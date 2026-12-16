"""Logging estruturado (texto key=value ou JSON lines) e logs de sessão em disco.

Campos passados via ``logger.info("msg", extra={...})`` são anexados à saída.
Quando uma sessão CLI é iniciada via :func:`start_session_logging`, todos os
eventos (a partir de ``DEBUG``) são gravados em ``session.jsonl`` e snapshots
estruturados de páginas/transcripts são salvos em ``pages/*.json``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

_RESERVED = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}

_SAFE_TOKEN_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "reasoning_tokens",
        "cached_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "tokens_used",
        "max_tokens",
    }
)
_SECRET_KEY_PARTS = (
    "authorization",
    "api_key",
    "apikey",
    "secret",
    "password",
    "credential",
    "access_token",
    "refresh_token",
    "auth_header",
)
_IMAGE_KEY_NAMES = frozenset({"screenshot", "image_b64", "image_bytes", "image_data"})
_DATA_IMAGE_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{10,}", re.IGNORECASE)
_BASIC_AUTH_RE = re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{12,}", re.IGNORECASE)
_GOOGLE_ACCESS_TOKEN_RE = re.compile(r"\bya29\.[A-Za-z0-9._\-]{10,}")
_GOOGLE_REFRESH_TOKEN_RE = re.compile(r"\b1//[A-Za-z0-9._\-]{10,}")
_OPENROUTER_KEY_RE = re.compile(r"\bsk-or-v1-[A-Za-z0-9]{10,}")
_KV_SECRET_RE = re.compile(
    r"([\"']?(?:access_token|refresh_token|client_secret|code_verifier)[\"']?\s*[:=]\s*[\"']?)([^\"'&\s,}]+)",
    re.IGNORECASE,
)
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclass(frozen=True)
class SessionRunContext:
    """Metadados e caminhos de artefatos de uma sessão CLI (``uv run main.py <cmd>``)."""

    session_id: str
    command: str
    session_dir: Path
    jsonl_path: Path
    pages_dir: Path


_ACTIVE_SESSION: SessionRunContext | None = None
_ACTIVE_FILE_HANDLER: logging.Handler | None = None


def get_active_session() -> SessionRunContext | None:
    """Retorna o contexto da sessão de log ativa, se houver."""
    return _ACTIVE_SESSION


def _is_secret_key(key: str) -> bool:
    low = key.strip().lower()
    if low in _SAFE_TOKEN_KEYS:
        return False
    if low == "token":
        return True
    return any(part in low for part in _SECRET_KEY_PARTS)


def sanitize_log_payload(value: Any, *, max_str: int = 8_000) -> Any:
    """Sanitiza recursivamente extras/artefatos antes de serializar em JSON/JSONL."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return f"[bytes omitted: {len(value)} bytes]"
    if isinstance(value, str):
        if _DATA_IMAGE_RE.match(value):
            return f"[image omitted: {len(value)} chars]"
        redacted = _BEARER_RE.sub(r"\1[redacted]", value)
        redacted = _BASIC_AUTH_RE.sub(r"\1[redacted]", redacted)
        redacted = _GOOGLE_ACCESS_TOKEN_RE.sub("[redacted_access_token]", redacted)
        redacted = _GOOGLE_REFRESH_TOKEN_RE.sub("[redacted_refresh_token]", redacted)
        redacted = _OPENROUTER_KEY_RE.sub("[redacted_api_key]", redacted)
        redacted = _KV_SECRET_RE.sub(r"\1[redacted]", redacted)
        if len(redacted) > max_str:
            omitted = len(redacted) - max_str
            return f"{redacted[:max_str]}... [truncated {omitted} chars]"
        return redacted
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            low = key.lower()
            if _is_secret_key(key):
                cleaned[key] = "[redacted]"
            elif low in _IMAGE_KEY_NAMES and v is not None:
                if isinstance(v, (bytes, bytearray, str)):
                    cleaned[key] = f"[image omitted: {len(v)} chars/bytes]"
                else:
                    cleaned[key] = "[image omitted]"
            elif low == "image_url" and isinstance(v, dict):
                raw_url = v.get("url")
                cleaned[key] = {
                    **{sk: sanitize_log_payload(sv, max_str=max_str) for sk, sv in v.items() if sk != "url"},
                    "url": sanitize_log_payload(raw_url, max_str=max_str),
                }
            else:
                cleaned[key] = sanitize_log_payload(v, max_str=max_str)
        return cleaned
    if isinstance(value, (list, tuple, set)):
        return [sanitize_log_payload(item, max_str=max_str) for item in value]
    return sanitize_log_payload(str(value), max_str=max_str)


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {
        k: v
        for k, v in vars(record).items()
        if k not in _RESERVED and not k.startswith("_")
    }


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        raw_extras = sanitize_log_payload(_extras(record), max_str=8_000)
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": sanitize_log_payload(record.getMessage(), max_str=8_000),
        }
        if isinstance(raw_extras, dict):
            for k, v in raw_extras.items():
                if k not in payload:
                    payload[k] = v
                else:
                    payload[f"extra_{k}"] = v
        if record.exc_info:
            payload["exc_info"] = sanitize_log_payload(
                self.formatException(record.exc_info),
                max_str=12_000,
            )
        return json.dumps(payload, ensure_ascii=False, default=str)


class KeyValueFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = sanitize_log_payload(_extras(record), max_str=2_000)
        if not isinstance(extras, dict) or not extras:
            return base
        rendered = " ".join(
            f"{k}={json.dumps(v, ensure_ascii=False, default=str)}"
            for k, v in extras.items()
        )
        return f"{base} | {rendered}"


class _SessionRecordDedupFilter(logging.Filter):
    """Evita gravar o mesmo LogRecord mais de uma vez no mesmo handler de sessão."""

    def __init__(self, handler: logging.Handler) -> None:
        super().__init__()
        self._handler_id = id(handler)

    def filter(self, record: logging.LogRecord) -> bool:
        seen: set[int] | None = getattr(record, "_session_handler_ids", None)
        if seen is None:
            seen = set()
            record._session_handler_ids = seen
        if self._handler_id in seen:
            return False
        seen.add(self._handler_id)
        return True


def _handler_reachable_above(logger: logging.Logger, handler: logging.Handler) -> bool:
    """Retorna True se ``handler`` já é atingido por propagação acima de ``logger``."""
    if not logger.propagate:
        return False
    current = logger.parent
    while current is not None:
        if handler in current.handlers:
            return True
        if not current.propagate:
            return False
        current = current.parent
    return False


def _close_active_file_handler() -> None:
    global _ACTIVE_FILE_HANDLER
    handler = _ACTIVE_FILE_HANDLER
    _ACTIVE_FILE_HANDLER = None
    if handler is None:
        return
    root = logging.getLogger()
    if handler in root.handlers:
        root.removeHandler(handler)
    for obj in list(logging.Logger.manager.loggerDict.values()):
        if isinstance(obj, logging.Logger) and handler in obj.handlers:
            obj.removeHandler(handler)
    try:
        handler.flush()
    finally:
        handler.close()


def attach_session_file_handler(logger_name: str) -> None:
    """Anexa o FileHandler ativo a loggers isolados (ex.: ``browser_use`` com propagate=False)."""
    handler = _ACTIVE_FILE_HANDLER
    if handler is None:
        return
    target = logging.getLogger(logger_name)
    # Quando o logger já propaga até o root (ou a um pai com este handler), anexar
    # aqui duplicaria cada linha no session.jsonl.
    if _handler_reachable_above(target, handler):
        if handler in target.handlers:
            target.removeHandler(handler)
        return
    if handler not in target.handlers:
        target.addHandler(handler)


