"""Extração estruturada de ``perfil.json`` (``CandidateProfile`` v2) via LLM com guardas anti-alucinação.

Fontes suportadas (FUT-3):
- Base principal: **1 Currículo Master** selecionado (``pt`` ou ``en``) ou 1 currículo avulso no modo standalone.
- Contexto adicional opcional: até **2 documentos complementares** (``.pdf``, ``.docx``, ``.txt``, ``.md``)
  e/ou **texto livre** digitado/colado pelo usuário.

A função :func:`extract_candidate_profile` **nunca** grava ``data/perfil.json`` em disco:
retorna apenas um rascunho validado + checklist de campos essenciais + avisos para revisão obrigatória.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from src.config import CandidateProfile
from src.resume.engine.ingestion import (
    MIN_RESUME_TEXT_CHARS,
    normalize_extracted_text,
    resume_data_to_raw_text,
)
from src.resume.engine.llm_client import NativeResumeLLMClient

MAX_CONTEXT_DOCUMENTS: int = 2
MAX_CONTEXT_TEXT_CHARS: int = 30_000
MIN_STANDALONE_CONTEXT_CHARS: int = MIN_RESUME_TEXT_CHARS

_E164_PHONE_RE = re.compile(r"^\+\d{8,15}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DIGITS_ONLY_RE = re.compile(r"\D+")
_URL_SCHEME_RE = re.compile(r"^https?://(?:www\.)?", re.IGNORECASE)
_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_PLACEHOLDER_STRINGS: frozenset[str] = frozenset(
    {
        "n/a",
        "na",
        "none",
        "null",
        "unknown",
        "tbd",
        "todo",
        "xxx",
        "nao informado",
        "nao informada",
        "a definir",
        "seu nome",
        "seu nome completo",
        "nome completo",
        "your name",
        "full name",
        "john doe",
        "jane doe",
        "email@example.com",
        "seu@email.com",
        "user@example.com",
        "example@example.com",
        "+5511999999999",
        "5511999999999",
        "00000-000",
        "00000000",
        "12345-678",
        "123.456.789-00",
        "000.000.000-00",
        "cidade",
        "estado",
        "uf",
        "cep",
        "https://github.com/username",
        "https://linkedin.com/in/username",
        "https://example.com",
    }
)

_SENIORITY_ALIASES: dict[str, str] = {
    "intern": "intern",
    "estagio": "intern",
    "estagiario": "intern",
    "estagiaria": "intern",
    "trainee": "intern",
    "junior": "junior",
    "jr": "junior",
    "entry": "junior",
    "mid": "mid",
    "mid-level": "mid",
    "mid level": "mid",
    "pleno": "mid",
    "pl": "mid",
    "senior": "senior",
    "sr": "senior",
    "staff": "staff",
    "principal": "principal",
    "lead": "lead",
    "tech lead": "lead",
}

_SKILL_LEVEL_ALIASES: dict[str, str] = {
    "beginner": "beginner",
    "iniciante": "beginner",
    "basic": "basic",
    "basico": "basic",
    "intermediate": "intermediate",
    "intermediario": "intermediate",
    "advanced": "advanced",
    "avancado": "advanced",
    "expert": "expert",
    "especialista": "expert",
}

_LANGUAGE_LEVEL_ALIASES: dict[str, str] = {
    "beginner": "beginner",
    "iniciante": "beginner",
    "a1": "beginner",
    "basic": "basic",
    "basico": "basic",
    "a2": "basic",
    "intermediate": "intermediate",
    "intermediario": "intermediate",
    "b1": "intermediate",
    "b2": "intermediate",
    "advanced": "advanced",
    "avancado": "advanced",
    "c1": "advanced",
    "fluent": "fluent",
    "fluente": "fluent",
    "c2": "fluent",
    "native": "native",
    "nativo": "native",
    "nativa": "native",
}

_CONTRACT_TYPE_ALIASES: dict[str, str] = {
    "clt": "CLT",
    "pj": "PJ",
    "contractor": "contractor",
    "freelance": "contractor",
    "freelancer": "contractor",
    "internship": "internship",
    "estagio": "internship",
    "other": "other",
    "outro": "other",
}

_WORK_MODEL_ALIASES: dict[str, str] = {
    "remote": "remote",
    "remoto": "remote",
    "home office": "remote",
    "hybrid": "hybrid",
    "hibrido": "hybrid",
    "onsite": "onsite",
    "on-site": "onsite",
    "presencial": "onsite",
}

_DIVERSITY_CUES_RE = re.compile(
    r"\b(?:pcd|deficienc|laudo|cid|autis|tea|libras|auditiv|visual|motora|fisica|"
    r"inss|reabilitad|diversidad|afirmativ|sexo|genero|cisgener|transgener|nao[\s-]?binar|"
    r"orientacao|heterossex|homossex|bissex|pansex|assex|lgbt|raca|etnia|ibge|"
    r"branc[oa]|pret[oa]|pard[oa]|amarel[oa]|indigena)\b",
    re.IGNORECASE,
)

PROFILE_EXTRACTION_SYSTEM_PROMPT = """You are a strict, factual candidate profile extractor for a Brazilian/international job application assistant.
Your task is to synthesize a valid CandidateProfile (schema_version: 2) JSON object ONLY from the candidate's primary resume and optional complementary context documents/notes provided by the user.

CRITICAL ANTI-HALLUCINATION RULES:
1. NEVER invent, guess, or use placeholder values for personal, sensitive, or operational fields:
   - Never fabricate CPF, national_id, date_of_birth, zip_code (CEP), phone number, email, URLs, salary amounts, notice_period_days, available_from, work_authorization, or diversity/PcD self-declarations.
   - If a required string field (full_name, email, phone, city, state, zip_code, primary_role, current_location) is NOT present in the provided sources, set it to "" (empty string). NEVER write "00000-000", "+5511999999999", "N/A", "Não informado", or example placeholders.
   - If an optional field is NOT present in the provided sources, set it to null (or [] for lists, {} for dicts).
