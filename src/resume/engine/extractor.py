"""Extração estruturada de texto bruto de currículo para ``ResumeData`` via LLM.

Implementa o Fluxo 2 da Fase FUT-2 com política estrita anti-alucinação:
- Converte texto bruto (PDF/DOCX/TXT/MD colado ou enviado) no schema ``ResumeData``.
- Preserva datas literais, empresas, instituições, contatos, URLs e tecnologias
  exatamente como constam no documento fonte.
- Aplica checagens determinísticas pós-LLM (grounding de contatos, URLs, datas,
  entidades e skills técnicas) removendo contatos/skills inventados e emitindo
  avisos explícitos para revisão humana.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

from src.resume.engine.ingestion import MIN_RESUME_TEXT_CHARS, detect_resume_language
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.schemas import (
    SKILL_ROW_BREAK,
    ResumeData,
    _SKILL_LABEL_RE,
    _split_skill_items,
    has_meaningful_resume_content,
    normalize_resume_data,
)
from src.resume.engine.translator import DEFAULT_SECTION_DISPLAY_NAMES

MasterSlot = Literal["pt", "en"]

_SLOT_LANGUAGE_LABELS: dict[MasterSlot, str] = {
    "pt": "Brazilian Portuguese (PT-BR)",
    "en": "English (EN)",
}

_YEAR_4DIGIT_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_DIGITS_ONLY_RE = re.compile(r"\D+")
_WORD_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_URL_SCHEME_RE = re.compile(r"^https?://(?:www\.)?", re.IGNORECASE)
_PLACEHOLDER_VALUES: frozenset[str] = frozenset(
    {
        "n/a",
        "na",
        "none",
        "null",
        "unknown",
        "not specified",
        "not provided",
        "não informado",
        "nao informado",
        "não especificado",
        "nao especificado",
        "example@example.com",
        "email@example.com",
        "john.doe@example.com",
        "jane.doe@example.com",
        "seu-email@exemplo.com",
    }
)
_ENTITY_STOPWORDS: frozenset[str] = frozenset(
    {
        "de",
        "da",
        "do",
        "das",
        "dos",
        "e",
        "em",
        "the",
        "of",
        "and",
        "for",
        "at",
        "in",
        "inc",
        "llc",
        "ltd",
        "ltda",
        "sa",
        "s",
        "a",
        "co",
        "corp",
        "company",
    }
)

EXTRACT_MASTER_SYSTEM_PROMPT = """You are a strictly factual resume parser and structured data extractor.
Your ONLY job is to convert the provided raw resume text into a single valid JSON object conforming to the ResumeData schema below.

NON-NEGOTIABLE ANTI-HALLUCINATION RULES:
1. Extract ONLY facts explicitly written in the source resume text.
2. NEVER invent, infer, embellish, summarize into new claims, or guess missing fields.
   - If a field is absent in the source text (e.g. website, github, linkedin, summary, location, awards, certifications), leave it as "" (empty string), null (for optional URLs/descriptions), or [] (empty array).
   - NEVER use placeholders such as "N/A", "Not specified", or fake contact info.
3. Preserve dates (`years`) LITERALLY as written in the source document (exact years, months, ranges, and "Present"/"Atual"). NEVER infer missing months or modify digits.
4. Preserve company names, institution names, project names, contact info (name, email, phone, URLs), metrics/numbers, and technical skill names EXACTLY as written in the source text.
5. Keep the original language of the resume text (do NOT translate prose during extraction).
6. Split each work experience or project description into clean individual bullet strings in `description` (preserving all factual content and metrics without inventing outcomes).
7. Assign sequential integer `id` values starting at 1 (1, 2, 3...) within `workExperience`, `education`, and `personalProjects`.
8. In `additional.technicalSkills`:
   - Preserve grouped categories as `"Category: Skill1, Skill2"` when the resume groups skills by category, or plain skill names when listed flat.
   - NEVER add technologies that are not explicitly mentioned in the source resume text.
9. Put any distinct extra sections that do not fit the standard fields (e.g. Publications, Volunteering) under `customSections` only if present; otherwise set `"customSections": {}`.
10. Output ONLY a valid JSON object — no markdown prose or commentary outside JSON.

