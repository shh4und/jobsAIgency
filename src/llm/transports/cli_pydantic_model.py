"""Adaptador ``CliPydanticAIModel`` (``pydantic_ai.models.Model``) para a etapa ``apply`` via CLI (FUT-5B).

Permite executar o ``browser-use 1.x`` integralmente sobre CLIs locais com assinatura
(``agy``, ``claude``, ``codex``, ``opencode``) preservando 100% dos guardrails do
``JobApplicator`` (ATS playbooks, bloqueio de submit sem ``auto_submit``, HITL,
captura de ``form_questions``, upload de PDF, ``dry_run`` e telemetria ``cost_usd=0.0``).

Características:
- Isolamento estrito: tools internas do CLI ficam desabilitadas (``--bare --tools ""``
  no ``claude``, ``--sandbox --disable-slash-commands`` no ``agy``, ``--sandbox read-only``
  no ``codex``) e o subprocesso roda em ``TemporaryDirectory`` dedicado.
- Sessão persistente ``--input-format stream-json --output-format stream-json`` nos CLIs
  compatíveis (``agy_cli`` e ``claude_cli``), enviando apenas o delta de mensagens por
  turno e evitando cold-start entre passos do ``browser-use``.
- Fallback transparente para chamada stateless via ``LLMTransport.complete_json`` caso a
  sessão persistente caia ou o CLI não suporte ``stream-json`` (``codex_cli``, ``opencode_cli``).
- Suporte opcional a visão/screenshots (base64 nativo no ``claude_cli``, ``-i <path>`` no
  ``codex_cli`` e fallback limpo DOM-only nos demais casos ou quando ``use_vision=False``).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic_ai.messages import (
    BinaryContent,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import RequestUsage

from src.llm.transports.agy_cli import (
    AgyCliTransport,
    _UNKNOWN_FLAG_RE as _AGY_UNKNOWN_FLAG_RE,
    _extract_agy_usage,
)
from src.llm.transports.base import (
    CLI_BINARY_NAMES,
    LLMCompletionResult,
    LLMProvider,
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    LLMSubprocessTimeoutError,
    LLMTransport,
    LLMTransportError,
    SubprocessRunner,
    _AUTH_ERROR_RE,
    _QUOTA_ERROR_RE,
    _get_cli_semaphore,
    is_cli_provider,
    parse_llm_json,
    resolve_cli_binary,
)
from src.llm.transports.claude_cli import (
    ClaudeCliTransport,
    _UNKNOWN_FLAG_RE as _CLAUDE_UNKNOWN_FLAG_RE,
    _extract_claude_usage,
)
from src.llm.transports.codex_cli import CodexCliTransport
from src.llm.transports.opencode_cli import OpenCodeCliTransport

logger = logging.getLogger(__name__)

# CLIs que suportam sessão persistente bidirecional NDJSON (stream-json)
PERSISTENT_STREAM_CLI_PROVIDERS: frozenset[str] = frozenset({"agy_cli", "claude_cli"})

# Limite do StreamReader para linhas NDJSON grandes (4 MiB; padrão do asyncio é 64 KiB)
_STREAM_READER_LIMIT = 4 * 1024 * 1024

# Limite máximo de tentativas de reparo quando o CLI devolve JSON/tool inválido
_MAX_TURN_REPAIR_ATTEMPTS = 2

# Limites conservadores de truncamento para manter histórico enxuto em modo stateless
_OLD_TOOL_RETURN_CHAR_LIMIT = 4_000
_RECENT_TOOL_RETURN_CHAR_LIMIT = 24_000
_RECENT_UNTRUNCATED_MESSAGES = 4

# Schema JSON estruturado imposto em cada turno do agente browser-use
CLI_AGENT_TURN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "thought": {
            "type": "string",
            "description": "Brief internal reasoning about the next browser action.",
        },
        "tool_calls": {
            "type": "array",
            "description": (
                "List of tool calls to execute via browser-use. "
                "Leave empty ONLY when finishing the task with final_text."
            ),
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["name", "arguments"],
            },
        },
        "final_text": {
            "type": "string",
            "description": "Final response text when no more tool calls are needed.",
        },
    },
    "required": ["tool_calls"],
}

_MEDIA_TYPE_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


@dataclass(slots=True)
class CapturedScreenshot:
    """Screenshot binário extraído de ``ModelRequest`` para anexo multimodal opcional."""

    data: bytes
    media_type: str
    identifier: str | None = None

    @property
    def extension(self) -> str:
        return _MEDIA_TYPE_TO_EXT.get(self.media_type.lower().strip(), ".png")


@dataclass(slots=True)
class SerializedTurnPayload:
    """Resultado da serialização do histórico e ferramentas ``pydantic_ai``."""

    system_prompt: str
    user_prompt: str
    allowed_tools: dict[str, ToolDefinition]
    screenshots: list[CapturedScreenshot] = field(default_factory=list)


def _truncate_block(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.7)
    tail = max(0, limit - head - 64)
    return (
        f"{text[:head]}\n"
        f"... [truncated {len(text) - head - tail} chars] ...\n"
        f"{text[-tail:] if tail else ''}"
    )


def _format_tool_catalog(tools: Sequence[ToolDefinition]) -> str:
    if not tools:
        return "No tools available. Return `tool_calls: []` and put your answer in `final_text`."
    entries: list[dict[str, Any]] = []
    for td in tools:
        entries.append(
            {
                "name": td.name,
                "description": (td.description or "").strip(),
                "parameters": td.parameters_json_schema or {"type": "object", "properties": {}},
            }
        )
    return json.dumps(entries, ensure_ascii=False, indent=2)


def _extract_content_and_screenshots(
    content: Any,
    *,
    collect_screenshots: bool,
    use_vision: bool,
    screenshots_out: list[CapturedScreenshot],
    char_limit: int,
) -> str:
    """Converte conteúdo textual ou multimodal (``UserPromptPart`` / ``ToolReturnPart``) em texto."""
    if content is None:
        return ""
    if isinstance(content, str):
        return _truncate_block(content, char_limit)
    if isinstance(content, BinaryContent):
        media = str(content.media_type or "application/octet-stream")
        if media.lower().startswith("image/"):
            if collect_screenshots and use_vision and content.data:
                idx = len(screenshots_out) + 1
                screenshots_out.append(
                    CapturedScreenshot(
                        data=bytes(content.data),
                        media_type=media,
                        identifier=content.identifier,
                    )
                )
                return f"[Screenshot #{idx} attached ({media}, {len(content.data)} bytes)]"
            return (
                "[Screenshot omitted — rely on the DOM/accessibility snapshot "
                "returned by bu.state()]"
            )
        return f"[Binary content omitted: {media}, {len(content.data)} bytes]"
    if isinstance(content, ImageUrl):
        if use_vision:
            return f"[Image URL: {content.url}]"
        return "[Image URL omitted (use_vision=False)]"
    if isinstance(content, dict):
        try:
            dumped = json.dumps(content, ensure_ascii=False)
        except TypeError:
            dumped = str(content)
        return _truncate_block(dumped, char_limit)
    if isinstance(content, (list, tuple)):
        pieces: list[str] = []
        for item in content:
            rendered = _extract_content_and_screenshots(
                item,
                collect_screenshots=collect_screenshots,
                use_vision=use_vision,
                screenshots_out=screenshots_out,
                char_limit=char_limit,
            )
            if rendered:
                pieces.append(rendered)
        return _truncate_block("\n".join(pieces), char_limit)
    return _truncate_block(str(content), char_limit)


def _collect_all_tools(params: ModelRequestParameters) -> dict[str, ToolDefinition]:
    tools_map: dict[str, ToolDefinition] = {}
    for td in getattr(params, "function_tools", None) or ():
        tools_map[td.name] = td
    for td in getattr(params, "output_tools", None) or ():
        tools_map[td.name] = td
    return tools_map


def _build_turn_system_prompt(
    *,
    system_blocks: Sequence[str],
    tools_map: dict[str, ToolDefinition],
    allow_text_output: bool,
) -> str:
    sections: list[str] = []
    sections.append(
        "### EXECUTION PROTOCOL (CRITICAL — READ FIRST)\n"
        "You are acting ONLY as the decision brain for an external browser automation runner (browser-use).\n"
        "- NEVER invoke your own internal CLI tools, shell commands, filesystem tools, or built-in browser tools.\n"
        "- Respond ONLY with a single valid JSON object matching the required response schema:\n"
        '  {"thought": "<short reasoning>", "tool_calls": [{"name": "<tool_name>", "arguments": {...}}], "final_text": ""}\n'
        "- Every tool call `name` MUST be one of the declared AVAILABLE BROWSER-USE TOOLS below.\n"
        "- When you need to interact with the browser (e.g., call `python` or custom guard tools like "
        "`request_human_review`, `record_unanswered_question`, `mark_job_expired`, `mark_already_applied`, "
        "`get_ats_playbook`), put the call(s) in `tool_calls` and leave `final_text` empty.\n"
        + (
            "- Only return `tool_calls: []` with a non-empty `final_text` when the entire task is finished."
            if allow_text_output
            else "- You MUST return at least one call in `tool_calls` (including an output tool when finishing)."
        )
    )
    if system_blocks:
        deduped: list[str] = []
        seen: set[str] = set()
        for block in system_blocks:
            cleaned = block.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                deduped.append(cleaned)
        if deduped:
            sections.append("### AGENT SYSTEM INSTRUCTIONS\n" + "\n\n".join(deduped))

    sections.append(
        "### AVAILABLE BROWSER-USE TOOLS\n"
        + _format_tool_catalog(list(tools_map.values()))
    )
    return "\n\n".join(sections)


def serialize_pydantic_messages(
    messages: Sequence[ModelMessage],
    model_request_parameters: ModelRequestParameters,
    *,
    start_index: int = 0,
    use_vision: bool = True,
    include_system_context: bool = True,
) -> SerializedTurnPayload:
    """Serializa ``messages`` (total ou incremental a partir de ``start_index``) e tools."""
    tools_map = _collect_all_tools(model_request_parameters)
    system_blocks: list[str] = []

    if include_system_context:
        # 1) instruction_parts de ModelRequestParameters (pydantic_ai 2.x)
        for ip in getattr(model_request_parameters, "instruction_parts", None) or ():
            ip_content = getattr(ip, "content", None)
            if isinstance(ip_content, str) and ip_content.strip():
                system_blocks.append(ip_content.strip())
        # 2) instructions / SystemPromptPart das mensagens
        for msg in messages:
            if isinstance(msg, ModelRequest):
                req_instr = getattr(msg, "instructions", None)
                if isinstance(req_instr, str) and req_instr.strip():
                    system_blocks.append(req_instr.strip())
                for part in msg.parts:
                    if isinstance(part, SystemPromptPart) and part.content.strip():
                        system_blocks.append(part.content.strip())

    allow_text = bool(getattr(model_request_parameters, "allow_text_output", True))
    system_prompt = (
        _build_turn_system_prompt(
            system_blocks=system_blocks,
            tools_map=tools_map,
            allow_text_output=allow_text,
        )
        if include_system_context
        else ""
    )

    total = len(messages)
    safe_start = max(0, min(start_index, total))
    sliced = list(messages[safe_start:])
    screenshots: list[CapturedScreenshot] = []
    turn_lines: list[str] = []

    for offset, msg in enumerate(sliced):
        abs_idx = safe_start + offset
        is_recent = abs_idx >= max(0, total - _RECENT_UNTRUNCATED_MESSAGES)
        is_latest = abs_idx == total - 1
        char_limit = _RECENT_TOOL_RETURN_CHAR_LIMIT if is_recent else _OLD_TOOL_RETURN_CHAR_LIMIT

        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                if isinstance(part, SystemPromptPart):
                    continue
                if isinstance(part, UserPromptPart):
                    rendered = _extract_content_and_screenshots(
                        part.content,
                        collect_screenshots=is_latest,
                        use_vision=use_vision,
                        screenshots_out=screenshots,
                        char_limit=char_limit,
                    )
                    if rendered:
                        turn_lines.append(f"[USER]\n{rendered}")
                elif isinstance(part, ToolReturnPart):
                    rendered = _extract_content_and_screenshots(
                        part.content,
                        collect_screenshots=is_latest,
                        use_vision=use_vision,
                        screenshots_out=screenshots,
                        char_limit=char_limit,
                    )
                    outcome = getattr(part, "outcome", "success")
                    turn_lines.append(
                        f"[TOOL_RESULT name={part.tool_name} id={part.tool_call_id} outcome={outcome}]\n"
                        f"{rendered}"
                    )
                elif isinstance(part, RetryPromptPart):
                    retry_text = (
                        part.model_response()
                        if hasattr(part, "model_response") and callable(part.model_response)
                        else str(getattr(part, "content", ""))
                    )
                    tname = getattr(part, "tool_name", None) or "unknown"
                    turn_lines.append(
                        f"[RETRY_FEEDBACK tool={tname}]\n{_truncate_block(str(retry_text), char_limit)}"
                    )
        elif isinstance(msg, ModelResponse):
            resp_chunks: list[str] = []
            for part in msg.parts:
                if isinstance(part, TextPart) and part.content.strip():
                    resp_chunks.append(part.content.strip())
                elif isinstance(part, ToolCallPart):
                    args_str = (
                        part.args
                        if isinstance(part.args, str)
                        else json.dumps(part.args or {}, ensure_ascii=False)
                    )
                    resp_chunks.append(
                        f"TOOL_CALL {part.tool_name}(id={part.tool_call_id}): "
                        f"{_truncate_block(args_str, 2000)}"
                    )
            if resp_chunks:
                turn_lines.append("[ASSISTANT]\n" + "\n".join(resp_chunks))

    if not turn_lines:
        turn_lines.append("[USER]\nProceed with the next step according to the instructions.")

    user_prompt = (
        "\n\n".join(turn_lines)
        + "\n\nRespond ONLY with the JSON object `{\"thought\": ..., \"tool_calls\": [...], \"final_text\": ...}`."
    )
    return SerializedTurnPayload(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        allowed_tools=tools_map,
        screenshots=screenshots,
    )


def _normalize_tool_call_arguments(
    raw_args: Any,
    tool_def: ToolDefinition | None,
) -> dict[str, Any]:
    if raw_args is None:
        return {}
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return {}
        try:
            decoded = json.loads(stripped)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            pass
        # Se a tool aceita exatamente 1 parâmetro string (ex.: python(code=...)), encapsula
        if tool_def is not None:
            props = (tool_def.parameters_json_schema or {}).get("properties")
            if isinstance(props, dict) and len(props) == 1:
                only_key = next(iter(props.keys()))
                return {only_key: raw_args}
        return {"input": raw_args}
    return {"value": raw_args}


def parse_cli_turn_to_parts(
    parsed: dict[str, Any],
    *,
    allowed_tools: dict[str, ToolDefinition],
    allow_text_output: bool,
    turn_index: int,
) -> tuple[list[ModelResponsePart], bool]:
    """Valida o JSON do turno CLI e converte em ``ModelResponsePart``s do ``pydantic_ai``.

    Retorna ``(parts, has_tool_calls)``.
    """
    if not isinstance(parsed, dict):
        raise ValueError(f"Turno CLI deve retornar objeto JSON, recebido {type(parsed).__name__}")

    raw_calls = parsed.get("tool_calls")
    # Suporte defensivo para formato singular {"tool_call": {"name": ..., "arguments": ...}}
    if raw_calls is None and isinstance(parsed.get("tool_call"), dict):
        raw_calls = [parsed["tool_call"]]
    # Suporte defensivo para formato direto {"name": "<tool>", "arguments": {...}}
    if raw_calls is None and isinstance(parsed.get("name"), str) and "arguments" in parsed:
        raw_calls = [{"name": parsed["name"], "arguments": parsed["arguments"]}]

    if raw_calls is None:
        raw_calls = []
    if not isinstance(raw_calls, list):
        raise ValueError("Campo 'tool_calls' deve ser uma lista JSON.")

    parts: list[ModelResponsePart] = []
    unknown_tools: list[str] = []

    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            raise ValueError(f"tool_calls[{idx}] deve ser um objeto JSON.")
        name = str(item.get("name") or item.get("tool_name") or "").strip()
        if not name:
            raise ValueError(f"tool_calls[{idx}] sem campo 'name'.")
        if allowed_tools and name not in allowed_tools:
            unknown_tools.append(name)
            continue
        raw_args = item.get("arguments")
        if raw_args is None and "args" in item:
            raw_args = item.get("args")
        args_dict = _normalize_tool_call_arguments(raw_args, allowed_tools.get(name))
        call_id = f"cli_tc_{turn_index}_{idx}_{uuid.uuid4().hex[:8]}"
        parts.append(
            ToolCallPart(
                tool_name=name,
                args=args_dict,
                tool_call_id=call_id,
            )
        )

    if unknown_tools:
        valid_names = ", ".join(sorted(allowed_tools.keys()))
        raise ValueError(
            f"Ferramenta(s) desconhecida(s) em tool_calls: {', '.join(unknown_tools)}. "
            f"Use apenas: {valid_names}."
        )

    if parts:
        return parts, True

    final_text = str(
        parsed.get("final_text")
        or parsed.get("text")
        or parsed.get("response")
        or parsed.get("message")
        or ""
    ).strip()

    if not final_text:
        thought = str(parsed.get("thought") or "").strip()
        if thought and allow_text_output:
            final_text = thought

    if not allow_text_output and allowed_tools:
        valid_names = ", ".join(sorted(allowed_tools.keys()))
        raise ValueError(
            f"Este turno exige ao menos uma chamada em 'tool_calls' (disponíveis: {valid_names})."
        )

    if not final_text:
        raise ValueError(
            "Resposta CLI vazia: forneça ao menos uma chamada em 'tool_calls' ou um 'final_text'."
        )

    return [TextPart(content=final_text)], False


class PersistentCliStreamSession:
    """Mantém um subprocesso CLI persistente em modo ``stream-json`` (``agy`` ou ``claude``)."""

    def __init__(
        self,
        *,
        provider: LLMProvider,
        binary: str,
        model: str | None,
        timeout_seconds: float,
        json_schema: dict[str, Any],
    ) -> None:
        if provider not in PERSISTENT_STREAM_CLI_PROVIDERS:
            raise ValueError(f"Provedor {provider!r} não suporta stream-json persistente.")
        self._provider = provider
        self._cli_name = CLI_BINARY_NAMES[provider]
        self._binary = binary
        self._model = (model or "").strip() or None
        self._timeout_seconds = max(10.0, float(timeout_seconds))
        self._json_schema = json_schema
        self._tmp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_chunks: list[str] = []
        self._stderr_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._started = False
        self._closed = False

    @property
    def is_alive(self) -> bool:
        return (
            self._started
            and not self._closed
            and self._proc is not None
            and self._proc.returncode is None
        )

    def _build_command(self, workdir: Path, system_prompt: str) -> list[str]:
        if self._provider == "agy_cli":
            schema_path = workdir / "turn_schema.json"
            schema_path.write_text(
                json.dumps(self._json_schema, ensure_ascii=False),
                encoding="utf-8",
            )
            args = [
                self._binary,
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
            args.extend(["--json-schema", str(schema_path)])
            return args

        # claude_cli
        args = [
            self._binary,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--bare",
            "--tools",
            "",
            "--no-session-persistence",
        ]
        if self._model:
            args.extend(["--model", self._model])
        if system_prompt.strip():
            args.extend(["--system-prompt", system_prompt.strip()])
        schema_str = json.dumps(self._json_schema, ensure_ascii=False)
        if len(schema_str) <= 32_000:
            args.extend(["--json-schema", schema_str])
        return args

    async def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                chunk = await self._proc.stderr.read(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                self._stderr_chunks.append(text)
                if len(self._stderr_chunks) > 40:
                    self._stderr_chunks = self._stderr_chunks[-20:]
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def _ensure_started(self, system_prompt: str) -> None:
        if self.is_alive:
            return
        await self.aclose()
        self._closed = False
        self._stderr_chunks = []
        self._tmp_dir = tempfile.TemporaryDirectory(
            prefix=f"job_agent_apply_{self._cli_name}_"
        )
        workdir = Path(self._tmp_dir.name)
        cmd = self._build_command(workdir, system_prompt)

        env = os.environ.copy()
        env.setdefault("NO_COLOR", "1")
        env.setdefault("TERM", "dumb")
        env.setdefault("CI", "1")

        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(workdir),
            env=env,
            limit=_STREAM_READER_LIMIT,
        )
        self._started = True
        self._stderr_task = asyncio.create_task(self._drain_stderr())

    def _encode_turn_line(
        self,
        *,
        prompt_text: str,
        screenshots: Sequence[CapturedScreenshot],
    ) -> bytes:
        if self._provider == "agy_cli":
            payload = {"event": "user", "message": {"content": prompt_text}}
            return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")

        # claude_cli stream-json suporta blocos multimodais base64 nativos!
        if screenshots:
            blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
            for shot in screenshots:
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": shot.media_type,
                            "data": base64.b64encode(shot.data).decode("ascii"),
                        },
                    }
                )
            content: Any = blocks
        else:
            content = prompt_text

        payload = {
            "type": "user",
            "message": {
                "role": "user",
                "content": content,
            },
        }
        return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")

    def _parse_stream_result_event(
        self,
        evt: dict[str, Any],
        *,
        fallback_model: str,
        latency_ms: float,
        stream_deltas: Sequence[str],
    ) -> LLMCompletionResult:
        if self._provider == "agy_cli":
            payload = evt.get("result") if isinstance(evt.get("result"), dict) else evt
            status_str = str(payload.get("status") or "").strip().upper()
            err_raw = payload.get("error")
            if (
                payload.get("is_error") is True
                or (isinstance(err_raw, str) and err_raw.strip())
                or status_str in ("ERROR", "FAILED", "CANCELLED", "TIMEOUT")
            ):
                err_msg = str(
                    err_raw or payload.get("message") or payload.get("response") or evt
                ).strip()
                if _QUOTA_ERROR_RE.search(err_msg):
                    raise LLMQuotaExhaustedError(f"Quota excedida no CLI agy: {err_msg[:400]}")
                if _AUTH_ERROR_RE.search(err_msg):
                    raise LLMProviderNotConfiguredError(
                        f"CLI agy não autenticado. Execute `agy login`. Detalhe: {err_msg[:400]}"
                    )
                raise LLMTransportError(f"CLI agy retornou erro no turno apply: {err_msg[:400]}")

            in_tok, out_tok, cached_tok, reasoning_tok, model_used = _extract_agy_usage(payload)
            gen_id = (
                str(payload.get("conversation_id") or evt.get("conversation_id") or "").strip()
                or None
            )
            structured = payload.get("structured_output")
            if isinstance(structured, dict):
                return LLMCompletionResult(
                    text=json.dumps(structured, ensure_ascii=False),
                    parsed_json=structured,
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
            text = str(payload.get("response") or "".join(stream_deltas) or "").strip()
            return LLMCompletionResult(
                text=text,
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

        # claude_cli stream-json result event
        if evt.get("is_error") is True:
            err_msg = str(evt.get("result") or evt.get("error") or evt).strip()
            if _QUOTA_ERROR_RE.search(err_msg):
                raise LLMQuotaExhaustedError(f"Quota excedida no CLI claude: {err_msg[:400]}")
            if _AUTH_ERROR_RE.search(err_msg):
                raise LLMProviderNotConfiguredError(
                    f"CLI claude não autenticado. Execute `claude login`. Detalhe: {err_msg[:400]}"
                )
            raise LLMTransportError(f"CLI claude retornou erro no turno apply: {err_msg[:400]}")

        in_tok, out_tok, cached_tok, model_used = _extract_claude_usage(evt)
        gen_id = (
            str(evt.get("session_id") or evt.get("uuid") or "").strip() or None
        )
        structured = evt.get("structured_output")
        if isinstance(structured, dict):
            return LLMCompletionResult(
                text=json.dumps(structured, ensure_ascii=False),
                parsed_json=structured,
                model=model_used or fallback_model,
                provider="claude_cli",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=0.0,
                latency_ms=latency_ms,
                generation_id=gen_id,
            )
        raw_res = evt.get("result")
        if isinstance(raw_res, dict):
            return LLMCompletionResult(
                text=json.dumps(raw_res, ensure_ascii=False),
                parsed_json=raw_res,
                model=model_used or fallback_model,
                provider="claude_cli",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=0.0,
                latency_ms=latency_ms,
                generation_id=gen_id,
            )
        text = str(raw_res if isinstance(raw_res, str) else "".join(stream_deltas)).strip()
        return LLMCompletionResult(
            text=text,
            model=model_used or fallback_model,
            provider="claude_cli",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=0.0,
            latency_ms=latency_ms,
            generation_id=gen_id,
        )

    async def send_turn(
        self,
        *,
        prompt_text: str,
        system_prompt: str,
        screenshots: Sequence[CapturedScreenshot],
        fallback_model: str,
    ) -> LLMCompletionResult:
        """Envia 1 turno NDJSON ao processo persistente e aguarda o evento ``result``."""
        async with self._lock:
            is_first_turn = not self.is_alive
            await self._ensure_started(system_prompt)
            assert self._proc is not None
            assert self._proc.stdin is not None
            assert self._proc.stdout is not None

            # Para agy_cli, instruções de sistema + tools entram no 1º turno do stream
            effective_prompt = prompt_text
            if self._provider == "agy_cli" and is_first_turn and system_prompt.strip():
                effective_prompt = f"{system_prompt.strip()}\n\n{prompt_text}"

            line_bytes = self._encode_turn_line(
                prompt_text=effective_prompt,
                screenshots=screenshots,
            )

            started = time.perf_counter()
            try:
                self._proc.stdin.write(line_bytes)
                await self._proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                stderr_tail = "".join(self._stderr_chunks).strip()[:500]
                await self.aclose()
                self._raise_stream_failure(
                    f"Pipe encerrado no CLI {self._cli_name}: {exc}", stderr_tail
                )

            stream_deltas: list[str] = []
            deadline = time.monotonic() + self._timeout_seconds
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    await self.aclose()
                    raise LLMSubprocessTimeoutError(
                        f"CLI persistente {self._cli_name} excedeu timeout de {self._timeout_seconds:.0f}s."
                    )
                try:
                    raw_line = await asyncio.wait_for(
                        self._proc.stdout.readline(),
                        timeout=remaining,
                    )
                except asyncio.TimeoutError as exc:
                    await self.aclose()
                    raise LLMSubprocessTimeoutError(
                        f"CLI persistente {self._cli_name} excedeu timeout de {self._timeout_seconds:.0f}s."
                    ) from exc

                if not raw_line:
                    # EOF inesperado antes do evento result
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                    rc = self._proc.returncode
                    stderr_tail = "".join(self._stderr_chunks).strip()[:600]
                    await self.aclose()
                    self._raise_stream_failure(
                        f"CLI persistente {self._cli_name} encerrou antes da resposta (exit={rc})",
                        stderr_tail,
                    )

                decoded = raw_line.decode("utf-8", errors="replace").strip()
                if not decoded.startswith("{"):
                    continue
                try:
                    evt = json.loads(decoded)
                except json.JSONDecodeError:
                    continue
                if not isinstance(evt, dict):
                    continue

                if self._provider == "agy_cli":
                    evt_name = str(evt.get("event") or "").strip().lower()
                    if evt_name == "step_update" and isinstance(evt.get("step_update"), dict):
                        step = evt["step_update"]
                        if str(step.get("step_type") or "").strip().lower() == "agent_response":
                            delta = step.get("text_delta")
                            if isinstance(delta, str) and delta:
                                stream_deltas.append(delta)
                    elif evt_name == "result":
                        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                        return self._parse_stream_result_event(
                            evt,
                            fallback_model=fallback_model,
                            latency_ms=latency_ms,
                            stream_deltas=stream_deltas,
                        )
                else:
                    # claude_cli stream-json
                    evt_type = str(evt.get("type") or "").strip().lower()
                    if evt_type == "assistant" and isinstance(evt.get("message"), dict):
                        for blk in evt["message"].get("content") or ():
                            if isinstance(blk, dict) and blk.get("type") == "text":
                                t_val = blk.get("text")
                                if isinstance(t_val, str) and t_val:
                                    stream_deltas.append(t_val)
                    elif evt_type == "result":
                        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
                        return self._parse_stream_result_event(
                            evt,
                            fallback_model=fallback_model,
                            latency_ms=latency_ms,
                            stream_deltas=stream_deltas,
                        )

    def _raise_stream_failure(self, summary: str, stderr_tail: str) -> None:
        combined = f"{stderr_tail}\n{summary}".strip()
        if _QUOTA_ERROR_RE.search(combined):
            raise LLMQuotaExhaustedError(
                f"Limite de quota/uso atingido no CLI {self._cli_name}: {combined[:500]}"
            )
        if _AUTH_ERROR_RE.search(combined):
            raise LLMProviderNotConfiguredError(
                f"CLI {self._cli_name} não autenticado. Execute `{self._cli_name} login`. "
                f"Detalhe: {combined[:500]}"
            )
        unknown_re = (
            _AGY_UNKNOWN_FLAG_RE if self._provider == "agy_cli" else _CLAUDE_UNKNOWN_FLAG_RE
        )
        if unknown_re.search(stderr_tail):
            raise _StreamFlagsUnsupportedError(combined[:500])
        raise LLMTransportError(f"{summary}: {stderr_tail[:400]}" if stderr_tail else summary)

    async def aclose(self) -> None:
        self._closed = True
        self._started = False
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.stdin is not None and not proc.stdin.is_closing():
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        with contextlib.suppress(ProcessLookupError):
                            proc.kill()
                        with contextlib.suppress(Exception):
                            await proc.wait()
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            with contextlib.suppress(BaseException):
                await self._stderr_task
            self._stderr_task = None
        if self._tmp_dir is not None:
            with contextlib.suppress(Exception):
                self._tmp_dir.cleanup()
            self._tmp_dir = None


class _StreamFlagsUnsupportedError(LLMTransportError):
    """Indica que o binário CLI local não aceita flags de sessão persistente stream-json."""


class _CodexVisionAwareTransport(CodexCliTransport):
    """Extensão opcional do ``CodexCliTransport`` que anexa screenshots via ``-i <path>``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pending_screenshots: list[CapturedScreenshot] = []

    def set_turn_screenshots(self, screenshots: Sequence[CapturedScreenshot]) -> None:
        self._pending_screenshots = list(screenshots)

    def _build_args(
        self,
        *,
        binary: str,
        output_path: Path,
        schema_path: Path | None,
        include_optional_flags: bool,
    ) -> list[str]:
        args = super()._build_args(
            binary=binary,
            output_path=output_path,
            schema_path=schema_path,
            include_optional_flags=include_optional_flags,
        )
        if include_optional_flags and self._pending_screenshots:
            # Insere -i <path> antes do "-" final de stdin
            image_flags: list[str] = []
            workdir = output_path.parent
            for idx, shot in enumerate(self._pending_screenshots, start=1):
                img_path = workdir / f"turn_screenshot_{idx}{shot.extension}"
                img_path.write_bytes(shot.data)
                image_flags.extend(["-i", str(img_path)])
            if args and args[-1] == "-":
                args = [*args[:-1], *image_flags, "-"]
            else:
                args.extend(image_flags)
        return args


