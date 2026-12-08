"""Testes unitários para Settings (Jev/ultrafast) e JevClient (OpenRouter Decisions API)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import httpx
from PIL import Image
from pydantic import ValidationError

from src.config import Settings
from src.llm import (
    DEFAULT_SCORE_CRITERIA,
    JevBinaryResult,
    JevChoiceResult,
    JevClient,
    JevHTTPError,
    JevInputError,
    JevResponseError,
    JevScoreResult,
    JevTimeoutError,
    JevTransportError,
)


def _sample_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-secret-0000",
        "BROWSER_AGENT_MODEL": "google/gemini-3.1-pro-preview",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": data_dir / "resumes",
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _make_png_bytes(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(32, 96, 208)).save(buf, format="PNG")
    return buf.getvalue()


class TestJevSettings(unittest.TestCase):
    def test_settings_defaults_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp))
            self.assertEqual(settings.BROWSER_AGENT_MODE, "ultrafast")
            self.assertEqual(settings.TRIAGE_CONCURRENCY, 4)
            self.assertTrue(settings.JEV_ENABLED)
            self.assertEqual(settings.JEV_MODEL, "~typesafe/jev-latest")
            self.assertEqual(
                settings.JEV_DECISIONS_URL,
                "https://openrouter.ai/api/alpha/decisions",
            )
            self.assertEqual(settings.JEV_TIMEOUT_SECONDS, 15.0)
            self.assertEqual(settings.JEV_CONCURRENCY, 8)
            self.assertEqual(settings.JEV_TRIAGE_MODE, "pre_filter")
            self.assertAlmostEqual(settings.JEV_PREFILTER_MIN_SCORE, 0.35)
            self.assertTrue(settings.JEV_BROWSER_GUARD_ENABLED)

            with self.assertRaises(ValidationError):
                _sample_settings(Path(tmp), JEV_TRIAGE_MODE="invalid")
            with self.assertRaises(ValidationError):
                _sample_settings(Path(tmp), JEV_PREFILTER_MIN_SCORE=1.5)
            with self.assertRaises(ValidationError):
                _sample_settings(Path(tmp), JEV_CONCURRENCY=0)


class TestJevClient(unittest.IsolatedAsyncioTestCase):
    async def test_noul_choice_score_and_batch_decide(self) -> None:
        captured_requests: list[dict[str, Any]] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "https://openrouter.ai/api/alpha/decisions")
            self.assertEqual(request.headers["authorization"], "Bearer sk-or-test-secret-0000")
            payload = json.loads(request.content.decode("utf-8"))
            captured_requests.append(payload)
            questions = payload["questions"]

            if "decision" in questions and questions["decision"]["type"] == "noul":
                return httpx.Response(
                    200,
                    json={
                        "id": "gen-dec-1",
                        "model": "typesafe/jev-1.14-20261014",
                        "provider": "TypeSafe",
                        "answers": {"decision": {"type": "noul", "noul": 0.92}},
                        "usage": {"input_tokens": 120, "output_tokens": 12},
                    },
                )
            if "decision" in questions and questions["decision"]["type"] == "choice":
                return httpx.Response(
                    200,
                    json={
                        "id": "gen-dec-2",
                        "model": "typesafe/jev-1.14-20261014",
                        "provider": "TypeSafe",
                        "answers": {
                            "decision": {
                                "type": "choice",
                                "choice": "already_applied",
                                "probabilities": {
                                    "job_open": 0,
                                    "already_applied": 1,
                                    "expired": 0,
                                },
                                "confidence": 1,
                            }
                        },
                    },
                )
            if "decision" in questions and questions["decision"]["type"] == "score":
                return httpx.Response(
                    200,
                    json={
                        "id": "gen-dec-3",
                        "model": "typesafe/jev-1.14-20261014",
                        "provider": "TypeSafe",
                        "answers": {
                            "decision": {
                                "type": "score",
                                "score": 3.83,
                                "legend": {
                                    str(i): text for i, text in enumerate(DEFAULT_SCORE_CRITERIA)
                                },
                                "probabilities": {
                                    "0": 0,
                                    "1": 0,
                                    "2": 0,
                                    "3": 0.16,
                                    "4": 0.84,
                                },
                                "confidence": 0.87,
                            }
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "gen-dec-4",
                    "model": "typesafe/jev-1.14-20261014",
                    "provider": "TypeSafe",
                    "answers": {
                        "is_fit": {"type": "noul", "noul": 0.25},
                        "fit_score": {
                            "type": "score",
                            "score": 1.0,
                            "legend": {"0": "No", "1": "Maybe", "2": "Yes"},
                            "probabilities": {"0": 0.2, "1": 0.6, "2": 0.2},
                            "confidence": 0.6,
                        },
                    },
                },
            )

        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp))
            async with JevClient(
                settings,
                transport=httpx.MockTransport(handler),
                retry_base_delay=0.0,
            ) as client:
                noul_res = await client.noul(
                    "Candidate Python Dev | Job: Python Junior",
                    "Is this job compatible?",
                    criteria={"false": "No", "true": "Yes"},
                )
                self.assertIsInstance(noul_res, JevBinaryResult)
                self.assertAlmostEqual(noul_res.probability, 0.92)
                self.assertTrue(noul_res.decision)

                choice_res = await client.choice(
                    {"url": "https://glassdoor.com.br/job", "visible_text": "Você se candidatou"},
                    ["job_open", "already_applied", "expired"],
                    "Classify the page state.",
                )
                self.assertIsInstance(choice_res, JevChoiceResult)
                self.assertEqual(choice_res.choice, "already_applied")
                self.assertEqual(choice_res.confidence, 1.0)
                self.assertEqual(choice_res.probabilities["already_applied"], 1.0)

                score_res = await client.score(
                    "Python/FastAPI JD",
                    "How strong is the candidate-job fit?",
                )
                self.assertIsInstance(score_res, JevScoreResult)
                self.assertAlmostEqual(score_res.raw_score, 3.83)
                self.assertEqual(score_res.max_score, 4.0)
                self.assertAlmostEqual(score_res.score, 3.83 / 4.0)
                self.assertAlmostEqual(score_res.confidence, 0.87)

                batch_res = await client.decide(
                    "Senior Java 10+ years",
                    {
                        "is_fit": {"type": "noul", "instructions": "Fits junior Python?"},
                        "fit_score": {
                            "type": "score",
                            "instructions": "Fit level?",
                            "criteria": ["No", "Maybe", "Yes"],
                        },
                    },
                )
                self.assertFalse(batch_res.answers["is_fit"].decision)  # type: ignore[union-attr]
                self.assertAlmostEqual(batch_res.answers["fit_score"].score, 0.5)  # type: ignore[union-attr]

        # Verifica contrato exato de envio
        self.assertEqual(captured_requests[0]["model"], "~typesafe/jev-latest")
        self.assertEqual(
            captured_requests[1]["questions"]["decision"]["criteria"],
            {
                "job_open": "job_open",
                "already_applied": "already_applied",
                "expired": "expired",
            },
        )
        self.assertEqual(
            captured_requests[2]["questions"]["decision"]["criteria"],
            list(DEFAULT_SCORE_CRITERIA),
        )

    async def test_multimodal_payload_and_image_dimension_normalization(self) -> None:
        sent_states: list[Any] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            sent_states.append(payload["state"])
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {
                        "decision": {
                            "type": "choice",
                            "choice": "job_open",
                            "probabilities": {"job_open": 0.96, "expired": 0.04},
                            "confidence": 0.96,
                        }
                    },
                },
            )

        tiny_b64 = base64.b64encode(_make_png_bytes(32, 32)).decode("ascii")
        oversized_bytes = _make_png_bytes(1920, 1080)
        valid_b64 = base64.b64encode(_make_png_bytes(512, 512)).decode("ascii")

        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp))
            async with JevClient(
                settings,
                transport=httpx.MockTransport(handler),
                retry_base_delay=0.0,
            ) as client:
                await client.choice(
                    "Visible text: Candidatura rápida",
                    {"job_open": "Open", "expired": "Expired"},
                    "Page state?",
                    image_b64=tiny_b64,
                )
                await client.choice(
                    {"url": "https://example.com"},
                    {"job_open": "Open", "expired": "Expired"},
                    "Page state?",
                    image_b64=oversized_bytes,
                )
                await client.choice(
                    "Valid image",
                    {"job_open": "Open", "expired": "Expired"},
                    "Page state?",
                    image_b64=f"data:image/png;base64,{valid_b64}",
                )

        self.assertEqual(len(sent_states), 3)
        for idx, expected_text in enumerate(
            [
                "Visible text: Candidatura rápida",
                '{"url": "https://example.com"}',
                "Valid image",
            ]
        ):
            parts = sent_states[idx]
            self.assertEqual(parts[0], {"type": "text", "text": expected_text})
            url = parts[1]["image_url"]["url"]
            self.assertTrue(url.startswith("data:image/png;base64,"))
            decoded = base64.b64decode(url.split(",", 1)[1])
            with Image.open(io.BytesIO(decoded)) as img:
                w, h = img.size
                self.assertGreaterEqual(min(w, h), 280)
                self.assertLessEqual(max(w, h), 1568)

        # Imagem 512x512 válida permanece intacta
        self.assertEqual(sent_states[2][1]["image_url"]["url"], f"data:image/png;base64,{valid_b64}")

    async def test_concurrency_bounded_by_semaphore(self) -> None:
        in_flight = 0
        max_in_flight = 0
        lock = asyncio.Lock()

        async def handler(request: httpx.Request) -> httpx.Response:
            nonlocal in_flight, max_in_flight
            async with lock:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            await asyncio.sleep(0.02)
            async with lock:
                in_flight -= 1
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {"decision": {"type": "noul", "noul": 0.8}},
                },
            )

        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp), JEV_CONCURRENCY=3)
            async with JevClient(
                settings,
                transport=httpx.MockTransport(handler),
                retry_base_delay=0.0,
            ) as client:
                results = await asyncio.gather(
                    *(client.noul(f"job {i}", "Fit?") for i in range(12))
                )

        self.assertEqual(len(results), 12)
        self.assertEqual(max_in_flight, 3)

    async def test_retries_on_429_5xx_timeout_and_transport_error(self) -> None:
        # 1) 429 -> 503 -> 200
        attempts_http = 0

        async def http_retry_handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts_http
            attempts_http += 1
            if attempts_http == 1:
                return httpx.Response(
                    429,
                    headers={"Retry-After": "0.01"},
                    json={"error": {"message": "Rate limited", "code": 429}},
                )
            if attempts_http == 2:
                return httpx.Response(
                    503,
                    json={"error": {"message": "Upstream unavailable", "code": 503}},
                )
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {"decision": {"type": "noul", "noul": 0.77}},
                },
            )

        # 2) ReadTimeout -> 200
        attempts_timeout = 0

        async def timeout_then_ok(request: httpx.Request) -> httpx.Response:
            nonlocal attempts_timeout
            attempts_timeout += 1
            if attempts_timeout == 1:
                raise httpx.ReadTimeout("read timed out", request=request)
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {"decision": {"type": "noul", "noul": 0.61}},
                },
            )

        # 3) Always timeout / always transport error / immediate 400 (no retry)
        attempts_400 = 0

        async def bad_request_handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts_400
            attempts_400 += 1
            return httpx.Response(
                400,
                json={"error": {"message": "Invalid input", "code": 400}},
            )

        async def always_timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("still timing out", request=request)

        async def always_connect_error(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp))

            async with JevClient(
                settings,
                transport=httpx.MockTransport(http_retry_handler),
                max_retries=2,
                retry_base_delay=0.005,
            ) as c1:
                r1 = await c1.noul("state", "Fit?")
                self.assertAlmostEqual(r1.probability, 0.77)
                self.assertEqual(attempts_http, 3)

            async with JevClient(
                settings,
                transport=httpx.MockTransport(timeout_then_ok),
                max_retries=2,
                retry_base_delay=0.005,
            ) as c2:
                r2 = await c2.noul("state", "Fit?")
                self.assertAlmostEqual(r2.probability, 0.61)
                self.assertEqual(attempts_timeout, 2)

            async with JevClient(
                settings,
                transport=httpx.MockTransport(bad_request_handler),
                max_retries=2,
                retry_base_delay=0.005,
            ) as c3:
                with self.assertRaises(JevHTTPError) as ctx:
                    await c3.noul("state", "Fit?")
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertNotIn("sk-or-test-secret-0000", str(ctx.exception))
                self.assertEqual(attempts_400, 1)

            async with JevClient(
                settings,
                transport=httpx.MockTransport(always_timeout),
                max_retries=1,
                retry_base_delay=0.001,
            ) as c4:
                with self.assertRaises(JevTimeoutError):
                    await c4.noul("state", "Fit?")

            async with JevClient(
                settings,
                transport=httpx.MockTransport(always_connect_error),
                max_retries=1,
                retry_base_delay=0.001,
            ) as c5:
                with self.assertRaises(JevTransportError):
                    await c5.noul("state", "Fit?")

    async def test_response_and_input_validation_and_lifecycle(self) -> None:
        async def bad_json_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"not-json")

        async def missing_answer_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"model": "~typesafe/jev-latest", "answers": {}})

        async def wrong_type_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {"decision": {"type": "choice", "choice": "yes"}},
                },
            )

        async def out_of_range_score_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "model": "~typesafe/jev-latest",
                    "answers": {
                        "decision": {
                            "type": "score",
                            "score": 9.5,
                            "legend": {"0": "Low", "1": "High"},
                        }
                    },
                },
            )

        with tempfile.TemporaryDirectory() as tmp:
            settings = _sample_settings(Path(tmp))

            for h in (
                bad_json_handler,
                missing_answer_handler,
                wrong_type_handler,
                out_of_range_score_handler,
            ):
                async with JevClient(
                    settings,
                    transport=httpx.MockTransport(h),
                    retry_base_delay=0.0,
                ) as client:
                    with self.assertRaises(JevResponseError):
                        if h is out_of_range_score_handler:
                            await client.score("state", "Rate?", criteria=["Low", "High"])
                        else:
                            await client.noul("state", "Fit?")

            async with JevClient(
                settings,
                transport=httpx.MockTransport(missing_answer_handler),
            ) as client:
                with self.assertRaises(JevInputError):
                    await client.noul("state", "   ")
                with self.assertRaises(JevInputError):
                    await client.choice("state", [], "Pick one")
                with self.assertRaises(JevInputError):
                    await client.score("state", "Rate?", criteria=["only_one"])
                with self.assertRaises(JevInputError):
                    await client.noul("state", "Fit?", image_b64="!!!invalid-base64!!!")

            # Injected external client must not be closed by JevClient.aclose()
            injected = httpx.AsyncClient(transport=httpx.MockTransport(missing_answer_handler))
            try:
                wrapper = JevClient(settings, client=injected)
                await wrapper.aclose()
                self.assertFalse(injected.is_closed)
            finally:
                await injected.aclose()


if __name__ == "__main__":
    unittest.main()