TARGET JSON SCHEMA (ResumeData):
{
  "personalInfo": {
    "name": "string",
    "title": "string (professional headline/role if present, else empty string)",
    "email": "string",
    "phone": "string",
    "location": "string",
    "website": "string or null",
    "linkedin": "string or null",
    "github": "string or null"
  },
  "summary": "string (professional summary/objective if present, else empty string)",
  "workExperience": [
    {
      "id": 1,
      "title": "string",
      "company": "string",
      "location": "string or null",
      "years": "string (literal date range from source)",
      "description": ["bullet 1", "bullet 2"],
      "descriptionStyles": ["bullet", "bullet"],
      "condensed": false
    }
  ],
  "education": [
    {
      "id": 1,
      "institution": "string",
      "degree": "string",
      "years": "string (literal date range from source)",
      "description": "string or null"
    }
  ],
  "personalProjects": [
    {
      "id": 1,
      "name": "string",
      "role": "string",
      "years": "string",
      "github": "string or null",
      "website": "string or null",
      "description": ["bullet 1"],
      "descriptionStyles": ["bullet"]
    }
  ],
  "additional": {
    "technicalSkills": ["Languages: Python, TypeScript", "Databases: PostgreSQL"],
    "languages": ["Portuguese (Native)", "English (Advanced)"],
    "certificationsTraining": ["AWS Certified Developer"],
    "awards": []
  },
  "customSections": {}
}"""

EXTRACT_MASTER_USER_PROMPT = """Extract the raw resume text below into the exact ResumeData JSON schema.
Target Master CV slot: {slot_label} ({target_language}).
Remember: preserve every date, company name, institution, contact detail, URL, number, and technical skill literally from the source text, and NEVER invent missing information.

RAW RESUME TEXT:
<<<RESUME_START>>>
{raw_text}
<<<RESUME_END>>>

Return ONLY the complete ResumeData JSON object."""


@dataclass(slots=True)
class ExtractionGroundingReport:
    """Relatório determinístico da política anti-alucinação pós-extração."""

    stripped_ungrounded_contacts: list[str] = field(default_factory=list)
    ungrounded_dates: list[str] = field(default_factory=list)
    ungrounded_entities: list[str] = field(default_factory=list)
    removed_ungrounded_skills: list[str] = field(default_factory=list)

    @property
    def strict_checks_passed(self) -> bool:
        return not (
            self.stripped_ungrounded_contacts
            or self.ungrounded_dates
            or self.ungrounded_entities
            or self.removed_ungrounded_skills
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "strict_checks_passed": self.strict_checks_passed,
            "stripped_ungrounded_contacts": list(self.stripped_ungrounded_contacts),
            "ungrounded_dates": list(self.ungrounded_dates),
            "ungrounded_entities": list(self.ungrounded_entities),
            "removed_ungrounded_skills": list(self.removed_ungrounded_skills),
        }


@dataclass(slots=True)
class MasterExtractionResult:
    """Resultado validado da extração estruturada de um Master CV via LLM."""

    structured_data: dict[str, Any]
    slot: MasterSlot
    model: str
    content_hash: str
    grounding: ExtractionGroundingReport
    warnings: list[str] = field(default_factory=list)
    llm_usage: list[dict[str, Any]] = field(default_factory=list)


def _fold_text(text: str) -> str:
    """Normaliza acentos, caixa e espaços para comparação determinística contra texto fonte."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().split())


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip().casefold()
    if not cleaned:
        return False
    if cleaned in _PLACEHOLDER_VALUES:
        return True
    if cleaned.startswith("[") and cleaned.endswith("]") and len(cleaned) <= 60:
        return True
    return False


def _email_grounded(email: str, raw_folded: str) -> bool:
    clean = _fold_text(email)
    return bool(clean) and clean in raw_folded


def _phone_grounded(phone: str, raw_digits: str) -> bool:
    digits = _DIGITS_ONLY_RE.sub("", phone or "")
    if len(digits) < 6:
        return False
    if digits in raw_digits:
        return True
    # Permite diferença de código do país (+55 / 0) comparando últimos 8 dígitos
    if len(digits) >= 8 and digits[-8:] in raw_digits:
        return True
    return False