StreamTurnSender = Callable[
    [str, str, Sequence[CapturedScreenshot], str],
    Awaitable[LLMCompletionResult],
]


class CliPydanticAIModel(Model):
    """Adaptador ``pydantic_ai.models.Model`` sobre CLIs locais para ``browser-use`` (FUT-5B)."""

    def __init__(
        self,
        *,
        provider: LLMProvider,
        model: str | None = None,
        binary_path: str | Path | None = None,
        timeout_seconds: float = 180.0,
        max_concurrency: int = 2,
        use_vision: bool = True,
        persistent_session: bool = True,
        subprocess_runner: SubprocessRunner | None = None,
        stateless_transport: LLMTransport | None = None,
        persistent_turn_sender: StreamTurnSender | None = None,
        settings: ModelSettings | None = None,
    ) -> None:
        if not is_cli_provider(provider):
            raise ValueError(
                f"CliPydanticAIModel exige provedor CLI válido (recebido: {provider!r})."
            )
        super().__init__(settings=settings)
        self._cli_provider: LLMProvider = provider
        self._cli_name: str = CLI_BINARY_NAMES[provider]
        self._model: str | None = (model or "").strip() or None
        self._binary_path = binary_path
        self._timeout_seconds = max(10.0, float(timeout_seconds))
        self._max_concurrency = max(1, min(int(max_concurrency), 8))
        self._use_vision = bool(use_vision)
        self._persistent_requested = bool(persistent_session) and (
            provider in PERSISTENT_STREAM_CLI_PROVIDERS or persistent_turn_sender is not None
        )
        self._persistent_disabled = False
        self._subprocess_runner = subprocess_runner
        self._external_transport = stateless_transport is not None
        self._stateless_transport: LLMTransport = stateless_transport or self._build_stateless_transport()
        self._persistent_turn_sender = persistent_turn_sender
        self._persistent_session: PersistentCliStreamSession | None = None
        self._sent_message_count: int = 0
        self._last_tool_signature: tuple[str, ...] | None = None
        self._turn_counter: int = 0

    def _build_stateless_transport(self) -> LLMTransport:
        common_kwargs: dict[str, Any] = {
            "model": self._model,
            "binary_path": self._binary_path,
            "timeout_seconds": self._timeout_seconds,
            "max_concurrency": self._max_concurrency,
            "subprocess_runner": self._subprocess_runner,
        }
        if self._cli_provider == "agy_cli":
            return AgyCliTransport(**common_kwargs)
        if self._cli_provider == "claude_cli":
            return ClaudeCliTransport(**common_kwargs)
        if self._cli_provider == "codex_cli":
            return _CodexVisionAwareTransport(**common_kwargs)
        return OpenCodeCliTransport(**common_kwargs)

    @property
    def cli_provider(self) -> str:
        return self._cli_provider

    @property
    def is_cli(self) -> bool:
        return True

    @property
    def model_name(self) -> str:
        if self._model:
            return self._model
        return f"{self._cli_name}:default"

    @property
    def system(self) -> str:
        return self._cli_provider

    def _resolve_binary_for_stream(self) -> str:
        resolved = resolve_cli_binary(self._cli_name, self._binary_path)
        if resolved is None:
            raise LLMProviderNotConfiguredError(
                f"Binário CLI '{self._cli_name}' não encontrado no PATH"
                + (f" nem em {self._binary_path!s}" if self._binary_path else "")
                + f". Instale '{self._cli_name}' ou configure {self._cli_name.upper()}_CLI_BIN."
            )
        return str(resolved)

    def _can_use_persistent(self) -> bool:
        if not self._persistent_requested or self._persistent_disabled:
            return False
        if self._persistent_turn_sender is not None:
            return True
        if self._subprocess_runner is not None or self._external_transport:
            # Quando testes injetam subprocess_runner ou stateless_transport, roteia por lá
            return False
        return self._cli_provider in PERSISTENT_STREAM_CLI_PROVIDERS

    async def _invoke_persistent(
        self,
        *,
        prompt_text: str,
        system_prompt: str,
        screenshots: Sequence[CapturedScreenshot],
    ) -> LLMCompletionResult:
        if self._persistent_turn_sender is not None:
            return await self._persistent_turn_sender(
                prompt_text,
                system_prompt,
                screenshots,
                self.model_name,
            )

        sem = _get_cli_semaphore(self._cli_provider, self._max_concurrency)
        async with sem:
            if self._persistent_session is None:
                binary = self._resolve_binary_for_stream()
                self._persistent_session = PersistentCliStreamSession(
                    provider=self._cli_provider,
                    binary=binary,
                    model=self._model,
                    timeout_seconds=self._timeout_seconds,
                    json_schema=CLI_AGENT_TURN_JSON_SCHEMA,
                )
            return await self._persistent_session.send_turn(
                prompt_text=prompt_text,
                system_prompt=system_prompt,
                screenshots=screenshots,
                fallback_model=self.model_name,
            )

    async def _invoke_stateless(
        self,
        *,
        prompt_text: str,
        system_prompt: str,
        operation: str,
        screenshots: Sequence[CapturedScreenshot],
        response_validator: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> LLMCompletionResult:
        if isinstance(self._stateless_transport, _CodexVisionAwareTransport):
            self._stateless_transport.set_turn_screenshots(
                screenshots if self._use_vision else ()
            )
        try:
            return await self._stateless_transport.complete_json(
                prompt=prompt_text,
                system_prompt=system_prompt,
                operation=operation,
                json_schema=CLI_AGENT_TURN_JSON_SCHEMA,
                max_tokens=4096,
                temperature=0.0,
                response_validator=response_validator,
            )
        finally:
            if isinstance(self._stateless_transport, _CodexVisionAwareTransport):
                self._stateless_transport.set_turn_screenshots(())

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        """Executa 1 turno do agente ``browser-use`` via CLI e retorna ``ModelResponse``."""
        _ = model_settings
        self._turn_counter += 1
        turn_idx = self._turn_counter
        operation = f"apply:turn_{turn_idx}"

        tools_map = _collect_all_tools(model_request_parameters)
        tool_sig = tuple(sorted(tools_map.keys()))
        allow_text = bool(getattr(model_request_parameters, "allow_text_output", True))

        # Se o histórico encolheu (nova run / reset) ou conjunto de tools mudou, reseta sessão persistente
        session_reset_needed = (
            len(messages) < self._sent_message_count
            or (self._last_tool_signature is not None and tool_sig != self._last_tool_signature)
        )
        if session_reset_needed and self._persistent_session is not None:
            await self._persistent_session.aclose()
            self._persistent_session = None
            self._sent_message_count = 0

        used_persistent = False
        result: LLMCompletionResult | None = None
        parsed_parts: list[ModelResponsePart] = []
        has_tool_calls = False

        def _validate_and_capture(candidate: dict[str, Any]) -> dict[str, Any]:
            nonlocal parsed_parts, has_tool_calls
            parts, has_calls = parse_cli_turn_to_parts(
                candidate,
                allowed_tools=tools_map,
                allow_text_output=allow_text,
                turn_index=turn_idx,
            )
            parsed_parts = parts
            has_tool_calls = has_calls
            return candidate

        if self._can_use_persistent():
            is_incremental = (
                self._sent_message_count > 0
                and (
                    self._persistent_turn_sender is not None
                    or (self._persistent_session is not None and self._persistent_session.is_alive)
                )
            )
            payload = serialize_pydantic_messages(
                messages,
                model_request_parameters,
                start_index=self._sent_message_count if is_incremental else 0,
                use_vision=self._use_vision,
                include_system_context=not is_incremental,
            )
            try:
                repair_hint = ""
                for attempt in range(1, _MAX_TURN_REPAIR_ATTEMPTS + 1):
                    turn_prompt = (
                        payload.user_prompt
                        if not repair_hint
                        else f"{payload.user_prompt}\n\n{repair_hint}"
                    )
                    res = await self._invoke_persistent(
                        prompt_text=turn_prompt,
                        system_prompt=payload.system_prompt,
                        screenshots=payload.screenshots if attempt == 1 else (),
                    )
                    try:
                        raw_dict = (
                            res.parsed_json
                            if isinstance(res.parsed_json, dict)
                            else parse_llm_json(res.text)
                        )
                        _validate_and_capture(raw_dict)
                        result = res
                        used_persistent = True
                        self._sent_message_count = len(messages)
                        self._last_tool_signature = tool_sig
                        break
                    except (ValueError, KeyError, TypeError) as exc:
                        repair_hint = (
                            "IMPORTANT: Your previous JSON response was invalid "
                            f"({exc}). Return ONLY a valid JSON object matching the schema "
                            f"with valid tool names from: {', '.join(sorted(tools_map.keys()))}."
                        )
                        logger.warning(
                            "CLI persistente %s retornou turno inválido em %s (tentativa %d/%d): %s",
                            self._cli_name,
                            operation,
                            attempt,
                            _MAX_TURN_REPAIR_ATTEMPTS,
                            str(exc)[:220],
                        )
                        if attempt >= _MAX_TURN_REPAIR_ATTEMPTS:
                            raise
            except (LLMQuotaExhaustedError, LLMProviderNotConfiguredError):
                raise
            except _StreamFlagsUnsupportedError as exc:
                logger.info(
                    "CLI %s não suporta sessão stream-json persistente (%s); alternando para modo stateless",
                    self._cli_name,
                    str(exc)[:180],
                )
                self._persistent_disabled = True
                self._sent_message_count = 0
                result = None
            except Exception as exc:
                logger.warning(
                    "Sessão persistente CLI %s falhou em %s (%s); fazendo fallback stateless com histórico completo",
                    self._cli_name,
                    operation,
                    str(exc)[:220],
                )
                if self._persistent_session is not None:
                    await self._persistent_session.aclose()
                    self._persistent_session = None
                self._sent_message_count = 0
                result = None

        if result is None:
            full_payload = serialize_pydantic_messages(
                messages,
                model_request_parameters,
                start_index=0,
                use_vision=self._use_vision,
                include_system_context=True,
            )
            result = await self._invoke_stateless(
                prompt_text=full_payload.user_prompt,
                system_prompt=full_payload.system_prompt,
                operation=operation,
                screenshots=full_payload.screenshots,
                response_validator=_validate_and_capture,
            )
            if not parsed_parts:
                raw_dict = (
                    result.parsed_json
                    if isinstance(result.parsed_json, dict)
                    else parse_llm_json(result.text)
                )
                _validate_and_capture(raw_dict)
            self._last_tool_signature = tool_sig

        usage_details: dict[str, int] = {}
        if result.reasoning_tokens is not None:
            usage_details["reasoning_tokens"] = int(result.reasoning_tokens)

        usage = RequestUsage(
            input_tokens=int(result.input_tokens or 0),
            output_tokens=int(result.output_tokens or 0),
            cache_read_tokens=int(result.cached_tokens or 0),
            details=usage_details or None,
            cost=0.0,
        )

        effective_model = result.model or self.model_name
        return ModelResponse(
            parts=parsed_parts,
            usage=usage,
            model_name=effective_model,
            provider_name=self._cli_provider,
            provider_response_id=result.generation_id,
            provider_details={
                "cost": 0.0,
                "downstream_provider": self._cli_provider,
                "cli_persistent_session": used_persistent,
                "latency_ms": result.latency_ms,
            },
            finish_reason="tool_call" if has_tool_calls else "stop",
        )

    async def aclose(self) -> None:
        if self._persistent_session is not None:
            await self._persistent_session.aclose()
            self._persistent_session = None
        if not self._external_transport:
            await self._stateless_transport.aclose()
        self._sent_message_count = 0

    async def __aenter__(self) -> CliPydanticAIModel:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()


__all__ = [
    "CLI_AGENT_TURN_JSON_SCHEMA",
    "CapturedScreenshot",
    "CliPydanticAIModel",
    "PERSISTENT_STREAM_CLI_PROVIDERS",
    "PersistentCliStreamSession",
    "SerializedTurnPayload",
    "parse_cli_turn_to_parts",
    "serialize_pydantic_messages",
]