2. SOURCE PRECEDENCE:
   - The PRIMARY RESUME is the factual source of truth for work experience, companies, titles, dates, education, projects, certifications, and core technical skills.
   - COMPLEMENTARY CONTEXT (attached documents and free-text notes written by the user) takes precedence for operational preferences and missing profile fields (salary expectations, contract_types, work_models, current city/CEP/phone, target_seniority, availability/notice_period_days, relocation, work_authorization, never_claim_skills, fixed_answers, diversity self-declaration, extra project details).
   - Never fabricate or erase career history dates/companies from the resume.
3. PHONE FORMAT:
   - When a phone number IS present in the sources, normalize it to E.164 if the country code is clear (e.g. Brazilian mobile "(11) 98765-4321" -> "+5511987654321"), using ONLY digits present in the source.
4. SKILLS & YEARS:
   - Only include skills explicitly supported by the resume or complementary context.
   - Estimate years_of_experience conservatively from the career timeline when not explicitly stated (use 0.5 or 1.0 when unsure rather than inflating).
   - Keep `familiar_concepts` only for technologies explicitly described as conceptual/studying/familiar, and `never_claim_skills` only if the user explicitly listed skills they do NOT want claimed.
5. STRICT SCHEMA COMPLIANCE:
   - Return a JSON object with exact shape: `{"profile": { ...CandidateProfile... }, "extraction_warnings": ["..."]}`.
   - Inside `profile`, DO NOT add any keys outside the exact CandidateProfile v2 schema below.

EXACT CandidateProfile v2 SCHEMA:
{
  "schema_version": 2,
  "target_seniority": ["string"],
  "personal": {
    "full_name": "string (empty '' if missing)",
    "preferred_name": "string | null",
    "email": "string (empty '' if missing)",
    "phone": "string E.164 (empty '' if missing)",
    "date_of_birth": "YYYY-MM-DD | null",
    "nationality": "string | null",
    "pronouns": "string | null",
    "cpf": "string | null (ONLY if explicitly present)",
    "national_id": "string | null (ONLY if explicitly present)",
    "city": "string (empty '' if missing)",
    "state": "string (empty '' if missing)",
    "country": "string (default 'Brasil' if Brazilian context, else country from source)",
    "zip_code": "string (empty '' if missing)"
  },
  "links": {
    "github": "string | null",
    "linkedin": "string | null",
    "portfolio": "string | null",
    "other": {"label": "url"}
  },
  "tech_stack": {
    "primary_role": "string (empty '' if missing)",
    "seniority": "intern | junior | mid | senior | staff | principal | lead",
    "total_years_of_experience": 0.0,
    "skills": [
      {
        "name": "string",
        "years_of_experience": 1.0,
        "level": "beginner | basic | intermediate | advanced | expert",
        "last_used_year": 2026,
        "professional": true
      }
    ],
    "familiar_concepts": ["string"],
    "certifications": ["string"]
  },
  "experience": [
    {
      "role": "string",
      "company": "string",
      "employment_type": "string | null",
      "location": "string | null",
      "start_date": "string (literal from source, e.g. '2022-03' or 'Mar 2022')",
      "end_date": "string | null",
      "current": false,
      "highlights": ["string"]
    }
  ],
  "education": [
    {
      "institution": "string",
      "degree": "string",
      "field_of_study": "string",
      "start_date": "string",
      "end_date": "string | null",
      "status": "string | null",
      "focus_areas": ["string"],
      "gpa_local": null,
      "gpa_local_scale": 10.0,
      "gpa_us": null
    }
  ],
  "projects": [
    {
      "name": "string",
      "role": "string | null",
      "url": "string | null",
      "start_date": "string | null",
      "end_date": "string | null",
      "current": false,
      "highlights": ["string"]
    }
  ],
  "languages": [
    {
      "language": "string",
      "proficiency": "beginner | basic | intermediate | advanced | fluent | native"
    }
  ],
  "salary": {
    "currency": "BRL",
    "period": "monthly | yearly | hourly",
    "contract_types": ["CLT" | "PJ" | "contractor" | "internship" | "other"],
    "minimum": null,
    "target": null,
    "pj_minimum": null,
    "pj_target": null,
    "has_active_cnpj": null,
    "has_pj_experience": null,
    "negotiable": true,
    "usd_minimum": null,
    "usd_target": null,
    "usd_period": "monthly | yearly | hourly",
    "usd_brl_rate": null,
    "eur_minimum": null,
    "eur_target": null,
    "eur_period": "monthly | yearly | hourly",
    "eur_brl_rate": null,
    "accept_min_offer_above": null,
    "last_remuneration": null,
    "last_benefits": null,
    "prefer_not_disclose_last_salary": true,
    "max_salary_multiplier_hitl": null
  },
  "location": {
    "current_location": "string (empty '' if missing)",
    "work_models": ["remote" | "hybrid" | "onsite"],
    "hybrid_cities": ["string"],
    "onsite_cities": ["string"],
    "willing_to_relocate": false,
    "willing_to_travel": false,
    "require_explicit_work_model_for_remote": false,
    "relocation_targets": ["string"],
    "accepted_timezones": ["string"],
    "work_authorization": [
      {"country": "string", "authorized": true, "requires_sponsorship": false}
    ],
    "notice_period_days": null,
    "available_from": "YYYY-MM-DD | null"
  },
  "diversity": {
    "is_pcd": false,
    "pcd_types": ["fisica" | "auditiva" | "visual" | "intelectual" | "psicossocial" | "tea" | "multipla" | "reabilitado_inss"],
    "pcd_has_medical_report": null,
    "biological_sex": "feminino | masculino | intersexo | prefer_not_to_say | null",
    "gender_identity": "mulher_cis | mulher_trans | homem_cis | homem_trans | nao_binario | outro | prefer_not_to_say | null",
    "sexual_orientation": "heterossexual | homossexual | bissexual | pansexual | assexual | outro | prefer_not_to_say | null",
    "race_ethnicity": "branca | preta | parda | amarela | indigena | prefer_not_to_say | null"
  },
  "summary": "string | null",
  "open_questions": {},
  "strict_constraints": {
    "unknown_answer_policy": "leave_blank_and_flag_hitl | abort_application",
    "never_claim_skills": ["string"],
    "require_human_review_for": ["string"],
    "forbidden_actions": ["string"],
    "fixed_answers": {},
    "rules": ["string"]
  }
}

