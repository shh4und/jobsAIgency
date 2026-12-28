"""Testes de API para F10 — adição manual de vaga (Link e Link + Descrição)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from starlette.testclient import TestClient

from src.config import Settings
from src.db import JobRepository
from src.server.app import create_app
from src.server.runner import PipelineConflictError, TaskRunState


def _make_settings(tmp: Path) -> Settings:
    data_dir = tmp / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        OPENROUTER_API_KEY="sk-or-test",
        CHROMIUM_USER_DATA_DIR=tmp / "chromium",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        BASE_CV_PATH=data_dir / "base_cv.md",
        RESUMES_DIR=data_dir / "resumes",
        SESSION_LOGS_ENABLED=False,
    )


class ManualJobCreationApiTests(unittest.TestCase):
    def test_create_by_link_only_canonicalizes_and_detects_dynamic_platform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                res = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://apply.workable.com/acme-labs/j/ABC123/?utm_source=email&ref=abc",
                        "title": "Engenheiro de Software Backend",
                        "company": "Acme Labs",
                        "expires_at": "2027-01-15",
                    },
                )
                self.assertEqual(res.status_code, 201)
                body = res.json()
                self.assertTrue(body["created"])
                self.assertFalse(body["overwritten"])
                job = body["job"]
                self.assertEqual(job["canonical_url"], "https://apply.workable.com/acme-labs/j/ABC123")
                self.assertEqual(job["source_platform"], "workable")
                self.assertEqual(job["status"], "NEW")
                self.assertEqual(job["title"], "Engenheiro de Software Backend")
                self.assertEqual(job["company"], "Acme Labs")
                self.assertEqual(job["expires_at"], "2027-01-15")

                with JobRepository(cfg.DB_PATH) as repo:
                    persisted = repo.get_job(job["id"])
                    self.assertIsNotNone(persisted)
                    assert persisted is not None
                    self.assertEqual(persisted.source_platform, "workable")

    def test_create_with_jd_defaults_to_jd_fetched_and_supports_triaged_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                res1 = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/99112233/?trk=foo",
                        "raw_jd": "Buscamos dev Python/FastAPI sênior 100% remoto.",
                    },
                )
                self.assertEqual(res1.status_code, 201)
                job1 = res1.json()["job"]
                self.assertEqual(job1["status"], "JD_FETCHED")
                self.assertEqual(job1["source_platform"], "linkedin")
                self.assertEqual(job1["canonical_url"], "https://www.linkedin.com/jobs/view/99112233")
                self.assertIn("FastAPI", job1["raw_jd"])

                res2 = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://empresa.gupy.io/jobs/777888",
                        "raw_jd": "Atuação com Python, SQL e Docker em time de dados.",
                        "title": "Pessoa Desenvolvedora Python",
                        "company": "Empresa Exemplo",
                        "initial_status": "TRIAGED_IN",
                    },
                )
                self.assertEqual(res2.status_code, 201)
                job2 = res2.json()["job"]
                self.assertEqual(job2["status"], "TRIAGED_IN")
                self.assertEqual(job2["source_platform"], "gupy")
                self.assertEqual(job2["title"], "Pessoa Desenvolvedora Python")

    def test_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                # URL inválida
                r = client.post("/api/jobs", json={"url": "not-a-url"})
                self.assertEqual(r.status_code, 400)

                # JD_FETCHED sem raw_jd
                r = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/111222",
                        "initial_status": "JD_FETCHED",
                    },
                )
                self.assertEqual(r.status_code, 400)

                # TRIAGED_IN sem title
                r = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/111222",
                        "raw_jd": "Descrição completa da vaga.",
                        "initial_status": "TRIAGED_IN",
                    },
                )
                self.assertEqual(r.status_code, 400)

                # Status fora da allowlist manual
                r = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/111222",
                        "initial_status": "APPLIED",
                    },
                )
                self.assertEqual(r.status_code, 400)

                # Etapa inválida em auto_run_steps
                r = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/111222",
                        "auto_run_steps": ["apply"],
                    },
                )
                self.assertEqual(r.status_code, 400)

                # Data de expiração inválida
                r = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/111222",
                        "expires_at": "31/12/2026",
                    },
                )
                self.assertEqual(r.status_code, 400)

    def test_duplicate_returns_409_and_overwrite_updates_existing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                first = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/445566/?trk=email",
                        "title": "Dev Inicial",
                    },
                )
                self.assertEqual(first.status_code, 201)
                job_id = first.json()["job"]["id"]

                # Mesmo link canônico sem overwrite -> 409 com existing_job
                dup = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/445566?utm_campaign=x",
                        "title": "Dev Atualizado",
                    },
                )
                self.assertEqual(dup.status_code, 409)
                dup_body = dup.json()
                self.assertIn("existing_job", dup_body)
                self.assertEqual(dup_body["existing_job"]["id"], job_id)
                self.assertEqual(dup_body["existing_job"]["title"], "Dev Inicial")

                # Com overwrite_existing=True -> 200 e atualiza JD + status + título
                ow = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://www.linkedin.com/jobs/view/445566",
                        "title": "Dev Atualizado",
                        "company": "Nova Empresa",
                        "raw_jd": "Descrição completa atualizada manualmente.",
                        "initial_status": "TRIAGED_IN",
                        "overwrite_existing": True,
                    },
                )
                self.assertEqual(ow.status_code, 200)
                ow_body = ow.json()
                self.assertFalse(ow_body["created"])
                self.assertTrue(ow_body["overwritten"])
                self.assertEqual(ow_body["job"]["id"], job_id)
                self.assertEqual(ow_body["job"]["status"], "TRIAGED_IN")
                self.assertEqual(ow_body["job"]["title"], "Dev Atualizado")
                self.assertEqual(ow_body["job"]["company"], "Nova Empresa")
                self.assertIn("atualizada manualmente", ow_body["job"]["raw_jd"])

    def test_auto_run_steps_starts_task_or_returns_pipeline_warning_when_busy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            mock_state = TaskRunState(
                task_id="abc123def456",
                step="triage -> build-cv",
                steps=["triage", "build-cv"],
                params={"job_id": "dummy"},
            )
            app.state.runner.start_steps = AsyncMock(return_value=mock_state)

            with TestClient(app) as client:
                res_ok = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://jobs.ashbyhq.com/acme/1234",
                        "raw_jd": "Vaga Fullstack TypeScript e Python.",
                        "auto_run_steps": ["build-cv", "triage"],
                    },
                )
                self.assertEqual(res_ok.status_code, 201)
                body_ok = res_ok.json()
                self.assertEqual(body_ok["task"]["task_id"], "abc123def456")
                self.assertNotIn("pipeline_warning", body_ok)
                # Verifica ordenação canônica das etapas e passagem de job_id
                app.state.runner.start_steps.assert_awaited_once_with(
                    ["triage", "build-cv"],
                    {"job_id": body_ok["job"]["id"]},
                )

                # Pipeline ocupado -> vaga ainda é criada (201) e retorna pipeline_warning
                app.state.runner.start_steps = AsyncMock(
                    side_effect=PipelineConflictError("Já existe uma execução ativa (apply).")
                )
                res_busy = client.post(
                    "/api/jobs",
                    json={
                        "url": "https://jobs.ashbyhq.com/acme/5678",
                        "auto_run_steps": ["fetch-jd"],
                    },
                )
                self.assertEqual(res_busy.status_code, 201)
                body_busy = res_busy.json()
                self.assertTrue(body_busy["created"])
                self.assertIsNone(body_busy["task"])
                self.assertIn("execução ativa", body_busy["pipeline_warning"])


if __name__ == "__main__":
    unittest.main()
