"""Interface unificada ``LLMTransport`` para chamadas LLM do job-agent."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

LLMProvider = Literal["openrouter", "agent"]

VALID_LLM_PROVIDERS: frozenset[str] = frozenset({"openrouter", "agent"})

_PROVIDER_ALIASES: dict[str, LLMProvider] = {
    "openrouter": "openrouter",
    "api": "openrouter",
    "agent": "agent",
    "coding_agent": "agent",
    "coding-agent": "agent",
    "mcp": "agent",
}

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


class LLMTransportError(RuntimeError):
    """Erro genérico de execução em um transporte LLM."""


class LLMProviderNotConfiguredError(LLMTransportError):
    """Indica ausência de chave de API ou configuração necessária para o provedor."""


class LLMAgentModeError(LLMProviderNotConfiguredError):
    """Indica tentativa de chamada LLM direta com o Modo Coding Agent (``LLM_PROVIDER=agent``) ativo."""


class LLMQuotaExhaustedError(LLMTransportError):
    """Indica esgotamento de quota/rate-limit no provedor LLM."""


def normalize_provider(
    raw: str | None,
    *,
    default: LLMProvider | None = "openrouter",
) -> LLMProvider | None:
    """Normaliza aliases de provedor para o identificador canônico."""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return default
    resolved = _PROVIDER_ALIASES.get(cleaned)
    if resolved is None:
        valid = ", ".join(sorted(VALID_LLM_PROVIDERS))
        raise ValueError(f"Provedor LLM inválido: {raw!r} (use: {valid}).")
    return resolved


def parse_llm_json(raw: str) -> dict[str, Any]:
    """Extrai um objeto JSON de respostas de LLM (incluindo blocos markdown)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("LLM retornou resposta vazia")

    candidates: list[str] = [text]
    for match in _JSON_FENCE_RE.finditer(text):
        inner = match.group(1).strip()
        if inner:
            candidates.append(inner)

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1])

    last_err: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_err = exc
            continue
        if isinstance(parsed, dict):
            return parsed
        last_err = ValueError(f"JSON esperado como objeto, recebido {type(parsed).__name__}")

    raise ValueError(f"Não foi possível decodificar JSON válido da LLM: {last_err}")


@dataclass(slots=True)
class LLMCompletionResult:
    """Resultado normalizado de uma chamada de transporte LLM."""

    text: str
    model: str
    provider: str
    parsed_json: dict[str, Any] | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    latency_ms: float = 0.0
    generation_id: str | None = None
    raw_metadata: dict[str, Any] | None = None
    attempt_metrics: list[dict[str, Any]] | None = None


class LLMTransport(ABC):
    """Interface comum para execução de etapas texto -> texto e texto -> JSON."""

    @property
    @abstractmethod
    def provider(self) -> str: ...

    @property
    @abstractmethod
    def model(self) -> str: ...

    @abstractmethod
    async def complete_json(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        response_validator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> LLMCompletionResult: ...

    @abstractmethod
    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> LLMCompletionResult: ...

    async def aclose(self) -> None:
        return None


__all__ = [
    "LLMAgentModeError",
    "LLMCompletionResult",
    "LLMProvider",
    "LLMProviderNotConfiguredError",
    "LLMQuotaExhaustedError",
    "LLMTransport",
    "LLMTransportError",
    "VALID_LLM_PROVIDERS",
    "normalize_provider",
    "parse_llm_json",
]
