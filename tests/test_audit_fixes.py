from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from src.agent.applicator import build_application_prompt
from src.config import (
    DEFAULT_TITLE_EXCLUDE_PATTERNS,
    DEFAULT_TITLE_INCLUDE_PATTERNS,
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    matches_included_title,
)
from src.db import JobRepository
from src.ingestion.link_resolver import extract_links, should_discard_url
from src.resume.matcher_bridge import sanitize_headline_title
from src.scraper.jd_extractor import _clean_title_and_company
from src.server.app import create_app
from src.triage.classifier import check_hard_disqualifiers
from starlette.testclient import TestClient


class TestAuditFixes(unittest.TestCase):
    def test_sanitize_headline_strips_remote_work_and_company(self) -> None:
        self.assertEqual(
            sanitize_headline_title("Python Developer - Remote Work", company="Contabilizei"),
            "Python Developer",
        )
        self.assertEqual(
            sanitize_headline_title(
                "Engenheiro de Software Go Júnior - Remote Work", company="Agnes"
            ),
            "Engenheiro de Software Go Júnior",
        )
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor de Software - Python - Trabalho remoto"),
            "Desenvolvedor de Software - Python",
        )
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor (a) | Mendelics", company="Mendelics"),
            "Desenvolvedor (a)",
        )
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor Python Júnior | Citz", company=None),
            "Desenvolvedor Python Júnior",
        )
        # Mantém sufixo técnico legítimo após pipe
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor Full Stack | Python", company=None),
            "Desenvolvedor Full Stack - Python",
        )

    def test_jd_extractor_cleans_title_and_promotes_pipe_company(self) -> None:
        title, company = _clean_title_and_company("Desenvolvedor Python Júnior | Citz", None)
        self.assertEqual(title, "Desenvolvedor Python Júnior")
        self.assertEqual(company, "Citz")

        title2, company2 = _clean_title_and_company(
            "Engenheiro de Software Go Júnior - Remote Work", "Agnes 4,5"
        )
        self.assertEqual(title2, "Engenheiro de Software Go Júnior")
        self.assertEqual(company2, "Agnes")

        title3, company3 = _clean_title_and_company("Desenvolvedor (a) | Mendelics", "Mendelics")
        self.assertEqual(title3, "Desenvolvedor (a)")
        self.assertEqual(company3, "Mendelics")

    def test_link_resolver_discards_non_job_urls(self) -> None:
        junk_urls = [
            "https://apps.microsoft.com/detail/9wzdncrfj4q7?cid=linkedin_email_upsell",
            "https://www.mercadopago.com.br/payments/192708098808/ticket",
            "https://www.pulses.com.br/app/experience?u=123",
            "https://cts.indeed.com/v3/H4sIAAAAAAAA_test",
            "https://apply.indeed.com/indeedapply/confirmemail/contactus?iaUid=1",
            "http://br.indeed.com/cmp/Jota/reviews?campaignid=IAconfirm",
            "https://www.indeed.com",
        ]
        for url in junk_urls:
            self.assertTrue(should_discard_url(url), f"Deveria descartar: {url}")

        self.assertFalse(should_discard_url("https://br.indeed.com/viewjob?jk=abc123"))

    def test_applicator_prompt_has_target_disabled_fast_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4")
            url = "https://example.com/jobs/42"
            job = JobPosting(
                id=hashlib.sha256(url.encode("utf-8")).hexdigest(),
                canonical_url=url,
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev Python",
                company="Acme",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            profile = CandidateProfile(
                personal={
                    "full_name": "Teste",
                    "email": "t@example.com",
                    "phone": "+5579999999999",
                    "city": "Itabaiana",
                    "state": "SE",
                    "zip_code": "49500-000",
                },
                links={"linkedin": "https://linkedin.com/in/teste"},
                summary="Dev Python",
                tech_stack={
                    "primary_role": "Backend Python",
                    "seniority": "junior",
                    "total_years_of_experience": 1,
                },
                salary={"minimum": 2500, "target": 3500},
                location={"current_location": "Itabaiana, SE, Brasil", "work_models": ["remote"]},
            )
            from src.agent.applicator import _ULTRAFAST_SYSTEM_EXTENSION

            prompt = build_application_prompt(job, profile)
            combined = f"{_ULTRAFAST_SYSTEM_EXTENSION}\n\n{prompt}"
            self.assertIn("Target disabled", combined)
            self.assertIn("Target detached", combined)

    def test_title_include_patterns_and_ingest_anchor_filtering(self) -> None:
        self.assertTrue(matches_included_title("Desenvolvedor Python Júnior"))
        self.assertTrue(matches_included_title("Analista de Vibe Coding"))
        self.assertTrue(matches_included_title("Graduate Engineer"))
        self.assertTrue(matches_included_title("Cientista de Dados Júnior"))
        self.assertTrue(matches_included_title("Cientista da Computação"))
        self.assertTrue(matches_included_title("Data Scientist"))
        self.assertTrue(matches_included_title("Go Júnior"))
        self.assertTrue(matches_included_title("Go Lang Pleno"))
        self.assertTrue(matches_included_title("Vendedor", patterns=[]))  # vazio = desativado

        self.assertFalse(matches_included_title("Vendedor"))
        self.assertFalse(matches_included_title("Vendedor - Goiânia/GO"))
        self.assertFalse(matches_included_title("VENDEDOR INBOUND B2B (Ycloud)"))
        self.assertFalse(matches_included_title("Representante de Negócios com Carro"))
        self.assertFalse(matches_included_title("Auxiliar Eletromecânico(a) - Medianeira"))

        html = """
        <a href="https://www.linkedin.com/jobs/view/1111111111">Desenvolvedor Python Júnior</a>
        <a href="https://www.linkedin.com/jobs/view/2222222222">Vendedor</a>
        <a href="https://www.linkedin.com/jobs/view/3333333333">Engenheiro de Software Sênior</a>
        <a href="https://www.linkedin.com/jobs/view/4444444444">Ver vaga</a>
        """
        links = extract_links(
            html,
            include_patterns=DEFAULT_TITLE_INCLUDE_PATTERNS,
            exclude_patterns=DEFAULT_TITLE_EXCLUDE_PATTERNS,
        )
        urls = [link.url for link in links]
        self.assertIn("https://www.linkedin.com/jobs/view/1111111111", urls)
        self.assertIn("https://www.linkedin.com/jobs/view/4444444444", urls)  # CTA genérico mantido
        self.assertNotIn("https://www.linkedin.com/jobs/view/2222222222", urls)  # fora de TI
        self.assertNotIn("https://www.linkedin.com/jobs/view/3333333333", urls)  # Sênior excluído

        profile = CandidateProfile(
            personal={
                "full_name": "Teste",
                "email": "t@example.com",
                "phone": "+5579999999999",
                "city": "Itabaiana",
                "state": "SE",
                "zip_code": "49500-000",
            },
            links={"linkedin": "https://linkedin.com/in/teste"},
            summary="Dev Python",
            tech_stack={
                "primary_role": "Backend Python",
                "seniority": "junior",
                "total_years_of_experience": 1,
            },
            salary={"minimum": 2500, "target": 3500},
            location={"current_location": "Itabaiana, SE, Brasil", "work_models": ["remote"]},
        )
        reason = check_hard_disqualifiers(
            "Vendedor",
            profile,
            include_patterns=DEFAULT_TITLE_INCLUDE_PATTERNS,
        )
        self.assertIsNotNone(reason)
        self.assertIn("TITLE_INCLUDE_PATTERNS", reason or "")

    def test_patch_job_title_and_company_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            url = "https://www.linkedin.com/jobs/view/9999999999"
            job = JobPosting(
                canonical_url=url,
                source_platform=SourcePlatform.LINKEDIN,
                title="Desenvolvedor Python Júnior | Citz",
                company=None,
                status=JobStatus.TRIAGED_IN,
            )
            with JobRepository(db_path) as repo:
                repo.insert_job(job)

            settings = Settings(DB_PATH=db_path)
            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                resp = client.patch(
                    f"/api/jobs/{job.id}",
                    json={"title": "Desenvolvedor Python Júnior", "company": "Citz"},
                )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertTrue(body["updated"])
                self.assertEqual(body["job"]["title"], "Desenvolvedor Python Júnior")
                self.assertEqual(body["job"]["company"], "Citz")

                bad = client.patch(f"/api/jobs/{job.id}", json={"title": "   "})
                self.assertEqual(bad.status_code, 400)

                missing = client.patch("/api/jobs/nao-existe", json={"title": "Dev"})
                self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
