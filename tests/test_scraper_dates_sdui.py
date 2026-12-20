"""Testes unitários para LinkedIn SDUI Top Card fallback, extração de datas de vagas e data de e-mail."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from src.config import JobPosting, JobStatus, Settings, SourcePlatform
from src.db import JobRepository
from src.ingestion.gmail_client import (
    GmailClient,
    ingest_job_alerts,
    parse_email_date,
)
from src.ingestion.link_resolver import HtmlResolutionResult, ResolvedLink
from src.scraper.jd_extractor import (
    ExtractedJobPage,
    JDExtractor,
    extract_job_content_from_html,
    extract_job_dates_from_html,
    parse_relative_date_to_iso,
)


def _make_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-or-test-key",
        BROWSER_AGENT_MODEL="google/gemini-2.5-flash",
        CHROMIUM_USER_DATA_DIR=tmp_path / "chrome-profile",
        DATA_DIR=data_dir,
        DB_PATH=data_dir / "jobs.db",
        PROFILE_PATH=data_dir / "perfil.json",
        BASE_CV_PATH=data_dir / "base_cv.md",
        RESUMES_DIR=data_dir / "resumes",
        SCRAPER_MIN_DELAY_SECONDS=0.0,
        SCRAPER_MAX_DELAY_SECONDS=0.0,
    )


class TestLinkedInSDUITopCardFallback(unittest.TestCase):
    def test_sdui_pt_extracts_location_work_mode_and_employment_type_without_ember_classes(self) -> None:
        html = """
        <html>
          <head>
            <title>Desenvolvedor Python Júnior | Empresa SDUI | LinkedIn</title>
          </head>
          <body>
            <header role="banner"><nav>Início Vagas Mensagens</nav></header>
            <main>
              <section>
                <div>
                  <a href="/company/empresa-sdui">Empresa SDUI</a>
                  <h1>Desenvolvedor Python Júnior</h1>
                  <div>
                    <span>São José do Rio Preto, São Paulo, Brasil</span>
                    <span>·</span>
                    <span>há 3 dias</span>
                    <span>·</span>
                    <span>Mais de 100 pessoas clicaram em Candidate-se</span>
                  </div>
                  <div>
                    <span>Presencial</span>
                    <span>Tempo integral</span>
                    <span>Vaga verificada</span>
                  </div>
                  <button>Candidatar-se</button>
                  <button>Salvar</button>
                  <button>Compartilhar</button>
                  <div>Use a IA para avaliar a adequação do seu perfil</div>
                  <div>Veja como você se compara a mais de 100 candidatos</div>
                </div>
                <div>
                  <h2>Pessoas que você pode contatar</h2>
                  <span>Maria Recrutadora</span>
                </div>
                <h2>Sobre a vaga</h2>
                <div data-testid="expandable-text-box">
                  <p>Buscamos pessoa desenvolvedora backend Python para criar APIs REST com FastAPI, PostgreSQL, Docker e testes automatizados.</p>
                </div>
              </section>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title, "Desenvolvedor Python Júnior")
        self.assertEqual(company, "Empresa SDUI")
        self.assertIn("São José do Rio Preto, São Paulo, Brasil", raw_jd)
        self.assertIn("Presencial", raw_jd)
        self.assertIn("Tempo integral", raw_jd)
        self.assertIn("APIs REST com FastAPI", raw_jd)
        # Ruídos não devem vazar para a JD
        for noise in (
            "há 3 dias",
            "Mais de 100 pessoas clicaram",
            "Vaga verificada",
            "Candidatar-se",
            "Salvar",
            "Compartilhar",
            "Use a IA",
            "Veja como você se compara",
            "Maria Recrutadora",
        ):
            self.assertNotIn(noise, raw_jd)

    def test_sdui_en_extracts_country_work_mode_and_full_time(self) -> None:
        html = """
        <html>
          <head><title>Backend Software Engineer | GlobalCo | LinkedIn</title></head>
          <body>
            <main>
              <div>GlobalCo</div>
              <h1>Backend Software Engineer</h1>
              <div>Brasil · Reposted 3 hours ago · Over 100 applicants</div>
              <div>Remote · Full-time</div>
              <button>Easy Apply</button>
              <button>Save</button>
              <h2>About the job</h2>
              <div data-testid="expandable-text-box">
                <p>Build reliable backend APIs in Python and Go with PostgreSQL, Redis, Docker, and automated CI/CD pipelines.</p>
              </div>
            </main>
          </body>
        </html>
        """
        raw_jd, title, company = extract_job_content_from_html(
            html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(title, "Backend Software Engineer")
        self.assertEqual(company, "GlobalCo")
        self.assertIn("Brasil", raw_jd)
        self.assertIn("Remote", raw_jd)
        self.assertIn("Full-time", raw_jd)
        self.assertNotIn("Reposted 3 hours ago", raw_jd)
        self.assertNotIn("Over 100 applicants", raw_jd)
        self.assertNotIn("Easy Apply", raw_jd)

    def test_sdui_falls_back_to_body_when_main_missing_and_avoids_duplicating_lines(self) -> None:
        html = """
        <html>
          <head><title>Desenvolvedor Backend | FinTech X | LinkedIn</title></head>
          <body>
            <div>FinTech X</div>
            <h1>Desenvolvedor Backend</h1>
            <div>Campinas, São Paulo, Brasil · Promovida pelo anunciante · há 2 dias</div>
            <div>Híbrido</div>
            <div>Tempo integral</div>
            <h2>Sobre a vaga</h2>
            <div data-testid="expandable-text-box">
              <p>Atuação em modelo Híbrido em time de engenharia backend com Python, Django, mensageria e banco relacional.</p>
            </div>
          </body>
        </html>
        """
        raw_jd, _, _ = extract_job_content_from_html(html, platform=SourcePlatform.LINKEDIN)
        self.assertIn("Campinas, São Paulo, Brasil", raw_jd)
        self.assertIn("Tempo integral", raw_jd)
        self.assertEqual(raw_jd.count("Híbrido"), 1)
        self.assertNotIn("Promovida pelo anunciante", raw_jd)


class TestJobDateExtraction(unittest.TestCase):
    REF_DT = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)

    def test_json_ld_priority_over_dom_dates(self) -> None:
        ld = {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": "Python Engineer",
            "datePosted": "2026-12-10T14:30:00Z",
            "validThrough": "2027-01-20T23:59:59-03:00",
        }
        html = f"""
        <html>
          <head><script type="application/ld+json">{json.dumps(ld)}</script></head>
          <body>
            <main>
              <div>Publicada em 12 de dezembro de 2026</div>
              <div>há 2 dias</div>
              <h2>Sobre a vaga</h2>
              <p>Descrição detalhada de vaga Python.</p>
            </main>
          </body>
        </html>
        """
        posted_at, source, expires_at = extract_job_dates_from_html(
            html, platform=SourcePlatform.LINKEDIN, reference_dt=self.REF_DT
        )
        self.assertEqual(posted_at, "2026-12-10")
        self.assertEqual(source, "json_ld")
        self.assertEqual(expires_at, "2027-01-20")

    def test_gupy_exact_published_and_expires_dates(self) -> None:
        html = """
        <html>
          <body>
            <main>
              <h1>Pessoa Desenvolvedora Backend</h1>
              <p>Publicada em 4 de dezembro de 2026</p>
              <p>Inscrições abertas até 15 de janeiro de 2027</p>
              <section data-testid="text-section">
                <p>Desenvolvimento em Python e APIs REST.</p>
              </section>
            </main>
          </body>
        </html>
        """
        posted_at, source, expires_at = extract_job_dates_from_html(
            html, platform=SourcePlatform.GUPY, reference_dt=self.REF_DT
        )
        self.assertEqual(posted_at, "2026-12-04")
        self.assertEqual(source, "dom_exact")
        self.assertEqual(expires_at, "2027-01-15")

        # Testa também mês com cedilha (março)
        html_march = "<html><body><main><p>Publicada em 5 de março de 2026</p></main></body></html>"
        p2, s2, e2 = extract_job_dates_from_html(
            html_march, platform=SourcePlatform.GUPY, reference_dt=self.REF_DT
        )
        self.assertEqual((p2, s2, e2), ("2026-03-05", "dom_exact", None))

    def test_glassdoor_expired_banner_date_and_relative_age(self) -> None:
        expired_html = """
        <html>
          <body>
            <main>
              <div data-test="expired-job-banner">
                Esta vaga de 4 de dez. de 2026 não está mais disponível para candidaturas.
              </div>
            </main>
          </body>
        </html>
        """
        posted_at, source, expires_at = extract_job_dates_from_html(
            expired_html, platform=SourcePlatform.GLASSDOOR, reference_dt=self.REF_DT
        )
        self.assertEqual(posted_at, "2026-12-04")
        self.assertEqual(source, "dom_exact")
        self.assertIsNone(expires_at)

        # Idade relativa no cabeçalho ignorando cards da barra lateral
        for age_str, expected_iso in (
            ("2d", "2026-12-18"),
            ("14d", "2026-12-06"),
            ("30d+", "2026-11-20"),
            ("há 5 dias", "2026-12-15"),
        ):
            with self.subTest(age=age_str):
                html = f"""
                <html>
                  <body>
                    <div class="JobsList_sidebar__1">
                      <div class="JobCard_card__1">
                        <span data-test="job-age">1d</span>
                      </div>
                    </div>
                    <main>
                      <header class="JobDetails_jobDetailsHeader__abc">
                        <h1>Backend Engineer</h1>
                        <span data-test="job-age">{age_str}</span>
                      </header>
                      <div data-test="jobDescriptionContent">
                        <p>Python backend role working on distributed systems.</p>
                      </div>
                    </main>
                  </body>
                </html>
                """
                p, s, e = extract_job_dates_from_html(
                    html, platform=SourcePlatform.GLASSDOOR, reference_dt=self.REF_DT
                )
                self.assertEqual(p, expected_iso)
                self.assertEqual(s, "dom_relative")
                self.assertIsNone(e)

    def test_linkedin_relative_dates_pt_and_en(self) -> None:
        cases = (
            ("há 3 dias", "2026-12-17"),
            ("há 1 semana", "2026-12-13"),
            ("há 2 meses", "2026-10-21"),
            ("republicada há 5 horas", "2026-12-20"),
            ("2 days ago", "2026-12-18"),
            ("1 week ago", "2026-12-13"),
            ("Reposted 3 hours ago", "2026-12-20"),
        )
        for label, expected_iso in cases:
            with self.subTest(label=label):
                html = f"""
                <html>
                  <body>
                    <main>
                      <h1>Python Developer</h1>
                      <div>São Paulo, Brasil · {label} · 45 applicants</div>
                      <h2>Sobre a vaga</h2>
                      <div data-testid="expandable-text-box">
                        <p>Work on Python microservices, REST APIs, and PostgreSQL databases.</p>
                      </div>
                    </main>
                  </body>
                </html>
                """
                p, s, e = extract_job_dates_from_html(
                    html, platform=SourcePlatform.LINKEDIN, reference_dt=self.REF_DT
                )
                self.assertEqual(p, expected_iso)
                self.assertEqual(s, "dom_relative")
                self.assertIsNone(e)

    def test_parse_relative_date_helper_edge_cases(self) -> None:
        self.assertIsNone(parse_relative_date_to_iso("", reference_dt=self.REF_DT))
        self.assertIsNone(parse_relative_date_to_iso("3D printing", reference_dt=self.REF_DT))
        self.assertEqual(
            parse_relative_date_to_iso("Hoje", reference_dt=self.REF_DT),
            "2026-12-20",
        )
        self.assertEqual(
            parse_relative_date_to_iso("Yesterday", reference_dt=self.REF_DT),
            "2026-12-19",
        )


