"""Classificador de aderência vaga x candidato via OpenRouter (``AsyncOpenAI``).

Avalia vagas em ``JD_FETCHED`` comparando ``raw_jd`` contra ``data/perfil.json``:
- ``REJECT`` ou ``match_score < 65`` -> ``TRIAGED_OUT``
- ``APPROVE`` (com ``match_score >= 65``) -> ``TRIAGED_IN``

Aplica travas determinísticas (pré e pós-LLM):
- ``TITLE_EXCLUDE_PATTERNS`` (sênior, sr., staff, principal, tech lead, especialista,
  estágio, estagiário(a), suporte) + áreas não-TI.
- Rejeição automática quando a JD exigir senioridade Sênior/Especialista/Tech Lead/Staff/Principal
  ou mais de 4 anos de experiência, independentemente do score de stack técnica.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import re
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from src.config import (
    DEFAULT_TITLE_EXCLUDE_PATTERNS,
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    load_profile,
    match_excluded_title,
    matches_included_title,
)
from src.db import JobRepository
from src.llm.jev_client import JevClient
from src.logging_utils import get_active_session

logger = logging.getLogger(__name__)

_MAX_JD_PROMPT_CHARS = 18_000
_MAX_JEV_JD_CHARS = 3_000
_MAX_LLM_ATTEMPTS = 3
_JEV_REASONING_PREFIX = "[Jev pre-filter]"
_JEV_ONLY_APPROVE_PREFIX = "[Jev only]"
_JEV_TRIAGE_SCORE_CRITERIA: tuple[str, ...] = (
    "Incompatível: senioridade Sênior/Staff/Principal/Tech Lead/Especialista/Estágio/Suporte/não-TI, ",
    "anos de experiência acima do limite, tecnologia proibida ou modelo presencial incompatível",
    "Aderência muito baixa: mesma área geral mas requisitos centrais ou stack principal divergem fortemente",
    "Limítrofe ou incerta: informação parcial ou requisitos mistos que exigem análise detalhada no Estágio 2",
    "Boa aderência: senioridade e experiência dentro do limite com bom alinhamento de stack e modelo",
    "Excelente aderência: vaga Júnior/Pleno totalmente alinhada à stack principal, experiência e modelo",
)

_JOVEM_APRENDIZ_RE = re.compile(r"\bjovem\s+aprendiz\b", re.IGNORECASE)
_TECH_SUPPORT_EXTRA_RE = re.compile(
    r"\b(?:help\s*desk|service\s*desk|field\s+service|atendimento\s+ao\s+cliente|customer\s+support)\b",
    re.IGNORECASE,
)
_NON_IT_TITLE_RE = re.compile(
    r"^(?:"
    r"vendedor(?:a)?|consultor(?:a)?\s+comercial|executivo(?:a)?\s+de\s+vendas"
    r"|assistente\s+administrativo|auxiliar\s+administrativo|recepcionista"
    r"|analista\s+cont[aá]bil|analista\s+fiscal|analista\s+de\s+rh"
    r"|advogad[oa]|enfermeir[oa]|motorista|operador(?:a)?\s+de\s+caixa"
    r")\b",
    re.IGNORECASE,
)

# Expressões explícitas de anos mínimos de experiência exigidos na JD.
# Evita falsos positivos como "empresa com 15 anos de mercado".
_MORE_THAN_N_YEARS_RE = re.compile(
    r"(?:"
    r"(?:mais\s+de|acima\s+de|superior\s+a)\s+(\d{1,2})\s*anos?\s+de\s+(?:experi[êe]ncia|atua[çc][ãa]o|viv[êe]ncia)"
    r"|(?:more\s+than|over)\s+(\d{1,2})\s*years?\s+(?:of\s+)?(?:[a-z\-]+\s+){0,2}experience"
    r")",
    re.IGNORECASE,
)

_MIN_YEARS_EXPERIENCE_RE = re.compile(
    r"(?:"
    # PT: "5+ anos de experiência", "mínimo de 5 anos de experiência", "5 a 7 anos de experiência"
    r"(?<!até\s)(?<!ate\s)(?<!a\s)(?<!-\s)(?<!–\s)"
    r"(\d{1,2})\s*(?:\+|\s*ou\s+mais|\s*(?:a|até|-|–)\s*\d{1,2})?\s*anos?\s+de\s+"
    r"(?:experi[êe]ncia|atua[çc][ãa]o|viv[êe]ncia)"
    # PT: "experiência mínima de 5 anos" / "experiência comprovada de 6+ anos"
    r"|experi[êe]ncia\s+(?:m[íi]nima|comprovada|pr[ée]via|s[óo]lida)?\s*(?:de\s+)?"
    r"(?:pelo\s+menos\s+|no\s+m[íi]nimo\s+)?(\d{1,2})\s*\+?\s*anos?"
    # EN: "5+ years of experience", "minimum 5 years experience", "5-8 years of Python experience"
    r"|(?<!to\s)(?<!-\s)(?<!–\s)"
    r"(\d{1,2})\s*(?:\+|\s*(?:to|-|–)\s*\d{1,2})?\s*years?\s+(?:of\s+)?"
    r"(?:[a-z\-]+\s+){0,2}experience"
    r")",
    re.IGNORECASE,
)

# Declarações explícitas de senioridade incompatível no corpo da JD
# (ignora "Pleno-sênior" / "Mid-Senior level" padrão do LinkedIn).
_JD_EXPLICIT_SENIOR_RE = re.compile(
    r"(?:"
    r"(?:senioridade|n[íi]vel\s+do\s+cargo)\s*:\s*"
    r"(?!pleno[\s/\-]+s[eê]nior|mid[\s/\-]+senior)"
    r"(s[eê]nior|senior|especialista|staff|principal|tech\s*lead)\b"
    r"|(?:buscamos|procuramos|vaga\s+(?:exclusiva\s+)?para|oportunidade\s+para)\s+"
    r"(?:um[a]?\s+|pessoa\s+)?"
    r"(?:desenvolvedor(?:a)?|engenheiro(?:a)?(?:\s+de\s+software)?|dev|software\s+engineer|analista)"
    r"\s+(s[eê]nior|senior|staff|principal|especialista|tech\s*lead)\b"
    r")",
    re.IGNORECASE,
)

_DISQUALIFIED_SENIORITY_LABELS_RE = re.compile(
    r"^(?:s[eê]nior|senior|sr\.?|staff|principal|tech\s*lead|especialista|lead|intern|est[aá]gio|estagi[aá]ri[oa])$",
    re.IGNORECASE,
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class RequirementAuditItem(BaseModel):
    """Auditoria individual de um requisito obrigatório/central da JD contra o perfil."""

    model_config = ConfigDict(str_strip_whitespace=True)

    requirement: str = Field(min_length=1)
    status: Literal["MET", "PARTIAL", "ADJACENT", "MISSING"]
    profile_evidence: str | None = None

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, value: Any) -> Any:
        if isinstance(value, str):
            norm = value.strip().upper()
            aliases = {
                "ATENDIDO": "MET",
                "OK": "MET",
                "YES": "MET",
                "SIM": "MET",
                "PARCIAL": "PARTIAL",
                "ADJACENTE": "ADJACENT",
                "AUSENTE": "MISSING",
                "FALTA": "MISSING",
                "FALTANTE": "MISSING",
                "NOT_MET": "MISSING",
                "NOT MET": "MISSING",
                "UNMET": "MISSING",
                "NO": "MISSING",
                "NAO": "MISSING",
                "NÃO": "MISSING",
            }
            return aliases.get(norm, norm)
        return value

    @field_validator("profile_evidence", mode="before")
    @classmethod
    def _clean_evidence(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class TriageResult(BaseModel):
    """Saída estruturada e validada da avaliação de uma vaga."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1)
    company: str = Field(default="Não informada", min_length=1)
    required_seniority: str | None = None
    min_years_required: float | None = Field(default=None, ge=0.0, le=50.0)
    language_required: str | None = None
    work_model_stated: str | None = None
    mandatory_requirements_audit: list[RequirementAuditItem] = Field(default_factory=list)
    missing_requirements: list[str] = Field(default_factory=list)
    reasoning: str = Field(min_length=1)
    match_score: float = Field(ge=0.0, le=100.0)
    decision: Literal["APPROVE", "REJECT"]

    @field_validator("title", mode="before")
    @classmethod
    def _default_title(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "Vaga sem título"
        return str(value)

    @field_validator("company", mode="before")
    @classmethod
    def _default_company(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "Não informada"
        return str(value)

    @field_validator("language_required", "work_model_stated", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("decision", mode="before")
    @classmethod
    def _normalize_decision(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("mandatory_requirements_audit", mode="before")
    @classmethod
    def _coerce_audit(cls, value: Any) -> list[Any]:
        if value is None or not isinstance(value, list):
            return []
        cleaned: list[Any] = []
        for item in value:
            if isinstance(item, RequirementAuditItem):
                cleaned.append(item)
            elif isinstance(item, dict) and str(item.get("requirement") or "").strip():
                cleaned.append(item)
        return cleaned

    @field_validator("missing_requirements", mode="before")
    @classmethod
    def _coerce_missing(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    @model_validator(mode="after")
    def _sync_missing_from_audit(self) -> TriageResult:
        if not self.mandatory_requirements_audit:
            return self
        existing = list(self.missing_requirements)
        existing_norm = [_strip_accents(x).casefold() for x in existing]
        for item in self.mandatory_requirements_audit:
            if item.status not in ("MISSING", "PARTIAL"):
                continue
            req = item.requirement.strip()
            if not req:
                continue
            req_norm = _strip_accents(req).casefold()
            if any(
                req_norm == ex or req_norm in ex or ex in req_norm
                for ex in existing_norm
                if ex
            ):
                continue
            existing.append(req)
            existing_norm.append(req_norm)
        self.missing_requirements = existing
        return self


@dataclass(slots=True)
class TriageReport:
    jobs_evaluated: int = 0
    jobs_approved: int = 0
    jobs_rejected: int = 0
    jobs_hitl: int = 0
    jobs_failed: int = 0
    auto_rejected_rules: int = 0
    stage0_rejected_rules: int = 0
    stage1_jev_rejected: int = 0
    stage1_jev_fail_open: int = 0
    stage2_llm_evaluated: int = 0
    duration_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class JevClientProtocol(Protocol):
    """Contrato duck-typed para o cliente System 1 TypeSafe Jev."""

    async def score(
        self, state: Any, query: str, image_b64: str | None = None
    ) -> Any: ...


@dataclass(slots=True)
class _Stage1Outcome:
    result: TriageResult | None = None
    rejected_by_jev: bool = False
    failed_open: bool = False


# --------------------------------------------------------------------------- #
# Regras determinísticas de descarte rápido e trava pós-LLM
# --------------------------------------------------------------------------- #
_COMPANY_BIO_CLAUSE_RE = re.compile(
    r"(?:"
    r"\b(?:somos\s+uma?\s+|a\s+nossa\s+|uma?\s+)?(?:empresa|companhia|consultoria|fintech|healthtech|startup|grupo|marca)\s+(?:com\s+|h[aá]\s+)?"
    r"|\b(?:no|de)\s+mercado\b"
    r"|\bfundad[oa]\b"
    r"|\bpossui\b"
    r"|\bpioneir[oa]s?\b"
    r"|\brefer[êe]ncia\b"
    r"|\batua\s+h[áa]\b"
    r"|\bhist[óo]ria\b"
    r"|\bcompany\s+with\b"
    r"|\bin\s+the\s+market\b"
    r")",
    re.IGNORECASE,
)


def _enclosing_clause(text: str, start: int, end: int) -> str:
    left = max(text.rfind(sep, 0, start) for sep in (".", "\n", ";", "!"))
    right_candidates = [pos for sep in (".", "\n", ";", "!") if (pos := text.find(sep, end)) != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 : right]


def detect_jd_experience_or_seniority_violation(
    raw_jd: str | None,
    *,
    max_years: int = 4,
) -> str | None:
    """Inspeciona ``raw_jd`` em busca de exigência explícita > ``max_years`` anos ou cargo Sênior+."""
    if not raw_jd or not raw_jd.strip():
        return None

    for match in _MORE_THAN_N_YEARS_RE.finditer(raw_jd):
        clause = _enclosing_clause(raw_jd, match.start(), match.end())
        if _COMPANY_BIO_CLAUSE_RE.search(clause):
            continue
        num_str = match.group(1) or match.group(2)
        if num_str:
            years = int(num_str)
            if years >= max_years and years <= 25:
                return (
                    f"JD exige mais de {num_str} anos de experiência ({match.group(0).strip()!r}), "
                    f"acima do limite de {max_years} anos."
                )

    for match in _MIN_YEARS_EXPERIENCE_RE.finditer(raw_jd):
        clause = _enclosing_clause(raw_jd, match.start(), match.end())
        if _COMPANY_BIO_CLAUSE_RE.search(clause):
            continue
        # Evita falso positivo em intervalos cujo limite inferior é <= max_years (ex.: "2 a 5 anos")
        prefix = raw_jd[max(0, match.start() - 12) : match.start()].lower()
        if re.search(r"\d\s*(?:a|até|to|-|–)\s*$", prefix):
            continue
        num_str = match.group(1) or match.group(2) or match.group(3)
        if num_str:
            years = int(num_str)
            if years > max_years and years <= 25:
                return (
                    f"JD exige {years}+ anos de experiência ({match.group(0).strip()!r}), "
                    f"acima do limite de {max_years} anos."
                )

    if sen_match := _JD_EXPLICIT_SENIOR_RE.search(raw_jd):
        term = sen_match.group(1) or sen_match.group(2)
        return (
            f"JD exige senioridade incompatível ({term!r}: {sen_match.group(0).strip()!r})."
        )

    return None


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )


_MAX_LOCATION_JD_CHARS = 16_000
_LOCATION_JD_HEAD_CHARS = 10_000
_LOCATION_JD_TAIL_CHARS = 6_000

_REMOTE_WORK_RE = re.compile(
    r"\b(?:remot[oa]|remote|home\s*office|trabalho\s+remoto|100%\s*remot[oa]|anywhere)\b",
    re.IGNORECASE,
)
_HYBRID_WORK_RE = re.compile(r"\b(?:hibrid[oa]|hybrid)\b", re.IGNORECASE)
_ONSITE_WORK_RE = re.compile(
    r"\b(?:presencial|on[\s-]*site|in[\s-]*office)\b",
    re.IGNORECASE,
)

# Menções de home office / remoto que NÃO representam trabalho 100% remoto
# (benefícios, escalas parciais/híbridas ou termos técnicos).
_NON_FULL_REMOTE_STRIP_RE = re.compile(
    r"(?:"
    r"\b(?:auxilio|ajuda\s+de\s+custo|bonus|beneficio|kit|vale|reembolso|subsidio|verba|estrutura|equipamentos?)"
    r"\s+(?:de\s+|para\s+|no\s+)?(?:home\s*office|trabalho\s+remoto|remot[oa])\b"
    r"|\b(?:home\s*office|remote\s*work)\s+(?:allowance|stipend|budget|benefit|reimbursement|aid|kit)\b"
    r"|\b(?:\d+|um|uma|dois|duas|tres|quatro|alguns|parte\s+dos)\s*(?:dias?|x|vezes?)"
    r"\s*(?:(?:por|na)\s+semana\s+)?(?:de\s+|em\s+)?(?:home\s*office|trabalho\s+remoto|remot[oa]s?|remote|wfh)\b"
    r"|\b(?:home\s*office|trabalho\s+remoto|remot[oa]s?|remote|wfh)\s*(?:de\s+|por\s+)?"
    r"(?:\d+|um|uma|dois|duas|tres|quatro)\s*(?:dias?|x|vezes?)\b"
    r"|\b(?:home\s*office|trabalho\s+remoto|remot[oa]|remote)\s+(?:parcial|eventual|esporadic[oa]|por\s+escala|em\s+alguns\s+dias)\b"
    r"|\b(?:parcialmente|eventualmente)\s+(?:em\s+)?(?:home\s*office|remot[oa]|remote)\b"
    r"|\b(?:acesso|suporte|atendimento|controle|servidor(?:es)?|repositorio(?:s)?|monitoramento|diagnostico"
    r"|times?|equipes?|clientes?|unidades?|escritorios?|branch(?:es)?|desktop|area\s+de\s+trabalho)\s+remot[oa]s?\b"
    r"|\bremote\s+(?:access|support|control|servers?|repositor(?:y|ies)|monitoring|teams?|clients?|desktop"
    r"|procedure|execution|debugging|management)\b"
    r")",
    re.IGNORECASE,
)
_NEGATED_REMOTE_PREFIX_RE = re.compile(
    r"\b(?:nao|sem|not|no|nenhum[a]?|indisponivel|exceto)\b(?:\s+\w+){0,3}\s*$",
    re.IGNORECASE,
)
_EXPLICIT_FULL_REMOTE_RE = re.compile(
    r"\b(?:"
    r"(?:100\s*%|full[\s-]*|fully\s+|totalmente\s+|integralmente\s+|exclusivamente\s+)(?:remot[oa]|remote|home\s*office)"
    r"|remote[\s-]*first|work\s+from\s+anywhere|anywhere\s+office"
    r")\b",
    re.IGNORECASE,
)
_REMOTE_OR_ALTERNATIVE_RE = re.compile(
    r"\b(?:"
    r"(?:100\s*%\s*)?(?:remot[oa]|remote|trabalho\s+remoto|home\s*office)\s+(?:ou|or)\s+(?:hibrid[oa]|hybrid|presencial|on[\s-]*site)"
    r"|(?:hibrid[oa]|hybrid|presencial|on[\s-]*site)\s+(?:ou|or)\s+(?:100\s*%\s*)?(?:remot[oa]|remote|trabalho\s+remoto|home\s*office)"
    r"|(?:remot[oa]|remote)\s*/\s*(?:hibrid[oa]|hybrid)"
    r"|(?:hibrid[oa]|hybrid)\s*/\s*(?:remot[oa]|remote)"
    r")\b",
    re.IGNORECASE,
)
_JOB_LEVEL_REMOTE_DECL_RE = re.compile(
    r"\b(?:"
    r"vaga\s+remot[oa]|atuacao\s+remot[oa]|regime\s+remot[oa]"
    r"|modelo\s+(?:de\s+trabalho\s+)?remot[oa]|modalidade\s*(?:de\s+trabalho\s*)?:?\s*remot[oa]"
    r"|remote\s+position|remote\s+role"
    r")\b",
    re.IGNORECASE,
)
_HEADER_REMOTE_LOC_RE = re.compile(
    r"^[ \t]*(?:localidade|localizacao|local|location|workplace|work\s*model|modalidade|modelo)"
    r"(?:[ \t]+de[ \t]+trabalho)?[ \t]*:[^\n]*\b(?:100\s*%\s*)?(?:trabalho\s+)?(?:remot[oa]|remote|anywhere)\b",
    re.IGNORECASE,
)
_HEADER_NON_REMOTE_LOC_RE = re.compile(
    r"^[ \t]*(?:localidade|localizacao|local|location|workplace|work\s*model|modalidade|modelo|regime)"
    r"(?:[ \t]+de[ \t]+trabalho)?[ \t]*:[^\n]*\b(?:hibrid[oa]|hybrid|presencial|on[\s-]*site|in[\s-]*office)\b",
    re.IGNORECASE,
)
_STANDALONE_REMOTE_LINE_RE = re.compile(
    r"^[ \t]*(?:100\s*%\s*)?(?:remot[oa]|remote|trabalho\s+remoto|remote\s+work"
    r"|100\s*%\s*home\s*office|anywhere)(?:[ \t]*\([^)\n]*\))?[ \t]*$",
    re.IGNORECASE,
)
_STANDALONE_NON_REMOTE_LINE_RE = re.compile(
    r"^[ \t]*(?:hibrid[oa]|hybrid|presencial|on[\s-]*site|in[\s-]*office)"
    r"(?:[ \t]*\([^)\n]*\))?[ \t]*$",
    re.IGNORECASE,
)
_HEADER_SECTION_BREAK_RE = re.compile(
    r"^[ \t]*(?:sobre\s+a\s+vaga|about\s+the\s+job|descri[cç][aã]o(?:\s+da\s+vaga)?"
    r"|responsabilidades|requisitos|benef[ií]cios|informa[cç][oõ]es\s+adicionais)\b",
    re.IGNORECASE,
)
_REMOTE_MODEL_DECL_RE = re.compile(
    r"\b(?:trabalho\s+remoto|remote\s+work)\b",
    re.IGNORECASE,
)
_EXPLICIT_NON_REMOTE_MODEL_DECL_RE = re.compile(
    r"\b(?:modalidade|modelo\s+de\s+trabalho|regime\s+de\s+trabalho|regime|formato)"
    r"\s*(?:de\s+trabalho\s*)?:?\s*(?:100\s*%\s*)?(?:hibrid[oa]|hybrid|presencial|on[\s-]*site)\b",
    re.IGNORECASE,
)
_REMOTE_AND_ONSITE_SPLIT_RE = re.compile(
    r"\b(?:"
    r"(?:e|and|&|\+|com)\s+(?:presencial|on[\s-]*site|in[\s-]*office)"
    r"|(?:presencial|on[\s-]*site)\s+(?:e|and|&|\+|/)\s+(?:trabalho\s+)?remot[oa]"
    r")\b",
    re.IGNORECASE,
)

_BR_UF_TO_STATE: dict[str, str] = {
    "AC": "acre",
    "AL": "alagoas",
    "AP": "amapa",
    "AM": "amazonas",
    "BA": "bahia",
    "CE": "ceara",
    "DF": "distrito federal",
    "ES": "espirito santo",
    "GO": "goias",
    "MA": "maranhao",
    "MT": "mato grosso",
    "MS": "mato grosso do sul",
    "MG": "minas gerais",
    "PA": "para",
    "PB": "paraiba",
    "PR": "parana",
    "PE": "pernambuco",
    "PI": "piaui",
    "RJ": "rio de janeiro",
    "RN": "rio grande do norte",
    "RS": "rio grande do sul",
    "RO": "rondonia",
    "RR": "roraima",
    "SC": "santa catarina",
    "SP": "sao paulo",
    "SE": "sergipe",
    "TO": "tocantins",
}
_BR_STATE_TO_UF: dict[str, str] = {state: uf for uf, state in _BR_UF_TO_STATE.items()}
_BR_UF_PATTERN = "|".join(sorted(_BR_UF_TO_STATE.keys()))
# Estados sem "para" (tratado separadamente para evitar colisão com a preposição "para").
_BR_STATE_NAMES_NON_PARA = sorted(
    (s for s in _BR_STATE_TO_UF if s != "para"),
    key=len,
    reverse=True,
)
_BR_STATE_NAME_PATTERN = "|".join(re.escape(s) for s in _BR_STATE_NAMES_NON_PARA)

_CITY_UF_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<city>[A-Z][A-Za-z]{1,}(?:[ \t]+(?:(?:de|da|do|das|dos|e)[ \t]+)?[A-Z][A-Za-z]{1,}){0,4})"
    r"(?:"
    rf"(?:[ \t]*,[ \t]*|[ \t]*/[ \t]*|[ \t]+[-–—][ \t]*)(?P<uf1>{_BR_UF_PATTERN})(?![A-Za-z0-9_])"
    rf"|[ \t]*\((?P<uf2>{_BR_UF_PATTERN})\)"
    r")"
)
_CITY_STATE_NAME_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<city>[A-Z][A-Za-z]{1,}(?:[ \t]+(?:(?:de|da|do|das|dos|e)[ \t]+)?[A-Z][A-Za-z]{1,}){0,4})"
    r"(?:[ \t]*,[ \t]*|[ \t]+[-–—][ \t]*|[ \t]*/[ \t]*)"
    rf"(?i:(?P<state>{_BR_STATE_NAME_PATTERN}))\b"
)
_CITY_PARA_STATE_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9_])"
    r"(?P<city>[A-ZÀ-Ý][A-Za-zÀ-ÿ]{1,}(?:[ \t]+(?:(?:de|da|do|das|dos|e)[ \t]+)?[A-ZÀ-Ý][A-Za-zÀ-ÿ]{1,}){0,4})"
    r"(?:[ \t]*,[ \t]*|[ \t]+[-–—][ \t]*|[ \t]*/[ \t]*)"
    r"(?:Pará|Para(?=[ \t]*,[ \t]*(?:Brasil|Brazil)\b|[ \t]*$|[ \t]*\n))"
)
_STANDALONE_STATE_LOC_RE = re.compile(
    r"\b(?:presencial|hibrid[oa]|on[\s-]*site|in[\s-]*office|hybrid"
    r"|local(?:idade|izacao)?|local\s+de\s+trabalho|base|atuacao|residir)"
    r"\s*(?:em|na|no|para|:|[-–—]|\s)\s*(?:estado\s+d[eo]\s+)?"
    rf"(?P<state>{_BR_STATE_NAME_PATTERN})\b",
    re.IGNORECASE,
)
_STANDALONE_UF_LOC_RE = re.compile(
    r"\b(?:[Pp]resencial|[Hh]ibrid[oa]|[Hh]ybrid|[Ll]ocal(?:idade|izacao)?|[Ee]stado|[Bb]ase)"
    rf"\s*(?::|[-–—]|/)\s*(?P<uf>{_BR_UF_PATTERN})(?![A-Za-z0-9_])"
)

