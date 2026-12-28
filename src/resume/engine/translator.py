"""Tradução estruturada de Master CV entre os slots ``pt`` e ``en`` com guardas factuais.

Preserva estrutura, IDs, empresas, instituições, contatos, URLs, datas numéricas e
habilidades técnicas sem alucinar informações novas.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from src.resume.engine.ingestion import resume_data_to_raw_text
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.schemas import (
    SKILL_ROW_BREAK,
    ResumeData,
    has_meaningful_resume_content,
    normalize_resume_data,
)

MasterSlot = Literal["pt", "en"]

DEFAULT_SECTION_DISPLAY_NAMES: dict[MasterSlot, dict[str, str]] = {
    "pt": {
        "personalInfo": "Informações Pessoais",
        "summary": "Resumo",
        "workExperience": "Experiência",
        "education": "Formação",
        "personalProjects": "Projetos",
        "additional": "Habilidades e Certificações",
    },
    "en": {
        "personalInfo": "Personal Info",
        "summary": "Summary",
        "workExperience": "Experience",
        "education": "Education",
        "personalProjects": "Projects",
        "additional": "Skills & Awards",
    },
}

_SLOT_LANGUAGE_LABELS: dict[MasterSlot, str] = {
    "pt": "Brazilian Portuguese (PT-BR)",
    "en": "English (EN)",
}

_DIGITS_RE = re.compile(r"\d+")
_SKILL_LABEL_RE = re.compile(r"^([^,:：，、]{1,40})(:|：)(.*)$")

TRANSLATE_MASTER_SYSTEM_PROMPT = """You are a precise, strictly factual technical resume translator.
Your task is to translate a structured JSON resume from one language to another while keeping EVERY factual detail, date, company name, institution, contact detail, URL, metric, and technical skill intact.

NON-NEGOTIABLE RULES:
1. Return ONLY a single valid JSON object matching the exact schema and structure of the input resume.
2. NEVER invent, exaggerate, add, or remove work experiences, education items, projects, skills, certifications, metrics, or bullets.
3. Keep exact counts and order of entries in workExperience, education, personalProjects, and customSections, and keep the exact integer `id` of every item.
4. NEVER modify:
   - personalInfo.name, personalInfo.email, personalInfo.phone, personalInfo.website, personalInfo.linkedin, personalInfo.github
   - workExperience[*].company, workExperience[*].id, workExperience[*].condensed
   - education[*].institution, education[*].id
   - personalProjects[*].name, personalProjects[*].github, personalProjects[*].website, personalProjects[*].id
   - Numeric digits in dates (`years`) or metrics (e.g., percentages, dollar amounts, user counts, latencies).
5. For `years` fields, keep all digits/years identical and translate ONLY month names or "Present"/"Current" <-> "Atual" when applicable.
6. Translate natural-language prose faithfully and idiomatically into the target language:
   - personalInfo.title, personalInfo.location (country/city localization if appropriate)
   - summary
   - workExperience[*].title, workExperience[*].location, workExperience[*].description (same number of bullets!)
   - education[*].degree, education[*].description
   - personalProjects[*].role, personalProjects[*].description (same number of bullets!)
   - additional.languages, additional.certificationsTraining, additional.awards
   - In additional.technicalSkills: keep every technology/tool/framework name and every "---" separator intact; translate ONLY category label prefixes before ":" (e.g. "Linguagens:" <-> "Languages:").
   - customSections text/strings/items descriptions & titles, and sectionMeta[*].displayName.
7. Output valid JSON only — no markdown commentary outside JSON."""

TRANSLATE_MASTER_USER_PROMPT = """Translate the following Master Resume JSON from {source_language} to {target_language}.

Preserve the exact JSON structure, item IDs, array lengths, dates, numbers, company/institution names, URLs, and technical keywords. Translate ONLY natural-language prose into {target_language}.

SOURCE RESUME JSON:
```json
{resume_json}
```

