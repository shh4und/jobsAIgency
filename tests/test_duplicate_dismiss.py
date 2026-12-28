"""Testes de banco e API para F2 — dispensar selo 'Possível duplicata'."""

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


class DismissDuplicateApiTests(unittest.TestCase):
    def test_dismiss_in_pair_clears_both_jobs_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            j1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/700001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Desenvolvedor Backend Pleno",
                company="Acme Corp",
                status=JobStatus.CV_READY,
            )
            j2 = JobPosting(
                canonical_url="https://www.glassdoor.com.br/job-listing/700002",
                source_platform=SourcePlatform.GLASSDOOR,
                title="Desenvolvedor Backend Pleno",
                company="Acme Corp",
                status=JobStatus.HITL_PENDING,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j1, j2])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                # Antes: ambas apontam uma para a outra
                before_list = client.get("/api/jobs").json()["items"]
                by_id = {item["id"]: item for item in before_list}
                self.assertEqual(by_id[j1.id]["possible_duplicate_of"]["id"], j2.id)
                self.assertEqual(by_id[j2.id]["possible_duplicate_of"]["id"], j1.id)

                # Dispensa na vaga j1 -> como havia apenas 2, limpa j1 e j2
                res = client.post(f"/api/jobs/{j1.id}/dismiss-duplicate", json={})
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertTrue(body["job"]["duplicate_dismissed"])
                self.assertIsNone(body["job"]["possible_duplicate_of"])
                self.assertCountEqual(body["cleared_job_ids"], [j1.id, j2.id])

                # Persistido ao recarregar GET /api/jobs e GET /api/jobs/{id}
                after_list = client.get("/api/jobs").json()["items"]
                by_id_after = {item["id"]: item for item in after_list}
                self.assertIsNone(by_id_after[j1.id]["possible_duplicate_of"])
                self.assertIsNone(by_id_after[j2.id]["possible_duplicate_of"])
                self.assertTrue(by_id_after[j1.id]["duplicate_dismissed"])
                self.assertFalse(by_id_after[j2.id]["duplicate_dismissed"])

                d1 = client.get(f"/api/jobs/{j1.id}").json()
                d2 = client.get(f"/api/jobs/{j2.id}").json()
                self.assertIsNone(d1["possible_duplicate_of"])
                self.assertIsNone(d2["possible_duplicate_of"])

                # Restaurar (dismissed=false) volta a parear ambas
                restore = client.post(
                    f"/api/jobs/{j1.id}/dismiss-duplicate",
                    json={"dismissed": False},
                )
                self.assertEqual(restore.status_code, 200)
                self.assertEqual(
                    restore.json()["job"]["possible_duplicate_of"]["id"], j2.id
                )

    def test_dismiss_in_trio_keeps_remaining_pair_until_second_dismissed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            j1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/710001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Engenheiro Backend",
                company="Beta Tech",
                status=JobStatus.CV_READY,
            )
            j2 = JobPosting(
                canonical_url="https://www.glassdoor.com.br/job-listing/710002",
                source_platform=SourcePlatform.GLASSDOOR,
                title="Engenheiro Backend",
                company="Beta Tech",
                status=JobStatus.HITL_PENDING,
            )
            j3 = JobPosting(
                canonical_url="https://br.indeed.com/viewjob?jk=710003",
                source_platform=SourcePlatform.INDEED,
                title="Engenheiro Backend",
                company="Beta Tech",
                status=JobStatus.TRIAGED_IN,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j1, j2, j3])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                # Dispensa j1: j2 e j3 ainda formam um par ativo!
                res1 = client.post(f"/api/jobs/{j1.id}/dismiss-duplicate")
                self.assertEqual(res1.status_code, 200)
                self.assertEqual(res1.json()["cleared_job_ids"], [j1.id])

                items = {it["id"]: it for it in client.get("/api/jobs").json()["items"]}
                self.assertIsNone(items[j1.id]["possible_duplicate_of"])
                self.assertEqual(items[j2.id]["possible_duplicate_of"]["id"], j3.id)
                self.assertEqual(items[j3.id]["possible_duplicate_of"]["id"], j2.id)

                # Agora dispensa j2: sobra apenas j3 (< 2), então j3 também perde o selo!
                res2 = client.post(f"/api/jobs/{j2.id}/dismiss-duplicate")
                self.assertEqual(res2.status_code, 200)
                self.assertCountEqual(res2.json()["cleared_job_ids"], [j2.id, j3.id])

                items2 = {it["id"]: it for it in client.get("/api/jobs").json()["items"]}
                self.assertIsNone(items2[j1.id]["possible_duplicate_of"])
                self.assertIsNone(items2[j2.id]["possible_duplicate_of"])
                self.assertIsNone(items2[j3.id]["possible_duplicate_of"])

    def test_dismiss_unknown_job_returns_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with JobRepository(cfg.DB_PATH):
                pass
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                res = client.post("/api/jobs/nonexistent/dismiss-duplicate")
                self.assertEqual(res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