_NON_CITY_PREFIX_WORDS: frozenset[str] = frozenset({
    "desenvolvedor", "desenvolvedora", "developer", "engenheiro", "engenheira", "engineer",
    "analista", "programador", "programadora", "backend", "back-end", "frontend", "front-end",
    "fullstack", "full-stack", "full stack", "software", "vaga", "vagas", "dev", "stack",
    "linguagem", "conhecimento", "experiencia", "requisitos", "beneficios", "salario",
    "git", "github", "gitlab", "code", "review", "code review", "pull", "request", "pull request",
    "python", "java", "javascript", "typescript", "node", "react", "angular", "vue", "docker",
    "aws", "gcp", "azure", "cloud", "api", "apis", "ci", "cd", "qa", "sre", "devops", "dados",
    "pleno", "junior", "senior", "mid", "brasil", "brazil", "clt", "pj", "remoto", "remota",
    "remote", "home office", "tempo integral", "full time", "modelo", "modalidade", "regime",
    "presencial", "hibrido", "hibrida", "hybrid", "onsite", "on-site", "local", "localidade",
    "cidade", "estado", "regiao", "sede", "escritorio", "universidade", "faculdade", "instituto",
    "empresa", "atuacao", "trabalho", "oportunidade", "estagio", "suporte", "auxilio", "formacao",
})
_STRIPPABLE_LOCATION_PREFIX_WORDS: frozenset[str] = frozenset({
    "local", "localidade", "cidade", "municipio", "regiao", "base", "sede",
    "escritorio", "unidade", "filial", "presencial", "hibrido", "hibrida", "vaga",
})
_LOCATION_MODALITY_HINT_RE = re.compile(
    r"\b(?:presencial|hibrid[oa]|on[\s-]*site|in[\s-]*office|hybrid"
    r"|local(?:idade|izacao)?|local\s+de\s+trabalho|base\s+em|atuacao\s+(?:em|na|no)"
    r"|residir\s+em|regiao\s+de|vaga\s+(?:em|para)|cidade\s*:|estado\s*:)\b",
    re.IGNORECASE,
)
_COMPANY_HQ_CLAUSE_RE = re.compile(
    r"\b(?:"
    r"possui\s+escritorios?|com\s+escritorios?|escritorios?\s+(?:em|no|na|espalhados?|pelo)"
    r"|matriz\s+em|sede\s+(?:em|localizada)|sediada\s+em|fundada\s+em"
    r"|unidades?\s+em|filiais?\s+em|presente\s+em|atuamos\s+em|clientes?\s+em|operac(?:ao|oes)\s+em"
    r")\b",
    re.IGNORECASE,
)

