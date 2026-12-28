"""Testes de API para F4 — seleção múltipla e troca de status em massa."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from src.config import JobPosting, JobStatus, Settings, SourcePlatform
from src.db import JobRepository
from src.server.app import create_app


def _make_settings(tmp: Path) -> Settings:
    data_dir = tmp / "data"
    resumes_dir = data_dir / "resumes"
    resumes_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        OPENROUTER_API_KEY="sk-or-test",
        CHROMIUM_USER_DATA_DIR=tmp / "chromium",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        BASE_CV_PATH=data_dir / "base_cv.md",
        RESUMES_DIR=resumes_dir,
        SESSION_LOGS_ENABLED=False,
    )


class BulkJobStatusApiTests(unittest.TestCase):
    def test_bulk_update_explicit_ids_emits_single_db_updated_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            j1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev 1",
                company="Co A",
                status=JobStatus.JD_FETCHED,
            )
            j2 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3002",
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev 2",
                company="Co B",
                status=JobStatus.JD_FETCHED,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j1, j2])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                before_events = len(app.state.hub.recent_events(250))
                res = client.post(
                    "/api/jobs/bulk-status",
                    json={
                        "status": "TRIAGED_OUT",
                        "job_ids": [j1.id, j2.id],
                        "notes": "Fora do perfil",
                    },
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["status"], "TRIAGED_OUT")
                self.assertEqual(body["requested_count"], 2)
                self.assertEqual(body["updated_count"], 2)
                self.assertEqual(body["failed_count"], 0)
                self.assertCountEqual(body["updated_ids"], [j1.id, j2.id])

                # Verifica emissão de exatamente 1 evento db_updated
                after_events = app.state.hub.recent_events(250)
                new_events = after_events[before_events:]
                db_events = [e for e in new_events if e["type"] == "db_updated"]
                self.assertEqual(len(db_events), 1)
                self.assertEqual(db_events[0]["payload"]["action"], "bulk_status")
                self.assertEqual(db_events[0]["payload"]["updated_count"], 2)

                with JobRepository(cfg.DB_PATH) as repo:
                    self.assertEqual(repo.get_job(j1.id).status, JobStatus.TRIAGED_OUT)
                    self.assertEqual(repo.get_job(j2.id).status, JobStatus.TRIAGED_OUT)

    def test_bulk_update_partial_failure_respects_cv_ready_guardrail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            pdf_file = cfg.RESUMES_DIR / "cv.pdf"
            pdf_file.write_bytes(b"%PDF-1.4\n%ok\n")

            j_with_pdf = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3010",
                source_platform=SourcePlatform.LINKEDIN,
                title="Com PDF",
                company="Co A",
                status=JobStatus.HITL_PENDING,
                pdf_path=pdf_file,
            )
            j_no_pdf = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3011",
                source_platform=SourcePlatform.LINKEDIN,
                title="Sem PDF",
                company="Co B",
                status=JobStatus.HITL_PENDING,
                pdf_path=None,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_with_pdf, j_no_pdf])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                res = client.post(
                    "/api/jobs/bulk-status",
                    json={
                        "status": "CV_READY",
                        "job_ids": [j_with_pdf.id, j_no_pdf.id, "nonexistent-id"],
                    },
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["requested_count"], 3)
                self.assertEqual(body["updated_count"], 1)
                self.assertEqual(body["failed_count"], 2)
                self.assertEqual(body["updated_ids"], [j_with_pdf.id])
                failed_by_id = {f["id"]: f for f in body["failed"]}
                self.assertIn("PDF", failed_by_id[j_no_pdf.id]["reason"])
                self.assertIn("não encontrada", failed_by_id["nonexistent-id"]["reason"])

    def test_bulk_update_select_all_matching_with_filters_and_exclude_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            j1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3020",
                source_platform=SourcePlatform.LINKEDIN,
                title="Python Backend",
                company="Acme",
                status=JobStatus.HITL_PENDING,
            )
            j2 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/3021",
                source_platform=SourcePlatform.LINKEDIN,
                title="Python Data",
                company="Beta",
                status=JobStatus.HITL_PENDING,
            )
            j3 = JobPosting(
                canonical_url="https://acme.gupy.io/jobs/3022",
                source_platform=SourcePlatform.GUPY,
                title="Python Platform",
                company="Gamma",
                status=JobStatus.HITL_PENDING,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j1, j2, j3])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                res = client.post(
                    "/api/jobs/bulk-status",
                    json={
                        "status": "EXPIRED",
                        "select_all_matching": True,
                        "filters": {
                            "status": "HITL_PENDING",
                            "platform": "linkedin",
                        },
                        "exclude_ids": [j2.id],
                    },
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["updated_count"], 1)
                self.assertEqual(body["updated_ids"], [j1.id])

                with JobRepository(cfg.DB_PATH) as repo:
                    self.assertEqual(repo.get_job(j1.id).status, JobStatus.EXPIRED)
                    self.assertEqual(repo.get_job(j2.id).status, JobStatus.HITL_PENDING)
                    self.assertEqual(repo.get_job(j3.id).status, JobStatus.HITL_PENDING)

                # Sem nenhuma vaga selecionada -> 400
                r_empty = client.post(
                    "/api/jobs/bulk-status",
                    json={"status": "EXPIRED", "job_ids": []},
                )
                self.assertEqual(r_empty.status_code, 400)


if __name__ == "__main__":
    unittest.main()
