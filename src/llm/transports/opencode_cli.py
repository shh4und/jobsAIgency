"""Adaptador ``OpenCodeCliTransport`` para execuções headless via ``opencode run`` (FUT-5A).

Flags headless do OpenCode CLI:
- ``opencode run`` (execução não-interativa sem TUI)
- ``--format json`` (stream JSONL de eventos ``text``, ``step_finish``, ``error``)
- ``--model <provider/model>`` (opcional)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from src.llm.transports.base import (
    BaseCliTransport,
    LLMCompletionResult,
    LLMProvider,
    LLMQuotaExhaustedError,
    LLMTransportError,
    _QUOTA_ERROR_RE,
    _safe_int,
)

logger = logging.getLogger(__name__)

# Acima deste limite evitamos passar o prompt completo em argv (preferindo stdin + instrução curta)
_MAX_ARGV_PROMPT_CHARS = 32_000


def _parse_opencode_output(
    stdout: str,
    *,
    fallback_model: str,
    latency_ms: float,
) -> LLMCompletionResult:
    raw = (stdout or "").strip()
    if not raw:
        return LLMCompletionResult(
            text="",
            model=fallback_model,
            provider="opencode_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    text_parts: list[str] = []
    in_tok: int | None = None
    out_tok: int | None = None
    cached_tok: int | None = None
    session_id: str | None = None
    model_used: str | None = None
    saw_json_event = False

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(evt, dict):
            continue
        saw_json_event = True

        evt_type = str(evt.get("type") or "").strip().lower()
        if evt_type == "error" or evt.get("is_error") is True:
            err_obj = evt.get("error")
            err_msg = (
                str(err_obj.get("message") or err_obj.get("data") or err_obj)
                if isinstance(err_obj, dict)
                else str(err_obj or evt.get("message") or line)
            ).strip()
            if _QUOTA_ERROR_RE.search(err_msg):
                raise LLMQuotaExhaustedError(f"Quota excedida no CLI opencode: {err_msg[:400]}")
            raise LLMTransportError(f"CLI opencode retornou erro: {err_msg[:400]}")

        for sid_key in ("sessionID", "session_id", "sessionId"):
            sid = evt.get(sid_key)
            if isinstance(sid, str) and sid.strip():
                session_id = sid.strip()
                break

        raw_model = evt.get("model") or evt.get("modelID")
        if isinstance(raw_model, str) and raw_model.strip():
            model_used = raw_model.strip()

        part = evt.get("part")
        if isinstance(part, dict):
            part_type = str(part.get("type") or evt_type).strip().lower()
            if part_type == "text":
                t_val = part.get("text")
                if isinstance(t_val, str) and t_val:
                    text_parts.append(t_val)
            tokens = part.get("tokens")
            if isinstance(tokens, dict):
                p_in = _safe_int(tokens.get("input") or tokens.get("input_tokens"))
                p_out = _safe_int(tokens.get("output") or tokens.get("output_tokens"))
                cache = tokens.get("cache")
                p_cached = (
                    _safe_int(cache.get("read"))
                    if isinstance(cache, dict)
                    else _safe_int(tokens.get("cached_tokens"))
                )
                if p_in is not None:
                    in_tok = (in_tok or 0) + p_in
                if p_out is not None:
                    out_tok = (out_tok or 0) + p_out
                if p_cached is not None:
                    cached_tok = (cached_tok or 0) + p_cached
        elif evt_type == "text":
            t_val = evt.get("text") or evt.get("content")
            if isinstance(t_val, str) and t_val:
                text_parts.append(t_val)
        elif "result" in evt and isinstance(evt["result"], str) and evt["result"].strip():
            text_parts.append(evt["result"].strip())

    if text_parts:
        final_text = "".join(text_parts).strip()
    elif not saw_json_event:
        final_text = raw
    else:
        final_text = ""

    return LLMCompletionResult(
        text=final_text,
        model=model_used or fallback_model,
        provider="opencode_cli",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_tokens=cached_tok,
        cost_usd=0.0,
        latency_ms=latency_ms,
        generation_id=session_id,
    )


class OpenCodeCliTransport(BaseCliTransport):
    """Transporte LLM via ``opencode run --format json`` (assinatura/plano)."""

    cli_name = "opencode"
    provider_id: LLMProvider = "opencode_cli"

    def _build_args(
        self,
        *,
        binary: str,
        prompt_arg: str | None,
    ) -> list[str]:
        args: list[str] = [binary, "run", "--format", "json"]
        if self._model:
            args.extend(["--model", self._model])
        if prompt_arg is not None:
            args.append(prompt_arg)
        return args

    async def _invoke_once(
        self,
        *,
        binary: str,
        prompt: str,
        system_prompt: str,
        operation: str,
        expect_json: bool,
        json_schema: dict[str, Any] | None,
        workdir: Path,
    ) -> LLMCompletionResult:
        combined_prompt = self._compose_combined_prompt(
            system_prompt=system_prompt,
            user_prompt=prompt,
            expect_json=expect_json,
            json_schema=json_schema,
        )

        # OpenCode aceita prompt como argumento ou via stdin com instrução curta.
        if len(combined_prompt) <= _MAX_ARGV_PROMPT_CHARS:
            args = self._build_args(binary=binary, prompt_arg=combined_prompt)
            stdin_payload = ""
        else:
            args = self._build_args(
                binary=binary,
                prompt_arg="Follow the instructions and payload provided via stdin.",
            )
            stdin_payload = combined_prompt

        res = await self._runner(args, stdin_payload, workdir, self._timeout_seconds)
        if res.returncode != 0:
            self._raise_for_nonzero_exit(res, operation)

        return _parse_opencode_output(
            res.stdout,
            fallback_model=self.model,
            latency_ms=res.latency_ms,
        )


__all__ = ["OpenCodeCliTransport"]