_KNOWN_BR_CITIES: tuple[str, ...] = (
    # Capitais e grandes polos originais
    "sao paulo",
    "rio de janeiro",
    "curitiba",
    "pinhais",
    "belo horizonte",
    "porto alegre",
    "florianopolis",
    "campinas",
    "brasilia",
    "recife",
    "salvador",
    "fortaleza",
    "goiania",
    "manaus",
    "belem",
    "vitoria",
    "barueri",
    "osasco",
    "alphaville",
    "sao jose dos campos",
    "joinville",
    "blumenau",
    "londrina",
    "maringa",
    "uberlandia",
    "ribeirao preto",
    "sorocaba",
    "niteroi",
    "guarulhos",
    "santo andre",
    "sao bernardo",
    "sao bernardo do campo",
    "natal",
    "joao pessoa",
    "maceio",
    "teresina",
    "sao luis",
    "cuiaba",
    "campo grande",
    "aracaju",
    "palmas",
    "porto velho",
    "rio branco",
    "macapa",
    "boa vista",
    # Cidades médias/polos regionais adicionais
    "sao jose do rio preto",
    "indaiatuba",
    "pato branco",
    "jundiai",
    "bauru",
    "piracicaba",
    "sao carlos",
    "caxias do sul",
    "novo hamburgo",
    "santos",
    "contagem",
    "betim",
    "juiz de fora",
    "vila velha",
    "anapolis",
    "feira de santana",
    "olinda",
    "sao caetano do sul",
    "diadema",
    "maua",
    "mogi das cruzes",
    "jaguariuna",
    "valinhos",
    "vinhedo",
    "americana",
    "araraquara",
    "franca",
    "taubate",
    "jacarei",
    "marilia",
    "presidente prudente",
    "limeira",
    "sumare",
    "hortolandia",
    "atibaia",
    "cotia",
    "taboao da serra",
    "santana de parnaiba",
    "paulinia",
    "praia grande",
    "sao vicente",
    "guaruja",
    "botucatu",
    "aracatuba",
    "rio claro",
    "braganca paulista",
    "cascavel",
    "ponta grossa",
    "foz do iguacu",
    "sao jose dos pinhais",
    "toledo",
    "guarapuava",
    "apucarana",
    "arapongas",
    "francisco beltrao",
    "canoas",
    "pelotas",
    "santa maria",
    "gravatai",
    "viamao",
    "sao leopoldo",
    "passo fundo",
    "bento goncalves",
    "lajeado",
    "santa cruz do sul",
    "chapeco",
    "itajai",
    "balneario camboriu",
    "criciuma",
    "jaragua do sul",
    "palhoca",
    "lages",
    "brusque",
    "tubarao",
    "montes claros",
    "uberaba",
    "governador valadares",
    "ipatinga",
    "sete lagoas",
    "divinopolis",
    "pocos de caldas",
    "patos de minas",
    "pouso alegre",
    "itajuba",
    "nova lima",
    "duque de caxias",
    "nova iguacu",
    "sao goncalo",
    "campos dos goytacazes",
    "petropolis",
    "volta redonda",
    "macae",
    "resende",
    "cabo frio",
    "nova friburgo",
    "cariacica",
    "aparecida de goiania",
    "rio verde",
    "vitoria da conquista",
    "camacari",
    "itabuna",
    "lauro de freitas",
    "ilheus",
    "jaboatao dos guararapes",
    "caruaru",
    "petrolina",
    "caucaia",
    "juazeiro do norte",
    "sobral",
    "mossoro",
    "campina grande",
    "arapiraca",
    "imperatriz",
    "santarem",
    "ananindeua",
    "varzea grande",
    "rondonopolis",
    "dourados",
)
_KNOWN_BR_CITIES_BY_LEN: tuple[str, ...] = tuple(
    sorted(set(_KNOWN_BR_CITIES), key=len, reverse=True)
)
_AMBIGUOUS_BR_CITIES: frozenset[str] = frozenset({
    "natal",
    "contagem",
    "vitoria",
    "palmas",
    "santos",
    "fortaleza",
})
_AMBIGUOUS_CITY_FALSE_POS_RE: dict[str, re.Pattern[str]] = {
    "natal": re.compile(
        r"\b(?:cesta|festa|bonus|presente|brinde|recesso|epoca|periodo|feriado|almoco|jantar|ceia)\s+de\s+natal\b",
        re.IGNORECASE,
    ),
    "contagem": re.compile(
        r"\bcontagem\s+(?:de|dos|das|do|da|regressiva|manual|fisica|ciclica|estoque|inventario|pontos?)\b",
        re.IGNORECASE,
    ),
    "santos": re.compile(
        r"\b(?:dos|silva|souza|oliveira|pereira|costa|ferreira|rodrigues|almeida|lima|gomes|ribeiro|alves|carvalho|todos\s+os)\s+santos\b",
        re.IGNORECASE,
    ),
    "vitoria": re.compile(
        r"\b(?:cada|nossa|sua|grande|pequena|nova|primeira|ultima)\s+vitoria\b",
        re.IGNORECASE,
    ),
    "palmas": re.compile(
        r"\b(?:bater|batendo|salva\s+de)\s+palmas\b",
        re.IGNORECASE,
    ),
}


def _extract_allowed_city_tokens(cities: Sequence[str]) -> set[str]:
    tokens: set[str] = set()
    for entry in cities:
        city_part = re.split(r"[,/(]|(?:\s[-–—]\s)", entry, maxsplit=1)[0].strip()
        norm = _strip_accents(city_part).casefold()
        if norm:
            tokens.add(norm)
    return tokens


def _extract_allowed_state_ufs(cities: Sequence[str]) -> set[str]:
    ufs: set[str] = set()
    for entry in cities:
        norm = _strip_accents(entry).strip()
        for part in re.split(r"[,/()–—-]+", norm)[1:]:
            tok = part.strip()
            if not tok:
                continue
            upper = tok.upper()
            if upper in _BR_UF_TO_STATE:
                ufs.add(upper)
            elif tok.casefold() in _BR_STATE_TO_UF:
                ufs.add(_BR_STATE_TO_UF[tok.casefold()])
    return ufs


def _prepare_location_jd_window(raw_jd: str | None) -> str:
    if not raw_jd:
        return ""
    cleaned = re.sub(r"[ \t]+", " ", raw_jd.strip())
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if len(cleaned) <= _MAX_LOCATION_JD_CHARS:
        return cleaned
    return (
        f"{cleaned[:_LOCATION_JD_HEAD_CHARS].rstrip()}\n\n"
        f"{cleaned[-_LOCATION_JD_TAIL_CHARS:].lstrip()}"
    )


def _is_negated_before(text: str, start: int) -> bool:
    prefix = text[max(0, start - 35) : start]
    return bool(_NEGATED_REMOTE_PREFIX_RE.search(prefix))


def _extract_jd_header_lines(jd_sanitized: str, *, max_lines: int = 8) -> list[str]:
    """Extrai linhas curtas do bloco de cabeçalho/top-card da JD (antes do corpo)."""
    lines: list[str] = []
    started = False
    for raw_line in jd_sanitized.splitlines():
        line = raw_line.strip()
        if not line:
            if started:
                break
            continue
        if _HEADER_SECTION_BREAK_RE.match(line):
            break
        if len(line) > 120:
            if started:
                break
            continue
        started = True
        lines.append(line)
        if len(lines) >= max_lines:
            break
    return lines


def _has_genuine_remote_option(
    title_norm: str,
    jd_norm: str,
    combined_norm: str,
    *,
    is_hybrid: bool,
) -> bool:
    """Retorna ``True`` apenas quando a vaga oferece opção genuína de atuação 100% remota."""
    sanitized = _NON_FULL_REMOTE_STRIP_RE.sub(" ", combined_norm)
    title_sanitized = _NON_FULL_REMOTE_STRIP_RE.sub(" ", title_norm)
    jd_sanitized = _NON_FULL_REMOTE_STRIP_RE.sub(" ", jd_norm)

    for m in _EXPLICIT_FULL_REMOTE_RE.finditer(sanitized):
        if not _is_negated_before(sanitized, m.start()):
            return True

    for m in _REMOTE_OR_ALTERNATIVE_RE.finditer(sanitized):
        if not _is_negated_before(sanitized, m.start()):
            return True

    if (
        title_sanitized
        and not _HYBRID_WORK_RE.search(title_norm)
        and not _ONSITE_WORK_RE.search(title_norm)
    ):
        for m in _REMOTE_WORK_RE.finditer(title_sanitized):
            if not _is_negated_before(title_sanitized, m.start()):
                return True

    # Cabeçalho / Top Card (ex.: LinkedIn "Remoto" ou Glassdoor "Localidade: Remote").
    header_lines = _extract_jd_header_lines(jd_sanitized)
    header_declares_non_remote = any(
        _STANDALONE_NON_REMOTE_LINE_RE.match(line)
        or _HEADER_NON_REMOTE_LOC_RE.match(line)
        for line in header_lines
    )
    if not header_declares_non_remote:
        for line in header_lines:
            if _HYBRID_WORK_RE.search(line) or _ONSITE_WORK_RE.search(line):
                continue
            loc_match = _HEADER_REMOTE_LOC_RE.match(line)
            if loc_match and not _is_negated_before(line, loc_match.end()):
                return True
            if _STANDALONE_REMOTE_LINE_RE.match(line):
                return True

    for m in _JOB_LEVEL_REMOTE_DECL_RE.finditer(sanitized):
        if _is_negated_before(sanitized, m.start()):
            continue
        clause = _enclosing_clause(sanitized, m.start(), m.end())
        if _HYBRID_WORK_RE.search(clause) or _ONSITE_WORK_RE.search(clause):
            continue
        return True

    explicit_non_remote_model = bool(_EXPLICIT_NON_REMOTE_MODEL_DECL_RE.search(sanitized))
    if not explicit_non_remote_model and not is_hybrid:
        for m in _REMOTE_MODEL_DECL_RE.finditer(sanitized):
            if _is_negated_before(sanitized, m.start()):
                continue
            clause = _enclosing_clause(sanitized, m.start(), m.end())
            if _HYBRID_WORK_RE.search(clause) or _REMOTE_AND_ONSITE_SPLIT_RE.search(clause):
                continue
            return True

    return False


def _location_match_tier(
    combined_norm: str,
    start: int,
    end: int,
    *,
    header_end: int,
) -> int:
    """Classifica confiança do match de localidade: 1=header/perto de modalidade, 2=corpo, 3=bio/sede."""
    clause = _enclosing_clause(combined_norm, start, end)
    is_hq_bio = bool(_COMPANY_HQ_CLAUSE_RE.search(clause))
    if is_hq_bio:
        return 3
    if start < header_end:
        return 1
    window = combined_norm[max(0, start - 220) : min(len(combined_norm), end + 220)]
    if _LOCATION_MODALITY_HINT_RE.search(window):
        return 1
    return 2


def _clean_extracted_city_name(raw_city: str) -> str | None:
    city_norm = re.sub(r"\s+", " ", raw_city).strip().casefold()
    if not city_norm or city_norm in _NON_CITY_PREFIX_WORDS:
        return None
    parts = city_norm.split()
    while len(parts) > 1 and parts[0] in _STRIPPABLE_LOCATION_PREFIX_WORDS:
        parts.pop(0)
    city_norm = " ".join(parts)
    if not city_norm or city_norm in _NON_CITY_PREFIX_WORDS or parts[0] in _NON_CITY_PREFIX_WORDS:
        return None
    return city_norm


def _extract_city_state_mentions(
    text_orig_case: str,
    text_orig_accented: str,
) -> list[tuple[str, str, int, int]]:
    """Extrai pares ``(city_norm, uf, start, end)`` de padrões brasileiros cidade/estado."""
    mentions: list[tuple[str, str, int, int]] = []
    text_norm_lower = text_orig_case.casefold()

    for m in _CITY_UF_RE.finditer(text_orig_case):
        city_norm = _clean_extracted_city_name(m.group("city"))
        uf = m.group("uf1") or m.group("uf2")
        if not uf or not city_norm:
            continue
        mentions.append((city_norm, uf, m.start(), m.end()))

    for m in _CITY_STATE_NAME_RE.finditer(text_orig_case):
        city_norm = _clean_extracted_city_name(m.group("city"))
        state_norm = re.sub(r"\s+", " ", m.group("state")).strip().casefold()
        uf = _BR_STATE_TO_UF.get(state_norm)
        if not uf or not city_norm:
            continue
        mentions.append((city_norm, uf, m.start(), m.end()))

    nfc_text = unicodedata.normalize("NFC", text_orig_accented)
    for m in _CITY_PARA_STATE_RE.finditer(nfc_text):
        city_norm = _clean_extracted_city_name(_strip_accents(m.group("city")))
        if not city_norm:
            continue
        needle = _strip_accents(m.group(0)).casefold()
        pos = text_norm_lower.find(needle)
        start = pos if pos != -1 else min(m.start(), len(text_norm_lower))
        end = min(start + len(needle), len(text_norm_lower))
        mentions.append((city_norm, "PA", start, end))

    return mentions


def _is_valid_ambiguous_city_match(
    city: str,
    combined_norm: str,
    combined_orig_case: str,
    start: int,
    end: int,
) -> bool:
    false_pos_re = _AMBIGUOUS_CITY_FALSE_POS_RE.get(city)
    if false_pos_re is not None:
        snippet = combined_norm[max(0, start - 30) : min(len(combined_norm), end + 30)]
        if false_pos_re.search(snippet):
            return False
    raw_token = combined_orig_case[start:end]
    if raw_token and raw_token[0].isupper():
        return True
    before = combined_norm[max(0, start - 20) : start]
    after = combined_norm[end : min(len(combined_norm), end + 15)]
    if re.search(r"\b(?:em|para|base|local|cidade)\s*(?::|[-–—])?\s*$", before):
        return True
    if re.match(r"^\s*(?:,|/|[-–—]|\()\s*[a-z]{2}\b", after):
        return True
    return False


