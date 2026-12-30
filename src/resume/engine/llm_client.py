# Copyright 2026 job-agent Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Cliente OpenRouter direto para o motor nativo de currículos (sem proxy :8787)."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI, BadRequestError

from src.config import Settings
from src.db import JobRepository, record_usage_best_effort
from src.logging_utils import get_active_session

logger = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_MAX_ATTEMPTS = 3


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
class LLMCallUsage:
    operation: str
    model: str
    provider: str | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    reasoning_tokens: int | None
    cost_usd: float | None
    latency_ms: float
    generation_id: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "model": self.model,
            "provider": self.provider,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "generation_id": self.generation_id,
        }


class NativeResumeLLMClient:
    """Chama OpenRouter diretamente com ``reasoning`` nativo e grava custos em ``jobs.db``."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        reasoning_mode: str | None = None,
        openai_client: AsyncOpenAI | None = None,
        repository: JobRepository | None = None,
        job_id: str | None = None,
        stage: str = "build-cv",
    ) -> None:
        self._settings = settings
        self._model = (
            (model or "").strip()
            or (getattr(settings, "TAILORING_MODEL", None) or "").strip()
            or (getattr(settings, "RESUMEMATCHER_MODEL", None) or "").strip()
            or settings.TRIAGE_MODEL
        )
        raw_reasoning = (
            reasoning_mode
            or getattr(settings, "TAILORING_REASONING_MODE", None)
            or getattr(settings, "OPENROUTER_PROXY_REASONING_MODE", None)
            or "effort_none"
        )
        self._reasoning_mode = str(raw_reasoning).strip().lower()
        self._external_client = openai_client is not None
        self._client = openai_client or AsyncOpenAI(
            api_key=settings.OPENROUTER_API_KEY.get_secret_value(),
            base_url=settings.OPENROUTER_BASE_URL,
            timeout=getattr(settings, "RESUMEMATCHER_REQUEST_TIMEOUT_SECONDS", 180.0),
            default_headers={
                "HTTP-Referer": "https://job-agent.local",
                "X-Title": "job-agent-resume-engine",
            },
        )
        self._repository = repository
        self._job_id = job_id
        self._stage = stage
        self.usage_records: list[dict[str, Any]] = []

    @property
    def model(self) -> str:
        return self._model

    async def aclose(self) -> None:
        if not self._external_client:
            await self._client.close()

    def _record_usage(self, rec: LLMCallUsage) -> None:
        rec_dict = rec.as_dict()
        self.usage_records.append(rec_dict)
        active_session = get_active_session()
        session_id = active_session.session_id if active_session is not None else None
        source_key = f"native_cv:{rec.generation_id}" if rec.generation_id else None

        logger.info(
            "Resume-Matcher LLM custo",
            extra={
                "job_id": self._job_id,
                "operation": rec.operation,
                "model": rec.model,
                "provider": rec.provider or "openrouter",
                "cost_usd": rec.cost_usd,
                "input_tokens": rec.input_tokens,
                "output_tokens": rec.output_tokens,
                "cached_tokens": rec.cached_tokens,
                "reasoning_tokens": rec.reasoning_tokens,
                "latency_ms": rec.latency_ms,
                "generation_id": rec.generation_id,
                "source_key": source_key,
            },
        )

        if rec.cost_usd is None and rec.input_tokens is None and rec.output_tokens is None:
            return
        persisted_cost = max(0.0, rec.cost_usd) if rec.cost_usd is not None else 0.0
        try:
            if self._repository is not None:
                self._repository.record_llm_usage(
                    session_id=session_id,
                    stage=self._stage,
                    event_name=f"native_cv:{rec.operation}",
                    job_id=self._job_id,
                    model=rec.model,
                    provider=rec.provider or "openrouter",
                    input_tokens=rec.input_tokens,
                    output_tokens=rec.output_tokens,
                    cached_tokens=rec.cached_tokens,
                    cost_usd=persisted_cost,
                    latency_ms=rec.latency_ms,
                    source_key=source_key,
                )
            elif self._settings.DB_PATH.exists():
                record_usage_best_effort(
                    self._settings.DB_PATH,
                    session_id=session_id,
                    stage=self._stage,
                    event_name=f"native_cv:{rec.operation}",
                    job_id=self._job_id,
                    model=rec.model,
                    provider=rec.provider or "openrouter",
                    input_tokens=rec.input_tokens,
                    output_tokens=rec.output_tokens,
                    cached_tokens=rec.cached_tokens,
                    cost_usd=persisted_cost,
                    latency_ms=rec.latency_ms,
                    source_key=source_key,
                )
        except Exception as exc:
            logger.debug(
                "falha não-crítica ao gravar custo do motor nativo em jobs.db",
                extra={"job_id": self._job_id, "error": str(exc)},
            )

    @staticmethod
    def _extract_usage(
        completion: Any,
        *,
        operation: str,
        model: str,
        latency_ms: float,
    ) -> LLMCallUsage:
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
        return LLMCallUsage(
            operation=operation,
            model=str(getattr(completion, "model", None) or model),
            provider=str(provider) if isinstance(provider, str) and provider else "openrouter",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            generation_id=str(gen_id).strip() if isinstance(gen_id, str) and gen_id.strip() else None,
        )

    async def complete_json(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        response_validator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Executa uma chamada JSON na OpenRouter com fallback de reasoning/json_object."""
        use_json_mode = True
        use_reasoning_override = self._reasoning_mode in ("effort_none", "enabled_false")
        last_exc: Exception | None = None
        retry_hint = ""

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
                usage = self._extract_usage(
                    completion,
                    operation=operation,
                    model=self._model,
                    latency_ms=latency_ms,
                )
                self._record_usage(usage)

                content = (completion.choices[0].message.content or "").strip()
                parsed = parse_llm_json(content)
                if response_validator is not None:
                    parsed = response_validator(parsed)
                return parsed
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
            except (ValueError, KeyError, TypeError) as exc:
                last_exc = exc
                retry_hint = (
                    "IMPORTANT: Your previous response failed JSON validation "
                    f"({exc}). Return ONLY a valid JSON object matching the requested schema."
                )
                if attempt >= _MAX_ATTEMPTS:
                    raise

        raise RuntimeError(f"Falha na chamada LLM ({operation}): {last_exc}")

    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> str:
        """Executa uma chamada de texto livre na OpenRouter com fallback de reasoning e custo em jobs.db."""
        use_reasoning_override = self._reasoning_mode in ("effort_none", "enabled_false")
        last_exc: Exception | None = None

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
                usage = self._extract_usage(
                    completion,
                    operation=operation,
                    model=self._model,
                    latency_ms=latency_ms,
                )
                self._record_usage(usage)

                content = (completion.choices[0].message.content or "").strip()
                if not content:
                    raise ValueError("LLM retornou resposta de texto vazia")
                return content
            except BadRequestError as exc:
                err_lower = str(exc).lower()
                if use_reasoning_override and "reasoning" in err_lower:
                    use_reasoning_override = False
                    last_exc = exc
                    continue
                raise
            except ValueError as exc:
                last_exc = exc
                if attempt >= _MAX_ATTEMPTS:
                    raise

        raise RuntimeError(f"Falha na chamada LLM ({operation}): {last_exc}")
