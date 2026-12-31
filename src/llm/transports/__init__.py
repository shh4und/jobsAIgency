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
from src.llm.transports.cli_pydantic_model import (
    CLI_AGENT_TURN_JSON_SCHEMA,
    PERSISTENT_STREAM_CLI_PROVIDERS,
    CliPydanticAIModel,
    PersistentCliStreamSession,
)
from src.llm.transports.codex_cli import CodexCliTransport
from src.llm.transports.factory import (
    ALL_LLM_STAGES,
    TEXT_LLM_STAGES,
    StageLLMConfig,
    create_apply_cli_model,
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
    "ALL_LLM_STAGES",
    "AgyCliTransport",
    "BaseCliTransport",
    "CLI_AGENT_TURN_JSON_SCHEMA",
    "CLI_BINARY_NAMES",
    "CLI_DISPLAY_LABELS",
    "CLI_LLM_PROVIDERS",
    "ClaudeCliTransport",
    "CliPydanticAIModel",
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
    "PERSISTENT_STREAM_CLI_PROVIDERS",
    "PersistentCliStreamSession",
    "StageLLMConfig",
    "SubprocessExecutionResult",
    "SubprocessRunner",
    "TEXT_LLM_STAGES",
    "VALID_LLM_PROVIDERS",
    "create_apply_cli_model",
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
