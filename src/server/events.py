"""Barramento de eventos em tempo real (WebSocket) e handler de logs estruturados."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Iterator

from src.logging_utils import sanitize_log_payload

_RESERVED_LOG_KEYS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class EventHub:
    """Distribui eventos em tempo real para clientes WebSocket conectados."""

    def __init__(self, *, history_limit: int = 250, queue_maxsize: int = 512) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._queue_maxsize = queue_maxsize
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Vincula o event loop principal para publicações thread-safe."""
        self._loop = loop

    def recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        """Retorna os últimos ``limit`` eventos em ordem cronológica."""
        if limit <= 0:
            return []
        items = list(self._history)
        return items[-limit:]

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """Registra uma fila assinante para receber eventos futuros."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_maxsize)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove a fila assinante."""
        self._subscribers.discard(queue)

    def _enqueue(self, event: dict[str, Any]) -> None:
        self._history.append(event)
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Publica evento estruturado e sanitizado para todos os assinantes."""
        sanitized = sanitize_log_payload(payload or {}, max_str=8_000)
        event: dict[str, Any] = {
            "type": event_type,
            "ts": _now_iso(),
            "payload": sanitized if isinstance(sanitized, dict) else {"value": sanitized},
        }
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is not None and (self._loop is None or running_loop is self._loop):
            self._enqueue(event)
        elif self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._enqueue, event)
        else:
            self._enqueue(event)
        return event


class WebSocketLogHandler(logging.Handler):
    """Encaminha registros ``logging`` sanitizados para o :class:`EventHub`."""

    def __init__(self, hub: EventHub, *, level: int = logging.INFO) -> None:
        super().__init__(level=level)
        self._hub = hub

    def emit(self, record: logging.LogRecord) -> None:
        try:
            raw_extras = {
                k: v
                for k, v in vars(record).items()
                if k not in _RESERVED_LOG_KEYS and not k.startswith("_")
            }
            payload: dict[str, Any] = {
                "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
                "level": record.levelname,
                "logger": record.name,
                "message": sanitize_log_payload(record.getMessage(), max_str=4_000),
                "extras": sanitize_log_payload(raw_extras, max_str=4_000),
            }
            if record.exc_info:
                payload["exc_info"] = sanitize_log_payload(
                    self.formatException(record.exc_info), max_str=8_000
                )
            self._hub.publish("log", payload)
        except Exception:
            self.handleError(record)


@contextmanager
def capture_logs_to_hub(hub: EventHub, *, level: int = logging.INFO) -> Iterator[WebSocketLogHandler]:
    """Anexa temporariamente um :class:`WebSocketLogHandler` ao root e ``browser_use``."""
    handler = WebSocketLogHandler(hub, level=level)
    root = logging.getLogger()
    root.addHandler(handler)
    bu_logger = logging.getLogger("browser_use")
    attached_bu = False
    if not bu_logger.propagate and handler not in bu_logger.handlers:
        bu_logger.addHandler(handler)
        attached_bu = True
    try:
        yield handler
    finally:
        if handler in root.handlers:
            root.removeHandler(handler)
        if attached_bu and handler in bu_logger.handlers:
            bu_logger.removeHandler(handler)
        handler.close()