Return ONLY valid JSON without markdown commentary."""


@dataclass(slots=True)
class ContextDocumentInput:
    """Documento complementar já extraído para enriquecer a criação de perfil."""

    filename: str
    raw_text: str
    char_count: int = 0
    page_count: int | None = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.char_count:
            self.char_count = len(self.raw_text)


@dataclass(slots=True)
class ProfileGroundingReport:
    stripped_ungrounded_fields: list[str] = field(default_factory=list)
    placeholder_fields_cleared: list[str] = field(default_factory=list)
    ungrounded_skills_removed: list[str] = field(default_factory=list)

    @property
    def strict_checks_passed(self) -> bool:
        return not (
            self.stripped_ungrounded_fields
            or self.placeholder_fields_cleared
            or self.ungrounded_skills_removed
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "strict_checks_passed": self.strict_checks_passed,
            "stripped_ungrounded_fields": list(self.stripped_ungrounded_fields),
            "placeholder_fields_cleared": list(self.placeholder_fields_cleared),
            "ungrounded_skills_removed": list(self.ungrounded_skills_removed),
        }


@dataclass(slots=True)
class EssentialFieldCheck:
    id: str
    group: str
    label: str
    ok: bool
    message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "label": self.label,
            "ok": self.ok,
            "message": self.message,
        }


@dataclass(slots=True)
class ProfileExtractionResult:
    draft_profile: dict[str, Any]
    missing_essential_fields: list[str]
    essential_checks: list[EssentialFieldCheck]
    warnings: list[str]
    grounding: ProfileGroundingReport
    sources_used: list[dict[str, Any]]
    model: str
    llm_usage: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "draft_profile": self.draft_profile,
            "missing_essential_fields": list(self.missing_essential_fields),
            "essential_checks": [item.as_dict() for item in self.essential_checks],
            "warnings": list(self.warnings),
            "grounding": self.grounding.as_dict(),
            "sources_used": list(self.sources_used),
            "model": self.model,
            "llm_usage": list(self.llm_usage),
        }


def _fold_text(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _compact_alnum(value: str) -> str:
    return _ALNUM_RE.sub("", _fold_text(value))


def _is_placeholder(value: str | None) -> bool:
    if value is None:
        return False
    folded = _fold_text(value)
    if not folded:
        return False
    if folded in _PLACEHOLDER_STRINGS:
        return True
    if folded.startswith("example@") or folded.endswith("@example.com"):
        return True
    return False


def _digits_only(value: str) -> str:
    return _DIGITS_ONLY_RE.sub("", value or "")


def _phone_grounded(phone: str, source_digits: str, source_folded: str) -> bool:
    digits = _digits_only(phone)
    if len(digits) < 8:
        return False
    if digits in source_digits:
        return True
    # Aceita normalização E.164 (+55...) quando os últimos 8-11 dígitos locais existem na fonte
    for tail_len in (11, 10, 9, 8):
        if len(digits) >= tail_len and digits[-tail_len:] in source_digits:
            return True
    return _fold_text(phone) in source_folded


def _url_grounded(url: str, source_folded: str) -> bool:
    folded = _fold_text(url).rstrip("/")
    if not folded:
        return False
    without_scheme = _URL_SCHEME_RE.sub("", folded).rstrip("/")
    if without_scheme and without_scheme in source_folded:
        return True
    # Aceita match pelo path principal (ex.: github.com/usuario -> /usuario)
    parts = [part for part in without_scheme.split("/") if part]
    if len(parts) >= 2:
        host_and_handle = f"{parts[0]}/{parts[1]}"
        if host_and_handle in source_folded:
            return True
    return False


def _amount_grounded(amount: float | int, source_folded: str, source_digits: str) -> bool:
    if not math.isfinite(float(amount)):
        return False
    int_val = int(round(float(amount)))
    if int_val <= 0:
        return True
    str_int = str(int_val)
    if str_int in source_digits:
        return True
    # Suporta notações abreviadas comuns como "12k", "12.5k", "12,5k" ou "12 mil"
    if int_val >= 1000 and int_val % 100 == 0:
        thousands = int_val / 1000.0
        if thousands.is_integer():
            t_str = str(int(thousands))
            if re.search(rf"\b{re.escape(t_str)}\s*(?:k|mil)\b", source_folded):
                return True
        else:
            t_dot = f"{thousands:.1f}"
            t_comma = t_dot.replace(".", ",")
            if re.search(
                rf"\b(?:{re.escape(t_dot)}|{re.escape(t_comma)})\s*(?:k|mil)\b",
                source_folded,
            ):
                return True
    return False


def _skill_grounded(skill_name: str, source_folded: str, source_alnum: str) -> bool:
    folded = _fold_text(skill_name)
    if not folded:
        return False
    if len(folded) <= 2:
        return bool(
            re.search(rf"(?<![a-z0-9]){re.escape(folded)}(?![a-z0-9])", source_folded)
        )
    if folded in source_folded:
        return True
    compact = _compact_alnum(skill_name)
    if len(compact) >= 3 and compact in source_alnum:
        return True
    # Habilidades compostas como "Python (FastAPI)" ou "Node.js / Express"
    parts = [part.strip() for part in re.split(r"[/,()|]+", folded) if part.strip()]
    if len(parts) > 1:
        return any(_skill_grounded(part, source_folded, source_alnum) for part in parts)
    return False


def _nullify_empty(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _normalize_candidate_payload(parsed: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Extrai e normaliza benignamente campos nulos/enums antes da validação Pydantic."""
    llm_warnings: list[str] = []
    raw_warnings = parsed.get("extraction_warnings")
    if isinstance(raw_warnings, list):
        llm_warnings = [str(item).strip() for item in raw_warnings if str(item).strip()]

    candidate = parsed.get("profile") if isinstance(parsed.get("profile"), dict) else parsed
    data = json.loads(json.dumps(candidate))

    if not isinstance(data, dict):
        raise ValueError("Objeto 'profile' inválido na resposta da LLM.")

    data["schema_version"] = 2

    # Containers obrigatórios com defaults vazios seguros (sem inventar dados)
    personal = data.get("personal")
    if not isinstance(personal, dict):
        personal = {}
        data["personal"] = personal
    for req_str in ("full_name", "email", "phone", "city", "state", "zip_code"):
        if personal.get(req_str) is None:
            personal[req_str] = ""
    if not str(personal.get("country") or "").strip():
        personal["country"] = "Brasil"
    for opt_key in (
        "preferred_name",
        "date_of_birth",
        "nationality",
        "pronouns",
        "cpf",
        "national_id",
    ):
        if opt_key in personal:
            personal[opt_key] = _nullify_empty(personal[opt_key])

    links = data.get("links")
    if not isinstance(links, dict):
        links = {}
        data["links"] = links
    for opt_link in ("github", "linkedin", "portfolio"):
        if opt_link in links:
            links[opt_link] = _nullify_empty(links[opt_link])
    if links.get("other") is None:
        links["other"] = {}

    tech_stack = data.get("tech_stack")
    if not isinstance(tech_stack, dict):
        tech_stack = {}
        data["tech_stack"] = tech_stack
    if tech_stack.get("primary_role") is None:
        tech_stack["primary_role"] = ""
    raw_sen = _fold_text(str(tech_stack.get("seniority") or ""))
    tech_stack["seniority"] = _SENIORITY_ALIASES.get(raw_sen, raw_sen or "mid")
    if tech_stack.get("total_years_of_experience") in (None, ""):
        tech_stack["total_years_of_experience"] = 0.0
    if isinstance(tech_stack.get("skills"), list):
        clean_skills: list[dict[str, Any]] = []
        for item in tech_stack["skills"]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            raw_lvl = _fold_text(str(item.get("level") or "intermediate"))
            item["level"] = _SKILL_LEVEL_ALIASES.get(raw_lvl, raw_lvl or "intermediate")
            if item.get("years_of_experience") in (None, ""):
                item["years_of_experience"] = 0.0
            if "last_used_year" in item:
                item["last_used_year"] = _nullify_empty(item["last_used_year"])
            clean_skills.append(item)
        tech_stack["skills"] = clean_skills

    if isinstance(data.get("experience"), list):
        for exp in data["experience"]:
            if not isinstance(exp, dict):
                continue
            for opt_key in ("employment_type", "location", "end_date"):
                if opt_key in exp:
                    exp[opt_key] = _nullify_empty(exp[opt_key])
            if exp.get("start_date") is None:
                exp["start_date"] = ""

    if isinstance(data.get("education"), list):
        for edu in data["education"]:
            if not isinstance(edu, dict):
                continue
            for opt_key in ("end_date", "status", "gpa_local", "gpa_local_scale", "gpa_us"):
                if opt_key in edu:
                    edu[opt_key] = _nullify_empty(edu[opt_key])
            for req_key in ("institution", "degree", "field_of_study", "start_date"):
                if edu.get(req_key) is None:
                    edu[req_key] = ""

    if isinstance(data.get("projects"), list):
        for proj in data["projects"]:
            if not isinstance(proj, dict):
                continue
            for opt_key in ("role", "url", "start_date", "end_date"):
                if opt_key in proj:
                    proj[opt_key] = _nullify_empty(proj[opt_key])

    if isinstance(data.get("languages"), list):
        clean_langs: list[dict[str, Any]] = []
        for lang in data["languages"]:
            if not isinstance(lang, dict):
                continue
            lang_name = str(lang.get("language") or "").strip()
            if not lang_name:
                continue
            raw_prof = _fold_text(str(lang.get("proficiency") or "intermediate"))
            lang["proficiency"] = _LANGUAGE_LEVEL_ALIASES.get(
                raw_prof, raw_prof or "intermediate"
            )
            clean_langs.append(lang)
        data["languages"] = clean_langs

    salary = data.get("salary")
    if not isinstance(salary, dict):
        salary = {}
        data["salary"] = salary
    if not str(salary.get("currency") or "").strip():
        salary["currency"] = "BRL"
    if isinstance(salary.get("contract_types"), list):
        mapped_contracts: list[str] = []
        for ct in salary["contract_types"]:
            mapped = _CONTRACT_TYPE_ALIASES.get(_fold_text(str(ct)))
            if mapped and mapped not in mapped_contracts:
                mapped_contracts.append(mapped)
        salary["contract_types"] = mapped_contracts
    for opt_sal in (
        "minimum",
        "target",
        "pj_minimum",
        "pj_target",
        "has_active_cnpj",
        "has_pj_experience",
        "usd_minimum",
        "usd_target",
        "usd_brl_rate",
        "eur_minimum",
        "eur_target",
        "eur_brl_rate",
        "accept_min_offer_above",
        "last_remuneration",
        "last_benefits",
        "max_salary_multiplier_hitl",
    ):
        if opt_sal in salary:
            salary[opt_sal] = _nullify_empty(salary[opt_sal])

    location = data.get("location")
    if not isinstance(location, dict):
        location = {}
        data["location"] = location
    if location.get("current_location") is None:
        city = str(personal.get("city") or "").strip()
        state = str(personal.get("state") or "").strip()
        country = str(personal.get("country") or "").strip()
        parts = [p for p in (city, state, country) if p]
        location["current_location"] = ", ".join(parts) if city else ""
    if isinstance(location.get("work_models"), list):
        mapped_wm: list[str] = []
        for wm in location["work_models"]:
            mapped = _WORK_MODEL_ALIASES.get(_fold_text(str(wm)))
            if mapped and mapped not in mapped_wm:
                mapped_wm.append(mapped)
        location["work_models"] = mapped_wm
    for opt_loc in ("notice_period_days", "available_from"):
        if opt_loc in location:
            location[opt_loc] = _nullify_empty(location[opt_loc])

    diversity = data.get("diversity")
    if diversity is None or not isinstance(diversity, dict):
        data["diversity"] = {}
    else:
        for opt_div in (
            "pcd_has_medical_report",
            "biological_sex",
            "gender_identity",
            "sexual_orientation",
            "race_ethnicity",
        ):
            if opt_div in diversity:
                diversity[opt_div] = _nullify_empty(diversity[opt_div])

    if "summary" in data:
        data["summary"] = _nullify_empty(data["summary"])

    strict = data.get("strict_constraints")
    if not isinstance(strict, dict):
        data["strict_constraints"] = {}
    elif not str(strict.get("unknown_answer_policy") or "").strip():
        strict["unknown_answer_policy"] = "leave_blank_and_flag_hitl"

    return data, llm_warnings


