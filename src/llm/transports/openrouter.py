"""Transporte OpenRouter via ``AsyncOpenAI`` compatível com ``LLMTransport`` (FUT-5A)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Callable
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import ValidationError

from src.llm.transports.base import (
    LLMCompletionResult,
    LLMTransport,
    parse_llm_json,
)

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 3


class OpenRouterTransport(LLMTransport):
    """Executa chamadas JSON e texto diretamente na API OpenRouter via ``AsyncOpenAI``."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://openrouter.ai/api/v1",
        model: str,
        reasoning_mode: str = "effort_none",
        timeout_seconds: float = 180.0,
        max_retries: int = 2,
        retry_transient: bool = False,
        default_headers: dict[str, str] | None = None,
        openai_client: AsyncOpenAI | None = None,
    ) -> None:
        self._model = model.strip()
        self._reasoning_mode = (reasoning_mode or "effort_none").strip().lower()
        self._retry_transient = retry_transient
        self._external_client = openai_client is not None
        self._client = openai_client or AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=max_retries,
            default_headers=default_headers
            or {
                "HTTP-Referer": "https://job-agent.local",
                "X-Title": "job-agent",
            },
        )

    @property
    def provider(self) -> str:
        return "openrouter"

    @property
    def model(self) -> str:
        return self._model

    @property
    def is_cli(self) -> bool:
        return False

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.close()

    @staticmethod
    def _extract_completion_metrics(
        completion: Any,
        *,
        fallback_model: str,
        latency_ms: float,
    ) -> dict[str, Any]:
        raw_usage = getattr(completion, "usage", None)
        usage_dump = (
            raw_usage.model_dump()
            if hasattr(raw_usage, "model_dump")
            else (dict(raw_usage) if isinstance(raw_usage, dict) else {})
        )
        cost_usd: float | None = None
        raw_cost = usage_dump.get("cost")
        if raw_cost is not None and not isinstance(raw_cost, bool):
            try:
                parsed_cost = float(raw_cost)
                if math.isfinite(parsed_cost) and parsed_cost >= 0.0:
                    cost_usd = parsed_cost
            except (TypeError, ValueError):
                cost_usd = None

        input_tokens: int | None = None
        for key in ("prompt_tokens", "input_tokens"):
            val = usage_dump.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                input_tokens = val
                break

        output_tokens: int | None = None
        for key in ("completion_tokens", "output_tokens"):
            val = usage_dump.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                output_tokens = val
                break

        cached_tokens: int | None = None
        raw_cached = usage_dump.get("cached_tokens")
        if raw_cached is None and isinstance(usage_dump.get("prompt_tokens_details"), dict):
            raw_cached = usage_dump["prompt_tokens_details"].get("cached_tokens")
        if isinstance(raw_cached, int) and not isinstance(raw_cached, bool):
            cached_tokens = raw_cached

        reasoning_tokens: int | None = None
        raw_reasoning = usage_dump.get("reasoning_tokens")
        if raw_reasoning is None and isinstance(
            usage_dump.get("completion_tokens_details"), dict
        ):
            raw_reasoning = usage_dump["completion_tokens_details"].get("reasoning_tokens")
        if isinstance(raw_reasoning, int) and not isinstance(raw_reasoning, bool):
            reasoning_tokens = raw_reasoning

        gen_id = getattr(completion, "id", None)
        provider = getattr(completion, "provider", None)
        return {
            "model": str(getattr(completion, "model", None) or fallback_model),
            "provider": str(provider) if isinstance(provider, str) and provider else "openrouter",
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": cached_tokens,
            "reasoning_tokens": reasoning_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
            "generation_id": (
                str(gen_id).strip() if isinstance(gen_id, str) and gen_id.strip() else None
            ),
            "raw_metadata": {"usage": usage_dump} if usage_dump else None,
        }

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
    ) -> LLMCompletionResult:
        _ = json_schema
        use_json_mode = True
        use_reasoning_override = self._reasoning_mode in ("effort_none", "enabled_false")
        last_exc: Exception | None = None
        retry_hint = ""
        attempt_metrics: list[dict[str, Any]] = []

        for attempt in range(1, _MAX_ATTEMPTS + 1):
            user_content = prompt if not retry_hint else f"{prompt}\n\n{retry_hint}"
            kwargs: dict[str, Any] = {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}

            extra_body: dict[str, Any] = {"usage": {"include": True}}
            if use_reasoning_override:
                extra_body["reasoning"] = (
                    {"enabled": False}
                    if self._reasoning_mode == "enabled_false"
                    else {"effort": "none"}
                )
            kwargs["extra_body"] = extra_body

            try:
                started = time.perf_counter()
                completion = await self._client.chat.completions.create(**kwargs)
                latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                metrics = self._extract_completion_metrics(
                    completion,
                    fallback_model=self._model,
                    latency_ms=latency_ms,
                )
                attempt_metrics.append(metrics)

                content = (completion.choices[0].message.content or "").strip()
                parsed = parse_llm_json(content)
                if response_validator is not None:
                    parsed = response_validator(parsed)
                return LLMCompletionResult(
                    text=content,
                    parsed_json=parsed,
                    attempt_metrics=attempt_metrics,
                    **metrics,
                )
            except BadRequestError as exc:
                err_lower = str(exc).lower()
                if use_reasoning_override and "reasoning" in err_lower:
                    use_reasoning_override = False
                    last_exc = exc
                    continue
                if use_json_mode and "response_format" in err_lower:
                    use_json_mode = False
                    last_exc = exc
                    continue
                raise
            except (
                APITimeoutError,
                APIConnectionError,
                RateLimitError,
                InternalServerError,
            ) as exc:
                last_exc = exc
                if not self._retry_transient or attempt >= _MAX_ATTEMPTS:
                    raise
                delay = 1.0 * (2 ** (attempt - 1))
                logger.warning(
                    "falha transitória OpenRouter em %s (tentativa %d/%d); aguardando %.1fs",
                    operation,
                    attempt,
                    _MAX_ATTEMPTS,
                    delay,
                )
                await asyncio.sleep(delay)
            except (json.JSONDecodeError, ValidationError, ValueError, KeyError, TypeError) as exc:
                last_exc = exc
                retry_hint = (
                    "IMPORTANT: Your previous response failed JSON validation "
                    f"({exc}). Return ONLY a valid JSON object matching the requested schema."
                )
                if attempt >= _MAX_ATTEMPTS:
                    raise
                if self._retry_transient:
                    await asyncio.sleep(1.0 * (2 ** (attempt - 1)))
            except APIStatusError:
                raise

        assert last_exc is not None
        raise last_exc

    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> LLMCompletionResult:
        use_reasoning_override = self._reasoning_mode in ("effort_none", "enabled_false")
        last_exc: Exception | None = None
        attempt_metrics: list[dict[str, Any]] = []

        for attempt in range(1, _MAX_ATTEMPTS + 1):
            kwargs: dict[str, Any] = {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            extra_body: dict[str, Any] = {"usage": {"include": True}}
            if use_reasoning_override:
                extra_body["reasoning"] = (
                    {"enabled": False}
                    if self._reasoning_mode == "enabled_false"
                    else {"effort": "none"}
                )
            kwargs["extra_body"] = extra_body

            try:
                started = time.perf_counter()
                completion = await self._client.chat.completions.create(**kwargs)
                latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                metrics = self._extract_completion_metrics(
                    completion,
                    fallback_model=self._model,
                    latency_ms=latency_ms,
                )
                attempt_metrics.append(metrics)

                content = (completion.choices[0].message.content or "").strip()
                if not content:
                    raise ValueError("LLM retornou resposta de texto vazia")
                return LLMCompletionResult(
                    text=content,
                    parsed_json=None,
                    attempt_metrics=attempt_metrics,
                    **metrics,
                )
            except BadRequestError as exc:
                err_lower = str(exc).lower()
                if use_reasoning_override and "reasoning" in err_lower:
                    use_reasoning_override = False
                    last_exc = exc
                    continue
                raise
            except (
                APITimeoutError,
                APIConnectionError,
                RateLimitError,
                InternalServerError,
            ) as exc:
                last_exc = exc
                if not self._retry_transient or attempt >= _MAX_ATTEMPTS:
                    raise
                await asyncio.sleep(1.0 * (2 ** (attempt - 1)))
            except ValueError as exc:
                last_exc = exc
                if attempt >= _MAX_ATTEMPTS:
                    raise

        raise RuntimeError(f"Falha na chamada OpenRouter ({operation}): {last_exc}")


__all__ = ["OpenRouterTransport"]
