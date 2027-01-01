"""Testes de persistência de report.json por sessão, enriquecimento de /api/sessions e filtros server-side de logs."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient

from src.config import Settings
from src.server.app import create_app


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    resumes_dir = data_dir / "resumes"
    logs_dir = data_dir / "logs" / "sessions"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-secret-abcdef123456",
        "BROWSER_AGENT_MODEL": "google/gemma-4-31b-it",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": resumes_dir,
        "SESSION_LOGS_DIR": logs_dir,
        "GMAIL_CREDENTIALS_PATH": tmp_path / "credentials.json",
        "GMAIL_TOKEN_PATH": tmp_path / "token.json",
        "SESSION_LOGS_ENABLED": True,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _wait_pipeline_idle(client: TestClient, *, max_polls: int = 80) -> dict[str, object]:
    for _ in range(max_polls):
        status = client.get("/api/pipeline/status").json()
        if not status["running"]:
            return status
        import time

        time.sleep(0.02)
    raise AssertionError("Pipeline não finalizou dentro do tempo esperado.")


class TestSessionReportsPersistence(unittest.TestCase):
    def test_single_step_finished_persists_report_and_enriches_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            class _FakeTriageRep:
                def as_dict(self) -> dict[str, object]:
                    return {
                        "jobs_evaluated": 12,
                        "jobs_approved": 5,
                        "jobs_rejected": 6,
                        "jobs_hitl": 1,
                        "jobs_failed": 0,
                        "extra_path": Path("/tmp/demo-artifact"),
                    }

            app = create_app(settings_provider=lambda: settings)
            with (
                patch(
                    "src.server.runner.triage_fetched_jobs",
                    new=AsyncMock(return_value=_FakeTriageRep()),
                ),
                TestClient(app) as client,
            ):
                resp = client.post(
                    "/api/pipeline/run",
                    json={"step": "triage", "max_jobs": 15, "concurrency": 3},
                )
                self.assertEqual(resp.status_code, 202)
                task_id = resp.json()["task_id"]

                status = _wait_pipeline_idle(client)
                recent = status["recent"][0]
                session_id = recent["session_id"]
                self.assertIsNotNone(session_id)

                report_path = settings.SESSION_LOGS_DIR / session_id / "report.json"
                self.assertTrue(report_path.is_file(), "report.json deveria ter sido gravado")

                persisted = json.loads(report_path.read_text(encoding="utf-8"))
                self.assertEqual(persisted["task_id"], task_id)
                self.assertEqual(persisted["session_id"], session_id)
                self.assertEqual(persisted["step"], "triage")
                self.assertEqual(persisted["steps"], ["triage"])
                self.assertEqual(persisted["status"], "finished")
                self.assertIsInstance(persisted["started_at"], str)
                self.assertIsInstance(persisted["finished_at"], str)
                self.assertIsInstance(persisted["duration_seconds"], (int, float))
                self.assertEqual(persisted["params"], {"max_jobs": 15, "concurrency": 3})
                self.assertEqual(persisted["report"]["jobs_approved"], 5)
                self.assertEqual(persisted["report"]["extra_path"], "/tmp/demo-artifact")
                self.assertIsNone(persisted["error"])

                # GET /api/sessions deve enriquecer com metadados de report.json
                sessions_resp = client.get("/api/sessions")
                self.assertEqual(sessions_resp.status_code, 200)
                items = sessions_resp.json()["items"]
                self.assertEqual(len(items), 1)
                item = items[0]
                self.assertEqual(item["session_id"], session_id)
                self.assertTrue(item["has_report"])
                self.assertEqual(item["step"], "triage")
                self.assertEqual(item["steps"], ["triage"])
                self.assertEqual(item["status"], "finished")
                self.assertIsInstance(item["duration_seconds"], (int, float))
                self.assertEqual(item["summary_metrics"]["jobs_evaluated"], 12)
                self.assertEqual(item["summary_metrics"]["jobs_approved"], 5)

                # GET /api/sessions/{session_id} deve incluir has_report + report completo
                detail_resp = client.get(f"/api/sessions/{session_id}")
                self.assertEqual(detail_resp.status_code, 200)
                detail = detail_resp.json()
                self.assertTrue(detail["has_report"])
                self.assertEqual(detail["report"]["task_id"], task_id)
                self.assertEqual(detail["report"]["status"], "finished")
                self.assertEqual(detail["report"]["report"]["jobs_hitl"], 1)

    def test_pipeline_step_persists_expanded_steps_and_nested_summary_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            def _rep(payload: dict[str, object]):
                class _R:
                    def as_dict(self) -> dict[str, object]:
                        return payload

                return _R()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch(
                    "src.server.runner.ingest_job_alerts",
                    new=AsyncMock(return_value=_rep({"emails_processed": 4, "jobs_inserted": 7})),
                ),
                patch(
                    "src.server.runner.fetch_pending_jds",
                    new=AsyncMock(return_value=_rep({"jobs_fetched": 6, "jobs_failed": 1})),
                ),
                patch(
                    "src.server.runner.triage_fetched_jobs",
                    new=AsyncMock(return_value=_rep({"jobs_evaluated": 6, "jobs_approved": 3, "jobs_hitl": 1})),
                ),
                patch(
                    "src.server.runner.build_resumes_for_triaged_jobs",
                    new=AsyncMock(return_value=_rep({"cvs_built": 3, "jobs_failed": 0})),
                ),
                TestClient(app) as client,
            ):
                resp = client.post("/api/pipeline/run", json={"step": "pipeline"})
                self.assertEqual(resp.status_code, 202)
                status = _wait_pipeline_idle(client)
                session_id = status["recent"][0]["session_id"]

                report_path = settings.SESSION_LOGS_DIR / session_id / "report.json"
                persisted = json.loads(report_path.read_text(encoding="utf-8"))
                self.assertEqual(persisted["step"], "pipeline")
                self.assertEqual(
                    persisted["steps"],
                    ["ingest", "fetch-jd", "triage", "build-cv"],
                )
                self.assertEqual(persisted["status"], "finished")
                self.assertIn("ingest", persisted["report"])
                self.assertIn("fetch_jd", persisted["report"])
                self.assertIn("triage", persisted["report"])
                self.assertIn("build_cv", persisted["report"])

                item = client.get("/api/sessions").json()["items"][0]
                self.assertTrue(item["has_report"])
                self.assertEqual(item["steps"], ["ingest", "fetch-jd", "triage", "build-cv"])
                self.assertEqual(item["summary_metrics"]["jobs_inserted"], 7)
                self.assertEqual(item["summary_metrics"]["jobs_fetched"], 6)
                self.assertEqual(item["summary_metrics"]["jobs_approved"], 3)
                self.assertEqual(item["summary_metrics"]["cvs_built"], 3)
                self.assertEqual(item["summary_metrics"]["errors"], 1)

    def test_failed_and_cancelled_runs_persist_report_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            async def failing_triage(**_kwargs):
                raise RuntimeError("OpenRouter timeout 504")

            async def slow_apply(**_kwargs):
                await asyncio.sleep(5.0)

                class _R:
                    def as_dict(self):
                        return {}

                return _R()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.triage_fetched_jobs", new=AsyncMock(side_effect=failing_triage)),
                patch("src.server.runner.apply_for_ready_jobs", new=AsyncMock(side_effect=slow_apply)),
                TestClient(app) as client,
            ):
                # 1. Failed run
                r_fail = client.post("/api/pipeline/run", json={"step": "triage"})
                self.assertEqual(r_fail.status_code, 202)
                st_fail = _wait_pipeline_idle(client)
                fail_session_id = st_fail["recent"][0]["session_id"]
                fail_doc = json.loads(
                    (settings.SESSION_LOGS_DIR / fail_session_id / "report.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(fail_doc["status"], "failed")
                self.assertIn("OpenRouter timeout 504", fail_doc["error"])

                # 2. Cancelled run
                r_cancel = client.post("/api/pipeline/run", json={"step": "apply"})
                self.assertEqual(r_cancel.status_code, 202)
                cancel_res = client.post("/api/pipeline/cancel")
                self.assertEqual(cancel_res.status_code, 200)
                self.assertTrue(cancel_res.json()["cancelled"])

                st_cancel = _wait_pipeline_idle(client)
                cancel_session_id = st_cancel["recent"][0]["session_id"]
                cancel_doc = json.loads(
                    (settings.SESSION_LOGS_DIR / cancel_session_id / "report.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(cancel_doc["status"], "cancelled")
                self.assertIn("cancelada", (cancel_doc["error"] or "").lower())

    def test_disk_failure_while_persisting_report_does_not_crash_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            class _Rep:
                def as_dict(self):
                    return {"jobs_evaluated": 2}

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.triage_fetched_jobs", new=AsyncMock(return_value=_Rep())),
                patch("src.server.runner.os.replace", side_effect=OSError("disk full")),
                TestClient(app) as client,
            ):
                resp = client.post("/api/pipeline/run", json={"step": "triage"})
                self.assertEqual(resp.status_code, 202)
                status = _wait_pipeline_idle(client)
                self.assertEqual(status["recent"][0]["status"], "completed")
                self.assertEqual(status["recent"][0]["report"], {"jobs_evaluated": 2})

    def test_legacy_and_corrupt_report_sessions_are_handled_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            legacy_dir = settings.SESSION_LOGS_DIR / "20261201_100000_ui_triage_1"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "session.jsonl").write_text(
                json.dumps({"level": "INFO", "logger": "job_agent", "event": "legacy"}) + "\n",
                encoding="utf-8",
            )

            corrupt_dir = settings.SESSION_LOGS_DIR / "20261202_100000_ui_apply_2"
            corrupt_dir.mkdir(parents=True)
            (corrupt_dir / "session.jsonl").write_text(
                json.dumps({"level": "INFO", "logger": "job_agent", "event": "corrupt"}) + "\n",
                encoding="utf-8",
            )
            (corrupt_dir / "report.json").write_text("{not-valid-json", encoding="utf-8")

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                items = client.get("/api/sessions").json()["items"]
                by_id = {item["session_id"]: item for item in items}

                for sid in (legacy_dir.name, corrupt_dir.name):
                    self.assertFalse(by_id[sid]["has_report"])
                    self.assertIsNone(by_id[sid]["step"])
                    self.assertEqual(by_id[sid]["steps"], [])
                    self.assertIsNone(by_id[sid]["status"])
                    self.assertIsNone(by_id[sid]["duration_seconds"])
                    self.assertEqual(by_id[sid]["summary_metrics"], {})

                    detail = client.get(f"/api/sessions/{sid}").json()
                    self.assertFalse(detail["has_report"])
                    self.assertIsNone(detail["report"])


class TestServerSideSessionLogFilters(unittest.TestCase):
    def _seed_logs_session(self, settings: Settings, session_id: str) -> None:
        session_dir = settings.SESSION_LOGS_DIR / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            {
                "ts": "2026-12-31T10:00:01.000Z",
                "level": "DEBUG",
                "logger": "websockets.client",
                "event": "recv ping frame",
            },
            {
                "ts": "2026-12-31T10:00:02.000Z",
                "level": "INFO",
                "logger": "cdp_use.client",
                "event": "Target.attachedToTarget",
            },
            {
                "ts": "2026-12-31T10:00:03.000Z",
                "level": "DEBUG",
                "logger": "job_agent.triage",
                "event": "prompt montado para vaga",
                "job_id": "job-abc-123",
            },
            {
                "ts": "2026-12-31T10:00:04.000Z",
                "level": "INFO",
                "logger": "job_agent.triage",
                "event": "vaga avaliada com sucesso",
                "company": "Acme Corp",
            },
            {
                "ts": "2026-12-31T10:00:05.000Z",
                "level": "WARN",
                "logger": "job_agent.scraper",
                "message": "rate limit detectado na Gupy",
                "extras": {"retry_after": 30},
            },
            {
                "ts": "2026-12-31T10:00:06.000Z",
                "level": "ERROR",
                "logger": "job_agent.apply",
                "event": "falha ao enviar formulario",
                "exc_info": "Traceback: TimeoutError waiting for submit button",
            },
            {
                "ts": "2026-12-31T10:00:07.000Z",
                "level": "INFO",
                "logger": "httpx",
                "event": "HTTP Request: GET https://api.example.com",
            },
            {
                "ts": "2026-12-31T10:00:08.000Z",
                "level": "CRITICAL",
                "logger": "job_agent.runner",
                "event": "erro critico na etapa",
            },
            {
                "ts": "2026-12-31T10:00:09.000Z",
                "level": "DEBUG",
                "logger": "httpcore.connection",
                "event": "connect_tcp.started",
            },
            {
                "ts": "2026-12-31T10:00:10.000Z",
                "level": "WARNING",
                "logger": "urllib3.connectionpool",
                "event": "Retrying request",
            },
        ]
        (session_dir / "session.jsonl").write_text(
            "\n".join(json.dumps(item, ensure_ascii=False) for item in lines) + "\n",
            encoding="utf-8",
        )

    def test_logs_endpoint_filters_level_query_noise_and_pagination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            sid = "20261231_100000_ui_triage_77"
            self._seed_logs_session(settings, sid)
            app = create_app(settings_provider=lambda: settings)

            with TestClient(app) as client:
                # 1. Sem filtros: todas as 10 linhas
                all_res = client.get(f"/api/sessions/{sid}/logs")
                self.assertEqual(all_res.status_code, 200)
                body = all_res.json()
                self.assertEqual(body["total"], 10)
                self.assertEqual(body["unfiltered_total"], 10)
                self.assertEqual(body["filtered_noise_count"], 5)
                self.assertFalse(body["has_more"])
                self.assertEqual(len(body["entries"]), 10)

                # 2. hide_transport_noise=true: remove websockets, cdp_use, httpx, httpcore, urllib3
                no_noise = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"hide_transport_noise": "true"},
                ).json()
                self.assertEqual(no_noise["unfiltered_total"], 10)
                self.assertEqual(no_noise["total"], 5)
                self.assertEqual(no_noise["filtered_noise_count"], 5)
                self.assertEqual(no_noise["level_counts"]["DEBUG"], 1)
                self.assertEqual(no_noise["level_counts"]["INFO"], 1)
                self.assertEqual(no_noise["level_counts"]["WARNING"], 1)
                self.assertEqual(no_noise["level_counts"]["ERROR"], 2)
                self.assertEqual(no_noise["level_counts"]["INFO+"], 4)

                # 3. level=INFO+ + hide_transport_noise=true: exclui DEBUG, mantém INFO/WARN/ERROR/CRITICAL
                info_plus = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"level": "INFO+", "hide_transport_noise": "true"},
                ).json()
                self.assertEqual(info_plus["total"], 4)
                self.assertEqual(info_plus["unfiltered_total"], 10)
                levels = [e["level"] for e in info_plus["entries"]]
                self.assertNotIn("DEBUG", levels)
                self.assertEqual(levels, ["INFO", "WARN", "ERROR", "CRITICAL"])

                # 4. level=ERROR normaliza CRITICAL -> ERROR
                err_only = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"level": "ERROR"},
                ).json()
                self.assertEqual(err_only["total"], 2)
                self.assertEqual([e["logger"] for e in err_only["entries"]], [
                    "job_agent.apply",
                    "job_agent.runner",
                ])

                # 5. level=WARNING normaliza WARN -> WARNING
                warn_only = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"level": "WARNING", "hide_transport_noise": "true"},
                ).json()
                self.assertEqual(warn_only["total"], 1)
                self.assertEqual(warn_only["entries"][0]["logger"], "job_agent.scraper")

                # 6. Busca case-insensitive q em message, logger, extras, top-level extra e exc_info
                by_msg = client.get(f"/api/sessions/{sid}/logs", params={"q": "GUPY"}).json()
                self.assertEqual(by_msg["total"], 1)
                self.assertEqual(by_msg["entries"][0]["logger"], "job_agent.scraper")

                by_extras = client.get(f"/api/sessions/{sid}/logs", params={"q": "retry_after"}).json()
                self.assertEqual(by_extras["total"], 1)

                by_top_extra = client.get(f"/api/sessions/{sid}/logs", params={"q": "acme corp"}).json()
                self.assertEqual(by_top_extra["total"], 1)

                by_exc = client.get(f"/api/sessions/{sid}/logs", params={"q": "timeouterror"}).json()
                self.assertEqual(by_exc["total"], 1)
                self.assertEqual(by_exc["entries"][0]["logger"], "job_agent.apply")

                # 7. Paginação sobre resultado filtrado (total=4, limit=2)
                p1 = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"level": "INFO+", "hide_transport_noise": "true", "limit": 2, "offset": 0},
                ).json()
                self.assertEqual(p1["total"], 4)
                self.assertEqual(p1["unfiltered_total"], 10)
                self.assertEqual(len(p1["entries"]), 2)
                self.assertTrue(p1["has_more"])

                p2 = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"level": "INFO+", "hide_transport_noise": "true", "limit": 2, "offset": 2},
                ).json()
                self.assertEqual(p2["total"], 4)
                self.assertEqual(len(p2["entries"]), 2)
                self.assertFalse(p2["has_more"])

                # 8. Os mesmos filtros também funcionam em GET /api/sessions/{session_id}
                detail_filtered = client.get(
                    f"/api/sessions/{sid}",
                    params={"level": "ERROR", "hide_transport_noise": "true"},
                ).json()
                self.assertEqual(detail_filtered["total"], 2)
                self.assertEqual(detail_filtered["unfiltered_total"], 10)
                self.assertEqual(detail_filtered["total_lines"], 10)
                self.assertFalse(detail_filtered["has_more"])

                # 9. Erros de validação e 404
                bad_level = client.get(f"/api/sessions/{sid}/logs", params={"level": "INVALID"})
                self.assertEqual(bad_level.status_code, 400)

                bad_bool = client.get(
                    f"/api/sessions/{sid}/logs",
                    params={"hide_transport_noise": "maybe"},
                )
                self.assertEqual(bad_bool.status_code, 400)

                not_found = client.get("/api/sessions/20990101_000000_missing/logs")
                self.assertEqual(not_found.status_code, 404)


if __name__ == "__main__":
    unittest.main()