def verify_and_sanitize_profile_draft(
    combined_source_text: str,
    candidate_profile: dict[str, Any],
) -> tuple[dict[str, Any], ProfileGroundingReport, list[str]]:
    """Aplica política anti-alucinação ao rascunho de ``CandidateProfile``.

    Remove valores placeholder e campos sensíveis/operacionais não ancorados nas fontes
    fornecidas pelo usuário (currículo base + documentos complementares + texto livre).
    """
    profile = json.loads(json.dumps(candidate_profile))
    source_folded = _fold_text(combined_source_text)
    source_digits = _digits_only(combined_source_text)
    source_alnum = _compact_alnum(combined_source_text)

    report = ProfileGroundingReport()
    warnings: list[str] = []

    personal = profile.setdefault("personal", {})

    # 1. Limpeza de placeholders em campos pessoais obrigatórios e opcionais
    for req_key in ("full_name", "email", "phone", "city", "state", "zip_code"):
        val = str(personal.get(req_key) or "").strip()
        if val and _is_placeholder(val):
            personal[req_key] = ""
            report.placeholder_fields_cleared.append(f"personal.{req_key}")

    for opt_key in ("preferred_name", "nationality", "pronouns", "cpf", "national_id"):
        val = personal.get(opt_key)
        if isinstance(val, str) and _is_placeholder(val):
            personal[opt_key] = None
            report.placeholder_fields_cleared.append(f"personal.{opt_key}")

    # 2. Grounding de contato e documentos sensíveis
    email = str(personal.get("email") or "").strip()
    if email and _fold_text(email) not in source_folded:
        personal["email"] = ""
        report.stripped_ungrounded_fields.append("personal.email")

    phone = str(personal.get("phone") or "").strip()
    if phone and not _phone_grounded(phone, source_digits, source_folded):
        personal["phone"] = ""
        report.stripped_ungrounded_fields.append("personal.phone")

    zip_code = str(personal.get("zip_code") or "").strip()
    if zip_code:
        zip_digits = _digits_only(zip_code)
        if len(zip_digits) < 5 or zip_digits not in source_digits:
            personal["zip_code"] = ""
            report.stripped_ungrounded_fields.append("personal.zip_code")

    cpf = personal.get("cpf")
    if isinstance(cpf, str) and cpf.strip():
        cpf_compact = re.sub(r"[\s.\-/]+", "", cpf).lower()
        if cpf_compact not in source_alnum:
            personal["cpf"] = None
            report.stripped_ungrounded_fields.append("personal.cpf")

    national_id = personal.get("national_id")
    if isinstance(national_id, str) and national_id.strip():
        nid_compact = _compact_alnum(national_id)
        if not nid_compact or nid_compact not in source_alnum:
            personal["national_id"] = None
            report.stripped_ungrounded_fields.append("personal.national_id")

    dob = personal.get("date_of_birth")
    if isinstance(dob, str) and dob.strip():
        dob_digits = _digits_only(dob)
        year_part = dob[:4]
        if (
            dob_digits not in source_digits
            and year_part not in source_digits
            and _fold_text(dob) not in source_folded
        ):
            personal["date_of_birth"] = None
            report.stripped_ungrounded_fields.append("personal.date_of_birth")

    # 3. Links profissionais
    links = profile.setdefault("links", {})
    for link_key in ("github", "linkedin", "portfolio"):
        val = links.get(link_key)
        if not isinstance(val, str) or not val.strip():
            continue
        if _is_placeholder(val):
            links[link_key] = None
            report.placeholder_fields_cleared.append(f"links.{link_key}")
        elif not _url_grounded(val, source_folded):
            links[link_key] = None
            report.stripped_ungrounded_fields.append(f"links.{link_key}")

    # 4. Valores salariais numéricos (nunca inventar)
    salary = profile.setdefault("salary", {})
    for sal_key in (
        "minimum",
        "target",
        "pj_minimum",
        "pj_target",
        "usd_minimum",
        "usd_target",
        "eur_minimum",
        "eur_target",
        "last_remuneration",
    ):
        val = salary.get(sal_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if not _amount_grounded(val, source_folded, source_digits):
                salary[sal_key] = None
                report.stripped_ungrounded_fields.append(f"salary.{sal_key}")

    # Garante invariantes target >= minimum após eventual limpeza
    for min_k, tgt_k in (
        ("minimum", "target"),
        ("pj_minimum", "pj_target"),
        ("usd_minimum", "usd_target"),
        ("eur_minimum", "eur_target"),
    ):
        mn, tg = salary.get(min_k), salary.get(tgt_k)
        if mn is not None and tg is not None and float(tg) < float(mn):
            salary[tgt_k] = mn
            warnings.append(
                f"Ajustado salary.{tgt_k} para ser maior ou igual a salary.{min_k}."
            )

    # 5. Diversidade & PcD: só manter preenchido se houver menção explícita nas fontes
    diversity = profile.setdefault("diversity", {})
    has_diversity_values = bool(
        diversity.get("is_pcd")
        or diversity.get("pcd_types")
        or diversity.get("pcd_has_medical_report") is not None
        or diversity.get("biological_sex")
        or diversity.get("gender_identity")
        or diversity.get("sexual_orientation")
        or diversity.get("race_ethnicity")
    )
    if has_diversity_values and not _DIVERSITY_CUES_RE.search(source_folded):
        profile["diversity"] = {
            "is_pcd": False,
            "pcd_types": [],
            "pcd_has_medical_report": None,
            "biological_sex": None,
            "gender_identity": None,
            "sexual_orientation": None,
            "race_ethnicity": None,
        }
        report.stripped_ungrounded_fields.append("diversity")

    # 6. Grounding de skills técnicas
    tech_stack = profile.setdefault("tech_stack", {})
    if isinstance(tech_stack.get("skills"), list):
        kept_skills: list[dict[str, Any]] = []
        for skill in tech_stack["skills"]:
            if not isinstance(skill, dict):
                continue
            name = str(skill.get("name") or "").strip()
            if not name:
                continue
            if _skill_grounded(name, source_folded, source_alnum):
                kept_skills.append(skill)
            else:
                report.ungrounded_skills_removed.append(name)
        tech_stack["skills"] = kept_skills

    # 7. Recompor current_location se city/state foram preenchidos e location ficou vazia
    location = profile.setdefault("location", {})
    if _is_placeholder(str(location.get("current_location") or "")):
        location["current_location"] = ""
        report.placeholder_fields_cleared.append("location.current_location")
    if not str(location.get("current_location") or "").strip():
        city = str(personal.get("city") or "").strip()
        state = str(personal.get("state") or "").strip()
        country = str(personal.get("country") or "").strip()
        if city:
            location["current_location"] = ", ".join(p for p in (city, state, country) if p)

    # 8. Mensagens claras sobre itens removidos / ausentes
    if report.placeholder_fields_cleared:
        warnings.append(
            "Placeholders removidos automaticamente (preencha na revisão): "
            + ", ".join(report.placeholder_fields_cleared)
            + "."
        )
    if report.stripped_ungrounded_fields:
        warnings.append(
            "Campos não encontrados nas fontes foram limpos pela política anti-alucinação: "
            + ", ".join(report.stripped_ungrounded_fields)
            + "."
        )
    if report.ungrounded_skills_removed:
        warnings.append(
            "Skills não localizadas literalmente nas fontes foram removidas: "
            + ", ".join(report.ungrounded_skills_removed[:10])
            + ("…" if len(report.ungrounded_skills_removed) > 10 else ".")
        )

    if salary.get("minimum") is None and salary.get("target") is None and salary.get("pj_minimum") is None and salary.get("usd_minimum") is None:
        warnings.append(
            "Pretensão salarial não encontrada nas fontes — recomendamos informar na revisão antes de rodar a triagem."
        )

    validated = CandidateProfile.model_validate(profile).model_dump(mode="json")
    return validated, report, warnings


def evaluate_essential_profile_fields(
    profile: dict[str, Any],
) -> tuple[list[str], list[EssentialFieldCheck]]:
    """Avalia o checklist de campos essenciais obrigatórios antes de confirmar/salvar."""
    personal = profile.get("personal") if isinstance(profile.get("personal"), dict) else {}
    tech_stack = profile.get("tech_stack") if isinstance(profile.get("tech_stack"), dict) else {}
    experience = profile.get("experience") if isinstance(profile.get("experience"), list) else []
    education = profile.get("education") if isinstance(profile.get("education"), list) else []
    location = profile.get("location") if isinstance(profile.get("location"), dict) else {}
    salary = profile.get("salary") if isinstance(profile.get("salary"), dict) else {}
    strict = (
        profile.get("strict_constraints")
        if isinstance(profile.get("strict_constraints"), dict)
        else {}
    )
    diversity = profile.get("diversity") if isinstance(profile.get("diversity"), dict) else {}

    full_name = str(personal.get("full_name") or "").strip()
    email = str(personal.get("email") or "").strip()
    phone = str(personal.get("phone") or "").strip()
    city = str(personal.get("city") or "").strip()
    state = str(personal.get("state") or "").strip()
    zip_code = str(personal.get("zip_code") or "").strip()

    primary_role = str(tech_stack.get("primary_role") or "").strip()
    seniority = str(tech_stack.get("seniority") or "").strip()
    total_years = tech_stack.get("total_years_of_experience")
    skills = tech_stack.get("skills") if isinstance(tech_stack.get("skills"), list) else []
    valid_skills = [s for s in skills if isinstance(s, dict) and str(s.get("name") or "").strip()]

    valid_exp = [
        item
        for item in experience
        if isinstance(item, dict)
        and str(item.get("role") or "").strip()
        and str(item.get("company") or "").strip()
        and str(item.get("start_date") or "").strip()
    ]
    valid_edu = [
        item
        for item in education
        if isinstance(item, dict)
        and str(item.get("institution") or "").strip()
        and str(item.get("degree") or "").strip()
        and str(item.get("start_date") or "").strip()
    ]
    exp_items_complete = all(
        isinstance(item, dict)
        and str(item.get("role") or "").strip()
        and str(item.get("company") or "").strip()
        and str(item.get("start_date") or "").strip()
        for item in experience
    )
    edu_items_complete = all(
        isinstance(item, dict)
        and str(item.get("institution") or "").strip()
        and str(item.get("degree") or "").strip()
        and str(item.get("start_date") or "").strip()
        for item in education
    )
    has_career_history = (len(valid_exp) > 0 or len(valid_edu) > 0) and exp_items_complete and edu_items_complete

    current_location = str(location.get("current_location") or "").strip()
    work_models = location.get("work_models") if isinstance(location.get("work_models"), list) else []
    contract_types = salary.get("contract_types") if isinstance(salary.get("contract_types"), list) else []
    unknown_policy = str(strict.get("unknown_answer_policy") or "").strip()
    pcd_valid = isinstance(diversity.get("is_pcd"), bool)

    checks = [
        EssentialFieldCheck(
            id="personal.full_name",
            group="Identidade & Contato",
            label="Nome completo",
            ok=len(full_name) >= 2 and not _is_placeholder(full_name),
            message=None if len(full_name) >= 2 else "Informe seu nome completo.",
        ),
        EssentialFieldCheck(
            id="personal.email",
            group="Identidade & Contato",
            label="E-mail válido",
            ok=bool(_EMAIL_RE.match(email)) and not _is_placeholder(email),
            message=None if _EMAIL_RE.match(email) else "Informe um e-mail de contato válido.",
        ),
        EssentialFieldCheck(
            id="personal.phone",
            group="Identidade & Contato",
            label="Telefone em formato E.164 (ex.: +5511988887777)",
            ok=bool(_E164_PHONE_RE.match(phone)) and not _is_placeholder(phone),
            message=None
            if _E164_PHONE_RE.match(phone)
            else "Informe o telefone com DDI no formato E.164 (ex.: +5511988887777).",
        ),
        EssentialFieldCheck(
            id="personal.city_state",
            group="Identidade & Contato",
            label="Cidade e Estado",
            ok=bool(city) and bool(state),
            message=None if (city and state) else "Preencha cidade e estado.",
        ),
        EssentialFieldCheck(
            id="personal.zip_code",
            group="Identidade & Contato",
            label="CEP / Código postal",
            ok=len(_digits_only(zip_code)) >= 5 and not _is_placeholder(zip_code),
            message=None
            if len(_digits_only(zip_code)) >= 5
            else "Informe seu CEP / código postal.",
        ),
        EssentialFieldCheck(
            id="tech_stack.primary_role",
            group="Stack & Senioridade",
            label="Cargo principal e senioridade",
            ok=bool(primary_role)
            and seniority in ("intern", "junior", "mid", "senior", "staff", "principal", "lead")
            and isinstance(total_years, (int, float))
            and not isinstance(total_years, bool)
            and float(total_years) >= 0,
            message=None
            if primary_role
            else "Defina cargo principal, senioridade e anos de experiência.",
        ),
        EssentialFieldCheck(
            id="tech_stack.skills",
            group="Stack & Senioridade",
            label="Pelo menos 1 skill técnica cadastrada",
            ok=len(valid_skills) >= 1,
            message=None
            if len(valid_skills) >= 1
            else "Adicione ao menos uma skill técnica em tech_stack.skills.",
        ),
        EssentialFieldCheck(
            id="career.history",
            group="Experiências & Formação",
            label="Histórico com datas e cargos/instituições preenchidos",
            ok=has_career_history,
            message=None
            if has_career_history
            else "Inclua ao menos 1 experiência ou formação com datas, cargo/curso e empresa/instituição.",
        ),
        EssentialFieldCheck(
            id="location.work_models",
            group="Localização, Modelo & Pretensão",
            label="Localização atual e modelo de trabalho",
            ok=bool(current_location) and len(work_models) >= 1,
            message=None
            if (current_location and len(work_models) >= 1)
            else "Preencha localização atual e selecione ao menos 1 modelo (Remoto/Híbrido/Presencial).",
        ),
        EssentialFieldCheck(
            id="salary.contract_types",
            group="Localização, Modelo & Pretensão",
            label="Tipo(s) de contrato (CLT / PJ / etc.)",
            ok=len(contract_types) >= 1,
            message=None
            if len(contract_types) >= 1
            else "Selecione ao menos um tipo de contrato aceito.",
        ),
        EssentialFieldCheck(
            id="diversity.is_pcd",
            group="Diversidade & Regras",
            label="Declaração PcD (Sim/Não) definida",
            ok=pcd_valid,
            message=None if pcd_valid else "Confirme o campo obrigatório PcD (Sim ou Não).",
        ),
        EssentialFieldCheck(
            id="strict_constraints.unknown_answer_policy",
            group="Diversidade & Regras",
            label="Política anti-alucinação configurada",
            ok=unknown_policy in ("leave_blank_and_flag_hitl", "abort_application"),
            message=None
            if unknown_policy in ("leave_blank_and_flag_hitl", "abort_application")
            else "Defina a política para perguntas desconhecidas.",
        ),
    ]

    missing = [check.id for check in checks if not check.ok]
    return missing, checks


def _build_extraction_prompt(
    *,
    primary_resume_text: str | None,
    primary_resume_structured: dict[str, Any] | None,
    primary_resume_label: str | None,
    context_documents: list[ContextDocumentInput],
    context_text: str,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Monta o prompt do usuário, corpus de grounding combinado e metadados das fontes."""
    sections: list[str] = []
    grounding_parts: list[str] = []
    sources_used: list[dict[str, Any]] = []

    clean_resume = normalize_extracted_text(primary_resume_text or "")
    structured_flat = (
        resume_data_to_raw_text(primary_resume_structured)
        if primary_resume_structured
        else ""
    )

    if clean_resume or primary_resume_structured:
        label = primary_resume_label or "Currículo principal"
        resume_block_parts: list[str] = [f"=== PRIMARY RESUME ({label}) ==="]
        if primary_resume_structured:
            resume_block_parts.append("Structured ResumeData JSON:")
            resume_block_parts.append(
                json.dumps(primary_resume_structured, ensure_ascii=False, indent=2)
            )
            grounding_parts.append(structured_flat)
            grounding_parts.append(json.dumps(primary_resume_structured, ensure_ascii=False))
        if clean_resume:
            resume_block_parts.append("Raw Resume Text:")
            resume_block_parts.append(clean_resume)
            grounding_parts.append(clean_resume)
        sections.append("\n".join(resume_block_parts))
        sources_used.append(
            {
                "kind": "primary_resume",
                "label": label,
                "char_count": len(clean_resume) or len(structured_flat),
                "has_structured_data": bool(primary_resume_structured),
            }
        )

    for idx, doc in enumerate(context_documents, start=1):
        clean_doc_text = normalize_extracted_text(doc.raw_text)
        if not clean_doc_text:
            continue
        sections.append(
            f"=== COMPLEMENTARY CONTEXT DOCUMENT {idx} ({doc.filename}) ===\n"
            f"{clean_doc_text}"
        )
        grounding_parts.append(clean_doc_text)
        sources_used.append(
            {
                "kind": "context_document",
                "label": doc.filename,
                "char_count": len(clean_doc_text),
                "page_count": doc.page_count,
            }
        )

    clean_context_text = normalize_extracted_text(context_text or "")
    if clean_context_text:
        sections.append(
            "=== ADDITIONAL USER CONTEXT NOTES (FREE TEXT — OPERATIONAL PRECEDENCE) ===\n"
            f"{clean_context_text}"
        )
        grounding_parts.append(clean_context_text)
        sources_used.append(
            {
                "kind": "context_text",
                "label": "Texto livre de contexto",
                "char_count": len(clean_context_text),
            }
        )

    user_prompt = (
        "Extract a complete, grounded CandidateProfile (schema_version: 2) JSON draft "
        "from the sources below.\n"
        "Remember: NEVER fabricate missing personal/sensitive/salary/diversity data. "
        "Leave missing required strings as '' and missing optional fields as null.\n\n"
        + "\n\n".join(sections)
        + "\n\nReturn ONLY the JSON object `{\"profile\": {...}, \"extraction_warnings\": [...]}`."
    )
    combined_grounding = "\n\n".join(part for part in grounding_parts if part)
    return user_prompt, combined_grounding, sources_used


async def extract_candidate_profile(
    *,
    llm_client: NativeResumeLLMClient,
    primary_resume_text: str | None = None,
    primary_resume_structured: dict[str, Any] | None = None,
    primary_resume_label: str | None = None,
    context_documents: list[ContextDocumentInput] | None = None,
    context_text: str = "",
) -> ProfileExtractionResult:
    """Gera um rascunho validado de ``CandidateProfile`` v2 sem gravar em disco."""
    docs = list(context_documents or [])
    if len(docs) > MAX_CONTEXT_DOCUMENTS:
        raise ValueError(
            f"É permitido anexar no máximo {MAX_CONTEXT_DOCUMENTS} documentos complementares "
            f"(recebidos: {len(docs)})."
        )

    clean_context = normalize_extracted_text(context_text or "")
    if len(clean_context) > MAX_CONTEXT_TEXT_CHARS:
        raise ValueError(
            f"O texto livre de contexto excede o limite de {MAX_CONTEXT_TEXT_CHARS:,} caracteres."
        )

    clean_resume = normalize_extracted_text(primary_resume_text or "")
    has_primary = bool(clean_resume or primary_resume_structured)
    total_context_chars = len(clean_context) + sum(len(d.raw_text.strip()) for d in docs)

    if not has_primary and total_context_chars < MIN_STANDALONE_CONTEXT_CHARS:
        raise ValueError(
            "Informe um Currículo Master (ou currículo avulso) ou forneça conteúdo suficiente "
            f"(mínimo {MIN_STANDALONE_CONTEXT_CHARS} caracteres) em documentos/texto de contexto."
        )

    user_prompt, combined_grounding, sources_used = _build_extraction_prompt(
        primary_resume_text=clean_resume,
        primary_resume_structured=primary_resume_structured,
        primary_resume_label=primary_resume_label,
        context_documents=docs,
        context_text=clean_context,
    )

    llm_warnings: list[str] = []

    def _validate_response(parsed: dict[str, Any]) -> dict[str, Any]:
        nonlocal llm_warnings
        normalized, extracted_warnings = _normalize_candidate_payload(parsed)
        validated = CandidateProfile.model_validate(normalized).model_dump(mode="json")
        llm_warnings = extracted_warnings
        return validated

    raw_validated = await llm_client.complete_json(
        prompt=user_prompt,
        system_prompt=PROFILE_EXTRACTION_SYSTEM_PROMPT,
        operation="extract_profile",
        max_tokens=6144,
        temperature=0.0,
        response_validator=_validate_response,
    )

    draft_profile, grounding, sanitizer_warnings = verify_and_sanitize_profile_draft(
        combined_grounding,
        raw_validated,
    )
    missing_fields, essential_checks = evaluate_essential_profile_fields(draft_profile)

    all_warnings: list[str] = []
    for doc in docs:
        for w in doc.warnings:
            msg = f"[{doc.filename}] {w}"
            if msg not in all_warnings:
                all_warnings.append(msg)
    for w in (*llm_warnings, *sanitizer_warnings):
        if w and w not in all_warnings:
            all_warnings.append(w)

    return ProfileExtractionResult(
        draft_profile=draft_profile,
        missing_essential_fields=missing_fields,
        essential_checks=essential_checks,
        warnings=all_warnings,
        grounding=grounding,
        sources_used=sources_used,
        model=llm_client.model,
        llm_usage=list(llm_client.usage_records),
    )


__all__ = [
    "ContextDocumentInput",
    "EssentialFieldCheck",
    "MAX_CONTEXT_DOCUMENTS",
    "MAX_CONTEXT_TEXT_CHARS",
    "MIN_STANDALONE_CONTEXT_CHARS",
    "ProfileExtractionResult",
    "ProfileGroundingReport",
    "evaluate_essential_profile_fields",
    "extract_candidate_profile",
    "verify_and_sanitize_profile_draft",
]
