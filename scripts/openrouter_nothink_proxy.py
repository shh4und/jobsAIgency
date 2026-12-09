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
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

logger = logging.getLogger("openrouter_nothink_proxy")

DEFAULT_UPSTREAM_BASE = "https://openrouter.ai/api/v1"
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
    """Remove ``reasoning_effort`` e injeta ``reasoning`` desativado no payload."""
    updated = dict(payload)
    previous_effort = updated.pop("reasoning_effort", None)
    if reasoning_mode == "effort_none":
        updated["reasoning"] = {"effort": "none"}
    else:
        updated["reasoning"] = {"enabled": False}
    return updated, previous_effort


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
) -> Starlette:
    """Cria a aplicacao ASGI do proxy local."""
    normalized_base = upstream_base.rstrip("/") + "/"

    @asynccontextmanager
    async def lifespan(app: Starlette):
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
            }
        )

    async def proxy(request: Request) -> Response:
        rel_path = normalize_upstream_path(request.url.path)
        if request.url.query:
            rel_path = f"{rel_path}?{request.url.query}"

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

        return Response(
            content=body_bytes,
            status_code=upstream_resp.status_code,
            headers=resp_headers,
            media_type=content_type or None,
        )

    routes = [
        Route("/health", health, methods=["GET"]),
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
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args()
    logger.info(
        "Iniciando proxy OpenRouter no-think em http://%s:%s/api/v1 (mode=%s)",
        args.host,
        args.port,
        args.reasoning_mode,
    )
    app = create_app(
        upstream_base=args.upstream,
        reasoning_mode=args.reasoning_mode,
        timeout_seconds=args.timeout,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