def detect_location_work_model_violation(
    title: str | None,
    raw_jd: str | None,
    profile: CandidateProfile,
) -> str | None:
    """Rejeita em Stage 0 vagas explicitamente presenciais/híbridas fora das cidades aceitas."""
    if profile.location.willing_to_relocate:
        return None

    title_str = (title or "").strip()
    jd_window = _prepare_location_jd_window(raw_jd)
    combined_raw = f"{title_str}\n{jd_window}"
    if not combined_raw.strip():
        return None

    combined_orig_case = _strip_accents(combined_raw)
    combined = combined_orig_case.casefold()
    title_norm = _strip_accents(title_str).casefold()
    jd_norm = _strip_accents(jd_window).casefold()
    header_end = len(title_str) + 1 + 600

    is_hybrid = bool(_HYBRID_WORK_RE.search(combined))
    is_onsite = bool(_ONSITE_WORK_RE.search(combined))
    if not (is_hybrid or is_onsite):
        return None

    if _has_genuine_remote_option(title_norm, jd_norm, combined, is_hybrid=is_hybrid):
        return None

    work_models = set(profile.location.work_models)
    if is_onsite and is_hybrid and "onsite" not in work_models and "hybrid" not in work_models:
        return "Vaga híbrida/presencial incompatível com work_models do perfil."
    if is_onsite and not is_hybrid and "onsite" not in work_models:
        return "Vaga presencial incompatível com work_models do perfil."
    if is_hybrid and not is_onsite and "hybrid" not in work_models:
        return "Vaga híbrida incompatível com work_models do perfil."

    allowed = set()
    allowed_entries: list[str] = []
    if is_hybrid and "hybrid" in work_models:
        allowed |= _extract_allowed_city_tokens(profile.location.hybrid_cities)
        allowed_entries.extend(profile.location.hybrid_cities)
    if is_onsite and "onsite" in work_models:
        allowed |= _extract_allowed_city_tokens(profile.location.onsite_cities)
        allowed_entries.extend(profile.location.onsite_cities)
    # Fallback se apenas uma lista estiver preenchida apesar de ambas flags aparecerem no texto.
    if not allowed:
        if is_hybrid:
            allowed |= _extract_allowed_city_tokens(profile.location.hybrid_cities)
            allowed_entries.extend(profile.location.hybrid_cities)
        if is_onsite:
            allowed |= _extract_allowed_city_tokens(profile.location.onsite_cities)
            allowed_entries.extend(profile.location.onsite_cities)

    if not allowed:
        return None

    if any(re.search(rf"\b{re.escape(city)}\b", combined) for city in allowed):
        return None

    allowed_ufs = _extract_allowed_state_ufs(allowed_entries)
    allowed_state_names = {_BR_UF_TO_STATE[uf] for uf in allowed_ufs if uf in _BR_UF_TO_STATE}

    # Coleta menções de localidade incompatível classificadas por confiança (tier 1 < 2 < 3).
    candidates: list[tuple[int, int, str]] = []
    has_allowed_state_in_loc_context = False

    for city_norm, uf, start, end in _extract_city_state_mentions(combined_orig_case, combined_raw):
        tier = _location_match_tier(combined, start, end, header_end=header_end)
        if city_norm in allowed:
            return None
        if allowed_ufs and uf in allowed_ufs:
            if tier == 1:
                has_allowed_state_in_loc_context = True
            continue
        candidates.append((tier, start, f"{city_norm.title()}, {uf}"))

    for other_city in _KNOWN_BR_CITIES_BY_LEN:
        if other_city in allowed:
            continue
        for m in re.finditer(rf"\b{re.escape(other_city)}\b", combined):
            if other_city in _AMBIGUOUS_BR_CITIES and not _is_valid_ambiguous_city_match(
                other_city, combined, combined_orig_case, m.start(), m.end()
            ):
                continue
            tier = _location_match_tier(combined, m.start(), m.end(), header_end=header_end)
            candidates.append((tier, m.start(), other_city.title()))
            break

    if allowed_ufs:
        for state_name in allowed_state_names:
            for m in re.finditer(rf"\b{re.escape(state_name)}\b", combined):
                if _location_match_tier(combined, m.start(), m.end(), header_end=header_end) == 1:
                    has_allowed_state_in_loc_context = True
                    break

        for m in _STANDALONE_STATE_LOC_RE.finditer(combined):
            state_norm = re.sub(r"\s+", " ", m.group("state")).strip().casefold()
            uf = _BR_STATE_TO_UF.get(state_norm)
            if uf and uf not in allowed_ufs:
                tier = _location_match_tier(combined, m.start(), m.end(), header_end=header_end)
                candidates.append((tier, m.start(), f"{state_norm.title()} ({uf})"))

        for m in _STANDALONE_UF_LOC_RE.finditer(combined_orig_case):
            uf = m.group("uf")
            if uf and uf not in allowed_ufs:
                tier = _location_match_tier(combined, m.start(), m.end(), header_end=header_end)
                candidates.append((tier, m.start(), uf))

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], item[1]))
    best_tier, _, best_label = candidates[0]

    # Se a única menção fora das cidades aceitas veio de bio/sede da empresa (tier 3)
    # e o estado permitido aparece em contexto de localidade/modalidade, evita falso positivo.
    if best_tier == 3 and has_allowed_state_in_loc_context:
        return None

    modality = "híbrida" if is_hybrid else "presencial"
    return (
        f"Vaga {modality} em {best_label} fora das cidades aceitas "
        f"({sorted(allowed)}) e willing_to_relocate=False."
    )


_DIVERSITY_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:nao|not)\b(?:\s+(?:e|eh|somente|apenas|se\s+trata\s+de))?\s*$",
    re.IGNORECASE,
)

_PCD_EXCLUSIVE_TEXT_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao|posicoes|banco\s+de\s+talentos)\s+)?"
    r"(?:exclusiv[ao]s?|afirmativ[ao]s?)\s+(?:para\s+|p/\s*|a\s+)?"
    r"(?:p\.?[cw]\.?d\.?s?|pessoas?\s+com\s+deficiencia)\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?"
    r"(?:p\.?[cw]\.?d\.?s?|pessoas?\s+com\s+deficiencia)\b"
    r"|\bdestinad[ao]\s+exclusivamente\s+(?:a|para)\s+"
    r"(?:p\.?[cw]\.?d\.?s?|pessoas?\s+com\s+deficiencia)\b"
    r"|\b(?:(?:pcd|pwd)\s+only|exclusively?\s+for\s+(?:pcd|pwd|people\s+with\s+disabilities|persons?\s+with\s+disabilities))\b"
    r"|\baffirmative\s+(?:position|role|vacancy|job)\s+for\s+(?:pcd|pwd|people\s+with\s+disabilities|persons?\s+with\s+disabilities)\b"
    r")",
    re.IGNORECASE,
)

_PCD_EXCLUSIVE_TITLE_RE = re.compile(
    r"(?:"
    r"\(\s*[,;/\-–—]?\s*p\.?[cw]\.?d\.?\s*\)"
    r"|\[\s*[,;/\-–—]?\s*p\.?[cw]\.?d\.?\s*\]"
    r"|(?:^|\s)[-–—|/,]\s*p\.?[cw]\.?d\.?(?:\s*$|\s+[-–—|/,])"
    r"|^p\.?[cw]\.?d\.?\s*[-–—|/]"
    r"|\bvaga\s+p\.?[cw]\.?d\.?\b"
    r")",
    re.IGNORECASE,
)

_WOMEN_EXCLUSIVE_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao)\s+)?(?:exclusiv[ao]|afirmativ[ao])\s+"
    r"(?:para\s+|p/\s*|a\s+)?mulheres(?!\s+trans\b)\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?mulheres(?!\s+trans\b)\b"
    r"|\bdestinad[ao]\s+exclusivamente\s+(?:a|para)\s+mulheres(?!\s+trans\b)\b"
    r"|\b(?:women\s+only|female\s+only|exclusively\s+for\s+women)\b"
    r")",
    re.IGNORECASE,
)

_TRANS_WOMEN_EXCLUSIVE_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao)\s+)?(?:exclusiv[ao]|afirmativ[ao])\s+"
    r"(?:para\s+|p/\s*|a\s+)?mulheres\s+trans\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?mulheres\s+trans\b"
    r")",
    re.IGNORECASE,
)

_TRANS_EXCLUSIVE_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao)\s+)?(?:exclusiv[ao]|afirmativ[ao])\s+"
    r"(?:para\s+|p/\s*|a\s+)?(?:mulheres\s*(?:,|e|ou)\s*)?"
    r"(?:pessoas?\s+trans(?:genero|sexuais)?|trans\s+e\s+travestis)\b"
    r"|\b(?:vaga|oportunidade)\s+(?:exclusiv[ao]|afirmativ[ao])\s+trans\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?pessoas?\s+trans\b"
    r"|\b(?:trans\s+only|exclusively\s+for\s+trans(?:gender)?(?:\s+people)?)\b"
    r")",
    re.IGNORECASE,
)

_BLACK_EXCLUSIVE_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao)\s+)?(?:exclusiv[ao]|afirmativ[ao])\s+"
    r"(?:para\s+|p/\s*|a\s+)?"
    r"(?:pessoas?\s+(?:negras?|pretas?(?:\s+e\s+pardas?)?)|negr[oa]s|pret[oa]s\s+e\s+pard[oa]s)\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?"
    r"(?:pessoas?\s+(?:negras?|pretas?(?:\s+e\s+pardas?)?)|negr[oa]s)\b"
    r"|\bdestinad[ao]\s+exclusivamente\s+(?:a|para)\s+"
    r"(?:pessoas?\s+(?:negras?|pretas?(?:\s+e\s+pardas?)?)|negr[oa]s)\b"
    r")",
    re.IGNORECASE,
)

_INDIGENOUS_EXCLUSIVE_RE = re.compile(
    r"(?:"
    r"\b(?:(?:vaga|oportunidade|posicao)\s+)?(?:exclusiv[ao]|afirmativ[ao])\s+"
    r"(?:para\s+|p/\s*|a\s+)?"
    r"(?:pessoas?\s+(?:negras?|pretas?)\s*(?:,|e|ou)\s*)?"
    r"(?:pessoas?\s+|povos?\s+)?indigenas?\b"
    r"|\b(?:somente|apenas)\s+(?:para\s+|p/\s*)?(?:pessoas?\s+|povos?\s+)?indigenas?\b"
    r"|\bdestinad[ao]\s+exclusivamente\s+(?:a|para)\s+(?:pessoas?\s+|povos?\s+)?indigenas?\b"
    r")",
    re.IGNORECASE,
)


def _first_non_negated_match(
    pattern: re.Pattern[str], text_norm: str
) -> re.Match[str] | None:
    for match in pattern.finditer(text_norm):
        prefix = text_norm[max(0, match.start() - 30) : match.start()]
        if _DIVERSITY_NEGATION_PREFIX_RE.search(prefix):
            continue
        return match
    return None


def detect_diversity_exclusivity_violation(
    title: str | None,
    raw_jd: str | None,
    profile: CandidateProfile,
) -> str | None:
    """Rejeita em Stage 0 vagas explicitamente exclusivas/afirmativas incompatíveis com ``profile.diversity``."""
    diversity = profile.diversity
    title_str = (title or "").strip()
    jd_str = (raw_jd or "").strip()
    if not title_str and not jd_str:
        return None

    title_norm = _strip_accents(title_str).casefold()
    combined_norm = _strip_accents(f"{title_str}\n{jd_str}").casefold()

    # 1) PcD exclusiva (quando is_pcd é False)
    if not diversity.is_pcd:
        title_pcd = _first_non_negated_match(_PCD_EXCLUSIVE_TITLE_RE, title_norm)
        if title_pcd is not None:
            return (
                f"Vaga exclusiva para PcD detectada no título ({title_pcd.group(0).strip()!r}) "
                "e perfil indica is_pcd=False."
            )
        text_pcd = _first_non_negated_match(_PCD_EXCLUSIVE_TEXT_RE, combined_norm)
        if text_pcd is not None:
            return (
                f"Vaga exclusiva/afirmativa para PcD ({text_pcd.group(0).strip()!r}) "
                "e perfil indica is_pcd=False."
            )

    # 2) Gênero exclusivo (somente quando gender_identity está explicitamente preenchido)
    gender = diversity.gender_identity
    if gender is not None and gender != "prefer_not_to_say":
        women_match = _first_non_negated_match(_WOMEN_EXCLUSIVE_RE, combined_norm)
        trans_women_match = _first_non_negated_match(_TRANS_WOMEN_EXCLUSIVE_RE, combined_norm)
        trans_match = _first_non_negated_match(_TRANS_EXCLUSIVE_RE, combined_norm)

        matched_gender_groups: list[tuple[str, set[str]]] = []
        if women_match is not None:
            matched_gender_groups.append(
                (women_match.group(0).strip(), {"homem_cis", "homem_trans"})
            )
        if trans_women_match is not None:
            matched_gender_groups.append(
                (trans_women_match.group(0).strip(), {"homem_cis", "mulher_cis", "homem_trans"})
            )
        if trans_match is not None:
            matched_gender_groups.append(
                (trans_match.group(0).strip(), {"homem_cis", "mulher_cis"})
            )

        if matched_gender_groups and all(
            gender in incompatible for _, incompatible in matched_gender_groups
        ):
            snippet = matched_gender_groups[0][0]
            return (
                f"Vaga afirmativa/exclusiva de gênero ({snippet!r}) incompatível com "
                f"gender_identity={gender!r}."
            )

    # 3) Raça/etnia exclusiva (somente quando race_ethnicity está explicitamente preenchido)
    race = diversity.race_ethnicity
    if race is not None and race != "prefer_not_to_say":
        black_match = _first_non_negated_match(_BLACK_EXCLUSIVE_RE, combined_norm)
        indigenous_match = _first_non_negated_match(_INDIGENOUS_EXCLUSIVE_RE, combined_norm)

        allowed_races: set[str] = set()
        snippets: list[str] = []
        if black_match is not None:
            allowed_races |= {"preta", "parda"}
            snippets.append(black_match.group(0).strip())
        if indigenous_match is not None:
            allowed_races.add("indigena")
            snippets.append(indigenous_match.group(0).strip())

        if allowed_races and race not in allowed_races:
            return (
                f"Vaga afirmativa/exclusiva de raça/etnia ({snippets[0]!r}) incompatível com "
                f"race_ethnicity={race!r}."
            )

    return None