class TestGmailEmailDateAndScraperDatePersistence(unittest.IsolatedAsyncioTestCase):
    def test_parse_email_date_variants(self) -> None:
        self.assertEqual(
            parse_email_date("Fri, 04 Dec 2026 14:25:00 -0300"),
            "2026-12-04",
        )
        self.assertEqual(
            parse_email_date("Mon, 14 Dec 2026 09:00:00 +0000"),
            "2026-12-14",
        )
        self.assertIsNone(parse_email_date(None))
        self.assertIsNone(parse_email_date(""))
        self.assertIsNone(parse_email_date("not-a-valid-date"))

    async def test_gmail_ingestion_saves_email_date_and_scraper_upgrades_and_persists_expired_date(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings = _make_settings(tmp_path)
            db_path = settings.DB_PATH

            encoded_html = base64.urlsafe_b64encode(
                b"<html><body><a href='https://empresa.gupy.io/jobs/101'>Vaga 1</a></body></html>"
            ).decode("ascii")

            fake_gmail = SimpleNamespace(
                list_message_ids=AsyncMock(return_value=["msg-1"]),
                get_message=AsyncMock(
                    return_value={
                        "id": "msg-1",
                        "payload": {
                            "mimeType": "text/html",
                            "headers": [
                                {"name": "Subject", "value": "Novas vagas"},
                                {"name": "Date", "value": "Tue, 15 Dec 2026 10:30:00 -0300"},
                            ],
                            "body": {"data": encoded_html},
                        },
                    }
                ),
                extract_html=GmailClient.extract_html.__get__(
                    SimpleNamespace(_part_bytes=AsyncMock(return_value=b"<a href='https://empresa.gupy.io/jobs/101'>Vaga</a>")),
                    object,
                ),
                mark_as_read=AsyncMock(),
            )

            class FakeResolver:
                async def __aenter__(self) -> FakeResolver:
                    return self

                async def __aexit__(self, *args: Any) -> None:
                    return None

                async def resolve_html(self, html: str) -> HtmlResolutionResult:
                    return HtmlResolutionResult(
                        extracted=2,
                        accepted=[
                            ResolvedLink(
                                original_url="https://empresa.gupy.io/jobs/101",
                                final_url="https://empresa.gupy.io/jobs/101",
                                canonical_url="https://empresa.gupy.io/jobs/101",
                                platform=SourcePlatform.GUPY,
                            ),
                            ResolvedLink(
                                original_url="https://www.glassdoor.com.br/job-listing/vaga-202",
                                final_url="https://www.glassdoor.com.br/job-listing/vaga-202",
                                canonical_url="https://www.glassdoor.com.br/job-listing/vaga-202",
                                platform=SourcePlatform.GLASSDOOR,
                            ),
                        ],
                    )

            with JobRepository(db_path) as repo:
                ing_report = await ingest_job_alerts(
                    settings=settings,
                    repository=repo,
                    gmail=fake_gmail,  # type: ignore[arg-type]
                    resolver=FakeResolver(),  # type: ignore[arg-type]
                    mark_as_read=True,
                )
                self.assertEqual(ing_report.jobs_inserted, 2)

                gupy_job = repo.get_by_url("https://empresa.gupy.io/jobs/101")
                gd_job = repo.get_by_url("https://www.glassdoor.com.br/job-listing/vaga-202")
                assert gupy_job is not None and gd_job is not None
                self.assertEqual(gupy_job.posted_at, "2026-12-15")
                self.assertEqual(gupy_job.posted_at_source, "email_date")
                self.assertEqual(gd_job.posted_at, "2026-12-15")
                self.assertEqual(gd_job.posted_at_source, "email_date")

                # Agora JDExtractor faz upgrade para dom_exact na Gupy e salva data mesmo em vaga Glassdoor EXPIRED
                extractor = JDExtractor(settings)
                fake_page = SimpleNamespace(url="about:blank")
                fake_context = SimpleNamespace(pages=[fake_page])

                async def _fake_scrape(_page: Any, job: JobPosting) -> ExtractedJobPage:
                    if job.id == gupy_job.id:
                        return ExtractedJobPage(
                            raw_jd="Desenvolvimento backend Python com FastAPI, PostgreSQL e Docker. " * 6,
                            title="Desenvolvedor Python Pleno",
                            company="Empresa Gupy",
                            posted_at="2026-12-10",
                            posted_at_source="dom_exact",
                            expires_at="2027-01-10",
                        )
                    return ExtractedJobPage(
                        raw_jd="",
                        title=None,
                        company=None,
                        expired=True,
                        expired_reason="esta vaga de 4 de dez. de 2026 não está mais disponível",
                        posted_at="2026-12-04",
                        posted_at_source="dom_exact",
                    )

                from src.scraper.jd_extractor import ExtractionReport

                ext_report = ExtractionReport(jobs_pending=2)
                with patch.object(extractor, "_scrape_job_page", side_effect=_fake_scrape):
                    await extractor._process_batch(
                        fake_context,  # type: ignore[arg-type]
                        [gupy_job, gd_job],
                        repo,
                        ext_report,
                    )

                self.assertEqual(ext_report.jobs_fetched, 1)
                self.assertEqual(ext_report.jobs_expired, 1)

                gupy_after = repo.get_job(gupy_job.id)
                gd_after = repo.get_job(gd_job.id)
                assert gupy_after is not None and gd_after is not None
                self.assertEqual(gupy_after.status, JobStatus.JD_FETCHED)
                self.assertEqual(gupy_after.posted_at, "2026-12-10")
                self.assertEqual(gupy_after.posted_at_source, "dom_exact")
                self.assertEqual(gupy_after.expires_at, "2027-01-10")

                self.assertEqual(gd_after.status, JobStatus.EXPIRED)
                self.assertEqual(gd_after.posted_at, "2026-12-04")
                self.assertEqual(gd_after.posted_at_source, "dom_exact")


if __name__ == "__main__":
    unittest.main()