def configure_logging(
    level: str = "INFO",
    fmt: Literal["text", "json"] = "text",
    *,
    session_jsonl_path: Path | None = None,
    file_level: str = "DEBUG",
) -> None:
    """Configura handler ``stderr`` e, opcionalmente, ``session.jsonl`` em disco."""
    global _ACTIVE_FILE_HANDLER
    _close_active_file_handler()

    stderr_level_num = getattr(logging, level.upper(), logging.INFO)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(stderr_level_num)
    stderr_handler.setFormatter(JsonFormatter() if fmt == "json" else KeyValueFormatter())

    handlers: list[logging.Handler] = [stderr_handler]
    root_level_num = stderr_level_num

    if session_jsonl_path is not None:
        session_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        file_level_num = getattr(logging, file_level.upper(), logging.DEBUG)
        file_handler = logging.FileHandler(session_jsonl_path, encoding="utf-8")
        file_handler.setLevel(file_level_num)
        file_handler.setFormatter(JsonFormatter())
        file_handler.addFilter(_SessionRecordDedupFilter(file_handler))
        handlers.append(file_handler)
        _ACTIVE_FILE_HANDLER = file_handler
        root_level_num = min(stderr_level_num, file_level_num)

    root = logging.getLogger()
    root.handlers[:] = handlers
    root.setLevel(root_level_num)

    # Bibliotecas de transporte / baixo nível ruidosas.
    for noisy in (
        "httpx",
        "httpx2",
        "httpcore",
        "httpcore2",
        "openai._base_client",
        "cdp_use",
        "googleapiclient.discovery_cache",
        "urllib3",
        "hpack",
        "charset_normalizer",
        "PIL",
        "requests_oauthlib",
        "oauthlib",
        "google_auth_oauthlib",
        "google.auth",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if session_jsonl_path is not None:
        attach_session_file_handler("browser_use")


def start_session_logging(
    command: str,
    logs_dir: Path,
    *,
    stderr_level: str = "INFO",
    stderr_fmt: Literal["text", "json"] = "text",
    file_level: str = "DEBUG",
) -> SessionRunContext:
    """Inicializa pasta de sessão (``session.jsonl`` + ``pages/``) e ativa logging DEBUG em arquivo."""
    global _ACTIVE_SESSION
    safe_cmd = _SAFE_FILENAME_RE.sub("_", command.strip() or "session").strip("_") or "session"
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    session_id = f"{stamp}_{safe_cmd}_{os.getpid()}"
    session_dir = logs_dir / session_id
    pages_dir = session_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = session_dir / "session.jsonl"

    configure_logging(
        level=stderr_level,
        fmt=stderr_fmt,
        session_jsonl_path=jsonl_path,
        file_level=file_level,
    )
    ctx = SessionRunContext(
        session_id=session_id,
        command=command,
        session_dir=session_dir,
        jsonl_path=jsonl_path,
        pages_dir=pages_dir,
    )
    _ACTIVE_SESSION = ctx
    return ctx


def save_session_artifact(
    filename: str,
    payload: Any,
    *,
    subdir: str = "pages",
) -> Path | None:
    """Salva artefato JSON sanitizado (snapshot de página ou transcript) na sessão ativa."""
    session = _ACTIVE_SESSION
    if session is None:
        return None
    safe_sub = _SAFE_FILENAME_RE.sub("_", subdir.strip() or "pages").strip("_") or "pages"
    safe_name = _SAFE_FILENAME_RE.sub("_", filename.strip() or "artifact.json").strip("_")
    if not safe_name.endswith(".json"):
        safe_name = f"{safe_name}.json"

    target_dir = session.pages_dir if safe_sub == "pages" else (session.session_dir / safe_sub)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / safe_name
    sanitized = sanitize_log_payload(payload, max_str=16_000)
    target_path.write_text(
        json.dumps(sanitized, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return target_path


def close_session_logging() -> None:
    """Finaliza e descarrega handlers de sessão ativos."""
    global _ACTIVE_SESSION
    _close_active_file_handler()
    _ACTIVE_SESSION = None
