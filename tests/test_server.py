"""Testes unitários para o servidor REST + WebSocket local (src/server/)."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient

from main import build_parser
from src.config import (
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    compute_job_id,
)
from src.db import JobRepository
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


def _minimal_profile_payload() -> dict[str, object]:
    return {
        "schema_version": 2,
        "target_seniority": ["Junior", "Pleno"],
        "personal": {
            "full_name": "Pessoa Teste",
            "email": "teste@example.com",
            "phone": "+5511999999999",
            "city": "São Paulo",
            "state": "SP",
            "zip_code": "01310-100",
        },
        "links": {},
        "tech_stack": {
            "primary_role": "Backend Engineer",
            "seniority": "mid",
            "total_years_of_experience": 3.0,
            "skills": [],
        },
        "salary": {
            "currency": "BRL",
            "period": "monthly",
            "contract_types": ["CLT"],
            "minimum": 6000,
            "target": 9000,
        },
        "location": {
            "current_location": "São Paulo, SP, Brasil",
            "work_models": ["remote"],
        },
    }


def _seed_job(
    repo: JobRepository,
    url: str,
    *,
    title: str = "Backend Python",
    company: str = "Acme",
    platform: SourcePlatform = SourcePlatform.LINKEDIN,
    status: JobStatus = JobStatus.CV_READY,
    pdf_path: Path | None = None,
    raw_jd: str = "Descrição da vaga Python FastAPI.",
) -> JobPosting:
    job = JobPosting(
        id=compute_job_id(url),
        canonical_url=url,
        source_platform=platform,
        title=title,
        company=company,
        raw_jd=raw_jd,
        status=status,
        match_score=82.5 if status != JobStatus.NEW else None,
        ats_score=88.0 if status == JobStatus.CV_READY else None,
        pdf_path=pdf_path,
    )
    repo.insert_job(job)
    return job


class TestLocalServerAPI(unittest.TestCase):
    def test_cli_serve_parser_defaults_and_flags(self) -> None:
        args = build_parser().parse_args(["serve", "--host", "0.0.0.0", "--port", "8799"])
        self.assertEqual(args.command, "serve")
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 8799)

    def test_jobs_summary_filter_status_and_pdf_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            valid_pdf = settings.RESUMES_DIR / "cv_ok.pdf"
            valid_pdf.write_bytes(b"%PDF-1.4\n%ok\n")
            outside_pdf = tmp_path / "secret.pdf"
            outside_pdf.write_bytes(b"%PDF-1.4\n%secret\n")

            with JobRepository(settings.DB_PATH) as repo:
                j1 = _seed_job(
                    repo,
                    "https://www.linkedin.com/jobs/view/101/",
                    title="Python Dev",
                    company="Alpha",
                    status=JobStatus.CV_READY,
                    pdf_path=valid_pdf,
                )
                j2 = _seed_job(
                    repo,
                    "https://www.gupy.io/jobs/202/",
                    title="Java Dev",
                    company="Beta",
                    platform=SourcePlatform.GUPY,
                    status=JobStatus.HITL_PENDING,
                    pdf_path=outside_pdf,
                )

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["status"], "ok")

                summary = client.get("/api/summary")
                self.assertEqual(summary.status_code, 200)
                self.assertEqual(summary.json()["total_jobs"], 2)
                self.assertEqual(summary.json()["counts"]["HITL_PENDING"], 1)

                filtered = client.get("/api/jobs", params={"status": "HITL_PENDING", "q": "Beta"})
                self.assertEqual(filtered.status_code, 200)
                self.assertEqual(filtered.json()["total"], 1)
                self.assertEqual(filtered.json()["items"][0]["id"], j2.id)

                detail = client.get(f"/api/jobs/{j1.id}")
                self.assertEqual(detail.status_code, 200)
                self.assertIn("raw_jd", detail.json())

                pdf_ok = client.get(f"/api/jobs/{j1.id}/pdf")
                self.assertEqual(pdf_ok.status_code, 200)
                self.assertEqual(pdf_ok.headers["content-type"], "application/pdf")
                self.assertEqual(pdf_ok.content, b"%PDF-1.4\n%ok\n")
                self.assertIn("no-store", pdf_ok.headers.get("cache-control", ""))
                self.assertIn("no-cache", pdf_ok.headers.get("cache-control", ""))
                self.assertIn("must-revalidate", pdf_ok.headers.get("cache-control", ""))
                self.assertIn("max-age=0", pdf_ok.headers.get("cache-control", ""))
                self.assertEqual(pdf_ok.headers.get("pragma"), "no-cache")
                self.assertEqual(pdf_ok.headers.get("expires"), "0")

                # Sobrescrever o PDF no disco deve devolver imediatamente os bytes novos
                updated_pdf_bytes = b"%PDF-1.4\n%regenerated-cv-v2\n"
                valid_pdf.write_bytes(updated_pdf_bytes)
                pdf_regenerated = client.get(f"/api/jobs/{j1.id}/pdf", params={"v": "2026-12-19T01:00:00Z"})
                self.assertEqual(pdf_regenerated.status_code, 200)
                self.assertEqual(pdf_regenerated.content, updated_pdf_bytes)
                self.assertIn("no-store", pdf_regenerated.headers.get("cache-control", ""))

                pdf_blocked = client.get(f"/api/jobs/{j2.id}/pdf")
                self.assertEqual(pdf_blocked.status_code, 404)

                upd = client.post(
                    f"/api/jobs/{j2.id}/status",
                    json={"status": "APPLIED", "notes": "Enviada manualmente"},
                )
                self.assertEqual(upd.status_code, 200)
                self.assertEqual(upd.json()["job"]["status"], "APPLIED")

    def test_profile_settings_accounts_and_sessions_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_file = tmp_path / ".env"
            env_file.write_text(
                "OPENROUTER_API_KEY=sk-or-secret-abcdef123456\n"
                "BROWSER_AGENT_MODEL=google/gemma-4-31b-it\n"
                f"CHROMIUM_USER_DATA_DIR={tmp_path / 'chromium-profile'}\n"
                "TRIAGE_MIN_SCORE=65.0\n",
                encoding="utf-8",
            )
            settings = _make_settings(tmp_path)
            settings.GMAIL_CREDENTIALS_PATH.write_text("{}", encoding="utf-8")

            session_dir = settings.SESSION_LOGS_DIR / "20261212_010000_triage_123"
            pages_dir = session_dir / "pages"
            pages_dir.mkdir(parents=True)
            (session_dir / "session.jsonl").write_text(
                json.dumps({"level": "INFO", "event": "sessão iniciada"}) + "\n",
                encoding="utf-8",
            )
            (pages_dir / "sample_transcript.json").write_text(
                json.dumps({"ok": True}),
                encoding="utf-8",
            )

            app = create_app(settings_provider=lambda: settings)
            app.state.env_path = env_file
            with TestClient(app) as client:
                # Perfil inválido -> 422; válido -> 200
                bad_prof = client.put("/api/config/profile", json={"schema_version": 2})
                self.assertEqual(bad_prof.status_code, 422)

                good_prof = client.put("/api/config/profile", json=_minimal_profile_payload())
                self.assertEqual(good_prof.status_code, 200)
                self.assertEqual(
                    client.get("/api/config/profile").json()["personal"]["full_name"],
                    "Pessoa Teste",
                )

                # Settings mascara chave OpenRouter e atualiza .env
                pub = client.get("/api/config/settings").json()
                self.assertTrue(pub["has_openrouter_key"])
                self.assertNotIn("abcdef123456", pub["openrouter_api_key_masked"])

                patched = client.patch(
                    "/api/config/settings",
                    json={"TRIAGE_MIN_SCORE": 72.5, "HEADLESS": True},
                )
                self.assertEqual(patched.status_code, 200)
                self.assertEqual(patched.json()["TRIAGE_MIN_SCORE"], 72.5)
                self.assertIn("TRIAGE_MIN_SCORE=72.5", env_file.read_text(encoding="utf-8"))

                # Accounts & sessions
                accounts = client.get("/api/accounts/status").json()
                self.assertTrue(accounts["gmail"]["credentials_present"])
                self.assertFalse(accounts["gmail"]["token_present"])
                self.assertTrue(accounts["profile"]["valid"])

                sessions = client.get("/api/sessions").json()["items"]
                self.assertEqual(len(sessions), 1)
                self.assertEqual(sessions[0]["session_id"], "20261212_010000_triage_123")

                detail = client.get("/api/sessions/20261212_010000_triage_123").json()
                self.assertEqual(detail["entries"][0]["event"], "sessão iniciada")
                self.assertEqual(detail["artifacts"], ["sample_transcript.json"])

                art = client.get(
                    "/api/sessions/20261212_010000_triage_123/artifacts/sample_transcript.json"
                )
                self.assertEqual(art.status_code, 200)
                self.assertEqual(art.json(), {"ok": True})

                bad_sess = client.get("/api/sessions/..%2F..%2Fetc")
                self.assertIn(bad_sess.status_code, (400, 404))

    def test_pipeline_run_websocket_streaming_and_hitl_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            with JobRepository(settings.DB_PATH) as repo:
                job = _seed_job(
                    repo,
                    "https://www.linkedin.com/jobs/view/999/",
                    title="Fullstack Engineer",
                    company="Delta",
                    status=JobStatus.CV_READY,
                )

            async def fake_apply(**kwargs):
                repo_arg: JobRepository = kwargs["repository"]
                logging.getLogger("job_agent.test").info("preenchendo formulário")
                repo_arg.mark_hitl_pending(
                    job.id,
                    "Revisão final antes do envio",
                    job.canonical_url,
                )

                class _Rep:
                    def as_dict(self):
                        return {"jobs_ready": 1, "hitl_pending": 1, "applied": 0}

                return _Rep()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.apply_for_ready_jobs", new=AsyncMock(side_effect=fake_apply)),
                TestClient(app) as client,
                client.websocket_connect("/ws/events") as ws,
            ):
                hello = ws.receive_json()
                self.assertEqual(hello["type"], "hello")

                ws.send_text("ping")
                pong = ws.receive_json()
                self.assertEqual(pong["type"], "pong")

                resp = client.post("/api/pipeline/run", json={"step": "apply", "max_jobs": 1})
                self.assertEqual(resp.status_code, 202)
                task_id = resp.json()["task_id"]

                collected: list[dict[str, object]] = []
                for _ in range(20):
                    msg = ws.receive_json()
                    collected.append(msg)
                    if msg["type"] == "task_finished":
                        break

                types = [m["type"] for m in collected]
                self.assertIn("task_started", types)
                self.assertIn("log", types)
                self.assertIn("hitl_pending", types)
                self.assertIn("task_finished", types)

                hitl_evt = next(m for m in collected if m["type"] == "hitl_pending")
                self.assertEqual(hitl_evt["payload"]["job_id"], job.id)
                self.assertEqual(hitl_evt["payload"]["hitl_reason"], "Revisão final antes do envio")

                status_resp = client.get("/api/pipeline/status").json()
                self.assertFalse(status_resp["running"])
                self.assertEqual(status_resp["recent"][0]["task_id"], task_id)
                self.assertEqual(status_resp["recent"][0]["status"], "completed")

    def test_pipeline_conflict_and_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)

            async def slow_triage(**_kwargs):
                await asyncio.sleep(5.0)

                class _Rep:
                    def as_dict(self):
                        return {}

                return _Rep()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.triage_fetched_jobs", new=AsyncMock(side_effect=slow_triage)),
                TestClient(app) as client,
            ):
                r1 = client.post("/api/pipeline/run", json={"step": "triage"})
                self.assertEqual(r1.status_code, 202)

                r2 = client.post("/api/pipeline/run", json={"step": "ingest"})
                self.assertEqual(r2.status_code, 409)

                cancel = client.post("/api/pipeline/cancel")
                self.assertEqual(cancel.status_code, 200)
                self.assertTrue(cancel.json()["cancelled"])

    def test_update_job_status_rejects_cv_ready_without_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
            valid_pdf = settings.RESUMES_DIR / "valid.pdf"
            valid_pdf.write_bytes(b"%PDF-1.4\n%ok\n")

            with JobRepository(settings.DB_PATH) as repo:
                no_pdf_job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/no-pdf",
                    source_platform=SourcePlatform.GLASSDOOR,
                    title="Dev Full Stack",
                    company="Jobbol",
                    status=JobStatus.HITL_PENDING,
                    hitl_reason="Possível clone cross-city",
                    hitl_url="https://www.glassdoor.com.br/job-listing/no-pdf",
                )
                with_pdf_job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/999000",
                    source_platform=SourcePlatform.LINKEDIN,
                    title="Backend Engineer",
                    company="Acme",
                    status=JobStatus.HITL_PENDING,
                    pdf_path=str(valid_pdf),
                )
                repo.insert_job(no_pdf_job)
                repo.insert_job(with_pdf_job)

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                blocked = client.post(
                    f"/api/jobs/{no_pdf_job.id}/status",
                    json={"status": "CV_READY"},
                )
                self.assertEqual(blocked.status_code, 400)
                self.assertIn("TRIAGED_IN", blocked.json()["error"])
                self.assertIn("build-cv", blocked.json()["error"])

                # Mover para TRIAGED_IN (para gerar PDF via build-cv) continua permitido e limpa HITL
                triaged = client.post(
                    f"/api/jobs/{no_pdf_job.id}/status",
                    json={"status": "TRIAGED_IN"},
                )
                self.assertEqual(triaged.status_code, 200)
                self.assertEqual(triaged.json()["job"]["status"], "TRIAGED_IN")
                self.assertIsNone(triaged.json()["job"]["hitl_reason"])
                self.assertIsNone(triaged.json()["job"]["hitl_url"])

                # Com PDF existente no disco, mover para CV_READY funciona normalmente
                allowed = client.post(
                    f"/api/jobs/{with_pdf_job.id}/status",
                    json={"status": "CV_READY"},
                )
                self.assertEqual(allowed.status_code, 200)
                self.assertEqual(allowed.json()["job"]["status"], "CV_READY")

    def test_pipeline_run_multi_step_sequence_and_merged_params(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            calls: list[tuple[str, dict[str, object]]] = []

            async def fake_ingest(**kwargs):
                calls.append(("ingest", {k: v for k, v in kwargs.items() if k not in ("settings", "repository")}))

                class _Rep:
                    def as_dict(self):
                        return {"emails_processed": 3, "jobs_inserted": 2}

                return _Rep()

            async def fake_fetch(**kwargs):
                calls.append(("fetch-jd", {k: v for k, v in kwargs.items() if k not in ("settings", "repository")}))

                class _Rep:
                    aborted_by_auth_block = False
                    auth_block_reason = None

                    def as_dict(self):
                        return {"jobs_fetched": 2}

                return _Rep()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.ingest_job_alerts", new=AsyncMock(side_effect=fake_ingest)),
                patch("src.server.runner.fetch_pending_jds", new=AsyncMock(side_effect=fake_fetch)),
                TestClient(app) as client,
                client.websocket_connect("/ws/events") as ws,
            ):
                ws.receive_json()  # hello
                resp = client.post(
                    "/api/pipeline/run",
                    json={
                        "steps": ["ingest", "fetch-jd"],
                        "max_emails": 12,
                        "mark_as_read": False,
                        "max_jobs": 5,
                        "headless": False,
                    },
                )
                self.assertEqual(resp.status_code, 202)
                body = resp.json()
                self.assertEqual(body["step"], "ingest → fetch-jd")
                self.assertEqual(body["steps"], ["ingest", "fetch-jd"])

                for _ in range(25):
                    msg = ws.receive_json()
                    if msg["type"] == "task_finished":
                        self.assertEqual(
                            msg["payload"]["report"],
                            {
                                "ingest": {"emails_processed": 3, "jobs_inserted": 2},
                                "fetch_jd": {"jobs_fetched": 2},
                            },
                        )
                        break
                else:
                    self.fail("task_finished não recebido para sequência")

            self.assertEqual(
                calls,
                [
                    ("ingest", {"max_emails": 12, "mark_as_read": False}),
                    ("fetch-jd", {"max_jobs": 5, "headless": False, "job_id": None}),
                ],
            )

    def test_pipeline_run_job_id_validation_and_forwarding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            with JobRepository(settings.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/777888",
                    source_platform=SourcePlatform.LINKEDIN,
                    title="Python Engineer",
                    company="Acme",
                    status=JobStatus.NEW,
                )
                repo.insert_job(job)

            seen_calls: list[tuple[str, str | None]] = []

            async def fake_fetch(**kwargs):
                seen_calls.append(("fetch-jd", kwargs.get("job_id")))

                class _Rep:
                    aborted_by_auth_block = False
                    auth_block_reason = None

                    def as_dict(self):
                        return {"jobs_fetched": 1}

                return _Rep()

            async def fake_triage(**kwargs):
                seen_calls.append(("triage", kwargs.get("job_id")))

                class _Rep:
                    def as_dict(self):
                        return {"jobs_approved": 1}

                return _Rep()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.fetch_pending_jds", new=AsyncMock(side_effect=fake_fetch)),
                patch("src.server.runner.triage_fetched_jobs", new=AsyncMock(side_effect=fake_triage)),
                TestClient(app) as client,
                client.websocket_connect("/ws/events") as ws,
            ):
                ws.receive_json()  # hello

                # Rejects non-existent job_id with HTTP 400
                missing = client.post(
                    "/api/pipeline/run",
                    json={"step": "apply", "job_id": "nonexistent-id"},
                )
                self.assertEqual(missing.status_code, 400)
                self.assertIn("Vaga não encontrada", missing.json()["error"])

                # Rejects job_id on ingest (or sequence containing ingest) with HTTP 400
                bad_step = client.post(
                    "/api/pipeline/run",
                    json={"steps": ["ingest", "fetch-jd"], "job_id": job.id},
                )
                self.assertEqual(bad_step.status_code, 400)
                self.assertIn("ingest", bad_step.json()["error"])

                # Accepts existing job_id on fetch-jd -> triage sequence and forwards it to both stages
                ok = client.post(
                    "/api/pipeline/run",
                    json={"steps": ["fetch-jd", "triage"], "job_id": job.id},
                )
                self.assertEqual(ok.status_code, 202)
                for _ in range(25):
                    msg = ws.receive_json()
                    if msg["type"] == "task_finished":
                        break
                else:
                    self.fail("task_finished não recebido para sequência com job_id")

            self.assertEqual(seen_calls, [("fetch-jd", job.id), ("triage", job.id)])


if __name__ == "__main__":
    unittest.main()
