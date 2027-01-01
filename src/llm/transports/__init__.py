"""Subpacote ``src.llm.transports`` — interface unificada ``LLMTransport``."""

from __future__ import annotations

from src.llm.transports.base import (
    VALID_LLM_PROVIDERS,
    LLMAgentModeError,
    LLMCompletionResult,
    LLMProvider,
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    LLMTransport,
    LLMTransportError,
    normalize_provider,
    parse_llm_json,
)
from src.llm.transports.factory import (
    ALL_LLM_STAGES,
    TEXT_LLM_STAGES,
    StageLLMConfig,
    create_llm_transport,
    effective_triage_concurrency,
    is_agent_mode,
    normalize_llm_stage,
    resolve_stage_provider_and_model,
    validate_stage_provider_ready,
)
from src.llm.transports.openrouter import OpenRouterTransport

__all__ = [
    "ALL_LLM_STAGES",
    "LLMAgentModeError",
    "LLMCompletionResult",
    "LLMProvider",
    "LLMProviderNotConfiguredError",
    "LLMQuotaExhaustedError",
    "LLMTransport",
    "LLMTransportError",
    "OpenRouterTransport",
    "StageLLMConfig",
    "TEXT_LLM_STAGES",
    "VALID_LLM_PROVIDERS",
    "create_llm_transport",
    "effective_triage_concurrency",
    "is_agent_mode",
    "normalize_llm_stage",
    "normalize_provider",
    "parse_llm_json",
    "resolve_stage_provider_and_model",
    "validate_stage_provider_ready",
]
