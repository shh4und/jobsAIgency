"""Fábrica, roteamento por etapa e diagnóstico dos transportes LLM (FUT-5A).

Etapas cobertas pela Sub-fase 5A (texto -> JSON / texto livre):
- ``triage``
- ``build-cv``
- ``master-cv`` (extração e tradução)
- ``onboarding-profile`` (FUT-3)
- ``onboarding-questions`` (FUT-4)
- ``cover-letter``
- ``interview-prep``
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

from src.config import Settings
from src.llm.transports.agy_cli import AgyCliTransport
from src.llm.transports.base import (
    CLI_BINARY_NAMES,
    CLI_DISPLAY_LABELS,
    CLI_LLM_PROVIDERS,
    LLMProvider,
    LLMProviderNotConfiguredError,
    LLMTransport,
    SubprocessRunner,
    is_cli_provider,
    normalize_provider,
    parse_provider_model_spec,
    resolve_cli_binary,
)
from src.llm.transports.claude_cli import ClaudeCliTransport
from src.llm.transports.cli_pydantic_model import CliPydanticAIModel, StreamTurnSender
from src.llm.transports.codex_cli import CodexCliTransport
from src.llm.transports.opencode_cli import OpenCodeCliTransport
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

_STAGE_PROVIDER_ATTR: dict[str, str] = {
    "triage": "TRIAGE_PROVIDER",
    "build-cv": "TAILORING_PROVIDER",
    "master-cv": "MASTER_CV_PROVIDER",
    "onboarding-profile": "ONBOARDING_PROVIDER",
    "onboarding-questions": "ONBOARDING_PROVIDER",
    "cover-letter": "CAREER_KIT_PROVIDER",
    "interview-prep": "CAREER_KIT_PROVIDER",
    "apply": "APPLY_PROVIDER",
}

_CLI_BIN_ATTR: dict[str, str] = {
    "agy_cli": "AGY_CLI_BIN",
    "claude_cli": "CLAUDE_CLI_BIN",
    "codex_cli": "CODEX_CLI_BIN",
    "opencode_cli": "OPENCODE_CLI_BIN",
}

_CLI_MODEL_ATTR: dict[str, str] = {
    "agy_cli": "AGY_CLI_MODEL",
    "claude_cli": "CLAUDE_CLI_MODEL",
    "codex_cli": "CODEX_CLI_MODEL",
    "opencode_cli": "OPENCODE_CLI_MODEL",
}

_CLI_TRANSPORT_CLS: dict[str, type[Any]] = {
    "agy_cli": AgyCliTransport,
    "claude_cli": ClaudeCliTransport,
    "codex_cli": CodexCliTransport,
    "opencode_cli": OpenCodeCliTransport,
}


@dataclass(frozen=True, slots=True)
class StageLLMConfig:
    """Configuração efetiva resolvida de provedor e modelo para uma etapa."""

    stage: str
    provider: LLMProvider
    model: str | None
    reasoning_mode: str
    is_cli: bool
    binary_path: str | None = None

    @property
    def display_model(self) -> str:
        if self.model:
            return self.model
        if self.is_cli:
            return f"{CLI_BINARY_NAMES[self.provider]}:default"
        return "unknown"


def normalize_llm_stage(stage: str | None) -> str:
    cleaned = (stage or "build-cv").strip().lower()
    return _STAGE_ALIASES.get(cleaned, cleaned.replace("_", "-"))


def _looks_like_openrouter_slug(model: str | None) -> bool:
    if not model:
        return False
    return "/" in model.strip()


def _configured_cli_model(settings: Settings, provider: LLMProvider) -> str | None:
    attr = _CLI_MODEL_ATTR.get(provider)
    if not attr:
        return None
    val = getattr(settings, attr, None)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _configured_cli_bin(settings: Settings, provider: LLMProvider) -> str | Path | None:
    attr = _CLI_BIN_ATTR.get(provider)
    if not attr:
        return None
    val = getattr(settings, attr, None)
    if isinstance(val, Path):
        return val
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _default_openrouter_model_for_stage(settings: Settings, stage: str) -> str:
    if stage == "triage":
        return settings.TRIAGE_MODEL
    if stage == "apply":
        return settings.BROWSER_AGENT_MODEL
    if stage == "build-cv":
        return (
            (getattr(settings, "TAILORING_MODEL", None) or "").strip()
            or (getattr(settings, "RESUMEMATCHER_MODEL", None) or "").strip()
            or settings.TRIAGE_MODEL
        )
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
    """Resolve ``(provider, model, reasoning_mode)`` para ``stage`` respeitando overrides granulares."""
    norm_stage = normalize_llm_stage(stage)

    global_provider = normalize_provider(
        getattr(settings, "LLM_PROVIDER", "openrouter"),
        default="openrouter",
    )
    assert global_provider is not None

    stage_attr = _STAGE_PROVIDER_ATTR.get(norm_stage)
    raw_stage_provider = getattr(settings, stage_attr, None) if stage_attr else None
    stage_provider = (
        normalize_provider(raw_stage_provider, default=global_provider)
        if raw_stage_provider
        else global_provider
    )
    assert stage_provider is not None

    resolved_provider: LLMProvider = stage_provider
    resolved_model: str | None = None
    model_had_explicit_prefix = False

    if explicit_provider is not None and str(explicit_provider).strip():
        norm_explicit = normalize_provider(explicit_provider, default=stage_provider)
        assert norm_explicit is not None
        resolved_provider = norm_explicit

    if explicit_model is not None and str(explicit_model).strip():
        parsed_prov, parsed_model = parse_provider_model_spec(
            explicit_model,
            default_provider=resolved_provider,
        )
        if parsed_prov != resolved_provider or (
            explicit_model.strip().lower() in (parsed_prov, CLI_BINARY_NAMES.get(parsed_prov, ""))
            or ":" in explicit_model.strip()
        ):
            model_had_explicit_prefix = True
        if explicit_provider is None or not str(explicit_provider).strip():
            # Se o usuário escolheu explicitamente um slug OpenRouter ("vendor/model")
            # sem prefixo CLI (ex.: dropdown de Career Kit / Master CV / Onboarding),
            # respeita a escolha roteando para OpenRouter em vez de descartar o modelo.
            if (
                not model_had_explicit_prefix
                and is_cli_provider(parsed_prov)
                and _looks_like_openrouter_slug(parsed_model)
            ):
                resolved_provider = "openrouter"
            else:
                resolved_provider = parsed_prov
        resolved_model = parsed_model

    cli_mode = is_cli_provider(resolved_provider)
    if cli_mode:
        if resolved_model is None:
            # Verifica se o stage model configurado já é um override explícito não-OpenRouter
            stage_raw_model: str | None = None
            if norm_stage == "triage":
                stage_raw_model = getattr(settings, "TRIAGE_MODEL", None)
            elif norm_stage == "build-cv":
                stage_raw_model = getattr(settings, "TAILORING_MODEL", None)
            elif norm_stage == "apply":
                stage_raw_model = getattr(settings, "BROWSER_AGENT_MODEL", None)
            if stage_raw_model and str(stage_raw_model).strip():
                p_from_stage, m_from_stage = parse_provider_model_spec(
                    stage_raw_model, default_provider=resolved_provider
                )
                if p_from_stage == resolved_provider and m_from_stage and (
                    resolved_provider == "opencode_cli"
                    or not _looks_like_openrouter_slug(m_from_stage)
                ):
                    # Só reaproveita se não for um slug OpenRouter legado
                    if not _looks_like_openrouter_slug(stage_raw_model):
                        resolved_model = m_from_stage
            if resolved_model is None:
                resolved_model = _configured_cli_model(settings, resolved_provider)
        elif (
            not model_had_explicit_prefix
            and resolved_provider != "opencode_cli"
            and _looks_like_openrouter_slug(resolved_model)
        ):
            # Evita passar slugs OpenRouter (ex.: "deepseek/deepseek-v4.1-flash-1214") para agy/claude/codex
            resolved_model = _configured_cli_model(settings, resolved_provider)
    else:
        if not resolved_model:
            resolved_model = _default_openrouter_model_for_stage(settings, norm_stage)

    binary_path: str | None = None
    if cli_mode:
        found = resolve_cli_binary(
            CLI_BINARY_NAMES[resolved_provider],
            _configured_cli_bin(settings, resolved_provider),
        )
        binary_path = str(found) if found is not None else None

    return StageLLMConfig(
        stage=norm_stage,
        provider=resolved_provider,
        model=resolved_model,
        reasoning_mode=_default_reasoning_for_stage(settings, norm_stage, reasoning_mode),
        is_cli=cli_mode,
        binary_path=binary_path,
    )


def validate_stage_provider_ready(
    settings: Settings,
    stage: str,
    *,
    explicit_provider: str | None = None,
    explicit_model: str | None = None,
    openai_client: AsyncOpenAI | None = None,
) -> StageLLMConfig:
    """Valida se o provedor resolvido para ``stage`` está pronto para execução.

    - Se ``openai_client`` for injetado (testes), retorna imediatamente pronto.
    - Para ``openrouter``, exige ``OPENROUTER_API_KEY`` não-vazia.
    - Para provedores CLI, exige binário executável localizado no PATH ou ``*_CLI_BIN``.
    """
    cfg = resolve_stage_provider_and_model(
        settings,
        stage,
        explicit_provider=explicit_provider,
        explicit_model=explicit_model,
    )
    if openai_client is not None:
        return cfg

    if not cfg.is_cli:
        api_key = (settings.OPENROUTER_API_KEY.get_secret_value() or "").strip()
        if not api_key:
            raise LLMProviderNotConfiguredError(
                "OPENROUTER_API_KEY não configurada. Configure a chave em Configurações "
                "ou selecione um provedor CLI local (agy_cli, claude_cli, codex_cli, opencode_cli)."
            )
        return cfg

    if not cfg.binary_path:
        cli_name = CLI_BINARY_NAMES[cfg.provider]
        bin_env = _CLI_BIN_ATTR[cfg.provider]
        raise LLMProviderNotConfiguredError(
            f"Provedor '{cfg.provider}' selecionado para '{cfg.stage}', mas o binário "
            f"'{cli_name}' não foi encontrado no PATH. Instale o CLI ou configure {bin_env}."
        )
    return cfg


def effective_triage_concurrency(
    settings: Settings,
    *,
    requested_concurrency: int | None = None,
    provider: str | None = None,
) -> int:
    """Calcula a concorrência segura da triagem (conservadora para subprocessos CLI)."""
    resolved_provider = (
        normalize_provider(provider, default="openrouter")
        if provider
        else resolve_stage_provider_and_model(settings, "triage").provider
    )
    if is_cli_provider(resolved_provider):
        cli_cap = max(1, min(int(getattr(settings, "CLI_TRIAGE_CONCURRENCY", 2)), 4))
        if requested_concurrency is None:
            return cli_cap
        return max(1, min(int(requested_concurrency), cli_cap))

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
    subprocess_runner: SubprocessRunner | None = None,
) -> LLMTransport:
    """Constrói o ``LLMTransport`` apropriado (OpenRouter ou CLI) para ``stage``."""
    cfg = resolve_stage_provider_and_model(
        settings,
        stage,
        explicit_provider=(provider or "openrouter") if openai_client is not None else provider,
        explicit_model=model,
        reasoning_mode=reasoning_mode,
    )

    if openai_client is not None or not cfg.is_cli:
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

    transport_cls = _CLI_TRANSPORT_CLS[cfg.provider]
    cli_timeout = float(
        timeout_seconds
        if timeout_seconds is not None
        else getattr(settings, "CLI_LLM_TIMEOUT_SECONDS", 180.0)
    )
    cli_concurrency = int(
        getattr(
            settings,
            "CLI_TRIAGE_CONCURRENCY" if cfg.stage == "triage" else "CLI_LLM_CONCURRENCY",
            2,
        )
    )
    return transport_cls(
        model=cfg.model,
        binary_path=_configured_cli_bin(settings, cfg.provider),
        timeout_seconds=cli_timeout,
        max_concurrency=cli_concurrency,
        subprocess_runner=subprocess_runner,
    )


def create_apply_cli_model(
    settings: Settings,
    *,
    provider: str | None = None,
    model: str | None = None,
    use_vision: bool | None = None,
    persistent_session: bool = True,
    timeout_seconds: float | None = None,
    subprocess_runner: SubprocessRunner | None = None,
    stateless_transport: LLMTransport | None = None,
    persistent_turn_sender: StreamTurnSender | None = None,
) -> CliPydanticAIModel:
    """Constrói o ``CliPydanticAIModel`` para a etapa ``apply`` (Sub-fase 5B)."""
    cfg = resolve_stage_provider_and_model(
        settings,
        "apply",
        explicit_provider=provider,
        explicit_model=model,
    )
    if not cfg.is_cli:
        raise ValueError(
            f"create_apply_cli_model requer provedor CLI na etapa apply (resolvido: {cfg.provider!r})."
        )
    if (
        subprocess_runner is None
        and stateless_transport is None
        and persistent_turn_sender is None
    ):
        validate_stage_provider_ready(
            settings,
            "apply",
            explicit_provider=cfg.provider,
            explicit_model=cfg.model,
        )
    cli_timeout = float(
        timeout_seconds
        if timeout_seconds is not None
        else getattr(settings, "CLI_LLM_TIMEOUT_SECONDS", 180.0)
    )
    cli_concurrency = int(getattr(settings, "CLI_LLM_CONCURRENCY", 2))
    effective_vision = (
        bool(use_vision)
        if use_vision is not None
        else bool(getattr(settings, "BROWSER_AGENT_USE_VISION", True))
    )
    return CliPydanticAIModel(
        provider=cfg.provider,
        model=cfg.model,
        binary_path=_configured_cli_bin(settings, cfg.provider),
        timeout_seconds=cli_timeout,
        max_concurrency=cli_concurrency,
        use_vision=effective_vision,
        persistent_session=persistent_session,
        subprocess_runner=subprocess_runner,
        stateless_transport=stateless_transport,
        persistent_turn_sender=persistent_turn_sender,
    )


def is_cli_only_mode(settings: Settings) -> bool:
    """Retorna ``True`` quando todas as etapas LLM (5A + 5B apply) estão configuradas para provedor CLI."""
    return all(
        resolve_stage_provider_and_model(settings, stage).is_cli
        for stage in ALL_LLM_STAGES
    )


def probe_cli_providers(settings: Settings) -> dict[str, Any]:
    """Inspeciona localmente os 4 CLIs suportados e o mapeamento ativo por etapa (sem rede)."""
    providers: dict[str, dict[str, Any]] = {}
    installed_count = 0
    for prov in CLI_LLM_PROVIDERS:
        cli_name = CLI_BINARY_NAMES[prov]
        configured_bin = _configured_cli_bin(settings, prov)
        resolved = resolve_cli_binary(cli_name, configured_bin)
        available = resolved is not None
        if available:
            installed_count += 1
        providers[prov] = {
            "provider": prov,
            "cli_name": cli_name,
            "label": CLI_DISPLAY_LABELS[prov],
            "available": available,
            "binary_path": str(resolved) if resolved is not None else None,
            "configured_model": _configured_cli_model(settings, prov),
            "cost_usd": 0.0,
        }

    stages: dict[str, dict[str, Any]] = {}
    for stage in ALL_LLM_STAGES:
        cfg = resolve_stage_provider_and_model(settings, stage)
        stages[stage] = {
            "provider": cfg.provider,
            "model": cfg.display_model,
            "is_cli": cfg.is_cli,
            "ready": (
                bool(cfg.binary_path)
                if cfg.is_cli
                else bool(settings.OPENROUTER_API_KEY.get_secret_value().strip())
            ),
        }

    global_provider = normalize_provider(
        getattr(settings, "LLM_PROVIDER", "openrouter"),
        default="openrouter",
    )
    has_openrouter_key = bool(settings.OPENROUTER_API_KEY.get_secret_value().strip())
    all_cli = all(info["is_cli"] for info in stages.values())
    any_cli = any(info["is_cli"] for info in stages.values())
    mode = "cli_only" if all_cli else ("hybrid" if any_cli else "openrouter")

    return {
        "mode": mode,
        "global_provider": global_provider,
        "has_openrouter_key": has_openrouter_key,
        "cli_only_no_openrouter_key": all_cli and not has_openrouter_key,
        "installed_count": installed_count,
        "cli_triage_concurrency": int(getattr(settings, "CLI_TRIAGE_CONCURRENCY", 2)),
        "cli_llm_concurrency": int(getattr(settings, "CLI_LLM_CONCURRENCY", 2)),
        "providers": providers,
        "stages": stages,
    }


__all__ = [
    "ALL_LLM_STAGES",
    "StageLLMConfig",
    "TEXT_LLM_STAGES",
    "create_apply_cli_model",
    "create_llm_transport",
    "effective_triage_concurrency",
    "is_cli_only_mode",
    "normalize_llm_stage",
    "probe_cli_providers",
    "resolve_stage_provider_and_model",
    "validate_stage_provider_ready",
]
