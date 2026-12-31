"""Adaptador ``ClaudeCliTransport`` para execuções headless via ``claude`` CLI (FUT-5A).

Flags headless do Claude Code:
- ``-p`` / ``--print`` (não-interativo, lê prompt via stdin)
- ``--bare`` (ignora hooks/MCP/auto-memory locais para execução hermética)
- ``--tools ""`` (desativa ferramentas internas para respostas puras texto -> JSON)
- ``--output-format json`` (envelope JSON estruturado com ``result`` / ``structured_output``)
- ``--no-session-persistence`` (evita acumular sessões em disco)
- ``--system-prompt <text>`` (instruções de sistema dedicadas)
- ``--json-schema <schema_json>`` (saída validada em ``structured_output``)
- ``--model <model>`` (opcional)
"""

from __future__ import annotations

import json
import logging
import re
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

_UNKNOWN_FLAG_RE = re.compile(
    r"(?:unknown\s+option|unrecognized\s+option|invalid\s+option|unexpected\s+argument)",
    re.IGNORECASE,
)


def _extract_claude_usage(envelope: dict[str, Any]) -> tuple[int | None, int | None, int | None, str | None]:
    usage = envelope.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    in_tok = _safe_int(usage.get("input_tokens"))
    out_tok = _safe_int(usage.get("output_tokens"))
    cached_tok = _safe_int(
        usage.get("cache_read_input_tokens") or usage.get("cached_tokens")
    )

    model_used: str | None = None
    raw_model = envelope.get("model")
    if isinstance(raw_model, str) and raw_model.strip():
        model_used = raw_model.strip()
    elif isinstance(envelope.get("modelUsage"), dict) and envelope["modelUsage"]:
        first_key = next(iter(envelope["modelUsage"].keys()))
        if isinstance(first_key, str) and first_key.strip():
            model_used = first_key.strip()

    return in_tok, out_tok, cached_tok, model_used


def _parse_claude_output(
    stdout: str,
    *,
    expect_json: bool,
    fallback_model: str,
    latency_ms: float,
) -> LLMCompletionResult:
    raw = (stdout or "").strip()
    if not raw:
        return LLMCompletionResult(
            text="",
            model=fallback_model,
            provider="claude_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    envelope: dict[str, Any] | None = None
    try:
        parsed_root = json.loads(raw)
        if isinstance(parsed_root, dict):
            envelope = parsed_root
        elif isinstance(parsed_root, list):
            # Algumas versões retornam lista de eventos JSON; busca o evento type=result
            for item in reversed(parsed_root):
                if isinstance(item, dict) and (
                    item.get("type") == "result" or "structured_output" in item or "result" in item
                ):
                    envelope = item
                    break
    except json.JSONDecodeError:
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict) and (
                candidate.get("type") == "result"
                or "structured_output" in candidate
                or "result" in candidate
            ):
                envelope = candidate
                break

    if envelope is None:
        return LLMCompletionResult(
            text=raw,
            model=fallback_model,
            provider="claude_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    if envelope.get("is_error") is True:
        err_msg = str(envelope.get("result") or envelope.get("error") or raw).strip()
        if _QUOTA_ERROR_RE.search(err_msg):
            raise LLMQuotaExhaustedError(f"Quota excedida no CLI claude: {err_msg[:400]}")
        raise LLMTransportError(f"CLI claude retornou erro: {err_msg[:400]}")

    in_tok, out_tok, cached_tok, model_used = _extract_claude_usage(envelope)
    gen_id = (
        str(envelope["session_id"]).strip()
        if isinstance(envelope.get("session_id"), str) and envelope["session_id"].strip()
        else (
            str(envelope["uuid"]).strip()
            if isinstance(envelope.get("uuid"), str) and envelope["uuid"].strip()
            else None
        )
    )

    structured = envelope.get("structured_output")
    if isinstance(structured, dict):
        return LLMCompletionResult(
            text=json.dumps(structured, ensure_ascii=False),
            parsed_json=structured if expect_json else None,
            model=model_used or fallback_model,
            provider="claude_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    result_val = envelope.get("result")
    if isinstance(result_val, dict) and expect_json:
        return LLMCompletionResult(
            text=json.dumps(result_val, ensure_ascii=False),
            parsed_json=result_val,
            model=model_used or fallback_model,
            provider="claude_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )
    if isinstance(result_val, str):
        return LLMCompletionResult(
            text=result_val.strip(),
            model=model_used or fallback_model,
            provider="claude_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    return LLMCompletionResult(
        text=raw,
        model=model_used or fallback_model,
        provider="claude_cli",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_tokens=cached_tok,
        cost_usd=0.0,
        latency_ms=latency_ms,
        generation_id=gen_id,
    )


class ClaudeCliTransport(BaseCliTransport):
    """Transporte LLM via ``claude -p --output-format json`` (assinatura/plano)."""

    cli_name = "claude"
    provider_id: LLMProvider = "claude_cli"

    def _build_args(
        self,
        *,
        binary: str,
        system_prompt: str,
        json_schema: dict[str, Any] | None,
        include_modern_flags: bool,
    ) -> list[str]:
        args: list[str] = [binary, "-p", "--output-format", "json"]
        if include_modern_flags:
            args.extend(["--bare", "--tools", "", "--no-session-persistence"])
        if self._model:
            args.extend(["--model", self._model])
        if system_prompt.strip():
            args.extend(["--system-prompt", system_prompt.strip()])
        if json_schema is not None and include_modern_flags:
            schema_str = json.dumps(json_schema, ensure_ascii=False)
            if len(schema_str) <= 32_000:
                args.extend(["--json-schema", schema_str])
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
        effective_system = system_prompt.strip()
        if expect_json:
            contract = (
                "Respond ONLY with a single valid JSON object matching the requested schema. "
                "Do not invoke any tools or emit markdown commentary outside the JSON."
            )
            effective_system = f"{effective_system}\n\n{contract}" if effective_system else contract

        args = self._build_args(
            binary=binary,
            system_prompt=effective_system,
            json_schema=json_schema if expect_json else None,
            include_modern_flags=True,
        )
        res = await self._runner(args, prompt, workdir, self._timeout_seconds)

        if res.returncode != 0 and _UNKNOWN_FLAG_RE.search(res.stderr or ""):
            logger.debug(
                "claude rejeitou flags modernas em %s; repetindo com conjunto mínimo de flags",
                operation,
            )
            fallback_prompt = prompt
            if expect_json and json_schema:
                compact_schema = json.dumps(json_schema, ensure_ascii=False)
                if len(compact_schema) <= 12_000:
                    fallback_prompt = (
                        f"{prompt}\n\n### REQUIRED JSON SCHEMA\n{compact_schema}"
                    )
            fallback_args = self._build_args(
                binary=binary,
                system_prompt=effective_system,
                json_schema=None,
                include_modern_flags=False,
            )
            res = await self._runner(fallback_args, fallback_prompt, workdir, self._timeout_seconds)

        if res.returncode != 0:
            self._raise_for_nonzero_exit(res, operation)

        return _parse_claude_output(
            res.stdout,
            expect_json=expect_json,
            fallback_model=self.model,
            latency_ms=res.latency_ms,
        )


__all__ = ["ClaudeCliTransport"]
