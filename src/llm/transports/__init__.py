"""Subpacote ``src.llm.transports`` — interface unificada ``LLMTransport`` (FUT-5A)."""

from __future__ import annotations

from src.llm.transports.agy_cli import AgyCliTransport
from src.llm.transports.base import (
    CLI_BINARY_NAMES,
    CLI_DISPLAY_LABELS,
    CLI_LLM_PROVIDERS,
    VALID_LLM_PROVIDERS,
    BaseCliTransport,
    LLMCompletionResult,
    LLMProvider,
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    LLMSubprocessTimeoutError,
    LLMTransport,
    LLMTransportError,
    SubprocessExecutionResult,
    SubprocessRunner,
    is_cli_provider,
    normalize_provider,
    parse_llm_json,
    parse_provider_model_spec,
    resolve_cli_binary,
)
from src.llm.transports.claude_cli import ClaudeCliTransport
from src.llm.transports.codex_cli import CodexCliTransport
from src.llm.transports.factory import (
    TEXT_LLM_STAGES,
    StageLLMConfig,
    create_llm_transport,
    effective_triage_concurrency,
    is_cli_only_mode,
    normalize_llm_stage,
    probe_cli_providers,
    resolve_stage_provider_and_model,
    validate_stage_provider_ready,
)
from src.llm.transports.opencode_cli import OpenCodeCliTransport
from src.llm.transports.openrouter import OpenRouterTransport

__all__ = [
    "AgyCliTransport",
    "BaseCliTransport",
    "CLI_BINARY_NAMES",
    "CLI_DISPLAY_LABELS",
    "CLI_LLM_PROVIDERS",
    "ClaudeCliTransport",
    "CodexCliTransport",
    "LLMCompletionResult",
    "LLMProvider",
    "LLMProviderNotConfiguredError",
    "LLMQuotaExhaustedError",
    "LLMSubprocessTimeoutError",
    "LLMTransport",
    "LLMTransportError",
    "OpenCodeCliTransport",
    "OpenRouterTransport",
    "StageLLMConfig",
    "SubprocessExecutionResult",
    "SubprocessRunner",
    "TEXT_LLM_STAGES",
    "VALID_LLM_PROVIDERS",
    "create_llm_transport",
    "effective_triage_concurrency",
    "is_cli_only_mode",
    "is_cli_provider",
    "normalize_llm_stage",
    "normalize_provider",
    "parse_llm_json",
    "parse_provider_model_spec",
    "probe_cli_providers",
    "resolve_cli_binary",
    "resolve_stage_provider_and_model",
    "validate_stage_provider_ready",
]
