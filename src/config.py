"""Configuração central e modelos de domínio do job-agent.

- ``Settings``: variáveis de ambiente carregadas do ``.env`` via pydantic-settings.
- ``JobPosting``: vaga persistida no SQLite (id = SHA-256 da canonical_url).
- ``CandidateProfile``: perfil do candidato usado em triagem, geração de CV e
  preenchimento de formulários (com ``strict_constraints`` anti-alucinação).

``settings`` é resolvido de forma *lazy* (PEP 562): importar os modelos deste
módulo não exige que o ``.env`` esteja completo.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DEFAULT_TITLE_INCLUDE_PATTERNS: tuple[str, ...] = (
    r"\bdesenvolvedor(?:a|es)?\b",
    r"\bdesarrollador(?:a|es)?\b",
    r"\bdeveloper\b",
    r"\bdev\b",
    r"\bprogramador(?:a|es)?\b",
    r"\bprogrammer\b",
    r"\bcoding\b",
    r"\bsoftware\b",
    r"\b(?:back[\s-]*end|front[\s-]*end|full[\s-]*stack)\b",
    r"\b(?:forward\s+deployed|graduate)\s+engineer\b",
    r"\bengenheir[oa](?:\(a\))?\s+de\s+(?:software|dados|ia|ai|cloud|devops|plataforma|sistemas)\b",
    r"\b(?:ai|ia|ml|machine\s+learning|genai|data|cloud|platform|systems)\s+engineer\b",
    r"\banalista\s+de\s+(?:sistemas|desenvolvimento|ti|dados|software|qa|testes|automa[cç][aã]o|vibe\s+coding)\b",
    r"\bcientista\s+(?:de|da)\s+(?:dados|computa[cç][aã]o)\b",
    r"\b(?:data|computer|research)\s+scientist\b",
    r"\b(?:devops|sre|site\s+reliability|qa|quality\s+assurance)\b",
    r"\bgo\s*lang\b",
    r"\bgo\s+(?:j[uú]nior|jr\.?|pleno|pl\.?)\b",
    r"\b(?:python|java|javascript|typescript|node\.?js|react|angular|vue|django|fastapi|flask|rust|php|ruby|\.net|c#|sql|aws|cloud|kubernetes)\b",
)

DEFAULT_TITLE_EXCLUDE_PATTERNS: tuple[str, ...] = (
    r"\bs[eê]nior\b",
    r"\bsr\b\.?",
    r"\bstaff\b",
    r"\bprincipal\b",
    r"\btech\s*lead\b",
    r"\bespecialista\b",
    r"\best[aá]gio\b",
    r"\bestagi[aá]ri[oa]s?\b",
    r"\bsuporte\b",
)


def matches_included_title(
    title: str | None,
    patterns: Sequence[str] = DEFAULT_TITLE_INCLUDE_PATTERNS,
) -> bool:
    """Indica se ``title`` pertence à área configurada em ``TITLE_INCLUDE_PATTERNS``.

    Retorna ``True`` quando ``patterns`` está vazio (filtro desativado) ou quando
    ``title`` está vazio (fail-open para links sem título conhecido).
    """
    if not patterns or not title or not title.strip():
        return True
    return any(re.search(pattern, title, flags=re.IGNORECASE) for pattern in patterns)


def match_excluded_title(
    title: str | None,
    patterns: Sequence[str] = DEFAULT_TITLE_EXCLUDE_PATTERNS,
) -> tuple[str, str] | None:
    """Verifica se ``title`` casa com algum padrão eliminatório.

    Retorna ``(trecho_casado, padrao_regex)`` ou ``None``.
    """
    if not title or not title.strip():
        return None
    for pattern in patterns:
        if match := re.search(pattern, title, flags=re.IGNORECASE):
            return match.group(0), pattern
    return None


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
class Settings(BaseSettings):
    """Configuração carregada de variáveis de ambiente / ``.env``."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # LLM / OpenRouter & Provedores CLI (FUT-5A)
    # Em modo 100% CLI (LLM_PROVIDER != "openrouter"), OPENROUTER_API_KEY pode ficar vazia.
    OPENROUTER_API_KEY: SecretStr = Field(default_factory=lambda: SecretStr(""))
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    LLM_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] = "openrouter"
    TRIAGE_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    TAILORING_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    MASTER_CV_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    ONBOARDING_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    CAREER_KIT_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    APPLY_PROVIDER: Literal[
        "openrouter", "agy_cli", "claude_cli", "codex_cli", "opencode_cli"
    ] | None = None
    CLI_LLM_CONCURRENCY: int = Field(default=2, ge=1, le=8)
    CLI_TRIAGE_CONCURRENCY: int = Field(default=2, ge=1, le=4)
    CLI_LLM_TIMEOUT_SECONDS: float = Field(default=180.0, gt=0.0, le=900.0)
    AGY_CLI_BIN: Path | None = None
    CLAUDE_CLI_BIN: Path | None = None
    CODEX_CLI_BIN: Path | None = None
    OPENCODE_CLI_BIN: Path | None = None
    AGY_CLI_MODEL: str | None = None
    CLAUDE_CLI_MODEL: str | None = None
    CODEX_CLI_MODEL: str | None = None
    OPENCODE_CLI_MODEL: str | None = None
    TRIAGE_MODEL: str = "deepseek/deepseek-v4.1-flash-1214"
    BROWSER_AGENT_MODEL: str = "mistralai/mistral-5-flash"
    BROWSER_AGENT_MODE: str = "ultrafast"
    BROWSER_AGENT_TEMPERATURE: float | None = Field(default=None, ge=0.0, le=2.0)
    BROWSER_AGENT_REASONING: Literal["none", "low", "medium"] | None = None
    BROWSER_AGENT_REASONING_MODE: Literal["effort_none", "enabled_false", "default"] = (
        "effort_none"
    )
    BROWSER_AGENT_USE_VISION: bool = True
    BROWSER_AGENT_MAX_STEPS: int = Field(default=50, ge=10, le=120)

    # TypeSafe Jev (System 1) & Concorrência de Triagem
    TRIAGE_CONCURRENCY: int = Field(default=4, ge=1, le=32)
    JEV_ENABLED: bool = True
    JEV_MODEL: str = "~typesafe/jev-latest"
    JEV_DECISIONS_URL: str = "https://openrouter.ai/api/alpha/decisions"
    JEV_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)
    JEV_CONCURRENCY: int = Field(default=8, ge=1, le=64)
    JEV_TRIAGE_MODE: Literal["pre_filter", "only"] = "pre_filter"
    JEV_PREFILTER_MIN_SCORE: float = Field(default=0.35, ge=0.0, le=1.0)
    JEV_BROWSER_GUARD_ENABLED: bool = True

    # Navegador / Scraping (Playwright & browser-use)
    # HEADLESS=False por padrão pois o Cloudflare bloqueia fingerprints headless no Glassdoor.
    CHROMIUM_USER_DATA_DIR: Path
    CHROMIUM_EXECUTABLE_PATH: Path | None = None
    BROWSER_CDP_URL: str | None = None
    BROWSER_CDP_PORT: int = Field(default=9222, ge=1024, le=65535)
    HEADLESS: bool = False
    USD_BRL_FALLBACK_RATE: float = Field(default=5.5, gt=0.0)
    EUR_BRL_FALLBACK_RATE: float = Field(default=6.2, gt=0.0)
    FX_IOF_PCT: float = Field(default=3.5, ge=0.0, le=25.0)
    BUILD_CV_PRECHECK_EXPIRED: bool = True
    SCRAPER_MIN_DELAY_SECONDS: float = Field(default=3.0, ge=0.0, le=60.0)
    SCRAPER_MAX_DELAY_SECONDS: float = Field(default=8.0, ge=0.0, le=120.0)
    SCRAPER_NAV_TIMEOUT_MS: int = Field(default=45_000, ge=5_000, le=180_000)

    # Filtro preventivo de títulos (allowlist da área + exclusões) e corte de triagem
    TITLE_INCLUDE_PATTERNS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_TITLE_INCLUDE_PATTERNS)
    )
    TITLE_EXCLUDE_PATTERNS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_TITLE_EXCLUDE_PATTERNS)
    )
    TRIAGE_MIN_SCORE: float = Field(default=65.0, ge=0.0, le=100.0)
    TRIAGE_MAX_REQUIRED_YEARS: int = Field(default=4, ge=0, le=30)
    TRIAGE_MAX_TOKENS: int = Field(default=1600, ge=400, le=4096)
    TRIAGE_REASONING_MODE: Literal["effort_none", "enabled_false", "off"] = "effort_none"
    TRIAGE_MIN_JD_CHARS_HITL: int = Field(default=1000, ge=0, le=10000)
    TRIAGE_CROSS_CITY_DEDUP_SIMILARITY: float = Field(default=0.85, ge=0.0, le=1.0)
    MAX_DAILY_APPLICATIONS: int = Field(default=10, ge=1, le=500)

    # Persistência / arquivos locais
    DATA_DIR: Path = PROJECT_ROOT / "data"
    DB_PATH: Path = PROJECT_ROOT / "data" / "jobs.db"
    PROFILE_PATH: Path = PROJECT_ROOT / "data" / "perfil.json"
    RESUMES_DIR: Path = PROJECT_ROOT / "data" / "resumes"
    SESSION_LOGS_ENABLED: bool = True
    SESSION_LOGS_DIR: Path = PROJECT_ROOT / "data" / "logs" / "sessions"

    # Motor nativo de currículos (tailoring + PDF local)
    TAILORING_MODEL: str | None = None
    TAILORING_PROMPT_ID: Literal["nudge", "keywords", "full", "heavy"] | None = None
    TAILORING_REASONING_MODE: Literal["effort_none", "enabled_false", "off"] | None = None
    PDF_ENGINE: Literal["auto", "typst", "playwright"] = "auto"
    TYPST_PDF_BIN: Path | None = None

    # Configurações legadas do Resume-Matcher (mantidas como fallback compatível com .env antigo)
    RESUMEMATCHER_URL: str = "http://127.0.0.1:8000"
    RESUMEMATCHER_BACKEND_DIR: Path = (
        PROJECT_ROOT.parent / "Resume-Matcher" / "apps" / "backend"
    )
    RESUMEMATCHER_MODEL: str | None = "anthropic/claude-haiku-5.5"
    RESUMEMATCHER_PROMPT_ID: Literal["nudge", "keywords", "full", "heavy"] = "nudge"
    RESUMEMATCHER_ENABLE_INTERVIEW_PREP: bool = False
    RESUMEMATCHER_FRONTEND_URL: str = "http://127.0.0.1:3000"
    RESUMEMATCHER_FRONTEND_DIR: Path = (
        PROJECT_ROOT.parent / "Resume-Matcher" / "apps" / "frontend"
    )
    RESUMEMATCHER_AUTOSTART_FRONTEND: bool = True
    RESUMEMATCHER_STARTUP_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0)
    RESUMEMATCHER_REQUEST_TIMEOUT_SECONDS: float = Field(default=300.0, gt=0)

    # Proxy local OpenRouter no-think (iniciado antes do Resume-Matcher)
    OPENROUTER_PROXY_AUTOSTART: bool = True
    OPENROUTER_PROXY_URL: str = "http://127.0.0.1:8787"
    OPENROUTER_PROXY_SCRIPT: Path = (
        PROJECT_ROOT / "scripts" / "openrouter_nothink_proxy.py"
    )
    OPENROUTER_PROXY_REASONING_MODE: Literal["enabled_false", "effort_none"] = (
        "effort_none"
    )
    OPENROUTER_PROXY_STARTUP_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)

    # Gmail
    GMAIL_CREDENTIALS_PATH: Path = PROJECT_ROOT / "credentials.json"
    GMAIL_TOKEN_PATH: Path = PROJECT_ROOT / "token.json"
    GMAIL_QUERY: str = "label:vagas is:unread"

    # Resolução de links (HTTP)
    HTTP_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)
    HTTP_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0)
    HTTP_MAX_REDIRECTS: int = Field(default=10, ge=1, le=30)
    HTTP_MAX_CONCURRENCY: int = Field(default=8, ge=1, le=64)
    HTTP_MAX_RETRIES: int = Field(default=2, ge=0, le=5)

    @field_validator("LLM_PROVIDER", mode="before")
    @classmethod
    def _normalize_global_llm_provider(cls, value: Any) -> Any:
        if value is None:
            return "openrouter"
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if not cleaned:
                return "openrouter"
            aliases = {
                "agy": "agy_cli",
                "agy-cli": "agy_cli",
                "claude": "claude_cli",
                "claude-cli": "claude_cli",
                "claude_code": "claude_cli",
                "codex": "codex_cli",
                "codex-cli": "codex_cli",
                "opencode": "opencode_cli",
                "opencode-cli": "opencode_cli",
                "api": "openrouter",
            }
            return aliases.get(cleaned, cleaned)
        return value

    @field_validator(
        "TRIAGE_PROVIDER",
        "TAILORING_PROVIDER",
        "MASTER_CV_PROVIDER",
        "ONBOARDING_PROVIDER",
        "CAREER_KIT_PROVIDER",
        "APPLY_PROVIDER",
        mode="before",
    )
    @classmethod
    def _normalize_optional_llm_provider(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if not cleaned or cleaned in ("inherit", "default", "global"):
                return None
            aliases = {
                "agy": "agy_cli",
                "agy-cli": "agy_cli",
                "claude": "claude_cli",
                "claude-cli": "claude_cli",
                "claude_code": "claude_cli",
                "codex": "codex_cli",
                "codex-cli": "codex_cli",
                "opencode": "opencode_cli",
                "opencode-cli": "opencode_cli",
                "api": "openrouter",
            }
            return aliases.get(cleaned, cleaned)
        return value

    @field_validator(
        "AGY_CLI_BIN",
        "CLAUDE_CLI_BIN",
        "CODEX_CLI_BIN",
        "OPENCODE_CLI_BIN",
        "AGY_CLI_MODEL",
        "CLAUDE_CLI_MODEL",
        "CODEX_CLI_MODEL",
        "OPENCODE_CLI_MODEL",
        mode="before",
    )
    @classmethod
    def _empty_cli_opt_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("BROWSER_AGENT_TEMPERATURE", "BROWSER_AGENT_REASONING", mode="before")
    @classmethod
    def _empty_browser_agent_opt_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            return cleaned.lower()
        return value

    @field_validator("TITLE_INCLUDE_PATTERNS", "TITLE_EXCLUDE_PATTERNS", mode="before")
    @classmethod
    def _parse_title_patterns(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("TITLE_*_PATTERNS JSON deve ser uma lista")
                items = [str(item).strip() for item in parsed if str(item).strip()]
            else:
                items = [part.strip() for part in raw.split(",") if part.strip()]
        elif isinstance(value, (list, tuple, set)):
            items = [str(item).strip() for item in value if str(item).strip()]
        else:
            raise ValueError("TITLE_*_PATTERNS inválido")

        for pat in items:
            re.compile(pat, flags=re.IGNORECASE)
        return items

    @field_validator(
        "CHROMIUM_USER_DATA_DIR",
        "CHROMIUM_EXECUTABLE_PATH",
        "AGY_CLI_BIN",
        "CLAUDE_CLI_BIN",
        "CODEX_CLI_BIN",
        "OPENCODE_CLI_BIN",
        "DATA_DIR",
        "DB_PATH",
        "PROFILE_PATH",
        "RESUMES_DIR",
        "SESSION_LOGS_DIR",
        "RESUMEMATCHER_BACKEND_DIR",
        "RESUMEMATCHER_FRONTEND_DIR",
        "OPENROUTER_PROXY_SCRIPT",
        "GMAIL_CREDENTIALS_PATH",
        "GMAIL_TOKEN_PATH",
        mode="after",
    )
    @classmethod
    def _resolve_path(cls, value: Path | None) -> Path | None:
        """Expande ``~`` e ancora caminhos relativos na raiz do projeto."""
        if value is None:
            return None
        value = value.expanduser()
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @model_validator(mode="after")
    def _validate_delay_range(self) -> Settings:
        if self.SCRAPER_MAX_DELAY_SECONDS < self.SCRAPER_MIN_DELAY_SECONDS:
            raise ValueError(
                "SCRAPER_MAX_DELAY_SECONDS deve ser >= SCRAPER_MIN_DELAY_SECONDS"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Instância única (cacheada) de ``Settings``."""
    return Settings()  # type: ignore[call-arg]  # campos obrigatórios vêm do ambiente


def __getattr__(name: str) -> Any:
    # Permite ``from src.config import settings`` sem instanciar no import do módulo.
    if name == "settings":
        return get_settings()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# --------------------------------------------------------------------------- #
# Enums e helpers
# --------------------------------------------------------------------------- #
class JobStatus(StrEnum):
    NEW = "NEW"
    EXPIRED = "EXPIRED"
    JD_FETCHED = "JD_FETCHED"
    TRIAGED_IN = "TRIAGED_IN"
    TRIAGED_OUT = "TRIAGED_OUT"
    CV_READY = "CV_READY"
    HITL_PENDING = "HITL_PENDING"
    APPLIED = "APPLIED"
    ERROR = "ERROR"


class SourcePlatform(StrEnum):
    LINKEDIN = "linkedin"
    GLASSDOOR = "glassdoor"
    INDEED = "indeed"
    GUPY = "gupy"
    NERDIN = "nerdin"
    OTHER = "other"


_CORE_PLATFORMS: dict[str, SourcePlatform] = {p.value: p for p in SourcePlatform}
_PLATFORM_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")

PLATFORM_DISPLAY_LABELS: dict[str, str] = {
    "linkedin": "LinkedIn",
    "glassdoor": "Glassdoor",
    "indeed": "Indeed",
    "gupy": "Gupy",
    "nerdin": "Nerdin",
    "greenhouse": "Greenhouse",
    "workable": "Workable",
    "ashby": "Ashby",
    "lever": "Lever",
    "workday": "Workday",
    "bamboohr": "BambooHR",
    "smartrecruiters": "SmartRecruiters",
    "recruitee": "Recruitee",
    "breezy": "Breezy HR",
    "geekhunter": "GeekHunter",
    "inhire": "InHire",
    "solides": "Sólides",
    "catho": "Catho",
    "infojobs": "InfoJobs",
    "jobbol": "Jobbol",
    "pandape": "Pandapé",
    "workatastartup": "Work at a Startup",
    "vagas": "Vagas.com",
    "programathor": "ProgramaThor",
    "trampos": "Trampos",
    "coodesh": "Coodesh",
    "revelo": "Revelo",
    "remotar": "Remotar",
    "kenoby": "Kenoby",
    "compleo": "Compleo",
    "abler": "Abler",
    "quickin": "Quickin",
    "empregos": "Empregos.com.br",
    "bairesdev": "BairesDev",
    "wellfound": "Wellfound",
    "github": "GitHub",
    "zendesk": "Zendesk",
    "starred": "Starred",
    "other": "Outro",
}


def normalize_platform(value: Any) -> str:
    """Normaliza o identificador de plataforma para slug lowercase (fallback ``'other'``).

    Retorna membro :class:`SourcePlatform` quando corresponder a uma plataforma core
    (preservando retrocompatibilidade com ``StrEnum``) e ``str`` normalizada para
    plataformas dinâmicas.
    """
    if isinstance(value, SourcePlatform):
        return value
    raw = str(value or "").strip().lower()
    if not raw:
        return SourcePlatform.OTHER
    slug = _PLATFORM_SLUG_CLEAN_RE.sub("_", raw).strip("_-")
    if not slug:
        return SourcePlatform.OTHER
    core = _CORE_PLATFORMS.get(slug)
    return core if core is not None else slug


def format_platform_label(platform: str) -> str:
    """Retorna rótulo amigável para exibição de uma plataforma dinâmica."""
    slug = str(normalize_platform(platform))
    if slug in PLATFORM_DISPLAY_LABELS:
        return PLATFORM_DISPLAY_LABELS[slug]
    words = [w for w in re.split(r"[_-]+", slug) if w]
    return " ".join(w.capitalize() for w in words) if words else "Outro"


def utcnow() -> datetime:
    return datetime.now(UTC)


def compute_job_id(canonical_url: str) -> str:
    """SHA-256 (hex) da URL canônica — chave de deduplicação entre fontes."""
    return hashlib.sha256(canonical_url.strip().encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# JobPosting
# --------------------------------------------------------------------------- #
class JobPosting(BaseModel):
    """Vaga de emprego conforme persistida em ``data/jobs.db``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    id: str = Field(description="SHA-256 hex da canonical_url", min_length=64, max_length=64)
    canonical_url: str = Field(min_length=1)
    source_platform: SourcePlatform | str = SourcePlatform.OTHER
    title: str | None = None
    company: str | None = None
    raw_jd: str | None = None
    status: JobStatus = JobStatus.NEW
    match_score: float | None = Field(default=None, ge=0, le=100)
    ats_score: float | None = Field(default=None, ge=0, le=100)
    ats_details: dict[str, Any] | None = None
    missing_requirements: list[str] = Field(default_factory=list)
    triage_reasoning: str | None = None
    pdf_path: Path | None = None
    hitl_reason: str | None = None
    hitl_url: str | None = None
    applied_at: datetime | None = None
    posted_at: str | None = None
    posted_at_source: str | None = None
    expires_at: str | None = None
    duplicate_dismissed: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime | None = None
    last_error: str | None = None

    @field_validator("source_platform", mode="before")
    @classmethod
    def _normalize_source_platform(cls, value: Any) -> str:
        return normalize_platform(value)

    @model_validator(mode="before")
    @classmethod
    def _derive_id(cls, data: Any) -> Any:
        """Calcula ``id`` a partir da URL e rejeita ids inconsistentes."""
        if not isinstance(data, dict) or not data.get("canonical_url"):
            return data
        expected = compute_job_id(str(data["canonical_url"]))
        provided = data.get("id")
        if not provided:
            return {**data, "id": expected}
        if provided != expected:
            raise ValueError("id não corresponde ao SHA-256 da canonical_url")
        return data


# --------------------------------------------------------------------------- #
# CandidateProfile
# --------------------------------------------------------------------------- #
class _StrictModel(BaseModel):
    # extra="forbid" pega erros de digitação no perfil.json (ex.: "linkdin").
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PersonalInfo(_StrictModel):
    full_name: str
    preferred_name: str | None = None
    email: str
    phone: str = Field(description="Formato E.164, ex.: +5511999999999")
    date_of_birth: date | None = None
    nationality: str | None = None
    pronouns: str | None = None
    cpf: str | None = Field(
        default=None,
        description="CPF brasileiro (11 caracteres alfanuméricos, ex.: 123.456.789-00 ou 12A.456.B89-00)",
    )
    national_id: str | None = Field(
        default=None,
        description="Documento de identificação adicional opcional (ex.: RG, Passaporte, National ID)",
    )
    city: str
    state: str
    country: str = "Brasil"
    zip_code: str

    @field_validator("cpf", mode="before")
    @classmethod
    def _normalize_cpf(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("personal.cpf deve ser uma string")
        cleaned = value.strip()
        if not cleaned:
            return None
        compact = re.sub(r"[\s.\-/]+", "", cleaned).upper()
        if not re.fullmatch(r"[A-Z0-9]{11}", compact):
            raise ValueError(
                "personal.cpf deve conter exatamente 11 caracteres alfanuméricos (letras e/ou dígitos)"
            )
        return f"{compact[:3]}.{compact[3:6]}.{compact[6:9]}-{compact[9:]}"

    @field_validator("national_id", mode="before")
    @classmethod
    def _normalize_national_id(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("personal.national_id deve ser uma string")
        cleaned = value.strip()
        return cleaned or None


class ProfessionalLinks(_StrictModel):
    github: str | None = None
    linkedin: str | None = None
    portfolio: str | None = None
    other: dict[str, str] = Field(default_factory=dict)


class SkillItem(_StrictModel):
    name: str
    years_of_experience: float = Field(ge=0, le=50)
    level: Literal["beginner", "basic", "intermediate", "advanced", "expert"]
    last_used_year: int | None = Field(default=None, ge=1990, le=2100)
    professional: bool = Field(
        default=True, description="False se a experiência for apenas acadêmica/pessoal"
    )

    @field_validator("level", mode="before")
    @classmethod
    def _normalize_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value


# Alias retrocompatível com a Fase 1
TechSkill = SkillItem


class TechStack(_StrictModel):
    primary_role: str = Field(description="Ex.: 'Backend Engineer'")
    seniority: Literal["intern", "junior", "mid", "senior", "staff", "principal", "lead"]
    total_years_of_experience: float = Field(ge=0, le=60)
    skills: list[SkillItem] = Field(default_factory=list)
    familiar_concepts: list[str] = Field(
        default_factory=list,
        description="Camada 2: tecnologias/conceitos adjacentes de familiaridade conceitual (nunca atribuir a projetos passados)",
    )
    certifications: list[str] = Field(default_factory=list)


class ExperienceItem(_StrictModel):
    role: str
    company: str
    employment_type: str | None = None
    location: str | None = None
    start_date: str
    end_date: str | None = None
    current: bool = False
    highlights: list[str] = Field(default_factory=list)


class EducationItem(_StrictModel):
    institution: str
    degree: str
    field_of_study: str
    start_date: str
    end_date: str | None = None
    status: str | None = None
    focus_areas: list[str] = Field(default_factory=list)
    gpa_local: float | None = Field(default=None, ge=0.0)
    gpa_local_scale: float | None = Field(default=10.0, gt=0.0)
    gpa_us: float | None = Field(default=None, ge=0.0, le=4.0)


class ProjectItem(_StrictModel):
    name: str
    role: str | None = None
    url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    current: bool = False
    highlights: list[str] = Field(default_factory=list)


class LanguageSkill(_StrictModel):
    language: str
    proficiency: Literal["beginner", "basic", "intermediate", "advanced", "fluent", "native"]


class SalaryExpectation(_StrictModel):
    currency: str = Field(default="BRL", min_length=3, max_length=3)
    period: Literal["monthly", "yearly", "hourly"] = "monthly"
    contract_types: list[Literal["CLT", "PJ", "contractor", "internship", "other"]] = Field(
        default_factory=lambda: ["CLT"]
    )
    minimum: float | None = Field(default=None, ge=0)
    target: float | None = Field(default=None, ge=0)
    pj_minimum: float | None = Field(default=None, ge=0)
    pj_target: float | None = Field(default=None, ge=0)
    has_active_cnpj: bool | None = None
    has_pj_experience: bool | None = None
    negotiable: bool = True
    usd_minimum: float | None = Field(default=None, ge=0)
    usd_target: float | None = Field(default=None, ge=0)
    usd_period: Literal["monthly", "yearly", "hourly"] = "monthly"
    usd_brl_rate: float | None = Field(default=None, gt=0.0)
    eur_minimum: float | None = Field(default=None, ge=0)
    eur_target: float | None = Field(default=None, ge=0)
    eur_period: Literal["monthly", "yearly", "hourly"] = "monthly"
    eur_brl_rate: float | None = Field(default=None, gt=0.0)
    accept_min_offer_above: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Se todas as opções obrigatórias de faixa salarial começarem acima deste valor "
            "(em BRL mensal), aceitar a menor faixa/opção disponível sem HITL."
        ),
    )
    last_remuneration: float | None = Field(default=None, ge=0)
    last_benefits: str | None = None
    prefer_not_disclose_last_salary: bool = True
    max_salary_multiplier_hitl: float | None = Field(
        default=None,
        gt=1.0,
        description="Multiplicador máximo sobre salary.target antes de sinalizar HITL para salário outlier",
    )

    @model_validator(mode="after")
    def _check_range(self) -> SalaryExpectation:
        if self.minimum is not None and self.target is not None and self.target < self.minimum:
            raise ValueError("salary.target deve ser >= salary.minimum")
        if (
            self.pj_minimum is not None
            and self.pj_target is not None
            and self.pj_target < self.pj_minimum
        ):
            raise ValueError("salary.pj_target deve ser >= salary.pj_minimum")
        if (
            self.usd_minimum is not None
            and self.usd_target is not None
            and self.usd_target < self.usd_minimum
        ):
            raise ValueError("salary.usd_target deve ser >= salary.usd_minimum")
        if (
            self.eur_minimum is not None
            and self.eur_target is not None
            and self.eur_target < self.eur_minimum
        ):
            raise ValueError("salary.eur_target deve ser >= salary.eur_minimum")
        return self


class WorkAuthorization(_StrictModel):
    country: str
    authorized: bool
    requires_sponsorship: bool = False


class LocationPreferences(_StrictModel):
    current_location: str = Field(description="Ex.: 'São Paulo, SP, Brasil'")
    work_models: list[Literal["remote", "hybrid", "onsite"]] = Field(
        default_factory=lambda: ["remote"]
    )
    hybrid_cities: list[str] = Field(default_factory=list)
    onsite_cities: list[str] = Field(default_factory=list)
    willing_to_relocate: bool = False
    willing_to_travel: bool | Literal["occasional"] = False
    require_explicit_work_model_for_remote: bool = False
    relocation_targets: list[str] = Field(default_factory=list)
    accepted_timezones: list[str] = Field(default_factory=list)
    work_authorization: list[WorkAuthorization] = Field(default_factory=list)
    notice_period_days: int | None = Field(default=None, ge=0, le=365)
    available_from: date | None = None


class StrictConstraints(_StrictModel):
    """Regras rígidas que o agente de formulários DEVE respeitar."""

    unknown_answer_policy: Literal["leave_blank_and_flag_hitl", "abort_application"] = (
        "leave_blank_and_flag_hitl"
    )
    never_claim_skills: list[str] = Field(
        default_factory=list, description="Tecnologias que nunca devem ser declaradas"
    )
    require_human_review_for: list[str] = Field(default_factory=list)
    forbidden_actions: list[str] = Field(default_factory=list)
    fixed_answers: dict[str, str] = Field(
        default_factory=dict,
        description="Respostas literais para perguntas recorrentes (pergunta normalizada -> resposta)",
    )
    rules: list[str] = Field(default_factory=list)


PCD_TYPES: tuple[str, ...] = (
    "fisica",
    "auditiva",
    "visual",
    "intelectual",
    "psicossocial",
    "tea",
    "multipla",
    "reabilitado_inss",
)


class DiversityInfo(_StrictModel):
    """Informações autodeclaradas de diversidade e inclusão (D&I / PcD)."""

    is_pcd: bool = False
    pcd_types: list[str] = Field(default_factory=list)
    pcd_has_medical_report: bool | None = None
    biological_sex: Literal[
        "feminino",
        "masculino",
        "intersexo",
        "prefer_not_to_say",
    ] | None = None
    gender_identity: Literal[
        "mulher_cis",
        "mulher_trans",
        "homem_cis",
        "homem_trans",
        "nao_binario",
        "outro",
        "prefer_not_to_say",
    ] | None = None
    sexual_orientation: Literal[
        "heterossexual",
        "homossexual",
        "bissexual",
        "pansexual",
        "assexual",
        "outro",
        "prefer_not_to_say",
    ] | None = None
    race_ethnicity: Literal[
        "branca",
        "preta",
        "parda",
        "amarela",
        "indigena",
        "prefer_not_to_say",
    ] | None = None

    @field_validator("pcd_types", mode="before")
    @classmethod
    def _normalize_pcd_types(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw_items = [part.strip().lower() for part in value.split(",")]
        elif isinstance(value, (list, tuple, set)):
            raw_items = [str(item).strip().lower() for item in value]
        else:
            raise ValueError("diversity.pcd_types deve ser uma lista de strings")
        seen: set[str] = set()
        normalized: list[str] = []
        for item in raw_items:
            if not item or item in seen:
                continue
            seen.add(item)
            normalized.append(item)
        return normalized

    @field_validator(
        "biological_sex",
        "gender_identity",
        "sexual_orientation",
        "race_ethnicity",
        mode="before",
    )
    @classmethod
    def _normalize_optional_literal(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return cleaned or None
        return value


class CandidateProfile(_StrictModel):
    schema_version: int = 2
    target_seniority: list[str] = Field(
        default_factory=lambda: ["Junior", "Pleno", "Mid-Level"]
    )
    personal: PersonalInfo
    links: ProfessionalLinks
    tech_stack: TechStack
    experience: list[ExperienceItem] = Field(default_factory=list)
    education: list[EducationItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    languages: list[LanguageSkill] = Field(default_factory=list)
    salary: SalaryExpectation
    location: LocationPreferences
    diversity: DiversityInfo = Field(default_factory=DiversityInfo)
    summary: str | None = None
    open_questions: dict[str, str] = Field(default_factory=dict)
    strict_constraints: StrictConstraints = Field(default_factory=StrictConstraints)

    @field_validator("diversity", mode="before")
    @classmethod
    def _default_diversity_if_none(cls, value: Any) -> Any:
        if value is None:
            return DiversityInfo()
        return value

    def years_for(self, technology: str) -> float | None:
        """Anos de experiência declarados para uma tecnologia (case-insensitive)."""
        needle = technology.casefold()
        for skill in self.tech_stack.skills:
            if skill.name.casefold() == needle:
                return skill.years_of_experience
        return None


def load_candidate_profile(path: Path | None = None) -> CandidateProfile:
    """Carrega e valida o ``perfil.json`` (schema v1/v2)."""
    profile_path = path or get_settings().PROFILE_PATH
    with profile_path.open(encoding="utf-8") as fh:
        return CandidateProfile.model_validate(json.load(fh))


# Alias retrocompatível
load_profile = load_candidate_profile
