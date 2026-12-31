"""Testes unitários para o serviço de câmbio USD→BRL (UX-5A) e endpoint /api/costs/fx-rate."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from starlette.testclient import TestClient

from src.config import Settings
from src.db import JobRepository
from src.server.app import create_app
from src.server.fx import (
    AWESOMEAPI_USD_BRL_URL,
    FRANKFURTER_USD_BRL_URL,
    get_usd_brl_rate,
)


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    resumes_dir = data_dir / "resumes"
    logs_dir = data_dir / "logs" / "sessions"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-key-1234567890",
        "BROWSER_AGENT_MODEL": "google/gemma-4-31b-it",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "RESUMES_DIR": resumes_dir,
        "SESSION_LOGS_DIR": logs_dir,
        "GMAIL_CREDENTIALS_PATH": tmp_path / "credentials.json",
        "GMAIL_TOKEN_PATH": tmp_path / "token.json",
        "SESSION_LOGS_ENABLED": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


class TestFxRatesService(unittest.TestCase):
    def test_awesomeapi_success_and_cache_hit_without_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            calls: list[str] = []

            def handler(request: httpx.Request) -> httpx.Response:
                calls.append(str(request.url))
                if str(request.url) == AWESOMEAPI_USD_BRL_URL:
                    return httpx.Response(200, json={"USDBRL": {"bid": "5.4321"}})
                return httpx.Response(500)

            async def run() -> None:
                transport = httpx.MockTransport(handler)
                async with httpx.AsyncClient(transport=transport) as client:
                    first = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    second = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    third = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )

                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0], AWESOMEAPI_USD_BRL_URL)
                self.assertEqual(first["pair"], "USD-BRL")
                self.assertAlmostEqual(first["rate"], 5.4321, places=4)
                self.assertEqual(first["rate_date"], "2026-12-31")
                self.assertEqual(first["source"], "awesomeapi")
                self.assertFalse(first["stale"])
                self.assertAlmostEqual(first["iof_pct"], 3.5, places=4)
                self.assertEqual(second, first)
                self.assertEqual(third, first)

            asyncio.run(run())

            # Simula reinício do app (novo repo/leitura direta do SQLite)
            with JobRepository(settings.DB_PATH) as repo:
                saved = repo.get_fx_rate("USD-BRL", "2026-12-31")
                attempt = repo.get_fx_attempt("USD-BRL", "2026-12-31")
                self.assertIsNotNone(saved)
                self.assertAlmostEqual(saved["rate"], 5.4321, places=4)  # type: ignore[index]
                self.assertIsNotNone(attempt)
                self.assertEqual(attempt["success"], 1)  # type: ignore[index]

    def test_fallback_awesomeapi_to_frankfurter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            calls: list[str] = []

            def handler(request: httpx.Request) -> httpx.Response:
                calls.append(str(request.url))
                if str(request.url) == AWESOMEAPI_USD_BRL_URL:
                    return httpx.Response(503, text="Service Unavailable")
                if str(request.url) == FRANKFURTER_USD_BRL_URL:
                    return httpx.Response(200, json={"rates": {"BRL": 5.51}})
                return httpx.Response(404)

            async def run() -> None:
                transport = httpx.MockTransport(handler)
                async with httpx.AsyncClient(transport=transport) as client:
                    first = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    second = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )

                self.assertEqual(
                    calls, [AWESOMEAPI_USD_BRL_URL, FRANKFURTER_USD_BRL_URL]
                )
                self.assertAlmostEqual(first["rate"], 5.51, places=4)
                self.assertEqual(first["source"], "frankfurter")
                self.assertFalse(first["stale"])
                self.assertEqual(second, first)

            asyncio.run(run())

    def test_single_attempt_per_day_even_on_total_failure_with_stale_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            with JobRepository(settings.DB_PATH) as repo:
                repo.upsert_fx_rate(
                    pair="USD-BRL",
                    rate_date="2026-12-30",
                    rate=5.30,
                    source="awesomeapi",
                    fetched_at="2026-12-30T10:00:00+00:00",
                )

            calls: list[str] = []

            def handler(request: httpx.Request) -> httpx.Response:
                calls.append(str(request.url))
                raise httpx.ConnectError("network down")

            async def run() -> None:
                transport = httpx.MockTransport(handler)
                async with httpx.AsyncClient(transport=transport) as client:
                    first = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    calls_after_first = len(calls)
                    second = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    third = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )

                # Tentou primária + fallback uma única vez no dia; chamadas seguintes = 0 HTTP.
                self.assertEqual(calls_after_first, 2)
                self.assertEqual(len(calls), 2)
                self.assertAlmostEqual(first["rate"], 5.30, places=4)
                self.assertEqual(first["rate_date"], "2026-12-30")
                self.assertEqual(first["source"], "awesomeapi")
                self.assertTrue(first["stale"])
                self.assertEqual(second, first)
                self.assertEqual(third, first)

            asyncio.run(run())

            with JobRepository(settings.DB_PATH) as repo:
                attempt = repo.get_fx_attempt("USD-BRL", "2026-12-31")
                self.assertIsNotNone(attempt)
                self.assertEqual(attempt["success"], 0)  # type: ignore[index]
                self.assertTrue(attempt["error"])  # type: ignore[index]

    def test_total_failure_without_previous_rate_returns_null_and_does_not_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            calls: list[str] = []

            def handler(request: httpx.Request) -> httpx.Response:
                calls.append(str(request.url))
                return httpx.Response(502)

            async def run() -> None:
                transport = httpx.MockTransport(handler)
                async with httpx.AsyncClient(transport=transport) as client:
                    first = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )
                    second = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )

                self.assertEqual(len(calls), 2)
                self.assertIsNone(first["rate"])
                self.assertIsNone(first["rate_date"])
                self.assertIsNone(first["source"])
                self.assertTrue(first["stale"])
                self.assertEqual(second, first)

            asyncio.run(run())

    def test_concurrent_calls_trigger_only_one_external_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            http_calls = 0

            async def fake_fetch(
                client: httpx.AsyncClient | None = None,
            ) -> tuple[float | None, str | None, str | None]:
                nonlocal http_calls
                http_calls += 1
                await asyncio.sleep(0.05)
                return 5.67, "awesomeapi", None

            async def run() -> None:
                with patch("src.server.fx._fetch_external_usd_brl", side_effect=fake_fetch):
                    results = await asyncio.gather(
                        *[
                            get_usd_brl_rate(settings, today="2026-12-31")
                            for _ in range(6)
                        ]
                    )

                self.assertEqual(http_calls, 1)
                for res in results:
                    self.assertAlmostEqual(res["rate"], 5.67, places=4)
                    self.assertEqual(res["rate_date"], "2026-12-31")
                    self.assertFalse(res["stale"])

            asyncio.run(run())

    def test_new_calendar_day_allows_new_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            rates_by_call = ["5.40", "5.55"]
            call_count = 0

            def handler(request: httpx.Request) -> httpx.Response:
                nonlocal call_count
                val = rates_by_call[call_count]
                call_count += 1
                return httpx.Response(200, json={"USDBRL": {"bid": val}})

            async def run() -> None:
                transport = httpx.MockTransport(handler)
                async with httpx.AsyncClient(transport=transport) as client:
                    day1 = await get_usd_brl_rate(
                        settings, today="2026-12-30", http_client=client
                    )
                    day2 = await get_usd_brl_rate(
                        settings, today="2026-12-31", http_client=client
                    )

                self.assertEqual(call_count, 2)
                self.assertAlmostEqual(day1["rate"], 5.40, places=4)
                self.assertAlmostEqual(day2["rate"], 5.55, places=4)
                self.assertEqual(day2["rate_date"], "2026-12-31")

            asyncio.run(run())

    def test_http_endpoint_get_api_costs_fx_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp), FX_IOF_PCT=4.25)
            fetch_calls = 0

            async def fake_fetch(
                client: httpx.AsyncClient | None = None,
            ) -> tuple[float | None, str | None, str | None]:
                nonlocal fetch_calls
                fetch_calls += 1
                return 5.48, "awesomeapi", None

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.fx._fetch_external_usd_brl", side_effect=fake_fetch),
                patch("src.server.fx.local_today_iso", return_value="2026-12-31"),
                TestClient(app) as client,
            ):
                r1 = client.get("/api/costs/fx-rate")
                r2 = client.get("/api/costs/fx-rate")
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r2.status_code, 200)
                body1 = r1.json()
                body2 = r2.json()
                self.assertEqual(fetch_calls, 1)
                self.assertEqual(body1["pair"], "USD-BRL")
                self.assertAlmostEqual(body1["rate"], 5.48, places=4)
                self.assertEqual(body1["rate_date"], "2026-12-31")
                self.assertEqual(body1["source"], "awesomeapi")
                self.assertFalse(body1["stale"])
                self.assertAlmostEqual(body1["iof_pct"], 4.25, places=4)
                self.assertEqual(body2, body1)


if __name__ == "__main__":
    unittest.main()
