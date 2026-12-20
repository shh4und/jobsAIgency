"""Proxy HTTP local para forcar reasoning desativado na OpenRouter.

Uso com Resume-Matcher:
    uv run python scripts/openrouter_nothink_proxy.py

Depois configure `api_base` no Resume-Matcher para:
    http://127.0.0.1:8787/api/v1
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

logger = logging.getLogger("openrouter_nothink_proxy")

DEFAULT_UPSTREAM_BASE = "https://openrouter.ai/api/v1"
DEFAULT_USAGE_LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "openrouter_proxy_usage.jsonl"
ReasoningMode = Literal["enabled_false", "effort_none"]

_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "content-encoding",
    }
)


def normalize_upstream_path(path: str) -> str:
    """Normaliza prefixos ``/api/v1``, ``/api`` ou ``/v1`` para o path relativo da OpenRouter."""
    cleaned = path.lstrip("/")
    for prefix in ("api/v1/", "api/", "v1/"):
        if cleaned.startswith(prefix):
            return cleaned[len(prefix) :]
    if cleaned in ("api/v1", "api", "v1"):
        return ""
    return cleaned


def rewrite_chat_payload(
    payload: dict[str, Any],
    *,
    reasoning_mode: ReasoningMode = "enabled_false",
) -> tuple[dict[str, Any], Any]:
    """Remove ``reasoning_effort``, injeta ``reasoning`` desativado e ``usage.include=True``."""
    updated = dict(payload)
    previous_effort = updated.pop("reasoning_effort", None)
    if reasoning_mode == "effort_none":
        updated["reasoning"] = {"effort": "none"}
    else:
        updated["reasoning"] = {"enabled": False}
    usage_cfg = updated.get("usage")
    if isinstance(usage_cfg, dict):
        merged_usage = dict(usage_cfg)
        merged_usage.setdefault("include", True)
        updated["usage"] = merged_usage
    elif usage_cfg is None:
        updated["usage"] = {"include": True}
    return updated, previous_effort


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_usage_record(
    body_bytes: bytes,
    *,
    requested_model: str | None = None,
    latency_ms: float | None = None,
) -> dict[str, Any] | None:
    """Extrai métricas de uso/custo de uma resposta JSON ``chat/completions`` da OpenRouter."""
    if not body_bytes:
        return None
    try:
        payload = json.loads(body_bytes)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None

    raw_usage = payload.get("usage")
    if not isinstance(raw_usage, dict) or not raw_usage:
        return None

    cost_usd = _opt_float(raw_usage.get("cost"))
    if cost_usd is None:
        cost_usd = _opt_float(raw_usage.get("total_cost"))
    if cost_usd is None:
        cost_usd = _opt_float(raw_usage.get("cost_usd"))

    prompt_tokens = _opt_int(raw_usage.get("prompt_tokens"))
    if prompt_tokens is None:
        prompt_tokens = _opt_int(raw_usage.get("input_tokens"))
    completion_tokens = _opt_int(raw_usage.get("completion_tokens"))
    if completion_tokens is None:
        completion_tokens = _opt_int(raw_usage.get("output_tokens"))
    total_tokens = _opt_int(raw_usage.get("total_tokens"))

    cached_tokens = _opt_int(raw_usage.get("cached_tokens"))
    if cached_tokens is None:
        details = raw_usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached_tokens = _opt_int(details.get("cached_tokens"))

    if cost_usd is None and prompt_tokens is None and completion_tokens is None:
        return None

    gen_id = str(payload["id"]).strip() if payload.get("id") is not None else None
    model = str(payload.get("model") or requested_model or "").strip() or None
    provider = str(payload["provider"]).strip() if payload.get("provider") is not None else None

    return {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "generation_id": gen_id or None,
        "model": model,
        "provider": provider or None,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost_usd,
        "latency_ms": latency_ms,
        "usage": raw_usage,
    }


def _append_usage_log(usage_log_path: Path, record: dict[str, Any]) -> None:
    try:
        usage_log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        with usage_log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as exc:
        logger.warning("falha ao gravar usage log do proxy: %s", exc)


def _filter_headers(headers: httpx.Headers | dict[str, str] | Any) -> dict[str, str]:
    filtered: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in _HOP_BY_HOP_HEADERS:
            continue
        filtered[key] = value
    return filtered


def create_app(
    *,
    upstream_base: str = DEFAULT_UPSTREAM_BASE,
    reasoning_mode: ReasoningMode = "enabled_false",
    timeout_seconds: float = 300.0,
    transport: httpx.AsyncBaseTransport | None = None,
    usage_log_path: Path | str | None = None,
) -> Starlette:
    """Cria a aplicacao ASGI do proxy local."""
    normalized_base = upstream_base.rstrip("/") + "/"
    resolved_usage_log: Path | None = (
        Path(usage_log_path).expanduser()
        if usage_log_path is not None and str(usage_log_path).strip()
        else None
    )

    @asynccontextmanager
    async def lifespan(app: Starlette):
        app.state.recent_usage = deque(maxlen=200)
        client_kwargs: dict[str, Any] = {
            "base_url": normalized_base,
            "timeout": httpx.Timeout(timeout_seconds, connect=15.0),
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            app.state.http_client = client
            yield

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "upstream": upstream_base.rstrip("/"),
                "reasoning_mode": reasoning_mode,
                "usage_log": str(resolved_usage_log) if resolved_usage_log else None,
            }
        )

    async def usage_recent(request: Request) -> JSONResponse:
        raw_limit = request.query_params.get("limit")
        items = list(getattr(request.app.state, "recent_usage", ()))
        if raw_limit is not None:
            try:
                lim = max(1, min(int(raw_limit), 200))
                items = items[-lim:]
            except ValueError:
                pass
        return JSONResponse({"items": items})

    async def proxy(request: Request) -> Response:
        rel_path = normalize_upstream_path(request.url.path)
        if request.url.query:
            rel_path = f"{rel_path}?{request.url.query}"

        started = time.perf_counter()
        raw_body = await request.body()
        req_headers = _filter_headers(request.headers)
        is_chat = request.method.upper() == "POST" and normalize_upstream_path(
            request.url.path
        ).endswith("chat/completions")

        forward_body = raw_body
        is_stream = False
        model_name: str | None = None
        previous_effort: Any = None

        if is_chat and raw_body:
            try:
                parsed = json.loads(raw_body)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                rewritten, previous_effort = rewrite_chat_payload(
                    parsed, reasoning_mode=reasoning_mode
                )
                model_name = rewritten.get("model")
                is_stream = bool(rewritten.get("stream"))
                forward_body = json.dumps(rewritten).encode("utf-8")

        client: httpx.AsyncClient = request.app.state.http_client
        upstream_req = client.build_request(
            method=request.method,
            url=rel_path,
            headers=req_headers,
            content=forward_body,
        )
        upstream_resp = await client.send(upstream_req, stream=True)
        resp_headers = _filter_headers(upstream_resp.headers)
        content_type = upstream_resp.headers.get("content-type", "")

        if is_chat:
            logger.info(
                "chat/completions model=%s stream=%s dropped_reasoning_effort=%r mode=%s status=%s",
                model_name,
                is_stream,
                previous_effort,
                reasoning_mode,
                upstream_resp.status_code,
            )

        if is_stream or "text/event-stream" in content_type.lower():

            async def _stream_body():
                try:
                    async for chunk in upstream_resp.aiter_bytes():
                        yield chunk
                finally:
                    await upstream_resp.aclose()

            return StreamingResponse(
                _stream_body(),
                status_code=upstream_resp.status_code,
                headers=resp_headers,
                media_type=content_type or None,
            )

        try:
            body_bytes = await upstream_resp.aread()
        finally:
            await upstream_resp.aclose()

        if is_chat and upstream_resp.status_code == 200:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
            usage_rec = extract_usage_record(
                body_bytes,
                requested_model=model_name,
                latency_ms=latency_ms,
            )
            if usage_rec is not None:
                recent = getattr(request.app.state, "recent_usage", None)
                if recent is not None:
                    recent.append(usage_rec)
                if resolved_usage_log is not None:
                    _append_usage_log(resolved_usage_log, usage_rec)

        return Response(
            content=body_bytes,
            status_code=upstream_resp.status_code,
            headers=resp_headers,
            media_type=content_type or None,
        )

    routes = [
        Route("/health", health, methods=["GET"]),
        Route("/usage/recent", usage_recent, methods=["GET"]),
        Route(
            "/{path:path}",
            proxy,
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        ),
    ]
    return Starlette(routes=routes, lifespan=lifespan)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Proxy local para desabilitar reasoning na OpenRouter via api_base."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host de escuta local.")
    parser.add_argument("--port", type=int, default=8787, help="Porta de escuta local.")
    parser.add_argument(
        "--upstream",
        default=DEFAULT_UPSTREAM_BASE,
        help="URL base da OpenRouter.",
    )
    parser.add_argument(
        "--reasoning-mode",
        choices=("enabled_false", "effort_none"),
        default="enabled_false",
        help="Formato do campo 'reasoning' injetado no payload.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="Timeout em segundos para chamadas upstream.",
    )
    parser.add_argument(
        "--usage-log",
        default=os.environ.get("OPENROUTER_PROXY_USAGE_LOG") or str(DEFAULT_USAGE_LOG_PATH),
        help="Arquivo JSONL onde o proxy registra uso/custo de chat/completions.",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args()
    logger.info(
        "Iniciando proxy OpenRouter no-think em http://%s:%s/api/v1 (mode=%s usage_log=%s)",
        args.host,
        args.port,
        args.reasoning_mode,
        args.usage_log,
    )
    app = create_app(
        upstream_base=args.upstream,
        reasoning_mode=args.reasoning_mode,
        timeout_seconds=args.timeout,
        usage_log_path=args.usage_log,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