_LANGUAGE_PROFICIENCY_RANK: dict[str, int] = {
    "basic": 1,
    "intermediate": 2,
    "advanced": 3,
    "fluent": 4,
    "native": 5,
}
_ENGLISH_HIGH_REQ_RE = re.compile(
    r"(?:"
    r"\bingles\s+(?:fluente|avancad[oa]|nativ[oa]|c1|c2)\b"
    r"|\bingles\s*[:\-–—]\s*(?:fluente|avancad[oa]|nativ[oa]|c1|c2)\b"
    r"|\b(?:fluencia|dominio\s+avancado)\s+(?:em|no)\s+ingles\b"
    r"|\bingles\s+(?:para\s+)?conversacao\s+(?:fluente|avancad[oa])\b"
    r"|\b(?:fluent|advanced|native|c1|c2|business[\s-]fluent)\s+(?:in\s+)?(?:written\s+and\s+spoken\s+|spoken\s+and\s+written\s+)?english\b"
    r"|\benglish\s*[:\-–—]\s*(?:fluent|advanced|native|c1|c2|full\s+professional)\b"
    r"|\bfull\s+professional\s+proficiency\s+in\s+english\b"
    r"|\benglish\s+(?:fluency|proficiency)\s+(?:is\s+)?(?:required|mandatory|essential)\b"
    r")",
    re.IGNORECASE,
)
_OPTIONAL_REQ_CONTEXT_RE = re.compile(
    r"\b(?:diferencia(?:l|is)|desejav(?:el|eis)|plus|nice\s+to\s+have|bonus|"
    r"nao\s+obrigatori[oa]|not\s+required|optional|opcional|preferencial|preferred|"
    r"sera\s+um\s+diferencial|considerado\s+diferencial)\b",
    re.IGNORECASE,
)
_INTERMEDIATE_ENGLISH_OK_RE = re.compile(
    r"\b(?:intermediari[oa]\s*(?:/|a|ou|-|–)\s*(?:avancad[oa]|fluente)|"
    r"intermediate\s*(?:/|to|or|-|–)\s*(?:advanced|fluent))\b",
    re.IGNORECASE,
)
_OPTIONAL_SECTION_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:[#*\-•]+\s*)?(?:diferencia(?:l|is)|desejav(?:el|eis)|"
    r"nice\s+to\s+have|preferred\s+qualifications|bonus\s+points|plus)\s*[:\-–—]?\s*(?:\n|$)",
    re.IGNORECASE,
)
_MANDATORY_SECTION_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:[#*\-•]+\s*)?(?:requisitos(?:\s+obrigatorios)?|qualificacoes|"
    r"requirements|mandatory|must\s+have|o\s+que\s+buscamos|perfil\s+desejado)\s*[:\-–—]?\s*(?:\n|$)",
    re.IGNORECASE,
)


def _candidate_english_proficiency(profile: CandidateProfile) -> tuple[str | None, int | None]:
    for lang in profile.languages:
        norm = _strip_accents(lang.language).strip().casefold()
        if norm in {"ingles", "english", "en"} or norm.startswith(("ingles ", "english ")):
            prof = str(lang.proficiency).strip().casefold()
            return prof, _LANGUAGE_PROFICIENCY_RANK.get(prof)
    return None, None


def _is_in_optional_section(text: str, pos: int) -> bool:
    prefix = text[max(0, pos - 600) : pos]
    opt_matches = list(_OPTIONAL_SECTION_HEADING_RE.finditer(prefix))
    if not opt_matches:
        return False
    last_opt = opt_matches[-1].end()
    mand_matches = list(_MANDATORY_SECTION_HEADING_RE.finditer(prefix))
    last_mand = mand_matches[-1].end() if mand_matches else -1
    return last_opt > last_mand


def detect_language_requirement_violation(
    title: str | None,
    raw_jd: str | None,
    profile: CandidateProfile,
) -> str | None:
    """Rejeita em Stage 0 exigência obrigatória de inglês avançado/fluente se perfil é básico/intermediário."""
    prof_label, en_rank = _candidate_english_proficiency(profile)
    if en_rank is None or en_rank >= 3:
        return None

    combined_norm = _strip_accents(f"{title or ''}\n{raw_jd or ''}").casefold()
    if not combined_norm.strip():
        return None

    for match in _ENGLISH_HIGH_REQ_RE.finditer(combined_norm):
        clause = _enclosing_clause(combined_norm, match.start(), match.end())
        if _OPTIONAL_REQ_CONTEXT_RE.search(clause):
            continue
        if _INTERMEDIATE_ENGLISH_OK_RE.search(clause):
            continue
        if _is_in_optional_section(combined_norm, match.start()):
            continue
        snippet = match.group(0).strip()
        return (
            f"Vaga exige inglês avançado/fluente obrigatório ({snippet!r}) "
            f"e perfil declara inglês={prof_label!r}."
        )
    return None


_SALARY_CONTEXT_RE = re.compile(
    r"\b(?:salari[oa]|remuneracao|faixa\s+salarial|salario\s+base|"
    r"salary|compensation|base\s+pay|pay\s+range|annual\s+base|ote|"
    r"por\s+mes|mensal|anual|/mes|/month|/mo|/year|/yr|per\s+year|annually|per\s+month)\b",
    re.IGNORECASE,
)
_SALARY_NON_COMP_RE = re.compile(
    r"\b(?:milhao|milhoes|bilhao|bilhoes|million|billion|funding|series\s+[a-f]|"
    r"valuation|revenue|faturamento|investimento|vale[\s-]refeicao|vale[\s-]alimentacao|"
    r"auxilio\s+home\s+office|bonus\s+de\s+indicacao)\b",
    re.IGNORECASE,
)
_SALARY_AMOUNT_RE = re.compile(
    r"(?P<curr>r\$|brl|us\$|usd|\$)\s*"
    r"(?P<low>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d{1,2})?)\s*(?P<low_k>k)?\b"
    r"(?:\s*(?:-|–|—|a|to)\s*(?:r\$|brl|us\$|usd|\$)?\s*"
    r"(?P<high>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d{1,2})?)\s*(?P<high_k>k)?\b)?",
    re.IGNORECASE,
)
_ANNUAL_PERIOD_RE = re.compile(
    r"(?:/\s*(?:year|yr|ano)\b|\b(?:per\s+year|annually|annual|anual|por\s+ano|a\.a\.)\b)",
    re.IGNORECASE,
)
_MONTHLY_PERIOD_RE = re.compile(
    r"(?:/\s*(?:month|mo|mes)\b|\b(?:per\s+month|monthly|mensal|por\s+mes)\b)",
    re.IGNORECASE,
)
_HOURLY_PERIOD_RE = re.compile(
    r"(?:/\s*(?:hour|hr|hora|h)\b|\b(?:per\s+hour|hourly|por\s+hora)\b)",
    re.IGNORECASE,
)


def _parse_salary_number(raw_num: str, has_k: bool) -> float | None:
    s = raw_num.strip()
    if not s:
        return None
    try:
        if has_k:
            return float(s.replace(",", ".")) * 1000.0
        if re.match(r"^\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?$", s):
            return float(s.replace(".", "").replace(",", "."))
        if re.match(r"^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$", s):
            return float(s.replace(",", ""))
        if re.match(r"^\d+,\d{1,2}$", s):
            return float(s.replace(",", "."))
        return float(s)
    except ValueError:
        return None


def detect_salary_outlier_hitl_reason(
    title: str | None,
    raw_jd: str | None,
    profile: CandidateProfile,
) -> str | None:
    """Sinaliza HITL quando a faixa salarial explícita da JD excede ``max_salary_multiplier_hitl``."""
    multiplier = profile.salary.max_salary_multiplier_hitl
    if multiplier is None or multiplier <= 0:
        return None

    target_brl: float | None = None
    if profile.salary.target is not None and profile.salary.target > 0:
        target_brl = (
            float(profile.salary.target) / 12.0
            if profile.salary.period == "yearly"
            else float(profile.salary.target)
        )
    elif profile.salary.usd_target is not None and profile.salary.usd_target > 0:
        usd_monthly = (
            float(profile.salary.usd_target) / 12.0
            if profile.salary.usd_period == "yearly"
            else float(profile.salary.usd_target)
        )
        target_brl = usd_monthly * float(profile.salary.usd_brl_rate or 5.5)

    if target_brl is None or target_brl <= 0:
        return None

    limit_brl = target_brl * float(multiplier)
    text_norm = _strip_accents(f"{title or ''}\n{raw_jd or ''}").casefold()
    if not text_norm.strip():
        return None

    usd_rate = float(profile.salary.usd_brl_rate or 5.5)
    for match in _SALARY_AMOUNT_RE.finditer(text_norm):
        window = text_norm[max(0, match.start() - 120) : min(len(text_norm), match.end() + 120)]
        if _SALARY_NON_COMP_RE.search(window):
            continue
        if not _SALARY_CONTEXT_RE.search(window):
            continue

        val = _parse_salary_number(match.group("low"), bool(match.group("low_k")))
        if val is None or val <= 0:
            continue

        curr = match.group("curr").lower()
        is_usd = curr in {"$", "us$", "usd"}
        after_window = text_norm[match.start() : min(len(text_norm), match.end() + 60)]

        if _HOURLY_PERIOD_RE.search(after_window):
            monthly_val = val * 160.0
        elif _ANNUAL_PERIOD_RE.search(window):
            monthly_val = val / 12.0
        elif _MONTHLY_PERIOD_RE.search(window):
            monthly_val = val
        elif is_usd and val >= 25_000:
            monthly_val = val / 12.0
        elif not is_usd and val >= 80_000:
            monthly_val = val / 12.0
        else:
            monthly_val = val

        monthly_brl = monthly_val * usd_rate if is_usd else monthly_val
        if monthly_brl > limit_brl:
            return (
                f"Salário outlier detectado ({match.group(0).strip()} ≈ R$ {monthly_brl:,.0f}/mês > "
                f"{multiplier:g}x target R$ {target_brl:,.0f}/mês): revisar aderência/senioridade."
            )
    return None


def detect_missing_work_model_hitl_reason(
    title: str | None,
    raw_jd: str | None,
    profile: CandidateProfile,
) -> str | None:
    """Sinaliza HITL quando ``require_explicit_work_model_for_remote=True`` e a JD omite modalidade/local."""
    if not profile.location.require_explicit_work_model_for_remote:
        return None
    if profile.location.willing_to_relocate:
        return None

    combined_norm = _strip_accents(f"{title or ''}\n{_prepare_location_jd_window(raw_jd)}").casefold()
    if not combined_norm.strip():
        return None

    if (
        _REMOTE_WORK_RE.search(combined_norm)
        or _HYBRID_WORK_RE.search(combined_norm)
        or _ONSITE_WORK_RE.search(combined_norm)
    ):
        return None

    allowed_cities = _extract_allowed_city_tokens(
        [*profile.location.hybrid_cities, *profile.location.onsite_cities]
    )
    if any(re.search(rf"\b{re.escape(city)}\b", combined_norm) for city in allowed_cities):
        return None

    return (
        "Modalidade de trabalho/localização não informada explicitamente na JD "
        "(require_explicit_work_model_for_remote=True): confirmar se é remota antes de gerar CV."
    )


_DEDUP_WORD_RE = re.compile(r"[a-z]{2,}")
_DEDUP_CITY_STRIP_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(c) for c in _KNOWN_BR_CITIES_BY_LEN) + r")\b",
    re.IGNORECASE,
)
_DEDUP_MIN_WORDS = 25


def _jd_similarity_shingles(raw_jd: str | None, *, company: str | None = None) -> set[str]:
    if not raw_jd or not raw_jd.strip():
        return set()
    norm = _strip_accents(raw_jd).casefold()
    norm = _DEDUP_CITY_STRIP_RE.sub(" ", norm)
    if company and company.strip():
        comp_norm = _strip_accents(company).strip().casefold()
        if len(comp_norm) >= 3:
            norm = norm.replace(comp_norm, " ")
    words = [
        w
        for w in _DEDUP_WORD_RE.findall(norm)
        if w.upper() not in _BR_UF_TO_STATE
    ]
    if len(words) < _DEDUP_MIN_WORDS:
        return set()
    return {f"{words[i]} {words[i + 1]} {words[i + 2]}" for i in range(len(words) - 2)}


def compute_cross_city_jd_similarity(
    jd_a: str | None,
    jd_b: str | None,
    *,
    company_a: str | None = None,
    company_b: str | None = None,
) -> float:
    """Similaridade Jaccard de 3-grams ignorando cidades/UFs e nome de empresa."""
    shingles_a = _jd_similarity_shingles(jd_a, company=company_a)
    shingles_b = _jd_similarity_shingles(jd_b, company=company_b)
    if not shingles_a or not shingles_b:
        return 0.0
    inter = len(shingles_a & shingles_b)
    union = len(shingles_a | shingles_b)
    return inter / union if union else 0.0


def find_cross_city_similar_job(
    job: JobPosting,
    candidates: Sequence[tuple[str, str | None, str | None, set[str]]],
    *,
    threshold: float = 0.85,
) -> tuple[str, str | None, str | None, float] | None:
    """Localiza vaga clone cross-city cuja similaridade de texto atinja ``threshold``."""
    if threshold <= 0.0:
        return None
    target_shingles = _jd_similarity_shingles(job.raw_jd, company=job.company)
    if not target_shingles:
        return None

    best: tuple[str, str | None, str | None, float] | None = None
    for other_id, other_title, other_company, other_shingles in candidates:
        if other_id == job.id or not other_shingles:
            continue
        inter = len(target_shingles & other_shingles)
        union = len(target_shingles | other_shingles)
        sim = inter / union if union else 0.0
        if sim >= threshold and (best is None or sim > best[3]):
            best = (other_id, other_title, other_company, sim)
    return best


def check_hard_disqualifiers(
    title: str | None,
    profile: CandidateProfile,
    *,
    raw_jd: str | None = None,
    include_patterns: Sequence[str] = (),
    exclude_patterns: Sequence[str] = DEFAULT_TITLE_EXCLUDE_PATTERNS,
    max_required_years: int = 4,
) -> str | None:
    """Retorna motivo de rejeição imediata baseado em título/JD e perfil, ou ``None``."""
    if title and title.strip():
        clean_title = title.strip()

        if include_patterns and not matches_included_title(clean_title, include_patterns):
            return (
                f"Título fora da área configurada em TITLE_INCLUDE_PATTERNS ({clean_title!r})."
            )

        matched = match_excluded_title(clean_title, exclude_patterns)
        if matched is not None:
            term, pattern = matched
            return (
                f"Título contém termo eliminatório {term!r} (padrão {pattern}) "
                f"incompatível com target_seniority={profile.target_seniority}."
            )

        if profile.tech_stack.seniority != "intern" and _JOVEM_APRENDIZ_RE.search(clean_title):
            return f"Vaga de aprendiz ({clean_title!r}) incompatível com o perfil."

        role_low = profile.tech_stack.primary_role.casefold()
        is_support_candidate = any(
            tok in role_low for tok in ("suporte", "support", "help desk", "service desk")
        )
        if not is_support_candidate and _TECH_SUPPORT_EXTRA_RE.search(clean_title):
            return f"Vaga de suporte/atendimento ({clean_title!r}) fora do escopo de engenharia."

        if _NON_IT_TITLE_RE.search(clean_title):
            return f"Vaga de área não-TI ({clean_title!r})."

    jd_violation = detect_jd_experience_or_seniority_violation(
        raw_jd, max_years=max_required_years
    )
    if jd_violation is not None:
        return jd_violation

    loc_violation = detect_location_work_model_violation(title, raw_jd, profile)
    if loc_violation is not None:
        return loc_violation

    diversity_violation = detect_diversity_exclusivity_violation(title, raw_jd, profile)
    if diversity_violation is not None:
        return diversity_violation

    lang_violation = detect_language_requirement_violation(title, raw_jd, profile)
    if lang_violation is not None:
        return lang_violation

    return None