def _url_grounded(url: str, raw_folded: str) -> bool:
    clean = _fold_text(url).strip().rstrip("/")
    if not clean:
        return False
    without_scheme = _URL_SCHEME_RE.sub("", clean).rstrip("/")
    if clean in raw_folded or (without_scheme and without_scheme in raw_folded):
        return True
    # Também aceita quando apenas o handle/path após domínio está presente (ex.: linkedin.com/in/foo)
    parts = [p for p in without_scheme.split("/") if p]
    if len(parts) >= 2:
        tail = "/".join(parts[-2:])
        if len(tail) >= 6 and tail in raw_folded:
            return True
    if parts and "." in parts[0] and len(parts[0]) >= 5 and parts[0] in raw_folded:
        if len(parts) == 1:
            return True
        if parts[-1] and len(parts[-1]) >= 3 and parts[-1] in raw_folded:
            return True
    return False


def _entity_grounded(entity: str, raw_folded: str, raw_tokens: set[str]) -> bool:
    clean = _fold_text(entity)
    if not clean:
        return True
    if clean in raw_folded:
        return True
    tokens = [
        tok for tok in _WORD_TOKEN_RE.findall(clean)
        if len(tok) >= 2 and tok not in _ENTITY_STOPWORDS
    ]
    if not tokens:
        return True
    matched = sum(1 for tok in tokens if tok in raw_tokens or tok in raw_folded)
    # Exige maioria significativa dos tokens da empresa/instituição no texto fonte
    if len(tokens) == 1:
        return matched == 1
    return (matched / len(tokens)) >= 0.6


