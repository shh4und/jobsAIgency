"""Testes de API para F3 — ordenação com NULLS LAST e filtros avançados (PDF + tags)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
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


class JobsSortingAndFiltersApiTests(unittest.TestCase):
    def test_sorting_allowlist_and_nulls_last_in_both_directions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
            j_low = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/1001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Beta Backend",
                company="Alpha Co",
                status=JobStatus.HITL_PENDING,
                match_score=65.0,
                ats_score=70.0,
                created_at=t0,
                updated_at=t0 + timedelta(hours=3),
            )
            j_high = JobPosting(
                canonical_url="https://acme.gupy.io/jobs/1002",
                source_platform=SourcePlatform.GUPY,
                title="alpha Frontend",
                company="Beta Co",
                status=JobStatus.HITL_PENDING,
                match_score=92.0,
                ats_score=88.0,
                created_at=t0 + timedelta(hours=2),
                updated_at=t0 + timedelta(hours=1),
            )
            j_null = JobPosting(
                canonical_url="https://apply.workable.com/acme/j/1003",
                source_platform="workable",
                title=None,
                company="Gamma Co",
                status=JobStatus.HITL_PENDING,
                match_score=None,
                ats_score=None,
                created_at=t0 + timedelta(hours=1),
                updated_at=t0 + timedelta(hours=2),
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_low, j_high, j_null])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                # match_score DESC -> high, low, null (NULLS LAST)
                r = client.get("/api/jobs?sort_by=match_score&sort_dir=desc")
                self.assertEqual(r.status_code, 200)
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_high.id, j_low.id, j_null.id])

                # match_score ASC -> low, high, null (NULLS LAST)
                r = client.get("/api/jobs?sort_by=match_score&sort_dir=asc")
                self.assertEqual(r.status_code, 200)
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_low.id, j_high.id, j_null.id])

                # ats_score DESC -> high, low, null
                r = client.get("/api/jobs?sort_by=ats_score&sort_dir=desc")
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_high.id, j_low.id, j_null.id])

                # title ASC (case-insensitive, NULLS LAST) -> alpha, Beta, None
                r = client.get("/api/jobs?sort_by=title&sort_dir=asc")
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_high.id, j_low.id, j_null.id])

                # title DESC (NULLS LAST) -> Beta, alpha, None
                r = client.get("/api/jobs?sort_by=title&sort_dir=desc")
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_low.id, j_high.id, j_null.id])

                # source_platform ASC -> gupy, linkedin, workable
                r = client.get("/api/jobs?sort_by=source_platform&sort_dir=asc")
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_high.id, j_low.id, j_null.id])

                # created_at ASC -> j_low (t0), j_null (t0+1h), j_high (t0+2h)
                r = client.get("/api/jobs?sort_by=created_at&sort_dir=asc")
                self.assertEqual([i["id"] for i in r.json()["items"]], [j_low.id, j_null.id, j_high.id])

                # Validação de allowlist -> 400
                self.assertEqual(client.get("/api/jobs?sort_by=drop_table").status_code, 400)
                self.assertEqual(client.get("/api/jobs?sort_dir=sideways").status_code, 400)
                self.assertEqual(client.get("/api/jobs?has_pdf=maybe").status_code, 400)
                self.assertEqual(client.get("/api/jobs?tag=unknown").status_code, 400)

    def test_has_pdf_and_possible_duplicate_filters_with_f2_and_pagination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            real_pdf = cfg.RESUMES_DIR / "valid.pdf"
            real_pdf.write_bytes(b"%PDF-1.4\n%fake\n")
            missing_pdf = cfg.RESUMES_DIR / "missing.pdf"

            j_dup1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/2001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Senior Backend",
                company="Acme",
                status=JobStatus.HITL_PENDING,
                ats_score=85.0,
                pdf_path=real_pdf,
            )
            j_dup2 = JobPosting(
                canonical_url="https://acme.gupy.io/jobs/2002",
                source_platform=SourcePlatform.GUPY,
                title="Senior Backend",
                company="Acme",
                status=JobStatus.HITL_PENDING,
                ats_score=91.0,
                pdf_path=missing_pdf,  # arquivo inexistente -> has_pdf=False
            )
            j_solo = JobPosting(
                canonical_url="https://apply.workable.com/other/j/2003",
                source_platform="workable",
                title="Staff Engineer",
                company="Other Co",
                status=JobStatus.HITL_PENDING,
                ats_score=77.0,
                pdf_path=None,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_dup1, j_dup2, j_solo])

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                # has_pdf=true -> apenas j_dup1 (arquivo real em disco)
                r_pdf = client.get("/api/jobs?status=HITL_PENDING&has_pdf=true")
                self.assertEqual(r_pdf.status_code, 200)
                self.assertEqual(r_pdf.json()["total"], 1)
                self.assertEqual([i["id"] for i in r_pdf.json()["items"]], [j_dup1.id])

                # has_pdf=false -> j_dup2 (stale path) e j_solo (None)
                r_nopdf = client.get("/api/jobs?status=HITL_PENDING&has_pdf=false&sort_by=ats_score&sort_dir=desc")
                self.assertEqual(r_nopdf.status_code, 200)
                self.assertEqual(r_nopdf.json()["total"], 2)
                self.assertEqual([i["id"] for i in r_nopdf.json()["items"]], [j_dup2.id, j_solo.id])

                # tag=possible_duplicate com paginação (limit=1) -> total=2 antes da paginação
                r_dup_p1 = client.get(
                    "/api/jobs?tag=possible_duplicate&sort_by=ats_score&sort_dir=desc&limit=1&offset=0"
                )
                self.assertEqual(r_dup_p1.status_code, 200)
                self.assertEqual(r_dup_p1.json()["total"], 2)
                self.assertEqual([i["id"] for i in r_dup_p1.json()["items"]], [j_dup2.id])

                r_dup_p2 = client.get(
                    "/api/jobs?tag=possible_duplicate&sort_by=ats_score&sort_dir=desc&limit=1&offset=1"
                )
                self.assertEqual(r_dup_p2.json()["total"], 2)
                self.assertEqual([i["id"] for i in r_dup_p2.json()["items"]], [j_dup1.id])

                # Respeita F2: dispensando j_dup1 em par de 2 -> ambos saem de possible_duplicate
                self.assertEqual(
                    client.post(f"/api/jobs/{j_dup1.id}/dismiss-duplicate", json={}).status_code,
                    200,
                )
                r_dup_after = client.get("/api/jobs?tag=possible_duplicate")
                self.assertEqual(r_dup_after.json()["total"], 0)
                self.assertEqual(r_dup_after.json()["items"], [])


if __name__ == "__main__":
    unittest.main()
