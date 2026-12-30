"""Adaptador ``CodexCliTransport`` para execuções headless via ``codex exec`` (FUT-5A).

Flags headless do OpenAI Codex CLI:
- ``codex exec`` (modo não-interativo)
- ``--json`` (stream JSONL de eventos para extrair ``usage`` e ``thread_id``)
- ``--sandbox read-only`` (impede escrita em disco)
- ``--skip-git-repo-check`` (permite execução em diretório temporário isolado)
- ``--output-schema <path>`` (esquema JSON estrito quando aplicável)
- ``-o <path>`` (grava a mensagem final do agente em arquivo dedicado)
- ``-m <model>`` (modelo opcional)
- ``-`` (lê prompt via stdin)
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
    r"(?:unexpected\s+argument|unknown\s+option|unrecognized\s+option|invalid\s+option)",
    re.IGNORECASE,
)


def _extract_codex_text_from_item(item: dict[str, Any]) -> str | None:
    for key in ("text", "content", "message"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list):
            chunks: list[str] = []
            for part in val:
                if isinstance(part, dict):
                    part_text = part.get("text") or part.get("output_text")
                    if isinstance(part_text, str) and part_text.strip():
                        chunks.append(part_text.strip())
            if chunks:
                return "\n".join(chunks)
    return None


def _parse_codex_output(
    stdout: str,
    *,
    last_message_text: str | None,
    fallback_model: str,
    latency_ms: float,
) -> LLMCompletionResult:
    in_tok: int | None = None
    out_tok: int | None = None
    cached_tok: int | None = None
    thread_id: str | None = None
    model_used: str | None = None
    event_messages: list[str] = []

    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(evt, dict):
            continue

        evt_type = str(evt.get("type") or "").strip().lower()
        if evt_type in ("error", "turn.failed"):
            err_detail = str(
                evt.get("message")
                or (evt.get("error", {}).get("message") if isinstance(evt.get("error"), dict) else evt.get("error"))
                or line
            ).strip()
            if _QUOTA_ERROR_RE.search(err_detail):
                raise LLMQuotaExhaustedError(f"Quota excedida no CLI codex: {err_detail[:400]}")
            raise LLMTransportError(f"CLI codex retornou erro: {err_detail[:400]}")

        if isinstance(evt.get("thread_id"), str) and evt["thread_id"].strip():
            thread_id = evt["thread_id"].strip()
        if isinstance(evt.get("model"), str) and evt["model"].strip():
            model_used = evt["model"].strip()

        usage = evt.get("usage")
        if isinstance(usage, dict):
            parsed_in = _safe_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
            parsed_out = _safe_int(usage.get("output_tokens") or usage.get("completion_tokens"))
            parsed_cached = _safe_int(
                usage.get("cached_input_tokens") or usage.get("cached_tokens")
            )
            if parsed_in is not None:
                in_tok = (in_tok or 0) + parsed_in
            if parsed_out is not None:
                out_tok = (out_tok or 0) + parsed_out
            if parsed_cached is not None:
                cached_tok = (cached_tok or 0) + parsed_cached

        item = evt.get("item")
        if isinstance(item, dict):
            item_type = str(item.get("type") or "").strip().lower()
            if item_type in ("agent_message", "assistant_message", "message"):
                extracted = _extract_codex_text_from_item(item)
                if extracted:
                    event_messages.append(extracted)
        elif evt_type in ("agent_message", "message", "response.completed"):
            extracted = _extract_codex_text_from_item(evt)
            if extracted:
                event_messages.append(extracted)

    text = (last_message_text or "").strip()
    if not text and event_messages:
        text = event_messages[-1]
    if not text:
        text = (stdout or "").strip()

    return LLMCompletionResult(
        text=text,
        model=model_used or fallback_model,
        provider="codex_cli",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_tokens=cached_tok,
        cost_usd=0.0,
        latency_ms=latency_ms,
        generation_id=thread_id,
    )


class CodexCliTransport(BaseCliTransport):
    """Transporte LLM via ``codex exec --json --sandbox read-only`` (assinatura/plano)."""

    cli_name = "codex"
    provider_id: LLMProvider = "codex_cli"

    def _build_args(
        self,
        *,
        binary: str,
        output_path: Path,
        schema_path: Path | None,
        include_optional_flags: bool,
    ) -> list[str]:
        args: list[str] = [
            binary,
            "exec",
            "--json",
            "--sandbox",
            "read-only",
            "-o",
            str(output_path),
        ]
        if include_optional_flags:
            args.append("--skip-git-repo-check")
        if self._model:
            args.extend(["-m", self._model])
        if schema_path is not None and include_optional_flags:
            args.extend(["--output-schema", str(schema_path)])
        args.append("-")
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
        output_path = workdir / "last_message.txt"
        schema_path: Path | None = None
        if expect_json and json_schema:
            schema_path = workdir / "output_schema.json"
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
            output_path=output_path,
            schema_path=schema_path,
            include_optional_flags=True,
        )
        res = await self._runner(args, combined_prompt, workdir, self._timeout_seconds)

        if res.returncode != 0 and _UNKNOWN_FLAG_RE.search(res.stderr or ""):
            logger.debug(
                "codex rejeitou flags opcionais em %s; repetindo com conjunto mínimo de flags",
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
                output_path=output_path,
                schema_path=None,
                include_optional_flags=False,
            )
            res = await self._runner(minimal_args, fallback_prompt, workdir, self._timeout_seconds)

        if res.returncode != 0:
            self._raise_for_nonzero_exit(res, operation)

        last_msg: str | None = None
        if output_path.is_file():
            try:
                last_msg = output_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                last_msg = None

        return _parse_codex_output(
            res.stdout,
            last_message_text=last_msg,
            fallback_model=self.model,
            latency_ms=res.latency_ms,
        )


__all__ = ["CodexCliTransport"]