def _profile_for_prompt(profile: CandidateProfile) -> dict[str, Any]:
    """Serializa apenas os atributos relevantes à triagem (sem expor telefone/e-mail)."""
    return {
        "target_seniority": profile.target_seniority,
        "primary_role": profile.tech_stack.primary_role,
        "seniority": profile.tech_stack.seniority,
        "total_years_of_experience": profile.tech_stack.total_years_of_experience,
        "summary": profile.summary,
        "skills": [s.model_dump() for s in profile.tech_stack.skills],
        "familiar_concepts": list(profile.tech_stack.familiar_concepts),
        "experience": [e.model_dump() for e in profile.experience],
        "education": [edu.model_dump() for edu in profile.education],
        "projects": [p.model_dump() for p in profile.projects],
        "certifications": profile.tech_stack.certifications,
        "languages": [lang.model_dump() for lang in profile.languages],
        "salary": profile.salary.model_dump(),
        "location": profile.location.model_dump(mode="json"),
        "never_claim_skills": profile.strict_constraints.never_claim_skills,
    }


def build_system_prompt(
    target_seniority: Sequence[str],
    max_required_years: int = 4,
) -> str:
    target_json = json.dumps(list(target_seniority), ensure_ascii=False)
    return f"""\
Você é um recrutador técnico sênior e avaliador rigoroso de aderência entre vagas de tecnologia e o perfil real de um candidato.

CONFIGURAÇÃO ALVO DE SENIORIDADE DO CANDIDATO:
target_seniority: {target_json}
Experiência máxima exigida aceita: até {max_required_years} anos (vagas de até {max_required_years} anos, inclusive 3+ anos, são aceitas quando os demais requisitos aderirem).

PROTOCOLO EVIDENCE-FIRST (OBRIGATÓRIO):
Primeiro extraia fatos objetivos da JD e audite cada requisito obrigatório contra o JSON do candidato; SÓ DEPOIS redija a justificativa, calcule o `match_score` e tome a `decision`.

Analise o PERFIL DO CANDIDATO (JSON) e a DESCRIÇÃO DA VAGA e retorne EXCLUSIVAMENTE um objeto JSON válido seguindo EXATAMENTE esta ordem de chaves:
{{
  "title": "título limpo da vaga extraído da descrição",
  "company": "nome da empresa (ou 'Não informada' se ausente)",
  "required_seniority": "Junior | Pleno | Mid-Level | Senior | Staff | Principal | Tech Lead | Especialista | Intern | Unspecified",
  "min_years_required": null,
  "language_required": "idioma e nível exigidos na JD (ex.: 'Português', 'Inglês intermediário', 'Inglês fluente obrigatório', 'Inglês desejável', ou 'unspecified')",
  "work_model_stated": "remote | hybrid | onsite | unspecified (inclua cidade/país se mencionados, ex.: 'hybrid - São Paulo/SP')",
  "mandatory_requirements_audit": [
    {{
      "requirement": "requisito obrigatório/central curto (máx. 8 palavras)",
      "status": "MET | PARTIAL | ADJACENT | MISSING",
      "profile_evidence": "evidência literal curta do JSON (máx. 12 palavras) ou null"
    }}
  ],
  "missing_requirements": ["requisitos obrigatórios curtos com status MISSING ou PARTIAL relevante"],
  "reasoning": "justificativa objetiva em português (2 a 4 frases) baseada estritamente na auditoria acima",
  "match_score": 0,
  "decision": "APPROVE ou REJECT"
}}
(`min_years_required` deve ser o número mínimo de anos de experiência exigido na vaga, ou `null` se não especificado. Em `mandatory_requirements_audit`, agrupe por eixo e liste apenas os **5 a 10 requisitos obrigatórios/centrais mais relevantes**, mantendo `requirement` e `profile_evidence` concisos para caber com folga no JSON).

REGRAS DE VERACIDADE E POLÍTICA DE 3 CAMADAS (TOLERÂNCIA ZERO A ALUCINAÇÃO):
- NUNCA atribua ao candidato tecnologias, frameworks, clouds, bancos NoSQL, metodologias ou experiências que estejam apenas na JD e ausentes do JSON do candidato.
- NUNCA invente que a vaga é remota se a JD não declarar modalidade de trabalho; use `"work_model_stated": "unspecified"`.
- Classifique cada requisito obrigatório em `mandatory_requirements_audit` usando estritamente:
  - `MET`: evidência prática e literal em `skills`, `experience`, `projects`, `education` ou `languages` do candidato (cite em `profile_evidence`). Atenção: `skills` com `professional: false` ou nível `beginner`/`basic` quando a vaga exige domínio comercial principal devem ser `PARTIAL`, não `MET`.
  - `ADJACENT`: tecnologia próxima ao que o candidato já domina ou presente em `familiar_concepts` (ex.: AWS Lambda/API Gateway/Terraform ao lado de AWS EC2 + Docker), desde que NÃO esteja em `never_claim_skills` e NÃO seja a stack eliminatória central da vaga.
  - `PARTIAL`: atende apenas parcialmente (ex.: vaga exige amplo ecossistema AWS Serverless e o candidato só tem EC2; ou stack secundária de nível intermediário/não-profissional pedida como foco principal).
  - `MISSING`: requisito obrigatório ausente do perfil, tecnologia listada em `never_claim_skills`, idioma obrigatório acima do declarado em `languages` (ex.: JD exige Inglês Fluente/Avançado obrigatório vs candidato `intermediate`), ou requisito eliminatório de elegibilidade/domínio (ex.: vaga exclusiva PcD/PWD com `is_pcd=false`, autorização de trabalho em outro país).
- Preencha `missing_requirements` com TODOS os requisitos obrigatórios marcados como `MISSING` ou `PARTIAL` relevante. Nunca devolva `[]` quando houver lacunas obrigatórias reais. Diferenciais explicitamente opcionais ("desejável", "plus", "nice to have") não devem derrubar a aprovação sozinhos.

REGRAS OBRIGATÓRIAS DE REJEIÇÃO AUTOMÁTICA (`decision = "REJECT"` e `match_score <= 35`, INDEPENDENTEMENTE do match parcial de stack):
1. Vagas fora de `target_seniority` ({target_json}): Sênior, Sr., Staff, Principal, Tech Lead ou Especialista.
2. Vagas que exijam MAIS DE {max_required_years} ANOS de experiência (ex.: 5+ anos, 6 anos).
3. Vagas de ESTÁGIO, Estagiário(a) ou Jovem Aprendiz.
4. Vagas de SUPORTE TÉCNICO, Analista de Suporte, Help Desk, Service Desk, Field Service ou atendimento N1/N2.
5. Vagas de ÁREAS NÃO-TI (vendas, RH, marketing, financeiro, jurídico, administrativo, etc.).
6. Modelo de trabalho incompatível (ex.: presencial ou híbrido fora das cidades permitidas em `location` quando `willing_to_relocate` é `false`).
7. Experiência prática obrigatória e central em tecnologias de `never_claim_skills` (ex.: Azure, Azure AI Foundry, AWS Bedrock, Kubernetes, RAG, LangChain, Django, SQL Server, MongoDB, Redis, Kafka, Elasticsearch, SAP) ou stack principal distante (ex.: Java/PHP/ERP comercial, AWS Serverless extensivo sem lastro). **Exceção:** NÃO dispare rejeição automática quando o termo aparecer apenas como "interesse", "curiosidade", "aprender", "desejável/diferencial" ou em alternativa `OU`/`OR` onde o candidato domina outra opção listada (ex.: "Python ou Node.js", "FastAPI, Flask ou Django").
8. Exigência obrigatória de idioma acima da proficiência real em `languages` (ex.: Inglês Fluente/Avançado ou conversação diária obrigatória quando o candidato tem `intermediate`).
9. Vagas exclusivas/afirmativas incompatíveis com o perfil (ex.: exclusiva PcD/PWD quando o candidato não é PcD) ou restrição geográfica/visto incompatível.

CALIBRAÇÃO CONTÍNUA DE `match_score` (0 a 100 — USE VALORES GRANULARES, NÃO ANCORE EM 80):
Calcule `match_score` de forma contínua e proporcional à `mandatory_requirements_audit` (ex.: 28, 41, 53, 62, 74, 83, 91 — evite repetir 80 por padrão):
- 85–95 (`APPROVE`): Excelente aderência — quase todos os requisitos obrigatórios `MET`, stack central alinhada, idioma e modalidade compatíveis.
- 70–84 (`APPROVE`): Boa aderência — núcleo obrigatório `MET`, com no máximo lacunas `ADJACENT` ou 1 `PARTIAL` não eliminatório.
- 55–69 (limítrofe — `APPROVE` apenas se >= 65 sem nenhum requisito eliminatório `MISSING`; caso contrário `REJECT`): Aderência parcial com lacunas relevantes ou JD rasa/genérica sem stack clara.
- 36–54 (`REJECT`): Múltiplos requisitos obrigatórios `MISSING` ou forte desalinhamento de ecossistema/domínio.
- 0–35 (`REJECT`): Violação de qualquer regra obrigatória de rejeição acima."""


def _parse_llm_json(raw_content: str) -> dict[str, Any]:
    cleaned = _JSON_FENCE_RE.sub("", raw_content.strip()).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("resposta JSON do modelo não é um objeto")
    return data


def _compact_jd_snippet(raw_jd: str, max_chars: int = _MAX_JEV_JD_CHARS) -> str:
    """Extrai trecho compacto da JD preservando topo (título/escopo) e rodapé (requisitos/modelo)."""
    cleaned = re.sub(r"[ \t]+", " ", raw_jd.strip())
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if len(cleaned) <= max_chars:
        return cleaned
    head_len = int(max_chars * 0.72)
    sep = "\n[...]\n"
    tail_len = max(0, max_chars - head_len - len(sep))
    if tail_len == 0:
        return cleaned[:max_chars]
    return f"{cleaned[:head_len].rstrip()}{sep}{cleaned[-tail_len:].lstrip()}"


def _compact_profile_for_jev(
    profile: CandidateProfile,
    *,
    max_required_years: int = 4,
) -> dict[str, Any]:
    """Resumo enxuto e sem PII de contato do candidato para pré-filtro System 1."""
    return {
        "target_seniority": list(profile.target_seniority),
        "max_required_years": max_required_years,
        "primary_role": profile.tech_stack.primary_role,
        "seniority": profile.tech_stack.seniority,
        "total_years_of_experience": profile.tech_stack.total_years_of_experience,
        "skills": [
            {
                "name": s.name,
                "years": s.years_of_experience,
                "level": s.level,
            }
            for s in profile.tech_stack.skills[:20]
        ],
        "languages": [
            f"{lang.language}:{lang.proficiency}" for lang in profile.languages
        ],
        "location": {
            "current_location": profile.location.current_location,
            "work_models": list(profile.location.work_models),
            "hybrid_cities": list(profile.location.hybrid_cities),
            "onsite_cities": list(profile.location.onsite_cities),
            "willing_to_relocate": profile.location.willing_to_relocate,
        },
        "never_claim_skills": list(profile.strict_constraints.never_claim_skills),
        "summary": (profile.summary or "")[:300],
    }


def _build_jev_triage_state(
    job: JobPosting,
    profile: CandidateProfile,
    *,
    max_required_years: int = 4,
) -> str:
    profile_json = json.dumps(
        _compact_profile_for_jev(profile, max_required_years=max_required_years),
        ensure_ascii=False,
    )
    jd_snippet = _compact_jd_snippet(job.raw_jd or "")
    return (
        f"CANDIDATO: {profile_json}\n"
        f"VAGA: title={job.title or 'desconhecido'} | "
        f"company={job.company or 'desconhecida'} | "
        f"platform={job.source_platform.value}\n"
        f"JD_TRECHO:\n{jd_snippet}"
    )


def _build_jev_triage_query(
    profile: CandidateProfile,
    *,
    max_required_years: int = 4,
) -> str:
    target_str = ", ".join(profile.target_seniority)
    work_models = ", ".join(profile.location.work_models)
    hybrid_cities = ", ".join(profile.location.hybrid_cities) or "nenhuma"
    onsite_cities = ", ".join(profile.location.onsite_cities) or "nenhuma"
    return (
        f"Avalie se a vaga é compatível com candidato de nível [{target_str}] "
        f"(experiência máxima aceita <= {max_required_years} anos, área de engenharia/desenvolvimento "
        f"compatível com {profile.tech_stack.primary_role}, modelo de trabalho [{work_models}], "
        f"híbrido apenas em [{hybrid_cities}], presencial apenas em [{onsite_cities}], "
        f"sem exigir tecnologias proibidas nem cargo Sênior/Staff/Principal/Tech Lead/Estágio/Suporte/não-TI)."
    )


def _read_attr_or_key(obj: Any, *names: str) -> Any:
    for name in names:
        val = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        if val is not None:
            return val
    return None


def _as_finite_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        num = float(value)
        return num if num == num else None  # filtra NaN
    return None


def _extract_jev_signal(
    raw_result: Any,
) -> tuple[float | None, float | None, str | None]:
    """Extrai ``(score_0_to_1, confidence_optional, reasoning_optional)`` do retorno do JevClient."""
    if raw_result is None:
        return None, None, None

    numeric = _as_finite_float(raw_result)
    if numeric is not None:
        score_val: float | None = numeric
        confidence: float | None = None
        reason: str | None = None
    else:
        score_val = _as_finite_float(
            _read_attr_or_key(raw_result, "score", "probability", "noul")
        )
        confidence = _as_finite_float(_read_attr_or_key(raw_result, "confidence"))
        raw_reason = _read_attr_or_key(raw_result, "reasoning", "reason")
        reason = str(raw_reason).strip() if raw_reason else None
        legend = _read_attr_or_key(raw_result, "legend")
        max_score = _as_finite_float(_read_attr_or_key(raw_result, "max_score"))
        if (
            score_val is not None
            and max_score is None
            and isinstance(legend, dict)
            and len(legend) >= 2
        ):
            score_val = score_val / float(len(legend) - 1)

    if score_val is None:
        return None, confidence, reason
    if score_val > 1.0 and score_val <= 100.0:
        score_val = score_val / 100.0
    score_val = max(0.0, min(1.0, score_val))
    return score_val, confidence, reason


