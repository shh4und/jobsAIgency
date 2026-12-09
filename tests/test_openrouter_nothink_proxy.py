"""Testes unitarios para scripts/openrouter_nothink_proxy.py."""

from __future__ import annotations

import json
import unittest

import httpx
from starlette.testclient import TestClient

from scripts.openrouter_nothink_proxy import (
    create_app,
    normalize_upstream_path,
    rewrite_chat_payload,
)


class OpenRouterNoThinkProxyTest(unittest.TestCase):
    def test_normalize_upstream_path(self) -> None:
        self.assertEqual(
            normalize_upstream_path("/api/v1/chat/completions"),
            "chat/completions",
        )
        self.assertEqual(
            normalize_upstream_path("/api/chat/completions"),
            "chat/completions",
        )
        self.assertEqual(
            normalize_upstream_path("/v1/chat/completions"),
            "chat/completions",
        )
        self.assertEqual(
            normalize_upstream_path("/chat/completions"),
            "chat/completions",
        )
        self.assertEqual(normalize_upstream_path("/models"), "models")

    def test_rewrite_chat_payload_modes(self) -> None:
        payload = {
            "model": "deepseek/deepseek-v4.1-flash",
            "reasoning_effort": "minimal",
            "messages": [{"role": "user", "content": "oi"}],
        }
        rewritten, dropped = rewrite_chat_payload(
            payload, reasoning_mode="enabled_false"
        )
        self.assertEqual(dropped, "minimal")
        self.assertNotIn("reasoning_effort", rewritten)
        self.assertEqual(rewritten["reasoning"], {"enabled": False})

        rewritten_effort, _ = rewrite_chat_payload(
            payload, reasoning_mode="effort_none"
        )
        self.assertNotIn("reasoning_effort", rewritten_effort)
        self.assertEqual(rewritten_effort["reasoning"], {"effort": "none"})

    def test_proxy_forwards_and_rewrites_chat_completions(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(
                200,
                json={"id": "gen-1", "choices": [{"message": {"content": "{}"}}]},
            )

        app = create_app(
            upstream_base="https://openrouter.ai/api/v1",
            reasoning_mode="enabled_false",
            transport=httpx.MockTransport(handler),
        )
        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "ok")

            for endpoint in (
                "/api/v1/chat/completions",
                "/api/chat/completions",
                "/v1/chat/completions",
                "/chat/completions",
            ):
                resp = client.post(
                    endpoint,
                    headers={"Authorization": "Bearer sk-or-test"},
                    json={
                        "model": "deepseek/deepseek-v4.1-flash",
                        "reasoning_effort": "minimal",
                        "messages": [{"role": "user", "content": "hi"}],
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["id"], "gen-1")

        self.assertEqual(len(captured), 4)
        for req in captured:
            self.assertEqual(
                str(req.url),
                "https://openrouter.ai/api/v1/chat/completions",
            )
            self.assertEqual(req.headers.get("authorization"), "Bearer sk-or-test")
            body = json.loads(req.content)
            self.assertNotIn("reasoning_effort", body)
            self.assertEqual(body["reasoning"], {"enabled": False})

    def test_proxy_streams_sse_responses(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            chunks = b'data: {"id":"1"}\n\ndata: [DONE]\n\n'
            return httpx.Response(
                200,
                content=chunks,
                headers={"content-type": "text/event-stream"},
            )

        app = create_app(
            reasoning_mode="effort_none",
            transport=httpx.MockTransport(handler),
        )
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/chat/completions",
                json={
                    "model": "deepseek/deepseek-v4.1-flash",
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn("text/event-stream", resp.headers["content-type"])
            self.assertIn("data: [DONE]", resp.text)


if __name__ == "__main__":
    unittest.main()
