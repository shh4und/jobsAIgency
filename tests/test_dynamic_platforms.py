"""Testes para F5 — plataformas dinâmicas, backfill SQLite e API."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from src.config import (
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    format_platform_label,
)
from src.db import JobRepository
from src.ingestion.link_resolver import LinkResolver, detect_platform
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


class DetectPlatformLayersTests(unittest.TestCase):
    def test_layer1_core_and_ats_playbooks(self) -> None:
        self.assertEqual(
            detect_platform("https://www.linkedin.com/jobs/view/123456"),
            SourcePlatform.LINKEDIN,
        )
        self.assertEqual(
            detect_platform("https://www.glassdoor.com.br/job-listing/backend?jl=999"),
            SourcePlatform.GLASSDOOR,
        )
        self.assertEqual(
            detect_platform("https://smartapply.indeed.com/beta/indeedapply/form"),
            SourcePlatform.INDEED,
        )
        self.assertEqual(
            detect_platform("https://empresa.gupy.io/jobs/123"),
            SourcePlatform.GUPY,
        )
        self.assertEqual(
            detect_platform("https://www.nerdin.com.br/vaga/123"),
            SourcePlatform.NERDIN,
        )
        self.assertEqual(
            detect_platform("https://job-boards.greenhouse.io/acme/jobs/123"),
            "greenhouse",
        )
        self.assertEqual(
            detect_platform("https://careers.acme.com/openings?gh_jid=987654"),
            "greenhouse",
        )
        self.assertEqual(
            detect_platform("https://apply.workable.com/tuxcare/j/6E1AD13F1F"),
            "workable",
        )
        self.assertEqual(
            detect_platform("https://jobs.ashbyhq.com/linear/abc"),
            "ashby",
        )

    def test_layer2_curated_real_world_platforms(self) -> None:
        cases = [
            ("https://www.catho.com.br/vagas/desenvolvedor/39124389", "catho"),
            ("https://www.infojobs.com.br/vacancydetail.aspx?iv=12104010", "infojobs"),
            ("https://www.geekhunter.com/pt/ntt-data/jobs/backend-1", "geekhunter"),
            ("https://carreira.inhire.com.br/carreiras/lwsa", "inhire"),
            ("https://www.workatastartup.com/companies/mixrank", "workatastartup"),
            ("https://www.pandape.com/pt-br", "pandape"),
            ("https://empresa.pandape.infojobs.com.br/Detail/123", "pandape"),
            ("https://www.jobbol.com.br/vaga/247029-desenvolvedor", "jobbol"),
            ("https://jobs.lever.co/nubank/123", "lever"),
            ("https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/123", "workday"),
            ("https://vagas.solides.com.br/vaga/999", "solides"),
            ("https://www.vagas.com.br/vagas/v123/backend", "vagas"),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                self.assertEqual(detect_platform(url), expected)

    def test_layer3_domain_extraction_and_other_fallback(self) -> None:
        self.assertEqual(
            detect_platform("https://jobs.acme.com.br/vagas/backend"),
            "acme",
        )
        self.assertEqual(
            detect_platform("https://careers.stripe.com/listing/123"),
            "stripe",
        )
        self.assertEqual(
            detect_platform("https://portal.novatech.co.uk/roles/dev"),
            "novatech",
        )
        # IPs, localhost e URLs sem host válido continuam como 'other'
        self.assertEqual(
            detect_platform("http://127.0.0.1:8080/jobs/1"),
            SourcePlatform.OTHER,
        )
        self.assertEqual(
            detect_platform("http://localhost:3000/jobs/1"),
            SourcePlatform.OTHER,
        )
        self.assertEqual(detect_platform("not-a-url"), SourcePlatform.OTHER)

    def test_format_platform_label_known_and_fallback(self) -> None:
        self.assertEqual(format_platform_label("workatastartup"), "Work at a Startup")
        self.assertEqual(format_platform_label("pandape"), "Pandapé")
        self.assertEqual(format_platform_label("solides"), "Sólides")
        self.assertEqual(format_platform_label("acme_tech"), "Acme Tech")

    def test_try_local_does_not_bypass_redirects_for_non_core_domains(self) -> None:
        resolver = LinkResolver(skip_network_for_known_jobs=True)
        # Domínio arbitrário que pode ser redirecionador não deve usar atalho local
        self.assertIsNone(
            resolver._try_local("https://click.mailtracker.com/r/abc123")
        )
        # LinkedIn com /jobs/view/<id> continua usando atalho local
        local = resolver._try_local("https://www.linkedin.com/jobs/view/123456789")
        self.assertIsNotNone(local)
        assert local is not None
        self.assertEqual(local.platform, SourcePlatform.LINKEDIN)


class PlatformBackfillAndApiTests(unittest.TestCase):
    def test_backfill_updates_other_rows_and_exposes_dynamic_platforms_in_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            j_workable = JobPosting(
                canonical_url="https://apply.workable.com/tuxcare/j/6E1AD13F1F",
                source_platform=SourcePlatform.OTHER,
                title="Backend Engineer",
                company="TuxCare",
                status=JobStatus.JD_FETCHED,
            )
            j_catho = JobPosting(
                canonical_url="https://www.catho.com.br/vagas/desenvolvedor/39124389",
                source_platform=SourcePlatform.OTHER,
                title="Dev Python",
                company="Catho Client",
                status=JobStatus.NEW,
            )
            j_local = JobPosting(
                canonical_url="http://127.0.0.1:9999/jobs/mock",
                source_platform=SourcePlatform.OTHER,
                title="Mock Job",
                company="Local",
                status=JobStatus.NEW,
            )

            # Insere inicialmente como 'other' diretamente no SQLite para simular banco legado
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_workable, j_catho, j_local])
            conn = sqlite3.connect(cfg.DB_PATH)
            conn.execute("UPDATE jobs SET source_platform = 'other'")
            conn.commit()
            conn.close()

            # Ao reabrir o JobRepository, backfill automático deve atualizar workable e catho
            with JobRepository(cfg.DB_PATH) as repo:
                r_workable = repo.get_job(j_workable.id)
                r_catho = repo.get_job(j_catho.id)
                r_local = repo.get_job(j_local.id)
                assert r_workable is not None and r_catho is not None and r_local is not None
                self.assertEqual(r_workable.source_platform, "workable")
                self.assertEqual(r_catho.source_platform, "catho")
                self.assertEqual(r_local.source_platform, "other")

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                summary = client.get("/api/summary").json()
                platform_map = {p["id"]: p for p in summary["platforms"]}
                self.assertEqual(platform_map["workable"]["label"], "Workable")
                self.assertEqual(platform_map["workable"]["count"], 1)
                self.assertEqual(platform_map["catho"]["label"], "Catho")
                self.assertEqual(platform_map["other"]["label"], "Outro")

                platforms_res = client.get("/api/platforms")
                self.assertEqual(platforms_res.status_code, 200)
                self.assertEqual(len(platforms_res.json()["items"]), 3)

                filtered = client.get("/api/jobs", params={"platform": "workable"})
                self.assertEqual(filtered.status_code, 200)
                items = filtered.json()["items"]
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["id"], j_workable.id)
                self.assertEqual(items[0]["source_platform"], "workable")


if __name__ == "__main__":
    unittest.main()