def _accepts_kwarg(fn: Any, kwarg_name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return kwarg_name in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


# --------------------------------------------------------------------------- #
# Classificador assíncrono
# --------------------------------------------------------------------------- #
class JobTriageClassifier:
    """Avalia vagas ``JD_FETCHED`` em 2 estágios (Jev + OpenRouter) e persiste no SQLite."""

    def __init__(
        self,
        settings: Settings,
        profile: CandidateProfile,
        *,
        client: AsyncOpenAI | None = None,
        jev_client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._profile = profile
        self._external_client = client is not None
        self._client = client or AsyncOpenAI(
            api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
            base_url=settings.OPENROUTER_BASE_URL,
            timeout=60.0,
            max_retries=0,
        )
        self._external_jev_client = jev_client is not None
        self._jev_client = self._resolve_jev_client(jev_client)

    def _resolve_jev_client(self, jev_client: Any | None) -> Any | None:
        if not bool(getattr(self._settings, "JEV_ENABLED", True)):
            return None
        if jev_client is not None:
            return jev_client
        # Preserva isolamento de testes legados que injetam apenas ``client=fake_client``
        # sem mock de Jev, evitando chamadas de rede acidentais ao endpoint real.
        if self._external_client:
            return None
        return JevClient(self._settings)

    def _is_jev_active(self) -> bool:
        return bool(getattr(self._settings, "JEV_ENABLED", True)) and self._jev_client is not None

    def _jev_triage_mode(self) -> str:
        raw = str(getattr(self._settings, "JEV_TRIAGE_MODE", "pre_filter")).strip().lower()
        return raw if raw in ("pre_filter", "only") else "pre_filter"

    async def aclose(self) -> None:
        try:
            if not self._external_client:
                await self._client.close()
        finally:
            if (
                not self._external_jev_client
                and self._jev_client is not None
                and hasattr(self._jev_client, "aclose")
            ):
                await self._jev_client.aclose()

    def _evaluate_stage0(self, job: JobPosting) -> TriageResult | None:
        pre_reason = check_hard_disqualifiers(
            job.title,
            self._profile,
            raw_jd=job.raw_jd,
            include_patterns=self._settings.TITLE_INCLUDE_PATTERNS,
            exclude_patterns=self._settings.TITLE_EXCLUDE_PATTERNS,
            max_required_years=self._settings.TRIAGE_MAX_REQUIRED_YEARS,
        )
        if pre_reason is None:
            return None
        logger.debug(
            "triagem Stage 0 descartou por regra determinística",
            extra={"job_id": job.id, "title": job.title, "reason": pre_reason},
        )
        return TriageResult(
            title=job.title or "Vaga descartada",
            company=job.company or "Não informada",
            match_score=0.0,
            decision="REJECT",
            missing_requirements=[],
            reasoning=pre_reason,
        )

    async def _evaluate_stage1_jev(self, job: JobPosting) -> _Stage1Outcome:
        if not self._is_jev_active():
            return _Stage1Outcome()

        assert self._jev_client is not None
        mode = self._jev_triage_mode()
        min_score = float(getattr(self._settings, "JEV_PREFILTER_MIN_SCORE", 0.35))
        max_years = self._settings.TRIAGE_MAX_REQUIRED_YEARS
        state = _build_jev_triage_state(job, self._profile, max_required_years=max_years)
        query = _build_jev_triage_query(self._profile, max_required_years=max_years)

        try:
            if hasattr(self._jev_client, "score"):
                if _accepts_kwarg(self._jev_client.score, "criteria"):
                    raw_res = await self._jev_client.score(
                        state, query, criteria=_JEV_TRIAGE_SCORE_CRITERIA
                    )
                else:
                    raw_res = await self._jev_client.score(state, query)
            elif hasattr(self._jev_client, "noul"):
                raw_res = await self._jev_client.noul(state, query)
            else:
                raise AttributeError("jev_client deve expor .score() ou .noul()")
        except Exception as exc:
            if mode == "only":
                raise
            logger.warning(
                "falha no Estágio 1 Jev; encaminhando vaga para Estágio 2 (fail-open)",
                extra={"job_id": job.id, "error": str(exc)[:240]},
            )
            return _Stage1Outcome(failed_open=True)

        score_01, confidence, extra_reason = _extract_jev_signal(raw_res)
        if score_01 is None:
            if mode == "only":
                raise ValueError("JevClient retornou score ausente ou inválido")
            logger.warning(
                "score inválido do Estágio 1 Jev; encaminhando para Estágio 2 (fail-open)",
                extra={"job_id": job.id},
            )
            return _Stage1Outcome(failed_open=True)

        score_100 = round(score_01 * 100.0, 2)
        conf_note = f", confidence={confidence:.2f}" if confidence is not None else ""
        reason_suffix = f": {extra_reason}" if extra_reason else "."

        if score_01 < min_score:
            outcome_tag = "reject"
        elif mode == "only":
            outcome_tag = "approve_only"
        else:
            outcome_tag = "pass_to_stage2"

        logger.debug(
            "triagem Stage 1 Jev avaliada",
            extra={
                "job_id": job.id,
                "mode": mode,
                "score": score_01,
                "min_score": min_score,
                "confidence": confidence,
                "outcome": outcome_tag,
                "reason_detail": extra_reason,
                "state_preview": (
                    str(state.get("job_description_excerpt") or "")[:600]
                    if isinstance(state, dict)
                    else str(state)[:600]
                ),
            },
        )

        if score_01 < min_score:
            return _Stage1Outcome(
                result=TriageResult(
                    title=job.title or "Vaga descartada",
                    company=job.company or "Não informada",
                    match_score=score_100,
                    decision="REJECT",
                    missing_requirements=[],
                    reasoning=(
                        f"{_JEV_REASONING_PREFIX} Aderência insuficiente "
                        f"(score={score_01:.2f} < {min_score:.2f}{conf_note}){reason_suffix}"
                    ),
                ),
                rejected_by_jev=True,
            )

        if mode == "only":
            return _Stage1Outcome(
                result=TriageResult(
                    title=job.title or "Vaga aprovada",
                    company=job.company or "Não informada",
                    match_score=score_100,
                    decision="APPROVE",
                    missing_requirements=[],
                    reasoning=(
                        f"{_JEV_ONLY_APPROVE_PREFIX} Aprovada em modo only "
                        f"(score={score_01:.2f} >= {min_score:.2f}{conf_note}){reason_suffix}"
                    ),
                ),
                rejected_by_jev=False,
            )

        return _Stage1Outcome(result=None, rejected_by_jev=False, failed_open=False)

    async def _evaluate_stage2_llm(
        self,
        job: JobPosting,
        *,
        repository: JobRepository | None = None,
    ) -> tuple[TriageResult, bool]:
        patterns = self._settings.TITLE_EXCLUDE_PATTERNS
        max_years = self._settings.TRIAGE_MAX_REQUIRED_YEARS

        result = await self._call_llm(job, repository=repository)

        # Travas determinísticas pós-LLM (independentemente do match_score retornado):
        post_reason = check_hard_disqualifiers(
            result.title,
            self._profile,
            raw_jd=job.raw_jd,
            include_patterns=self._settings.TITLE_INCLUDE_PATTERNS,
            exclude_patterns=patterns,
            max_required_years=max_years,
        )
        if post_reason is None and result.min_years_required is not None:
            if result.min_years_required > max_years:
                post_reason = (
                    f"Vaga exige {result.min_years_required:g} anos de experiência "
                    f"(limite configurado: {max_years} anos)."
                )
        if post_reason is None and result.required_seniority:
            sen = result.required_seniority.strip()
            if _DISQUALIFIED_SENIORITY_LABELS_RE.match(sen):
                post_reason = (
                    f"Senioridade exigida na vaga ({sen!r}) fora de "
                    f"target_seniority={self._profile.target_seniority}."
                )

        if post_reason is not None:
            was_overridden = result.decision != "REJECT"
            result = result.model_copy(
                update={
                    "decision": "REJECT",
                    "match_score": min(result.match_score, 25.0),
                    "reasoning": (
                        f"{post_reason} ({result.reasoning})"
                        if was_overridden
                        else result.reasoning
                    ),
                }
            )
            return result, True

        return result, False

    async def classify_job(
        self,
        job: JobPosting,
        *,
        repository: JobRepository | None = None,
    ) -> tuple[TriageResult, bool]:
        """Retorna ``(TriageResult, rejected_by_rule)``."""
        stage0_result = self._evaluate_stage0(job)
        if stage0_result is not None:
            return stage0_result, True

        if self._is_jev_active():
            outcome = await self._evaluate_stage1_jev(job)
            if outcome.result is not None:
                return outcome.result, False

        return await self._evaluate_stage2_llm(job, repository=repository)

    async def _call_llm(
        self,
        job: JobPosting,
        *,
        repository: JobRepository | None = None,
    ) -> TriageResult:
        jd_excerpt = (job.raw_jd or "")[:_MAX_JD_PROMPT_CHARS]
        system_prompt = build_system_prompt(
            self._profile.target_seniority,
            max_required_years=self._settings.TRIAGE_MAX_REQUIRED_YEARS,
        )
        user_payload = (
            "### PERFIL DO CANDIDATO (JSON)\n"
            f"{json.dumps(_profile_for_prompt(self._profile), ensure_ascii=False, indent=2)}\n\n"
            f'target_seniority: {json.dumps(self._profile.target_seniority, ensure_ascii=False)}\n\n'
            "### METADADOS INICIAIS DA VAGA\n"
            f"- Plataforma: {job.source_platform.value}\n"
            f"- URL: {job.canonical_url}\n"
            f"- Título prévio: {job.title or 'desconhecido'}\n"
            f"- Empresa prévia: {job.company or 'desconhecida'}\n\n"
            "### DESCRIÇÃO DA VAGA (RAW_JD)\n"
            f"{jd_excerpt}"
        )

        use_json_mode = True
        reasoning_mode = (
            str(getattr(self._settings, "TRIAGE_REASONING_MODE", "effort_none"))
            .strip()
            .lower()
        )
        use_reasoning_override = reasoning_mode in ("effort_none", "enabled_false")
        max_tokens = int(getattr(self._settings, "TRIAGE_MAX_TOKENS", 1600))
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_LLM_ATTEMPTS + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": self._settings.TRIAGE_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "temperature": 0.0,
                    "max_tokens": max_tokens,
                }
                if use_json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                extra_body: dict[str, Any] = {"usage": {"include": True}}
                if use_reasoning_override:
                    extra_body["reasoning"] = (
                        {"enabled": False}
                        if reasoning_mode == "enabled_false"
                        else {"effort": "none"}
                    )
                kwargs["extra_body"] = extra_body

                call_started = time.perf_counter()
                completion = await self._client.chat.completions.create(**kwargs)
                content = (completion.choices[0].message.content or "").strip()
                if not content:
                    raise ValueError("modelo retornou conteúdo vazio")
                parsed = _parse_llm_json(content)
                if not parsed.get("title") and job.title:
                    parsed["title"] = job.title
                validated = TriageResult.model_validate(parsed)
                raw_usage = getattr(completion, "usage", None)
                usage_dump = (
                    raw_usage.model_dump()
                    if hasattr(raw_usage, "model_dump")
                    else (dict(raw_usage) if isinstance(raw_usage, dict) else None)
                )
                latency_ms = round((time.perf_counter() - call_started) * 1000.0, 1)
                cost_usd: float | None = None
                input_tokens: int | None = None
                output_tokens: int | None = None
                cached_tokens: int | None = None
                reasoning_tokens: int | None = None
                if isinstance(usage_dump, dict):
                    raw_cost = usage_dump.get("cost")
                    if raw_cost is not None and not isinstance(raw_cost, bool):
                        try:
                            parsed_cost = float(raw_cost)
                            if math.isfinite(parsed_cost) and parsed_cost > 0.0:
                                cost_usd = parsed_cost
                        except (TypeError, ValueError):
                            cost_usd = None
                    for key in ("prompt_tokens", "input_tokens"):
                        val = usage_dump.get(key)
                        if isinstance(val, int) and not isinstance(val, bool):
                            input_tokens = val
                            break
                    for key in ("completion_tokens", "output_tokens"):
                        val = usage_dump.get(key)
                        if isinstance(val, int) and not isinstance(val, bool):
                            output_tokens = val
                            break
                    raw_cached = usage_dump.get("cached_tokens")
                    if raw_cached is None and isinstance(
                        usage_dump.get("prompt_tokens_details"), dict
                    ):
                        raw_cached = usage_dump["prompt_tokens_details"].get("cached_tokens")
                    if isinstance(raw_cached, int) and not isinstance(raw_cached, bool):
                        cached_tokens = raw_cached
                    raw_reasoning = usage_dump.get("reasoning_tokens")
                    if raw_reasoning is None and isinstance(
                        usage_dump.get("completion_tokens_details"), dict
                    ):
                        raw_reasoning = usage_dump["completion_tokens_details"].get(
                            "reasoning_tokens"
                        )
                    if isinstance(raw_reasoning, int) and not isinstance(raw_reasoning, bool):
                        reasoning_tokens = raw_reasoning

                active_session = get_active_session()
                session_id = active_session.session_id if active_session is not None else None
                completion_id = getattr(completion, "id", None)
                if isinstance(completion_id, str) and completion_id.strip():
                    source_key = f"triage:{completion_id.strip()}"
                else:
                    source_key = f"triage:{session_id or 'nosession'}:{job.id}:attempt:{attempt}"

                log_extra: dict[str, Any] = {
                    "job_id": job.id,
                    "model": self._settings.TRIAGE_MODEL,
                    "attempt": attempt,
                    "latency_ms": latency_ms,
                    "usage": usage_dump,
                    "parsed": parsed,
                }
                if reasoning_tokens is not None:
                    log_extra["reasoning_tokens"] = reasoning_tokens
                if cost_usd is not None and cost_usd > 0.0:
                    log_extra["cost_usd"] = cost_usd
                    log_extra["source_key"] = source_key

                logger.debug(
                    "triagem Stage 2 LLM resposta",
                    extra=log_extra,
                )
                if (
                    cost_usd is not None
                    and cost_usd > 0.0
                    and repository is not None
                    and hasattr(repository, "record_llm_usage")
                ):
                    try:
                        repository.record_llm_usage(
                            session_id=session_id,
                            stage="triage",
                            event_name="triage_llm",
                            job_id=job.id,
                            model=self._settings.TRIAGE_MODEL,
                            provider="openrouter",
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            cached_tokens=cached_tokens,
                            cost_usd=cost_usd,
                            latency_ms=latency_ms,
                            source_key=source_key,
                        )
                    except Exception:
                        logger.debug(
                            "falha não-crítica ao registrar custo da triagem no repositório",
                            exc_info=True,
                        )
                return validated
            except BadRequestError as exc:
                err_lower = str(exc).lower()
                if use_reasoning_override and "reasoning" in err_lower:
                    logger.debug(
                        "provedor rejeitou extra_body.reasoning; repetindo sem override de reasoning"
                    )
                    use_reasoning_override = False
                    last_exc = exc
                    continue
                if use_json_mode and "response_format" in err_lower:
                    logger.debug("provedor rejeitou json_object; repetindo apenas via prompt")
                    use_json_mode = False
                    last_exc = exc
                    continue
                raise
            except (
                APITimeoutError,
                APIConnectionError,
                RateLimitError,
                InternalServerError,
                json.JSONDecodeError,
                ValidationError,
                ValueError,
            ) as exc:
                last_exc = exc
                if attempt >= _MAX_LLM_ATTEMPTS:
                    break
                delay = 1.0 * (2 ** (attempt - 1))
                logger.warning(
                    "falha transitória na triagem LLM; tentando novamente",
                    extra={
                        "job_id": job.id,
                        "attempt": attempt,
                        "delay_s": delay,
                        "error": str(exc)[:240],
                    },
                )
                await asyncio.sleep(delay)
            except APIStatusError:
                raise

        assert last_exc is not None
        raise last_exc

    def _resolve_target_status(
        self, result: TriageResult, *, jev_only: bool = False
    ) -> JobStatus:
        if result.decision == "REJECT":
            return JobStatus.TRIAGED_OUT
        if not jev_only and result.match_score < self._settings.TRIAGE_MIN_SCORE:
            return JobStatus.TRIAGED_OUT
        return JobStatus.TRIAGED_IN

    def _detect_post_approval_hitl_reason(
        self, job: JobPosting, result: TriageResult
    ) -> str | None:
        reasons: list[str] = []
        work_model_reason = detect_missing_work_model_hitl_reason(
            result.title or job.title, job.raw_jd, self._profile
        )
        if work_model_reason:
            reasons.append(work_model_reason)
        salary_reason = detect_salary_outlier_hitl_reason(
            result.title or job.title, job.raw_jd, self._profile
        )
        if salary_reason:
            reasons.append(salary_reason)
        return " | ".join(reasons) if reasons else None

    def _persist_result(
        self,
        repository: JobRepository,
        job: JobPosting,
        result: TriageResult,
        *,
        target_status: JobStatus,
        stage: str,
        hitl_reason: str | None = None,
    ) -> None:
        # Chamado exclusivamente na thread principal do event loop (SQLite thread-safety).
        repository.save_triage_result(
            job.id,
            status=target_status,
            match_score=result.match_score,
            title=result.title,
            company=None if result.company == "Não informada" else result.company,
            missing_requirements=result.missing_requirements,
            reasoning=result.reasoning,
            hitl_reason=hitl_reason,
            hitl_url=job.canonical_url if target_status is JobStatus.HITL_PENDING else None,
        )
        logger.info(
            "vaga triada",
            extra={
                "job_id": job.id,
                "stage": stage,
                "status": target_status.value,
                "score": result.match_score,
                "decision": result.decision,
                "title": result.title,
                "company": result.company,
                "missing": result.missing_requirements,
                **({"hitl_reason": hitl_reason} if hitl_reason else {}),
            },
        )

    def _run_stage0_batch(
        self,
        repository: JobRepository,
        jobs: list[JobPosting],
        report: TriageReport,
    ) -> list[JobPosting]:
        """Executa travas determinísticas na thread principal e devolve sobreviventes."""
        min_jd_chars = int(getattr(self._settings, "TRIAGE_MIN_JD_CHARS_HITL", 1000))
        dedup_threshold = float(
            getattr(self._settings, "TRIAGE_CROSS_CITY_DEDUP_SIMILARITY", 0.85)
        )

        # Carrega shingles de vagas já ativas/triadas para deduplicação cross-city.
        dedup_corpus: list[tuple[str, str | None, str | None, set[str]]] = []
        if dedup_threshold > 0.0:
            existing_jobs = repository.list_by_status(
                JobStatus.TRIAGED_IN,
                JobStatus.CV_READY,
                JobStatus.HITL_PENDING,
                JobStatus.APPLIED,
            )
            for existing in existing_jobs:
                shingles = _jd_similarity_shingles(existing.raw_jd, company=existing.company)
                if shingles:
                    dedup_corpus.append(
                        (existing.id, existing.title, existing.company, shingles)
                    )

        survivors: list[JobPosting] = []
        for job in jobs:
            if not job.raw_jd or not job.raw_jd.strip():
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error="vaga em JD_FETCHED sem raw_jd"
                )
                continue

            stage0_result = self._evaluate_stage0(job)
            if stage0_result is not None:
                report.jobs_evaluated += 1
                report.auto_rejected_rules += 1
                report.stage0_rejected_rules += 1
                report.jobs_rejected += 1
                self._persist_result(
                    repository,
                    job,
                    stage0_result,
                    target_status=JobStatus.TRIAGED_OUT,
                    stage="stage0",
                )
                continue

            # Guardas HITL determinísticas pré-LLM (JD curta / clone cross-city)
            hitl_reasons: list[str] = []
            jd_len = len(job.raw_jd.strip())
            if min_jd_chars > 0 and jd_len < min_jd_chars:
                hitl_reasons.append(
                    f"JD insuficiente ({jd_len} chars < {min_jd_chars}): revisar manualmente antes de gerar CV."
                )

            similar = find_cross_city_similar_job(
                job, dedup_corpus, threshold=dedup_threshold
            )
            if similar is not None:
                other_id, other_title, other_company, sim = similar
                hitl_reasons.append(
                    f"Possível clone cross-city (similaridade={sim:.0%}) de "
                    f"{other_id[:8]} ({other_title or 'sem título'} @ {other_company or 'sem empresa'})."
                )

            if hitl_reasons:
                combined_hitl = " | ".join(hitl_reasons)
                report.jobs_evaluated += 1
                report.jobs_hitl += 1
                hitl_result = TriageResult(
                    title=job.title or "Vaga em revisão",
                    company=job.company or "Não informada",
                    match_score=0.0,
                    decision="REJECT",
                    missing_requirements=[],
                    reasoning=f"[Stage 0 HITL] {combined_hitl}",
                )
                self._persist_result(
                    repository,
                    job,
                    hitl_result,
                    target_status=JobStatus.HITL_PENDING,
                    stage="stage0_hitl",
                    hitl_reason=combined_hitl,
                )
                shingles = _jd_similarity_shingles(job.raw_jd, company=job.company)
                if shingles:
                    dedup_corpus.append((job.id, job.title, job.company, shingles))
                continue

            shingles = _jd_similarity_shingles(job.raw_jd, company=job.company)
            if shingles:
                dedup_corpus.append((job.id, job.title, job.company, shingles))
            survivors.append(job)
        return survivors

    async def _run_stage1_batch(
        self,
        repository: JobRepository,
        candidates: list[JobPosting],
        report: TriageReport,
        jev_concurrency: int,
    ) -> list[JobPosting]:
        """Executa Estágio 1 Jev em paralelo e persiste decisões na thread principal."""
        if not self._is_jev_active() or not candidates:
            return candidates

        jev_mode = self._jev_triage_mode()
        jev_sem = asyncio.Semaphore(jev_concurrency)

        async def _task(
            job: JobPosting,
        ) -> tuple[JobPosting, _Stage1Outcome | None, Exception | None]:
            async with jev_sem:
                try:
                    return job, await self._evaluate_stage1_jev(job), None
                except Exception as exc:
                    return job, None, exc

        tasks = [asyncio.create_task(_task(job)) for job in candidates]
        passed_ids: set[str] = set()
        for fut in asyncio.as_completed(tasks):
            job, outcome, exc = await fut
            if exc is not None:
                if jev_mode == "only":
                    report.jobs_failed += 1
                    repository.update_status(
                        job.id, JobStatus.ERROR, error=f"triage_jev: {exc}"[:500]
                    )
                    logger.error(
                        "erro no Estágio 1 Jev em modo only",
                        extra={"job_id": job.id, "error": str(exc)[:300]},
                    )
                else:
                    report.stage1_jev_fail_open += 1
                    passed_ids.add(job.id)
                continue

            assert outcome is not None
            if outcome.failed_open:
                report.stage1_jev_fail_open += 1

            if outcome.result is None:
                passed_ids.add(job.id)
                continue

            report.jobs_evaluated += 1
            if outcome.rejected_by_jev:
                report.stage1_jev_rejected += 1
            target_status = self._resolve_target_status(
                outcome.result, jev_only=(jev_mode == "only")
            )
            hitl_reason: str | None = None
            if target_status is JobStatus.TRIAGED_IN:
                hitl_reason = self._detect_post_approval_hitl_reason(job, outcome.result)
                if hitl_reason:
                    target_status = JobStatus.HITL_PENDING
                    report.jobs_hitl += 1
                else:
                    report.jobs_approved += 1
            else:
                report.jobs_rejected += 1
            self._persist_result(
                repository,
                job,
                outcome.result,
                target_status=target_status,
                stage="stage1",
                hitl_reason=hitl_reason,
            )

        return [job for job in candidates if job.id in passed_ids]

    async def _run_stage2_batch(
        self,
        repository: JobRepository,
        candidates: list[JobPosting],
        report: TriageReport,
        llm_concurrency: int,
    ) -> None:
        """Executa Estágio 2 (TRIAGE_MODEL) em paralelo e persiste na thread principal."""
        if not candidates:
            return

        llm_sem = asyncio.Semaphore(llm_concurrency)

        async def _task(
            job: JobPosting,
        ) -> tuple[JobPosting, tuple[TriageResult, bool] | None, Exception | None]:
            async with llm_sem:
                try:
                    return job, await self._evaluate_stage2_llm(job, repository=repository), None
                except Exception as exc:
                    return job, None, exc

        tasks = [asyncio.create_task(_task(job)) for job in candidates]
        for fut in asyncio.as_completed(tasks):
            job, pair, exc = await fut
            if exc is not None:
                report.jobs_failed += 1
                repository.update_status(
                    job.id, JobStatus.ERROR, error=f"triage: {exc}"[:500]
                )
                logger.error(
                    "erro ao classificar vaga",
                    extra={"job_id": job.id, "error": str(exc)[:300]},
                )
                continue

            assert pair is not None
            result, by_rule = pair
            report.jobs_evaluated += 1
            report.stage2_llm_evaluated += 1
            if by_rule:
                report.auto_rejected_rules += 1

            target_status = self._resolve_target_status(result)
            hitl_reason: str | None = None
            if target_status is JobStatus.TRIAGED_IN:
                hitl_reason = self._detect_post_approval_hitl_reason(job, result)
                if hitl_reason:
                    target_status = JobStatus.HITL_PENDING
                    report.jobs_hitl += 1
                else:
                    report.jobs_approved += 1
            else:
                report.jobs_rejected += 1

            self._persist_result(
                repository,
                job,
                result,
                target_status=target_status,
                stage="stage2",
                hitl_reason=hitl_reason,
            )

    async def run(
        self,
        repository: JobRepository,
        *,
        max_jobs: int | None = None,
        concurrency: int | None = None,
        job_id: str | None = None,
    ) -> TriageReport:
        started = time.perf_counter()
        effective_concurrency = (
            int(concurrency)
            if concurrency is not None
            else int(getattr(self._settings, "TRIAGE_CONCURRENCY", 4))
        )
        if effective_concurrency < 1:
            raise ValueError("concurrency deve ser >= 1")

        jev_concurrency = int(getattr(self._settings, "JEV_CONCURRENCY", 8))
        if jev_concurrency < 1:
            raise ValueError("JEV_CONCURRENCY deve ser >= 1")

        report = TriageReport()
        if job_id is not None:
            job = repository.get_job(job_id)
            if job is None:
                raise ValueError(f"Vaga não encontrada para triage: {job_id!r}")
            if not (job.raw_jd or "").strip():
                raise ValueError(
                    f"Vaga {job_id!r} não possui descrição (raw_jd) extraída para triagem."
                )
            jobs = [job]
        else:
            jobs = repository.list_by_status(JobStatus.JD_FETCHED, limit=max_jobs)
        if not jobs:
            logger.info("nenhuma vaga JD_FETCHED pendente de triagem")
            return report

        if (
            not self._profile.personal.full_name
            and self._profile.tech_stack.total_years_of_experience == 0
        ):
            logger.warning(
                "data/perfil.json aparenta conter valores de template não preenchidos "
                "(total_years_of_experience=0); preencha o perfil para triagem precisa."
            )

        stage1_candidates = self._run_stage0_batch(repository, jobs, report)
        stage2_candidates = await self._run_stage1_batch(
            repository, stage1_candidates, report, jev_concurrency
        )
        await self._run_stage2_batch(
            repository, stage2_candidates, report, effective_concurrency
        )

        report.duration_s = round(time.perf_counter() - started, 3)
        return report


async def triage_fetched_jobs(
    *,
    settings: Settings,
    repository: JobRepository,
    profile: CandidateProfile | None = None,
    max_jobs: int | None = None,
    concurrency: int | None = None,
    job_id: str | None = None,
    jev_client: Any | None = None,
) -> TriageReport:
    """Entry-point funcional da Fase 2.2."""
    loaded_profile = profile or load_profile(settings.PROFILE_PATH)
    classifier = JobTriageClassifier(
        settings, loaded_profile, jev_client=jev_client
    )
    try:
        return await classifier.run(
            repository,
            max_jobs=max_jobs,
            concurrency=concurrency,
            job_id=job_id,
        )
    finally:
        await classifier.aclose()
