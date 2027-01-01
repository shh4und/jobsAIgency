"""Fábrica e resolução de configuração de transporte LLM por etapa.

Etapas cobertas:
- ``triage``
- ``build-cv``
- ``master-cv`` (extração e tradução)
- ``onboarding-profile`` (FUT-3)
- ``onboarding-questions`` (FUT-4)
- ``cover-letter``
- ``interview-prep``
- ``apply``
"""

from __future__ import annotations

from dataclasses import dataclass

from openai import AsyncOpenAI

from src.config import Settings
from src.llm.transports.base import (
    LLMAgentModeError,
    LLMProvider,
    LLMProviderNotConfiguredError,
    LLMTransport,
    normalize_provider,
)
from src.llm.transports.openrouter import OpenRouterTransport

TEXT_LLM_STAGES: tuple[str, ...] = (
    "triage",
    "build-cv",
    "master-cv",
    "onboarding-profile",
    "onboarding-questions",
    "cover-letter",
    "interview-prep",
)

ALL_LLM_STAGES: tuple[str, ...] = (*TEXT_LLM_STAGES, "apply")

_STAGE_ALIASES: dict[str, str] = {
    "triage": "triage",
    "triagem": "triage",
    "build-cv": "build-cv",
    "build_cv": "build-cv",
    "tailoring": "build-cv",
    "master-cv": "master-cv",
    "master_cv": "master-cv",
    "resume_extraction": "master-cv",
    "resume_translation": "master-cv",
    "onboarding-profile": "onboarding-profile",
    "onboarding_profile": "onboarding-profile",
    "profile_extraction": "onboarding-profile",
    "onboarding-questions": "onboarding-questions",
    "onboarding_questions": "onboarding-questions",
    "question_drafting": "onboarding-questions",
    "cover-letter": "cover-letter",
    "cover_letter": "cover-letter",
    "interview-prep": "interview-prep",
    "interview_prep": "interview-prep",
    "apply": "apply",
    "browser-apply": "apply",
    "browser_apply": "apply",
}


@dataclass(frozen=True, slots=True)
class StageLLMConfig:
    """Configuração efetiva resolvida de provedor e modelo para uma etapa."""

    stage: str
    provider: LLMProvider
    model: str
    reasoning_mode: str

    @property
    def display_model(self) -> str:
        return self.model or "unknown"


def normalize_llm_stage(stage: str | None) -> str:
    cleaned = (stage or "build-cv").strip().lower()
    return _STAGE_ALIASES.get(cleaned, cleaned.replace("_", "-"))


def _default_openrouter_model_for_stage(settings: Settings, stage: str) -> str:
    if stage == "triage":
        return settings.TRIAGE_MODEL
    if stage == "apply":
        return settings.BROWSER_AGENT_MODEL
    return (
        (getattr(settings, "TAILORING_MODEL", None) or "").strip()
        or (getattr(settings, "RESUMEMATCHER_MODEL", None) or "").strip()
        or settings.TRIAGE_MODEL
    )


def _default_reasoning_for_stage(
    settings: Settings, stage: str, explicit_reasoning: str | None = None
) -> str:
    if explicit_reasoning and explicit_reasoning.strip():
        return explicit_reasoning.strip().lower()
    if stage == "triage":
        return str(getattr(settings, "TRIAGE_REASONING_MODE", "effort_none")).strip().lower()
    raw = (
        getattr(settings, "TAILORING_REASONING_MODE", None)
        or getattr(settings, "OPENROUTER_PROXY_REASONING_MODE", None)
        or "effort_none"
    )
    return str(raw).strip().lower()


def resolve_stage_provider_and_model(
    settings: Settings,
    stage: str,
    *,
    explicit_provider: str | None = None,
    explicit_model: str | None = None,
    reasoning_mode: str | None = None,
) -> StageLLMConfig:
    """Resolve ``(provider, model, reasoning_mode)`` para ``stage``."""
    norm_stage = normalize_llm_stage(stage)

    global_provider = normalize_provider(
        getattr(settings, "LLM_PROVIDER", "openrouter"),
        default="openrouter",
    )
    assert global_provider is not None

    resolved_provider: LLMProvider = global_provider
    if explicit_provider is not None and str(explicit_provider).strip():
        norm_explicit = normalize_provider(explicit_provider, default=global_provider)
        assert norm_explicit is not None
        resolved_provider = norm_explicit

    cleaned_model = (explicit_model or "").strip()
    resolved_model = cleaned_model or _default_openrouter_model_for_stage(settings, norm_stage)

    return StageLLMConfig(
        stage=norm_stage,
        provider=resolved_provider,
        model=resolved_model,
        reasoning_mode=_default_reasoning_for_stage(settings, norm_stage, reasoning_mode),
    )


