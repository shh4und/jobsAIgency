"""Adaptador ``AgyCliTransport`` para execuções headless via ``agy`` CLI (FUT-5A).

Flags verificadas no ``agy 1.6.6``:
- ``--input-format stream-json --output-format stream-json`` (NDJSON via stdin/stdout,
  sem limite de ``ARG_MAX`` e sem risco de colisão de parsing com ``--print``)
- ``--disable-slash-commands`` (impede expansão acidental de skills/slash commands)
- ``--sandbox`` (restrição de execução em diretório temporário isolado)
- ``--json-schema <path>`` (validação estruturada em ``structured_output``)
- ``--model <model>`` (modelo opcional)
- ``--print-timeout <Ns>`` (timeout nativo alinhado ao subprocesso)
- Fallback mínimo para versões sem ``stream-json``:
  ``--output-format json --print=<prompt>`` (prompt anexado diretamente à flag).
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
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    LLMTransportError,
    _AUTH_ERROR_RE,
    _QUOTA_ERROR_RE,
    _safe_int,
)

logger = logging.getLogger(__name__)

_UNKNOWN_FLAG_RE = re.compile(
    r"(?:unknown|unrecognized|flag\s+provided\s+but\s+not\s+defined|invalid\s+option)",
    re.IGNORECASE,
)

# Limite seguro para fallback em argv (--print=<prompt>) abaixo do MAX_ARG_STRLEN do Linux (128 KiB)
_MAX_PRINT_FLAG_CHARS = 110_000


def _first_int(mapping: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            parsed = _safe_int(mapping[key])
            if parsed is not None:
                return parsed
    return None


def _extract_agy_usage(
    envelope: dict[str, Any],
) -> tuple[int | None, int | None, int | None, int | None, str | None]:
    usage = envelope.get("usage")
    if not isinstance(usage, dict):
        stats = envelope.get("stats")
        usage = stats.get("usage") if isinstance(stats, dict) and isinstance(stats.get("usage"), dict) else {}
    in_tok = _first_int(usage, "input_tokens", "prompt_tokens", "inputTokens")
    out_tok = _first_int(usage, "output_tokens", "completion_tokens", "outputTokens")
    cached_tok = _first_int(
        usage,
        "cached_tokens",
        "cache_read_tokens",
        "cache_read_input_tokens",
        "cachedInputTokens",
    )
    reasoning_tok = _first_int(
        usage,
        "reasoning_tokens",
        "thinking_tokens",
        "reasoningTokens",
        "thinkingTokens",
    )
    model_used = None
    for key in ("model", "model_name", "modelName"):
        raw_m = envelope.get(key)
        if isinstance(raw_m, str) and raw_m.strip():
            model_used = raw_m.strip()
            break
    return in_tok, out_tok, cached_tok, reasoning_tok, model_used


def _unwrap_agy_envelope(raw: str) -> tuple[dict[str, Any] | None, str]:
    """Extrai o payload final do envelope JSON único ou do stream NDJSON do ``agy``.

    Retorna ``(payload_dict, fallback_stream_text)``.
    """
    try:
        parsed_root = json.loads(raw)
        if isinstance(parsed_root, dict):
            if parsed_root.get("event") == "result" and isinstance(parsed_root.get("result"), dict):
                merged = dict(parsed_root["result"])
                if "conversation_id" not in merged and parsed_root.get("conversation_id"):
                    merged["conversation_id"] = parsed_root["conversation_id"]
                return merged, ""
            return parsed_root, ""
    except json.JSONDecodeError:
        pass

    result_payload: dict[str, Any] | None = None
    last_dict: dict[str, Any] | None = None
    text_deltas: list[str] = []
    conv_id: str | None = None

    for line in raw.splitlines():
        cleaned = line.strip()
        if not cleaned.startswith("{"):
            continue
        try:
            evt = json.loads(cleaned)
        except json.JSONDecodeError:
            continue
        if not isinstance(evt, dict):
            continue
        last_dict = evt
        if isinstance(evt.get("conversation_id"), str) and evt["conversation_id"].strip():
            conv_id = evt["conversation_id"].strip()

        evt_name = str(evt.get("event") or "").strip().lower()
        if evt_name == "result" and isinstance(evt.get("result"), dict):
            merged = dict(evt["result"])
            if conv_id and not merged.get("conversation_id"):
                merged["conversation_id"] = conv_id
            result_payload = merged
        elif evt_name == "step_update" and isinstance(evt.get("step_update"), dict):
            step = evt["step_update"]
            if str(step.get("step_type") or "").strip().lower() == "agent_response":
                delta = step.get("text_delta")
                if isinstance(delta, str) and delta:
                    text_deltas.append(delta)

    if result_payload is not None:
        return result_payload, "".join(text_deltas).strip()
    return last_dict, "".join(text_deltas).strip()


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

    envelope, stream_text = _unwrap_agy_envelope(raw)

    if envelope is None:
        return LLMCompletionResult(
            text=stream_text or raw,
            model=fallback_model,
            provider="agy_cli",
            cost_usd=0.0,
            latency_ms=latency_ms,
        )

    # Verifica se o envelope representa erro explícito do CLI
    status_str = str(envelope.get("status") or "").strip().upper()
    has_error_field = isinstance(envelope.get("error"), str) and bool(envelope["error"].strip())
    if (
        envelope.get("is_error") is True
        or has_error_field
        or status_str in ("ERROR", "FAILED", "CANCELLED", "TIMEOUT")
    ):
        err_msg = str(
            envelope.get("error")
            or envelope.get("result")
            or envelope.get("message")
            or envelope.get("response")
            or raw
        ).strip()
        if _QUOTA_ERROR_RE.search(err_msg):
            raise LLMQuotaExhaustedError(f"Quota excedida no CLI agy: {err_msg[:400]}")
        if _AUTH_ERROR_RE.search(err_msg):
            raise LLMProviderNotConfiguredError(
                f"CLI agy não autenticado. Execute `agy login` no terminal. Detalhe: {err_msg[:400]}"
            )
        raise LLMTransportError(f"CLI agy retornou erro: {err_msg[:400]}")

    in_tok, out_tok, cached_tok, reasoning_tok, model_used = _extract_agy_usage(envelope)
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
            reasoning_tokens=reasoning_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    # Campos usuais de texto/payload em envelopes JSON de CLIs
    for field in ("response", "result", "text", "output", "content", "message"):
        val = envelope.get(field)
        if isinstance(val, str) and val.strip():
            return LLMCompletionResult(
                text=val.strip(),
                model=model_used or fallback_model,
                provider="agy_cli",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                reasoning_tokens=reasoning_tok,
                cost_usd=0.0,
                latency_ms=latency_ms,
                generation_id=gen_id,
            )
        if isinstance(val, dict):
            nested_text = val.get("response") or val.get("content") or val.get("text")
            if isinstance(nested_text, str) and nested_text.strip():
                return LLMCompletionResult(
                    text=nested_text.strip(),
                    model=model_used or fallback_model,
                    provider="agy_cli",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    reasoning_tokens=reasoning_tok,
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
                    reasoning_tokens=reasoning_tok,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    generation_id=gen_id,
                )

    if stream_text:
        return LLMCompletionResult(
            text=stream_text,
            model=model_used or fallback_model,
            provider="agy_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            reasoning_tokens=reasoning_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    # Se o próprio JSON retornado já é o objeto de domínio esperado (sem wrapper)
    if expect_json and not (
        {"type", "subtype", "session_id", "conversation_id", "event", "status"}
        & set(envelope.keys())
    ):
        return LLMCompletionResult(
            text=raw,
            parsed_json=envelope,
            model=model_used or fallback_model,
            provider="agy_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            reasoning_tokens=reasoning_tok,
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
        reasoning_tokens=reasoning_tok,
        cost_usd=0.0,
        latency_ms=latency_ms,
        generation_id=gen_id,
    )


class AgyCliTransport(BaseCliTransport):
    """Transporte LLM via ``agy --input-format stream-json --output-format stream-json``."""

    cli_name = "agy"
    provider_id: LLMProvider = "agy_cli"

    def _build_stream_args(
        self,
        *,
        binary: str,
        schema_path: Path | None,
    ) -> list[str]:
        args: list[str] = [
            binary,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
            "--sandbox",
            "--print-timeout",
            f"{int(self._timeout_seconds)}s",
        ]
        if self._model:
            args.extend(["--model", self._model])
        if schema_path is not None:
            args.extend(["--json-schema", str(schema_path)])
        return args

    def _build_print_fallback_args(
        self,
        *,
        binary: str,
        prompt_text: str,
    ) -> list[str]:
        safe_prompt = (
            prompt_text
            if len(prompt_text) <= _MAX_PRINT_FLAG_CHARS
            else prompt_text[:_MAX_PRINT_FLAG_CHARS]
        )
        args: list[str] = [
            binary,
            "--output-format",
            "json",
        ]
        if self._model:
            args.extend(["--model", self._model])
        # Anexa o prompt com '=' para evitar que --print consuma outra flag como valor.
        args.append(f"--print={safe_prompt}")
        return args

    @staticmethod
    def _encode_stream_user_message(prompt_text: str) -> str:
        return json.dumps(
            {"event": "user", "message": {"content": prompt_text}},
            ensure_ascii=False,
        ) + "\n"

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

        args = self._build_stream_args(
            binary=binary,
            schema_path=schema_path,
        )
        stdin_payload = self._encode_stream_user_message(combined_prompt)
        res = await self._runner(args, stdin_payload, workdir, self._timeout_seconds)

        if res.returncode != 0 and _UNKNOWN_FLAG_RE.search(res.stderr or ""):
            logger.debug(
                "agy rejeitou flags de stream-json/opcionais em %s; repetindo com --output-format json --print=...",
                operation,
            )
            fallback_prompt = self._compose_combined_prompt(
                system_prompt=system_prompt,
                user_prompt=prompt,
                expect_json=expect_json,
                json_schema=json_schema,
            )
            minimal_args = self._build_print_fallback_args(
                binary=binary,
                prompt_text=fallback_prompt,
            )
            res = await self._runner(minimal_args, "", workdir, self._timeout_seconds)

        if res.returncode != 0:
            self._raise_for_nonzero_exit(res, operation)

        return _parse_agy_output(
            res.stdout,
            expect_json=expect_json,
            fallback_model=self.model,
            latency_ms=res.latency_ms,
        )


__all__ = ["AgyCliTransport"]
