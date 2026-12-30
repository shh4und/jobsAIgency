"""Adaptador ``AgyCliTransport`` para execuções headless via ``agy`` CLI (FUT-5A).

Flags verificadas no ``agy 1.6.1``:
- ``--print`` / ``-p`` (execução não-interativa)
- ``--output-format json`` (envelope JSON estruturado)
- ``--disable-slash-commands`` (impede expansão acidental de skills/slash commands)
- ``--sandbox`` e ``--mode plan`` (restrição de execução em diretório isolado)
- ``--json-schema <path>`` (validação estruturada quando aplicável)
- ``--model <model>`` (modelo opcional)
- ``--print-timeout <Ns>`` (timeout nativo alinhado ao subprocesso)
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
    r"(?:unknown|unrecognized|flag\s+provided\s+but\s+not\s+defined|invalid\s+option)",
    re.IGNORECASE,
)


def _extract_agy_usage(envelope: dict[str, Any]) -> tuple[int | None, int | None, int | None, str | None]:
    usage = envelope.get("usage")
    if not isinstance(usage, dict):
        stats = envelope.get("stats")
        usage = stats.get("usage") if isinstance(stats, dict) and isinstance(stats.get("usage"), dict) else {}
    in_tok = _safe_int(
        usage.get("input_tokens")
        or usage.get("prompt_tokens")
        or usage.get("inputTokens")
    )
    out_tok = _safe_int(
        usage.get("output_tokens")
        or usage.get("completion_tokens")
        or usage.get("outputTokens")
    )
    cached_tok = _safe_int(
        usage.get("cached_tokens")
        or usage.get("cache_read_input_tokens")
        or usage.get("cachedInputTokens")
    )
    model_used = None
    for key in ("model", "model_name", "modelName"):
        raw_m = envelope.get(key)
        if isinstance(raw_m, str) and raw_m.strip():
            model_used = raw_m.strip()
            break
    return in_tok, out_tok, cached_tok, model_used


def _parse_agy_output(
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
            provider="agy_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    envelope: dict[str, Any] | None = None
    try:
        parsed_root = json.loads(raw)
        if isinstance(parsed_root, dict):
            envelope = parsed_root
    except json.JSONDecodeError:
        # Tenta recuperar última linha JSON válida (ex.: NDJSON / logs antes do envelope)
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                envelope = candidate
                break

    if envelope is None:
        return LLMCompletionResult(
            text=raw,
            model=fallback_model,
            provider="agy_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    # Verifica se o envelope representa erro explícito do CLI
    if envelope.get("is_error") is True or (
        isinstance(envelope.get("error"), str) and envelope["error"].strip()
    ):
        err_msg = str(
            envelope.get("error") or envelope.get("result") or envelope.get("message") or raw
        ).strip()
        if _QUOTA_ERROR_RE.search(err_msg):
            raise LLMQuotaExhaustedError(f"Quota excedida no CLI agy: {err_msg[:400]}")
        raise LLMTransportError(f"CLI agy retornou erro: {err_msg[:400]}")

    in_tok, out_tok, cached_tok, model_used = _extract_agy_usage(envelope)
    gen_id = None
    for id_key in ("conversation_id", "conversationId", "session_id", "sessionId", "id"):
        val = envelope.get(id_key)
        if isinstance(val, str) and val.strip():
            gen_id = val.strip()
            break

    # Se structured_output veio preenchido como objeto JSON, usa direto
    structured = envelope.get("structured_output")
    if isinstance(structured, dict):
        return LLMCompletionResult(
            text=json.dumps(structured, ensure_ascii=False),
            parsed_json=structured if expect_json else None,
            model=model_used or fallback_model,
            provider="agy_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    # Campos usuais de texto/payload em envelopes JSON de CLIs
    for field in ("result", "response", "text", "output", "content", "message"):
        val = envelope.get(field)
        if isinstance(val, str) and val.strip():
            return LLMCompletionResult(
                text=val.strip(),
                model=model_used or fallback_model,
                provider="agy_cli",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=0.0,
                latency_ms=latency_ms,
                generation_id=gen_id,
            )
        if isinstance(val, dict):
            nested_text = val.get("content") or val.get("text")
            if isinstance(nested_text, str) and nested_text.strip():
                return LLMCompletionResult(
                    text=nested_text.strip(),
                    model=model_used or fallback_model,
                    provider="agy_cli",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    generation_id=gen_id,
                )
            if expect_json:
                return LLMCompletionResult(
                    text=json.dumps(val, ensure_ascii=False),
                    parsed_json=val,
                    model=model_used or fallback_model,
                    provider="agy_cli",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    generation_id=gen_id,
                )

    # Se o próprio JSON retornado já é o objeto de domínio esperado (sem wrapper)
    if expect_json and not ({"type", "subtype", "session_id"} & set(envelope.keys())):
        return LLMCompletionResult(
            text=raw,
            parsed_json=envelope,
            model=model_used or fallback_model,
            provider="agy_cli",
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
        provider="agy_cli",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_tokens=cached_tok,
        cost_usd=0.0,
        latency_ms=latency_ms,
        generation_id=gen_id,
    )


class AgyCliTransport(BaseCliTransport):
    """Transporte LLM via ``agy --print --output-format json`` (assinatura/plano)."""

    cli_name = "agy"
    provider_id: LLMProvider = "agy_cli"

    def _build_args(
        self,
        *,
        binary: str,
        schema_path: Path | None,
        include_optional_flags: bool,
    ) -> list[str]:
        args: list[str] = [
            binary,
            "--print",
            "--output-format",
            "json",
        ]
        if include_optional_flags:
            args.extend(
                [
                    "--disable-slash-commands",
                    "--sandbox",
                    "--mode",
                    "plan",
                    "--print-timeout",
                    f"{int(self._timeout_seconds)}s",
                ]
            )
        if self._model:
            args.extend(["--model", self._model])
        if schema_path is not None and include_optional_flags:
            args.extend(["--json-schema", str(schema_path)])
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
        schema_path: Path | None = None
        if expect_json and json_schema:
            schema_path = workdir / "schema.json"
            schema_path.write_text(
                json.dumps(json_schema, ensure_ascii=False),
                encoding="utf-8",
            )

        combined_prompt = self._compose_combined_prompt(
            system_prompt=system_prompt,
            user_prompt=prompt,
            expect_json=expect_json,
            json_schema=json_schema if schema_path is None else None,
        )

        args = self._build_args(
            binary=binary,
            schema_path=schema_path,
            include_optional_flags=True,
        )
        res = await self._runner(args, combined_prompt, workdir, self._timeout_seconds)

        if res.returncode != 0 and _UNKNOWN_FLAG_RE.search(res.stderr or ""):
            logger.debug(
                "agy rejeitou flags opcionais em %s; repetindo com conjunto mínimo de flags",
                operation,
            )
            fallback_prompt = self._compose_combined_prompt(
                system_prompt=system_prompt,
                user_prompt=prompt,
                expect_json=expect_json,
                json_schema=json_schema,
            )
            minimal_args = self._build_args(
                binary=binary,
                schema_path=None,
                include_optional_flags=False,
            )
            res = await self._runner(minimal_args, fallback_prompt, workdir, self._timeout_seconds)

        if res.returncode != 0:
            self._raise_for_nonzero_exit(res, operation)

        return _parse_agy_output(
            res.stdout,
            expect_json=expect_json,
            fallback_model=self.model,
            latency_ms=res.latency_ms,
        )


__all__ = ["AgyCliTransport"]