Return the complete translated ResumeData JSON object."""


@dataclass(slots=True)
class MasterTranslationResult:
    """Resultado validado da tradução de um Master CV entre slots."""

    translated_data: dict[str, Any]
    raw_text: str
    source_slot: MasterSlot
    target_slot: MasterSlot
    model: str
    content_hash: str
    warnings: list[str] = field(default_factory=list)
    llm_usage: list[dict[str, Any]] = field(default_factory=list)


def _year_digits_match(source_years: Any, candidate_years: Any) -> bool:
    src = str(source_years or "").strip()
    cand = str(candidate_years or "").strip()
    if not src:
        return not cand
    if not cand:
        return False
    return _DIGITS_RE.findall(src) == _DIGITS_RE.findall(cand)


def _merge_translated_bullets(
    source_bullets: Any,
    candidate_bullets: Any,
    *,
    path: str,
    warnings: list[str],
) -> list[str]:
    src = [str(b).strip() for b in (source_bullets or []) if str(b).strip()]
    cand = (
        [str(b).strip() for b in candidate_bullets if str(b).strip()]
        if isinstance(candidate_bullets, list)
        else []
    )
    if not src:
        return []
    if len(cand) != len(src):
        warnings.append(
            f"{path}: contagem de bullets ajustada para preservar estrutura original "
            f"({len(cand)} -> {len(src)})."
        )
    merged: list[str] = []
    for idx, src_bullet in enumerate(src):
        if idx < len(cand) and cand[idx]:
            merged.append(cand[idx])
        else:
            merged.append(src_bullet)
    return merged


def _pair_entries_by_id_or_index(
    source_entries: list[dict[str, Any]],
    candidate_entries: list[dict[str, Any]],
) -> list[dict[str, Any] | None]:
    by_id: dict[int, dict[str, Any]] = {}
    for entry in candidate_entries:
        eid = entry.get("id")
        if isinstance(eid, int) and eid != 0 and eid not in by_id:
            by_id[eid] = entry

    paired: list[dict[str, Any] | None] = []
    for idx, src in enumerate(source_entries):
        src_id = src.get("id")
        if isinstance(src_id, int) and src_id != 0 and src_id in by_id:
            paired.append(by_id[src_id])
        elif idx < len(candidate_entries):
            paired.append(candidate_entries[idx])
        else:
            paired.append(None)
    return paired


def _preserve_technical_skills(
    source_skills: list[str],
    candidate_skills: list[str],
    warnings: list[str],
) -> list[str]:
    if not source_skills:
        return []
    if len(candidate_skills) != len(source_skills):
        warnings.append(
            "additional.technicalSkills: contagem de itens preservada do currículo original."
        )
        # Mantém ordem/separadores originais e aproveita apenas labels traduzidos se alinhados
        return list(source_skills)

    merged: list[str] = []
    for src_item, cand_item in zip(source_skills, candidate_skills):
        src_clean = src_item.strip()
        cand_clean = cand_item.strip()
        if src_clean == SKILL_ROW_BREAK:
            merged.append(SKILL_ROW_BREAK)
            continue
        src_match = _SKILL_LABEL_RE.match(src_clean)
        cand_match = _SKILL_LABEL_RE.match(cand_clean)
        if src_match and cand_match:
            # Permite traduzir o rótulo antes de ":" mantendo o valor técnico original se vazio
            new_label = cand_match.group(1).strip() or src_match.group(1).strip()
            src_rest = src_match.group(3)
            cand_rest = cand_match.group(3)
            if src_rest.strip():
                # Preserva a lista de tecnologias original para evitar perda/alucinação
                merged.append(f"{new_label}:{src_rest}")
            else:
                merged.append(f"{new_label}:{cand_rest}" if cand_rest.strip() else f"{new_label}:")
        else:
            # Para tokens técnicos avulsos, mantém o original para não corromper nomes de stack
            merged.append(src_clean)
    return merged


def preserve_translated_facts(
    source: dict[str, Any],
    candidate: dict[str, Any],
    *,
    target_slot: MasterSlot,
) -> tuple[dict[str, Any], list[str]]:
    """Aplica guardas determinísticos garantindo fidelidade estrutural e factual na tradução."""
    warnings: list[str] = []
    src = normalize_resume_data(ResumeData.model_validate(source).model_dump(mode="json"))
    cand_raw = candidate if isinstance(candidate, dict) else {}
    cand = normalize_resume_data(ResumeData.model_validate(cand_raw).model_dump(mode="json"))

    result = copy.deepcopy(src)

    # 1. PersonalInfo: apenas title e location podem ser traduzidos
    src_pi = src.get("personalInfo") or {}
    cand_pi = cand.get("personalInfo") or {}
    merged_pi = copy.deepcopy(src_pi)
    if str(src_pi.get("title") or "").strip() and str(cand_pi.get("title") or "").strip():
        merged_pi["title"] = str(cand_pi["title"]).strip()
    if str(src_pi.get("location") or "").strip() and str(cand_pi.get("location") or "").strip():
        merged_pi["location"] = str(cand_pi["location"]).strip()
    result["personalInfo"] = merged_pi

    # 2. Summary
    if str(src.get("summary") or "").strip():
        cand_summary = str(cand.get("summary") or "").strip()
        if cand_summary:
            result["summary"] = cand_summary
        else:
            warnings.append("summary: tradução vazia; mantido texto original.")

    # 3. Work Experience
    src_work = [e for e in (src.get("workExperience") or []) if isinstance(e, dict)]
    cand_work = [e for e in (cand.get("workExperience") or []) if isinstance(e, dict)]
    paired_work = _pair_entries_by_id_or_index(src_work, cand_work)
    merged_work: list[dict[str, Any]] = []
    for idx, (src_entry, cand_entry) in enumerate(zip(src_work, paired_work)):
        item = copy.deepcopy(src_entry)
        if cand_entry is None:
            warnings.append(f"workExperience[{idx}]: entrada ausente na tradução; mantido original.")
            merged_work.append(item)
            continue
        if str(src_entry.get("title") or "").strip() and str(cand_entry.get("title") or "").strip():
            item["title"] = str(cand_entry["title"]).strip()
        if str(src_entry.get("location") or "").strip() and str(cand_entry.get("location") or "").strip():
            item["location"] = str(cand_entry["location"]).strip()
        if _year_digits_match(src_entry.get("years"), cand_entry.get("years")):
            if str(cand_entry.get("years") or "").strip():
                item["years"] = str(cand_entry["years"]).strip()
        else:
            warnings.append(
                f"workExperience[{idx}].years: dígitos de data divergentes; restaurada data original."
            )
        item["description"] = _merge_translated_bullets(
            src_entry.get("description"),
            cand_entry.get("description"),
            path=f"workExperience[{idx}].description",
            warnings=warnings,
        )
        merged_work.append(item)
    result["workExperience"] = merged_work

    # 4. Education
    src_edu = [e for e in (src.get("education") or []) if isinstance(e, dict)]
    cand_edu = [e for e in (cand.get("education") or []) if isinstance(e, dict)]
    paired_edu = _pair_entries_by_id_or_index(src_edu, cand_edu)
    merged_edu: list[dict[str, Any]] = []
    for idx, (src_entry, cand_entry) in enumerate(zip(src_edu, paired_edu)):
        item = copy.deepcopy(src_entry)
        if cand_entry is None:
            warnings.append(f"education[{idx}]: entrada ausente na tradução; mantido original.")
            merged_edu.append(item)
            continue
        if str(src_entry.get("degree") or "").strip() and str(cand_entry.get("degree") or "").strip():
            item["degree"] = str(cand_entry["degree"]).strip()
        if _year_digits_match(src_entry.get("years"), cand_entry.get("years")):
            if str(cand_entry.get("years") or "").strip():
                item["years"] = str(cand_entry["years"]).strip()
        else:
            warnings.append(
                f"education[{idx}].years: dígitos de data divergentes; restaurada data original."
            )
        if str(src_entry.get("description") or "").strip() and str(cand_entry.get("description") or "").strip():
            item["description"] = str(cand_entry["description"]).strip()
        merged_edu.append(item)
    result["education"] = merged_edu

    # 5. Personal Projects
    src_proj = [e for e in (src.get("personalProjects") or []) if isinstance(e, dict)]
    cand_proj = [e for e in (cand.get("personalProjects") or []) if isinstance(e, dict)]
    paired_proj = _pair_entries_by_id_or_index(src_proj, cand_proj)
    merged_proj: list[dict[str, Any]] = []
    for idx, (src_entry, cand_entry) in enumerate(zip(src_proj, paired_proj)):
        item = copy.deepcopy(src_entry)
        if cand_entry is None:
            warnings.append(f"personalProjects[{idx}]: entrada ausente na tradução; mantido original.")
            merged_proj.append(item)
            continue
        if str(src_entry.get("role") or "").strip() and str(cand_entry.get("role") or "").strip():
            item["role"] = str(cand_entry["role"]).strip()
        if _year_digits_match(src_entry.get("years"), cand_entry.get("years")):
            if str(cand_entry.get("years") or "").strip():
                item["years"] = str(cand_entry["years"]).strip()
        else:
            warnings.append(
                f"personalProjects[{idx}].years: dígitos de data divergentes; restaurada data original."
            )
        item["description"] = _merge_translated_bullets(
            src_entry.get("description"),
            cand_entry.get("description"),
            path=f"personalProjects[{idx}].description",
            warnings=warnings,
        )
        merged_proj.append(item)
    result["personalProjects"] = merged_proj

    # 6. Additional
    src_add = src.get("additional") or {}
    cand_add = cand.get("additional") or {}
    merged_add = copy.deepcopy(src_add)
    merged_add["technicalSkills"] = _preserve_technical_skills(
        [str(x) for x in (src_add.get("technicalSkills") or [])],
        [str(x) for x in (cand_add.get("technicalSkills") or [])],
        warnings,
    )
    for field_name in ("languages", "certificationsTraining", "awards"):
        src_list = [str(x).strip() for x in (src_add.get(field_name) or []) if str(x).strip()]
        cand_list = [str(x).strip() for x in (cand_add.get(field_name) or []) if str(x).strip()]
        if src_list:
            if len(cand_list) == len(src_list):
                merged_add[field_name] = cand_list
            else:
                merged_add[field_name] = [
                    cand_list[i] if i < len(cand_list) and cand_list[i] else src_list[i]
                    for i in range(len(src_list))
                ]
                warnings.append(
                    f"additional.{field_name}: contagem ajustada para preservar original."
                )
    result["additional"] = merged_add

    # 7. Custom sections (preserva chaves e sectionType)
    src_custom = src.get("customSections") or {}
    cand_custom = cand.get("customSections") or {}
    merged_custom: dict[str, Any] = {}
    for key, src_sec in src_custom.items():
        if not isinstance(src_sec, dict):
            merged_custom[key] = copy.deepcopy(src_sec)
            continue
        sec_copy = copy.deepcopy(src_sec)
        cand_sec = cand_custom.get(key) if isinstance(cand_custom, dict) else None
        if isinstance(cand_sec, dict):
            sec_type = src_sec.get("sectionType")
            if sec_type == "text":
                if str(src_sec.get("text") or "").strip() and str(cand_sec.get("text") or "").strip():
                    sec_copy["text"] = str(cand_sec["text"]).strip()
            elif sec_type == "stringList":
                src_strings = [str(x).strip() for x in (src_sec.get("strings") or []) if str(x).strip()]
                cand_strings = [str(x).strip() for x in (cand_sec.get("strings") or []) if str(x).strip()]
                if src_strings:
                    sec_copy["strings"] = [
                        cand_strings[i] if i < len(cand_strings) and cand_strings[i] else src_strings[i]
                        for i in range(len(src_strings))
                    ]
            elif sec_type == "itemList":
                src_items = [e for e in (src_sec.get("items") or []) if isinstance(e, dict)]
                cand_items = [e for e in (cand_sec.get("items") or []) if isinstance(e, dict)]
                paired_items = _pair_entries_by_id_or_index(src_items, cand_items)
                new_items: list[dict[str, Any]] = []
                for idx, (si, ci) in enumerate(zip(src_items, paired_items)):
                    item_copy = copy.deepcopy(si)
                    if ci is not None:
                        for f in ("title", "subtitle", "location"):
                            if str(si.get(f) or "").strip() and str(ci.get(f) or "").strip():
                                item_copy[f] = str(ci[f]).strip()
                        if _year_digits_match(si.get("years"), ci.get("years")) and str(ci.get("years") or "").strip():
                            item_copy["years"] = str(ci["years"]).strip()
                        item_copy["description"] = _merge_translated_bullets(
                            si.get("description"),
                            ci.get("description"),
                            path=f"customSections.{key}.items[{idx}].description",
                            warnings=warnings,
                        )
                    new_items.append(item_copy)
                sec_copy["items"] = new_items
        merged_custom[key] = sec_copy
    result["customSections"] = merged_custom

    # 8. sectionMeta: mantém estrutura/ordem/visibilidade e localiza displayName
    default_names = DEFAULT_SECTION_DISPLAY_NAMES[target_slot]
    cand_meta_by_key = {
        str(m.get("key")): str(m.get("displayName") or "").strip()
        for m in (cand.get("sectionMeta") or [])
        if isinstance(m, dict) and m.get("key")
    }
    merged_meta: list[dict[str, Any]] = []
    for meta in src.get("sectionMeta") or []:
        if not isinstance(meta, dict):
            continue
        meta_copy = copy.deepcopy(meta)
        key = str(meta_copy.get("key") or "")
        if key in default_names:
            meta_copy["displayName"] = default_names[key]
        elif key in cand_meta_by_key and cand_meta_by_key[key]:
            meta_copy["displayName"] = cand_meta_by_key[key]
        merged_meta.append(meta_copy)
    result["sectionMeta"] = merged_meta

    validated = ResumeData.model_validate(result).model_dump(mode="json")
    return normalize_resume_data(validated), warnings


async def translate_master_resume(
    source_data: dict[str, Any],
    *,
    source_slot: MasterSlot,
    target_slot: MasterSlot,
    llm_client: NativeResumeLLMClient,
) -> MasterTranslationResult:
    """Traduz ``source_data`` de ``source_slot`` para ``target_slot`` via OpenRouter."""
    if source_slot == target_slot:
        raise ValueError("Os slots de origem e destino da tradução devem ser diferentes.")
    if not has_meaningful_resume_content(source_data):
        raise ValueError(
            f"O slot de origem ({source_slot.upper()}) não possui currículo estruturado para tradução."
        )

    normalized_source = normalize_resume_data(
        ResumeData.model_validate(source_data).model_dump(mode="json")
    )

    user_prompt = TRANSLATE_MASTER_USER_PROMPT.format(
        source_language=_SLOT_LANGUAGE_LABELS[source_slot],
        target_language=_SLOT_LANGUAGE_LABELS[target_slot],
        resume_json=json.dumps(normalized_source, ensure_ascii=False, indent=2),
    )

    def _validate_response(parsed: dict[str, Any]) -> dict[str, Any]:
        # Aceita resposta direta em formato ResumeData ou embrulhada em {"resume": {...}}
        candidate = parsed.get("resume") if isinstance(parsed.get("resume"), dict) else parsed
        validated = ResumeData.model_validate(candidate).model_dump(mode="json")
        if not has_meaningful_resume_content(validated):
            raise ValueError("LLM retornou currículo traduzido vazio.")
        return validated

    raw_translated = await llm_client.complete_json(
        prompt=user_prompt,
        system_prompt=TRANSLATE_MASTER_SYSTEM_PROMPT,
        operation=f"translate_master_{source_slot}_to_{target_slot}",
        max_tokens=6144,
        temperature=0.1,
        response_validator=_validate_response,
    )

    final_data, warnings = preserve_translated_facts(
        normalized_source,
        raw_translated,
        target_slot=target_slot,
    )
    raw_text = resume_data_to_raw_text(final_data)
    content_hash = hashlib.sha256(
        json.dumps(final_data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    return MasterTranslationResult(
        translated_data=final_data,
        raw_text=raw_text,
        source_slot=source_slot,
        target_slot=target_slot,
        model=llm_client.model,
        content_hash=content_hash,
        warnings=warnings,
        llm_usage=list(llm_client.usage_records),
    )
