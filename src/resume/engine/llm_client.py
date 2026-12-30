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

"""Cliente LLM unificado para o motor nativo de currículos, onboarding e Career Kit (FUT-5A).

Suporta OpenRouter direto (``OpenRouterTransport``) e provedores CLI locais
(``agy_cli``, ``claude_cli``, ``codex_cli``, ``opencode_cli``) gravando telemetria
e custos em ``llm_usage_events`` (``cost_usd=0.0`` para CLIs por assinatura).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI

from src.config import Settings
from src.db import JobRepository, record_usage_best_effort
from src.llm.transports import (
    LLMCompletionResult,
    LLMTransport,
    create_llm_transport,
    parse_llm_json,
)
from src.logging_utils import get_active_session

logger = logging.getLogger(__name__)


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
    """Executa chamadas JSON/texto sobre ``LLMTransport`` e grava custos/uso em ``jobs.db``."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        provider: str | None = None,
        reasoning_mode: str | None = None,
        openai_client: AsyncOpenAI | None = None,
        transport: LLMTransport | None = None,
        repository: JobRepository | None = None,
        job_id: str | None = None,
        stage: str = "build-cv",
    ) -> None:
        self._settings = settings
        self._external_transport = transport is not None
        self._transport: LLMTransport = transport or create_llm_transport(
            settings,
            stage=stage,
            model=model,
            provider=provider,
            reasoning_mode=reasoning_mode,
            openai_client=openai_client,
        )
        self._model = self._transport.model
        self._repository = repository
        self._job_id = job_id
        self._stage = stage
        self.usage_records: list[dict[str, Any]] = []

    @property
    def model(self) -> str:
        return self._transport.model

    @property
    def provider(self) -> str:
        return self._transport.provider

    @property
    def is_cli(self) -> bool:
        return self._transport.is_cli

    async def aclose(self) -> None:
        if not self._external_transport:
            await self._transport.aclose()

    def _record_usage(self, rec: LLMCallUsage) -> None:
        rec_dict = rec.as_dict()
        self.usage_records.append(rec_dict)
        active_session = get_active_session()
        session_id = active_session.session_id if active_session is not None else None
        source_key = f"native_cv:{rec.generation_id}" if rec.generation_id else None
        effective_provider = rec.provider or self._transport.provider or "openrouter"

        logger.info(
            "Resume-Matcher LLM custo",
            extra={
                "job_id": self._job_id,
                "operation": rec.operation,
                "model": rec.model,
                "provider": effective_provider,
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

        if (
            not self._transport.is_cli
            and rec.cost_usd is None
            and rec.input_tokens is None
            and rec.output_tokens is None
        ):
            return
        persisted_cost = (
            0.0
            if self._transport.is_cli
            else (max(0.0, rec.cost_usd) if rec.cost_usd is not None else 0.0)
        )
        try:
            if self._repository is not None:
                self._repository.record_llm_usage(
                    session_id=session_id,
                    stage=self._stage,
                    event_name=f"native_cv:{rec.operation}",
                    job_id=self._job_id,
                    model=rec.model,
                    provider=effective_provider,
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
                    provider=effective_provider,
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
    def _usages_from_result(result: LLMCompletionResult, *, operation: str) -> list[LLMCallUsage]:
        if result.attempt_metrics:
            return [
                LLMCallUsage(
                    operation=operation,
                    model=str(m.get("model") or result.model),
                    provider=m.get("provider") or result.provider,
                    input_tokens=m.get("input_tokens"),
                    output_tokens=m.get("output_tokens"),
                    cached_tokens=m.get("cached_tokens"),
                    reasoning_tokens=m.get("reasoning_tokens"),
                    cost_usd=m.get("cost_usd"),
                    latency_ms=float(m.get("latency_ms") or 0.0),
                    generation_id=m.get("generation_id"),
                )
                for m in result.attempt_metrics
            ]
        return [
            LLMCallUsage(
                operation=operation,
                model=result.model,
                provider=result.provider,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                reasoning_tokens=result.reasoning_tokens,
                cost_usd=result.cost_usd,
                latency_ms=result.latency_ms,
                generation_id=result.generation_id,
            )
        ]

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
    ) -> dict[str, Any]:
        """Executa uma chamada JSON no transporte configurado e registra uso/custo."""
        result = await self._transport.complete_json(
            prompt=prompt,
            system_prompt=system_prompt,
            operation=operation,
            json_schema=json_schema,
            max_tokens=max_tokens,
            temperature=temperature,
            response_validator=response_validator,
        )
        for rec in self._usages_from_result(result, operation=operation):
            self._record_usage(rec)
        if result.parsed_json is not None:
            return result.parsed_json
        return parse_llm_json(result.text)

    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> str:
        """Executa uma chamada de texto livre no transporte configurado e registra uso/custo."""
        result = await self._transport.complete_text(
            prompt=prompt,
            system_prompt=system_prompt,
            operation=operation,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        for rec in self._usages_from_result(result, operation=operation):
            self._record_usage(rec)
        return result.text


__all__ = [
    "LLMCallUsage",
    "NativeResumeLLMClient",
    "parse_llm_json",
]