def is_agent_mode(settings: Settings) -> bool:
    """Retorna ``True`` quando ``LLM_PROVIDER`` está configurado como ``'agent'`` (Modo Coding Agent)."""
    raw = getattr(settings, "LLM_PROVIDER", "openrouter")
    try:
        return normalize_provider(str(raw), default="openrouter") == "agent"
    except ValueError:
        return False


def _agent_mode_message(stage: str) -> str:
    return (
        f"Modo Coding Agent ativo (LLM_PROVIDER=agent): a etapa '{stage}' não faz "
        "chamadas diretas à OpenRouter. Copie o prompt pronto na interface e cole no seu "
        "agente de código (Claude Code, Codex, Antigravity, Cursor) usando job-agent-tool ou MCP."
    )


def validate_stage_provider_ready(
    settings: Settings,
    stage: str,
    *,
    explicit_provider: str | None = None,
    explicit_model: str | None = None,
    openai_client: AsyncOpenAI | None = None,
) -> StageLLMConfig:
    """Valida se o provedor resolvido para ``stage`` está pronto para execução."""
    cfg = resolve_stage_provider_and_model(
        settings,
        stage,
        explicit_provider=explicit_provider,
        explicit_model=explicit_model,
    )
    if openai_client is not None:
        return cfg

    if cfg.provider == "agent":
        raise LLMAgentModeError(_agent_mode_message(cfg.stage))

    api_key = (settings.OPENROUTER_API_KEY.get_secret_value() or "").strip()
    if not api_key:
        raise LLMProviderNotConfiguredError(
            "OPENROUTER_API_KEY não configurada. Informe sua chave em Configurações ou ative o Modo Coding Agent (LLM_PROVIDER=agent)."
        )
    return cfg


def effective_triage_concurrency(
    settings: Settings,
    *,
    requested_concurrency: int | None = None,
    provider: str | None = None,
) -> int:
    """Retorna a concorrência efetiva de triagem."""
    _ = provider
    if requested_concurrency is not None:
        if int(requested_concurrency) < 1:
            raise ValueError("concurrency deve ser >= 1")
        return int(requested_concurrency)
    return max(1, int(getattr(settings, "TRIAGE_CONCURRENCY", 4)))


def create_llm_transport(
    settings: Settings,
    *,
    stage: str,
    model: str | None = None,
    provider: str | None = None,
    reasoning_mode: str | None = None,
    openai_client: AsyncOpenAI | None = None,
    timeout_seconds: float | None = None,
    retry_transient: bool = False,
) -> LLMTransport:
    """Constrói o ``OpenRouterTransport`` configurado para ``stage``."""
    cfg = resolve_stage_provider_and_model(
        settings,
        stage,
        explicit_provider=(provider or "openrouter") if openai_client is not None else provider,
        explicit_model=model,
        reasoning_mode=reasoning_mode,
    )
    if openai_client is None and cfg.provider == "agent":
        raise LLMAgentModeError(_agent_mode_message(cfg.stage))

    effective_timeout = float(
        timeout_seconds
        if timeout_seconds is not None
        else (
            60.0
            if cfg.stage == "triage"
            else getattr(settings, "RESUMEMATCHER_REQUEST_TIMEOUT_SECONDS", 180.0)
        )
    )
    return OpenRouterTransport(
        api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
        base_url=settings.OPENROUTER_BASE_URL,
        model=cfg.model or _default_openrouter_model_for_stage(settings, cfg.stage),
        reasoning_mode=cfg.reasoning_mode,
        timeout_seconds=effective_timeout,
        max_retries=0 if cfg.stage == "triage" else 2,
        retry_transient=retry_transient,
        default_headers={
            "HTTP-Referer": "https://job-agent.local",
            "X-Title": f"job-agent-{cfg.stage}",
        },
        openai_client=openai_client,
    )


__all__ = [
    "ALL_LLM_STAGES",
    "StageLLMConfig",
    "TEXT_LLM_STAGES",
    "create_llm_transport",
    "effective_triage_concurrency",
    "is_agent_mode",
    "normalize_llm_stage",
    "resolve_stage_provider_and_model",
    "validate_stage_provider_ready",
]