def _skill_grounded(skill: str, raw_folded: str, raw_alnum_compact: str) -> bool:
    clean = _fold_text(skill)
    if not clean:
        return False

    # Verifica correspondência direta respeitando fronteiras para tokens curtos (ex.: "C", "R", "Go")
    def _token_present(term: str) -> bool:
        t = term.strip()
        if not t:
            return False
        if len(t) <= 2 and t.isalpha():
            return bool(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", raw_folded))
        if t in raw_folded:
            return True
        # Trata variações como "Node.js" vs "NodeJS", "Next.js" vs "NextJS", "CI/CD" vs "CI CD"
        compact = re.sub(r"[^a-z0-9+#]", "", t)
        if len(compact) >= 3 and compact in raw_alnum_compact:
            return True
        return False

    if _token_present(clean):
        return True

    # Para habilidades compostas como "Python (FastAPI, Django)" ou "AWS / GCP"
    sub_parts = [
        part.strip()
        for part in re.split(r"[()/,|&]+", clean)
        if part.strip()
    ]
    if len(sub_parts) > 1:
        # Aceita se todas as partes substantivas (len >= 2) aparecerem no texto fonte
        substantive = [p for p in sub_parts if len(p) >= 2]
        if substantive and all(_token_present(p) for p in substantive):
            return True
    return False


def _filter_ungrounded_technical_skills(
    skills: list[str],
    *,
    raw_folded: str,
    raw_alnum_compact: str,
    removed_out: list[str],
) -> list[str]:
    cleaned: list[str] = []
    for entry in skills:
        if not isinstance(entry, str):
            continue
        stripped = entry.strip()
        if not stripped:
            continue
        if stripped == SKILL_ROW_BREAK:
            cleaned.append(stripped)
            continue

        match = _SKILL_LABEL_RE.match(stripped)
        if match and match.group(1).strip():
            label = match.group(1).strip()
            rest = (match.group(2) or match.group(3) or "").strip()
            if not rest:
                cleaned.append(f"{label}:")
                continue
            items = _split_skill_items(rest)
            kept: list[str] = []
            for item in items:
                if _skill_grounded(item, raw_folded, raw_alnum_compact):
                    kept.append(item)
                else:
                    removed_out.append(item)
            if kept:
                cleaned.append(f"{label}: {', '.join(kept)}")
            continue

        if _skill_grounded(stripped, raw_folded, raw_alnum_compact):
            cleaned.append(stripped)
        else:
            removed_out.append(stripped)

    # Remove separadores "---" soltos nas pontas ou duplicados após remoção de skills
    compact_out: list[str] = []
    for item in cleaned:
        if item == SKILL_ROW_BREAK:
            if not compact_out or compact_out[-1] == SKILL_ROW_BREAK:
                continue
        compact_out.append(item)
    while compact_out and compact_out[-1] == SKILL_ROW_BREAK:
        compact_out.pop()
    return compact_out


def _localize_section_meta(
    data: dict[str, Any],
    *,
    target_slot: MasterSlot,
) -> dict[str, Any]:
    normalized = normalize_resume_data(data)
    localized_titles = DEFAULT_SECTION_DISPLAY_NAMES[target_slot]
    for meta in normalized.get("sectionMeta") or []:
        if isinstance(meta, dict):
            key = meta.get("key")
            if isinstance(key, str) and key in localized_titles:
                meta["displayName"] = localized_titles[key]
    return normalized


def _assign_sequential_ids(data: dict[str, Any]) -> None:
    for section_key in ("workExperience", "education", "personalProjects"):
        entries = data.get(section_key)
        if isinstance(entries, list):
            for idx, entry in enumerate(entries, start=1):
                if isinstance(entry, dict):
                    entry["id"] = idx
    custom = data.get("customSections")
    if isinstance(custom, dict):
        for section in custom.values():
            if isinstance(section, dict) and isinstance(section.get("items"), list):
                for idx, item in enumerate(section["items"], start=1):
                    if isinstance(item, dict):
                        item["id"] = idx


def verify_and_sanitize_extraction(
    raw_text: str,
    candidate_data: dict[str, Any],
    *,
    target_slot: MasterSlot,
) -> tuple[dict[str, Any], ExtractionGroundingReport, list[str]]:
    """Valida e higieniza ``candidate_data`` contra ``raw_text`` (anti-alucinação).

    - Remove contatos/URLs que não constam no texto fonte ou sejam placeholders.
    - Remove skills técnicas inventadas que não aparecem no texto fonte.
    - Sinaliza datas (anos 4 dígitos) e empresas/instituições não localizadas no texto fonte.
    - Garante IDs sequenciais e ``sectionMeta`` localizada para ``target_slot``.
    """
    validated = ResumeData.model_validate(candidate_data).model_dump(mode="json")
    data = copy.deepcopy(validated)
    _assign_sequential_ids(data)

    raw_folded = _fold_text(raw_text)
    raw_digits = _DIGITS_ONLY_RE.sub("", raw_text or "")
    raw_tokens = set(_WORD_TOKEN_RE.findall(raw_folded))
    raw_alnum_compact = re.sub(r"[^a-z0-9+#]", "", raw_folded)
    source_years = set(_YEAR_4DIGIT_RE.findall(raw_text or ""))

    report = ExtractionGroundingReport()
    warnings: list[str] = []

    # 1. Contatos & URLs em personalInfo
    personal = data.get("personalInfo") or {}
    if isinstance(personal, dict):
        for field_name in ("name", "title", "location"):
            val = str(personal.get(field_name) or "").strip()
            if val and _is_placeholder(val) and _fold_text(val) not in raw_folded:
                personal[field_name] = ""
                report.stripped_ungrounded_contacts.append(f"personalInfo.{field_name}")
                warnings.append(
                    f"personalInfo.{field_name}: valor placeholder '{val}' removido."
                )

        email = str(personal.get("email") or "").strip()
        if email and (_is_placeholder(email) or not _email_grounded(email, raw_folded)):
            personal["email"] = ""
            report.stripped_ungrounded_contacts.append(f"personalInfo.email ({email})")
            warnings.append(
                f"personalInfo.email ('{email}') removido por não constar no texto fonte."
            )

        phone = str(personal.get("phone") or "").strip()
        if phone and (_is_placeholder(phone) or not _phone_grounded(phone, raw_digits)):
            personal["phone"] = ""
            report.stripped_ungrounded_contacts.append(f"personalInfo.phone ({phone})")
            warnings.append(
                f"personalInfo.phone ('{phone}') removido por não constar no texto fonte."
            )

        for url_field in ("website", "linkedin", "github"):
            raw_url = personal.get(url_field)
            url = str(raw_url or "").strip()
            if url and (_is_placeholder(url) or not _url_grounded(url, raw_folded)):
                personal[url_field] = None
                report.stripped_ungrounded_contacts.append(
                    f"personalInfo.{url_field} ({url})"
                )
                warnings.append(
                    f"personalInfo.{url_field} ('{url}') removido por não constar no texto fonte."
                )
        data["personalInfo"] = personal

    # 2. Summary placeholder guard
    summary = str(data.get("summary") or "").strip()
    if summary and _is_placeholder(summary) and _fold_text(summary) not in raw_folded:
        data["summary"] = ""

    # 3. Datas e empresas em workExperience
    for idx, entry in enumerate(data.get("workExperience") or []):
        if not isinstance(entry, dict):
            continue
        years_val = str(entry.get("years") or "").strip()
        missing_years = [
            y for y in _YEAR_4DIGIT_RE.findall(years_val) if y not in source_years
        ]
        if missing_years:
            detail = f"workExperience[{idx}].years ('{years_val}'): ano(s) {', '.join(missing_years)}"
            report.ungrounded_dates.append(detail)
            warnings.append(
                f"{detail} não encontrado(s) no texto fonte — revise antes de confirmar."
            )
        company = str(entry.get("company") or "").strip()
        if company and not _entity_grounded(company, raw_folded, raw_tokens):
            detail = f"workExperience[{idx}].company ('{company}')"
            report.ungrounded_entities.append(detail)
            warnings.append(
                f"{detail} não localizado literalmente no texto fonte — revise."
            )

    # 4. Datas e instituições em education
    for idx, entry in enumerate(data.get("education") or []):
        if not isinstance(entry, dict):
            continue
        years_val = str(entry.get("years") or "").strip()
        missing_years = [
            y for y in _YEAR_4DIGIT_RE.findall(years_val) if y not in source_years
        ]
        if missing_years:
            detail = f"education[{idx}].years ('{years_val}'): ano(s) {', '.join(missing_years)}"
            report.ungrounded_dates.append(detail)
            warnings.append(
                f"{detail} não encontrado(s) no texto fonte — revise antes de confirmar."
            )
        institution = str(entry.get("institution") or "").strip()
        if institution and not _entity_grounded(institution, raw_folded, raw_tokens):
            detail = f"education[{idx}].institution ('{institution}')"
            report.ungrounded_entities.append(detail)
            warnings.append(
                f"{detail} não localizado literalmente no texto fonte — revise."
            )

    # 5. Datas e URLs em personalProjects
    for idx, entry in enumerate(data.get("personalProjects") or []):
        if not isinstance(entry, dict):
            continue
        years_val = str(entry.get("years") or "").strip()
        missing_years = [
            y for y in _YEAR_4DIGIT_RE.findall(years_val) if y not in source_years
        ]
        if missing_years:
            detail = f"personalProjects[{idx}].years ('{years_val}'): ano(s) {', '.join(missing_years)}"
            report.ungrounded_dates.append(detail)
            warnings.append(
                f"{detail} não encontrado(s) no texto fonte — revise antes de confirmar."
            )
        for url_field in ("github", "website"):
            url = str(entry.get(url_field) or "").strip()
            if url and (_is_placeholder(url) or not _url_grounded(url, raw_folded)):
                entry[url_field] = None
                report.stripped_ungrounded_contacts.append(
                    f"personalProjects[{idx}].{url_field} ({url})"
                )
                warnings.append(
                    f"personalProjects[{idx}].{url_field} ('{url}') removido por não constar no texto fonte."
                )

    # 6. Technical skills anti-hallucination filter
    additional = data.get("additional") or {}
    if isinstance(additional, dict):
        raw_skills = additional.get("technicalSkills") or []
        if isinstance(raw_skills, list) and raw_skills:
            filtered_skills = _filter_ungrounded_technical_skills(
                raw_skills,
                raw_folded=raw_folded,
                raw_alnum_compact=raw_alnum_compact,
                removed_out=report.removed_ungrounded_skills,
            )
            additional["technicalSkills"] = filtered_skills
            if report.removed_ungrounded_skills:
                preview = ", ".join(report.removed_ungrounded_skills[:8])
                suffix = (
                    f" (+{len(report.removed_ungrounded_skills) - 8})"
                    if len(report.removed_ungrounded_skills) > 8
                    else ""
                )
                warnings.append(
                    "Política anti-alucinação removeu skill(s) não encontradas no texto fonte: "
                    f"{preview}{suffix}."
                )
        data["additional"] = additional

    # 7. Aviso suave se o idioma detectado do texto fonte divergir do slot alvo
    detected_lang = detect_resume_language(raw_text)
    if detected_lang in ("pt", "en") and detected_lang != target_slot:
        slot_label = "Português (PT-BR)" if target_slot == "pt" else "Inglês (EN)"
        detected_label = "Português (PT-BR)" if detected_lang == "pt" else "Inglês (EN)"
        warnings.append(
            f"O texto extraído aparenta estar em {detected_label}, mas este slot é {slot_label}."
        )

    final_data = _localize_section_meta(
        ResumeData.model_validate(data).model_dump(mode="json"),
        target_slot=target_slot,
    )
    return final_data, report, warnings


async def extract_master_resume(
    raw_text: str,
    *,
    target_slot: MasterSlot,
    llm_client: NativeResumeLLMClient,
) -> MasterExtractionResult:
    """Converte ``raw_text`` em ``ResumeData`` estruturado via LLM com checagem factual."""
    cleaned_raw = (raw_text or "").strip()
    if len(cleaned_raw) < MIN_RESUME_TEXT_CHARS:
        raise ValueError(
            f"Texto fonte muito curto para extração ({len(cleaned_raw)} caracteres; "
            f"mínimo: {MIN_RESUME_TEXT_CHARS})."
        )

    slot_label = "Master PT-BR" if target_slot == "pt" else "Master EN"
    user_prompt = EXTRACT_MASTER_USER_PROMPT.format(
        slot_label=slot_label,
        target_language=_SLOT_LANGUAGE_LABELS[target_slot],
        raw_text=cleaned_raw,
    )

    def _validate_response(parsed: dict[str, Any]) -> dict[str, Any]:
        # Aceita resposta direta em formato ResumeData ou embrulhada em {"resume": {...}}
        candidate = parsed.get("resume") if isinstance(parsed.get("resume"), dict) else parsed
        validated = ResumeData.model_validate(candidate).model_dump(mode="json")
        if not has_meaningful_resume_content(validated):
            raise ValueError("LLM retornou ResumeData vazio após extração.")
        return validated

    raw_extracted = await llm_client.complete_json(
        prompt=user_prompt,
        system_prompt=EXTRACT_MASTER_SYSTEM_PROMPT,
        operation=f"extract_master_{target_slot}",
        max_tokens=6144,
        temperature=0.0,
        response_validator=_validate_response,
    )

    final_data, grounding, warnings = verify_and_sanitize_extraction(
        cleaned_raw,
        raw_extracted,
        target_slot=target_slot,
    )
    if not has_meaningful_resume_content(final_data):
        raise ValueError(
            "A extração não produziu dados factuais aproveitáveis após validação anti-alucinação."
        )

    content_hash = hashlib.sha256(
        json.dumps(final_data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    return MasterExtractionResult(
        structured_data=final_data,
        slot=target_slot,
        model=llm_client.model,
        content_hash=content_hash,
        grounding=grounding,
        warnings=warnings,
        llm_usage=list(llm_client.usage_records),
    )


__all__ = [
    "EXTRACT_MASTER_SYSTEM_PROMPT",
    "EXTRACT_MASTER_USER_PROMPT",
    "ExtractionGroundingReport",
    "MasterExtractionResult",
    "extract_master_resume",
    "verify_and_sanitize_extraction",
]
