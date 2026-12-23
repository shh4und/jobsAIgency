"""Suíte de testes automatizados da Parte A e Fase 2 (compatível com unittest e pytest)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
from pydantic import ValidationError

from main import build_parser
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    get_settings,
    load_profile,
    match_excluded_title,
)
from src.db import JobRepository
from src.ingestion.link_resolver import LinkResolver, extract_links, is_job_url, should_discard_url
from src.resume.matcher_bridge import (
    ResumeMatcherBridge,
    ResumeMatcherError,
    build_pdf_query_params,
    clean_jd_for_tailoring,
    detect_job_language,
    markdown_to_docx_bytes,
    render_resume_data_to_html,
    sanitize_headline_title,
)
from src.scraper.jd_extractor import (
    JDExtractor,
    clean_linkedin_jd_text,
    detect_auth_block,
    detect_expired_job,
    extract_job_content_from_html,
)
from src.triage.classifier import (
    JobTriageClassifier,
    build_system_prompt,
    check_hard_disqualifiers,
)


# --------------------------------------------------------------------------- #
# Servidor HTTP local mínimo (asyncio puro) para exercitar o JDExtractor real
# --------------------------------------------------------------------------- #
class _LocalTestServer:
    def __init__(self, routes: dict[str, tuple[int, dict[str, str], str]]) -> None:
        self._routes = routes
        self._server: asyncio.AbstractServer | None = None
        self.port: int = 0

    async def __aenter__(self) -> _LocalTestServer:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not request_line:
                return
            parts = request_line.decode("latin-1").split()
            path = parts[1].split("?", 1)[0] if len(parts) >= 2 else "/"
            while True:
                hdr = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if hdr in (b"\r\n", b"\n", b""):
                    break

            status, extra_headers, body = self._routes.get(
                path, (404, {}, "<html><body>Not found</body></html>")
            )
            body_bytes = body.encode("utf-8")
            reason = {200: "OK", 302: "Found", 404: "Not Found"}.get(status, "OK")
            headers = {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Length": str(len(body_bytes)),
                "Connection": "close",
                **extra_headers,
            }
            header_blob = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            writer.write(f"HTTP/1.1 {status} {reason}\r\n{header_blob}\r\n".encode("latin-1"))
            writer.write(body_bytes)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()


# --------------------------------------------------------------------------- #
# Testes
# --------------------------------------------------------------------------- #
class TestConfigAndTitlePatterns(unittest.TestCase):
    def test_headless_defaults_to_false(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            clean_settings = Settings(
                _env_file=None,
                OPENROUTER_API_KEY="sk-test",
                BROWSER_AGENT_MODEL="test/model",
                CHROMIUM_USER_DATA_DIR="/tmp/chrome-test",
            )
        self.assertFalse(clean_settings.HEADLESS)
        self.assertEqual(clean_settings.GMAIL_QUERY, "label:vagas is:unread")
        self.assertEqual(clean_settings.RESUMEMATCHER_MODEL, "anthropic/claude-haiku-5.5")
        self.assertEqual(clean_settings.RESUMEMATCHER_PROMPT_ID, "nudge")
        self.assertEqual(clean_settings.OPENROUTER_PROXY_REASONING_MODE, "effort_none")

        env_settings = get_settings()
        self.assertFalse(env_settings.HEADLESS)

    def test_resumematcher_prompt_id_validation(self) -> None:
        for prompt_id in ("nudge", "keywords", "full", "heavy"):
            cfg = Settings(
                _env_file=None,
                OPENROUTER_API_KEY="sk-test",
                BROWSER_AGENT_MODEL="test/model",
                CHROMIUM_USER_DATA_DIR="/tmp/chrome-test",
                RESUMEMATCHER_PROMPT_ID=prompt_id,
            )
            self.assertEqual(cfg.RESUMEMATCHER_PROMPT_ID, prompt_id)

        with self.assertRaises(ValidationError):
            Settings(
                _env_file=None,
                OPENROUTER_API_KEY="sk-test",
                BROWSER_AGENT_MODEL="test/model",
                CHROMIUM_USER_DATA_DIR="/tmp/chrome-test",
                RESUMEMATCHER_PROMPT_ID="invalid_mode",  # type: ignore[arg-type]
            )

    def test_title_exclude_patterns_word_boundaries(self) -> None:
        excluded_titles = [
            "Desenvolvedor .Net Sênior",
            "Senior Software Engineer - Python",
            "Backend Developer Sr.",
            "Engenheiro de Dados Sr - Remoto",
            "Staff Software Engineer",
            "Principal Backend Engineer",
            "Tech Lead Python",
            "TechLead Full Stack",
            "Especialista em Engenharia de Software",
            "Visagio Talentos - Estágio: Desenvolvedor(a) de Software",
            "Estagiário de Desenvolvimento Web",
            "Estagiária em Dados",
            "Analista de Suporte Sistemas Junior",
            "Técnico de Suporte N1",
        ]
        for title in excluded_titles:
            with self.subTest(title=title):
                self.assertIsNotNone(
                    match_excluded_title(title),
                    f"Deveria descartar o título: {title!r}",
                )

        allowed_titles = [
            "[Job-32900] Mid-Level Kotlin/Spring Boot/Golang, Brazil",
            "Desenvolvedor Backend Python Pleno",
            "Software Engineer Jr",
            "Engenheiro SRE Pleno",  # 'SRE' não deve colidir com 'Sr'
            "Dev Full Stack - Projeto Israel",  # 'Israel' não deve colidir com 'Sr'
            "Desenvolvedora Pleno (Srta. vaga afirmativa)",  # 'Srta' não deve colidir com 'Sr'
        ]
        for title in allowed_titles:
            with self.subTest(title=title):
                self.assertIsNone(
                    match_excluded_title(title),
                    f"Não deveria descartar o título válido: {title!r}",
                )

    def test_profile_has_explicit_target_seniority(self) -> None:
        from src.config import load_candidate_profile

        profile = load_candidate_profile()
        self.assertEqual(profile.target_seniority, ["Junior", "Pleno", "Mid-Level"])
        self.assertGreaterEqual(profile.schema_version, 2)
        self.assertTrue(any(s.level == "beginner" for s in profile.tech_stack.skills))
        self.assertGreater(len(profile.experience), 0)
        self.assertGreater(len(profile.education), 0)
        self.assertGreater(len(profile.projects), 0)
        prompt = build_system_prompt(profile.target_seniority, max_required_years=4)
        self.assertIn('target_seniority: ["Junior", "Pleno", "Mid-Level"]', prompt)

    def test_triage_result_title_fallback_and_location_disqualifier(self) -> None:
        from src.config import load_candidate_profile
        from src.triage.classifier import TriageResult, detect_location_work_model_violation

        res = TriageResult.model_validate(
            {
                "title": None,
                "company": None,
                "match_score": 80,
                "decision": "APPROVE",
                "reasoning": "ok",
            }
        )
        self.assertEqual(res.title, "Vaga sem título")
        self.assertEqual(res.company, "Não informada")

        profile = load_candidate_profile()
        # Híbrida/presencial fora de Aracaju/Itabaiana -> rejeita
        self.assertIsNotNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Modelo híbrido em São Paulo, SP.",
                profile,
            )
        )
        # Híbrida em Aracaju -> aceita
        self.assertIsNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python",
                "Modelo híbrido em Aracaju, SE.",
                profile,
            )
        )
        # Remota com sede em SP -> aceita
        self.assertIsNone(
            detect_location_work_model_violation(
                "Desenvolvedor Python (Remoto)",
                "Empresa de São Paulo busca dev 100% remoto.",
                profile,
            )
        )

    def test_build_cv_precheck_expired_is_fail_open(self) -> None:
        from src.resume.matcher_bridge import _precheck_job_expired

        expired_job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/123",
            title="Dev",
            raw_jd="Esta vaga não aceita candidaturas agora.",
        )
        self.assertIsNotNone(asyncio.run(_precheck_job_expired(expired_job)))

        unreachable_job = JobPosting(
            canonical_url="http://127.0.0.1:1/nonexistent",
            title="Dev",
            raw_jd="Vaga aberta para Python.",
        )
        self.assertIsNone(asyncio.run(_precheck_job_expired(unreachable_job, timeout=0.2)))


class TestLinkResolverFilters(unittest.IsolatedAsyncioTestCase):
    async def test_preventive_discard_zero_http_requests(self) -> None:
        discarded_urls = [
            "https://br.trabajo.org/vaga-python-123",
            "https://pt.bebee.com/job/20261203-abc",
            "https://br.jooble.org/desc/-123456789",
            "https://neuvoo.com/view/job?id=abc",
            "https://www.glassdoor.com.br/",
            "https://www.glassdoor.com.br/member/home/index.htm",
            "https://www.glassdoor.com.br/Vaga/sao-paulo-python-vagas-SRCH_IL.0,9.htm",
            "https://www.glassdoor.com.br/job-listing/dev-sem-id.htm",
            "https://www.linkedin.com/jobs/search/?keywords=python",
            "https://www.linkedin.com/comm/jobs/search-results/?keywords=python&geoId=106155080",
            "https://br.indeed.com/empregos-desenvolvedor-python",
            "https://portal.exemplo.com.br/vagas-backend",
            "https://portal.exemplo.com.br/alerts",
        ]
        for bad in discarded_urls:
            self.assertTrue(should_discard_url(bad), bad)

        hits: list[str] = []

        def transport(req: httpx.Request) -> httpx.Response:
            hits.append(str(req.url))
            raise AssertionError(f"Nenhum GET deveria ocorrer: {req.url}")

        html = (
            "<html><body>"
            + "".join(f'<a href="{u}">Ignorar</a>' for u in discarded_urls)
            + '<a href="https://www.glassdoor.com.br/partner/jobListing.htm?pos=1&jobListingId=1009888777">Vaga GD</a>'
            + "</body></html>"
        )
        self.assertEqual(len(extract_links(html)), 1)

        client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        async with LinkResolver(client=client) as resolver:
            res = await resolver.resolve_html(html)
        await client.aclose()

        self.assertEqual(
            [r.canonical_url for r in res.accepted],
            ["https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=1009888777"],
        )
        self.assertEqual(hits, [])

    async def test_relative_redirect_target_unwrapped_safely_and_relative_url_rejected(self) -> None:
        self.assertFalse(is_job_url("/jobs/search-results?keywords=python"))

        def transport(req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                302,
                headers={
                    "location": (
                        "https://www.linkedin.com/uas/login"
                        "?session_redirect=%2Fjobs%2Fview%2F4499112233%3Ftrk%3Dfoo"
                    )
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        async with LinkResolver(client=client, skip_network_for_known_jobs=False) as resolver:
            res = await resolver.resolve("https://tracker.exemplo.test/click/123")
            bad = await resolver.resolve(
                "https://www.linkedin.com/uas/login?session_redirect=%2Fjobs%2Fsearch-results%3Fkeywords%3Dpy"
            )
        await client.aclose()

        self.assertTrue(res.is_job)
        self.assertEqual(res.canonical_url, "https://www.linkedin.com/jobs/view/4499112233")
        self.assertFalse(bad.is_job)

    async def test_reset_page_opens_new_tab_before_closing_old_tab(self) -> None:
        events: list[str] = []

        class FakePage:
            async def close(self) -> None:
                events.append("close_old")

        class FakeContext:
            async def new_page(self) -> object:
                events.append("new_page")
                return object()

        new_tab = await JDExtractor._reset_page(FakeContext(), FakePage())  # type: ignore[arg-type]
        self.assertIsNotNone(new_tab)
        self.assertEqual(events, ["new_page", "close_old"])


class TestJDExtractorBrowser(unittest.IsolatedAsyncioTestCase):
    async def test_senior_support_intern_titles_triaged_out_and_cloudflare_polling(self) -> None:
        long_jd = (
            "Atuação no desenvolvimento de APIs RESTful em Python, FastAPI, SQL, Docker e mensageria "
            "em ambiente ágil colaborativo com boas práticas de testes automatizados."
        )
        routes = {
            "/jobs/senior": (
                200,
                {},
                f"""<html><head><title>Desenvolvedor Python Sênior | Empresa</title></head>
                <body><nav>Menu</nav><main><h1 data-test="job-title">Desenvolvedor Python Sênior</h1>
                <div data-test="employer-name">Insi 4,2</div>
                <div data-test="jobDescriptionContent"><p>{long_jd}</p></div></main>
                <footer>Rodapé</footer></body></html>""",
            ),
            "/jobs/sr": (
                200,
                {},
                f"""<html><body><h1>Software Engineer Sr.</h1>
                <div data-test="employer-name">TechCo</div>
                <article><p>{long_jd}</p></article></body></html>""",
            ),
            "/jobs/suporte": (
                200,
                {},
                f"""<html><body><h1>Analista de Suporte Sistemas Junior</h1>
                <div data-test="employer-name">Nexdom 3,7</div>
                <article><p>{long_jd}</p></article></body></html>""",
            ),
            "/jobs/cloudflare-ok": (
                200,
                {},
                f"""<html><head><title>Um momento...</title>
                <script>
                  setTimeout(() => {{
                    document.title = "Desenvolvedor Backend Python Pleno";
                    document.getElementById("root").innerHTML = `
                      <h1 data-test="job-title">Desenvolvedor Backend Python Pleno</h1>
                      <div data-test="employer-name">CI&amp;T</div>
                      <div id="job-details"><p>{long_jd}</p>
                      <p id="wd-flag">${{navigator.webdriver ? "WEBDRIVER_ON" : "STEALTH_OK"}}</p></div>
                    `;
                  }}, 600);
                </script></head>
                <body><div id="root">Verificando conexão...</div></body></html>""",
            ),
            "/jobs/expired": (
                200,
                {},
                """<html><body><h1>Desenvolvedor Pleno</h1>
                <div role="alert">Esta vaga não está mais disponível</div>
                <main><p>Vaga encerrada.</p></main></body></html>""",
            ),
        }

        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
                    "HEADLESS": True,  # headless em CI local; flags anti-automação continuam ativas
                    "SCRAPER_MIN_DELAY_SECONDS": 0.0,
                    "SCRAPER_MAX_DELAY_SECONDS": 0.0,
                }
            )

            async with _LocalTestServer(routes) as srv:
                with JobRepository(cfg.DB_PATH) as repo:
                    j_senior = JobPosting(canonical_url=srv.url("/jobs/senior"), source_platform=SourcePlatform.GLASSDOOR)
                    j_sr = JobPosting(canonical_url=srv.url("/jobs/sr"), source_platform=SourcePlatform.OTHER)
                    j_sup = JobPosting(canonical_url=srv.url("/jobs/suporte"), source_platform=SourcePlatform.GLASSDOOR)
                    j_cf_ok = JobPosting(canonical_url=srv.url("/jobs/cloudflare-ok"), source_platform=SourcePlatform.GLASSDOOR)
                    j_exp = JobPosting(canonical_url=srv.url("/jobs/expired"), source_platform=SourcePlatform.LINKEDIN)
                    repo.insert_jobs([j_senior, j_sr, j_sup, j_cf_ok, j_exp])

                    extractor = JDExtractor(
                        cfg,
                        challenge_timeout_s=6.0,
                        challenge_poll_interval_s=0.4,
                    )
                    report = await extractor.run(repo)

                    self.assertFalse(report.aborted_by_auth_block)
                    self.assertEqual(report.jobs_triaged_out_title, 3)
                    self.assertEqual(report.jobs_fetched, 1)
                    self.assertEqual(report.jobs_expired, 1)
                    self.assertEqual(report.jobs_failed, 0)

                    saved_senior = repo.get_job(j_senior.id)
                    assert saved_senior is not None
                    self.assertEqual(saved_senior.status, JobStatus.TRIAGED_OUT)
                    self.assertEqual(saved_senior.title, "Desenvolvedor Python Sênior")
                    self.assertEqual(saved_senior.company, "Insi")  # rating "4,2" removido!
                    self.assertIsNotNone(saved_senior.raw_jd)
                    self.assertIn("Descart", saved_senior.triage_reasoning or "")

                    saved_sr = repo.get_job(j_sr.id)
                    assert saved_sr is not None
                    self.assertEqual(saved_sr.status, JobStatus.TRIAGED_OUT)

                    saved_sup = repo.get_job(j_sup.id)
                    assert saved_sup is not None
                    self.assertEqual(saved_sup.status, JobStatus.TRIAGED_OUT)

                    saved_pleno = repo.get_job(j_cf_ok.id)
                    assert saved_pleno is not None
                    self.assertEqual(saved_pleno.status, JobStatus.JD_FETCHED)
                    self.assertEqual(saved_pleno.title, "Desenvolvedor Backend Python Pleno")
                    self.assertIn("STEALTH_OK", saved_pleno.raw_jd or "")

    async def test_persistent_cloudflare_challenge_aborts_without_marking_error(self) -> None:
        routes = {
            "/jobs/stuck-cf": (
                200,
                {},
                "<html><head><title>Just a moment...</title></head><body>Checking your browser...</body></html>",
            ),
        }
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
                    "HEADLESS": True,
                    "SCRAPER_MIN_DELAY_SECONDS": 0.0,
                    "SCRAPER_MAX_DELAY_SECONDS": 0.0,
                }
            )
            async with _LocalTestServer(routes) as srv:
                with JobRepository(cfg.DB_PATH) as repo:
                    job = JobPosting(canonical_url=srv.url("/jobs/stuck-cf"))
                    repo.insert_job(job)

                    extractor = JDExtractor(
                        cfg,
                        challenge_timeout_s=1.2,
                        challenge_poll_interval_s=0.4,
                    )
                    report = await extractor.run(repo)

                    self.assertTrue(report.aborted_by_auth_block)
                    still_new = repo.get_job(job.id)
                    assert still_new is not None
                    self.assertEqual(still_new.status, JobStatus.NEW)

    def test_linkedin_extract_strips_noise_in_pt_and_en_and_prefers_jsonld(self) -> None:
        pt_html = """
        <html><body><main>
          <div>Serasa Experian</div>
          <h1>Desenvolvedor(a) Backend Golang Júnior</h1>
          <div>São Paulo, Brasil</div>
          <div>Compartilhada há 6 dias</div>
          <div>Mais de 100 pessoas clicaram em Candidate-se</div>
          <div>Híbrido</div>
          <div>Tempo integral</div>
          <button>Candidatar-se</button><button>Salvar</button>
          <div>Use a IA para avaliar a adequação do seu perfil</div>
          <div>Pessoas que você pode contatar</div>
          <div>Ex-alunos da Universidade Federal</div>
          <h2>Sobre a vaga</h2>
          <p>Responsabilidades: construir APIs REST em Golang e integrações entre serviços com observabilidade e testes automatizados.</p>
          <p>Diferenciais: Java e IA.</p>
          <button>Exibir mais</button>
          <h3>Ative um alerta para vagas semelhantes</h3>
          <p>Contrate um redator de currículos</p>
          <h3>Estatísticas sobre a empresa</h3>
          <p>Concorrentes: Equifax, Boa Vista, cybersecurity...</p>
          <h3>Sobre a empresa</h3>
          <p>766.244 seguidores</p>
          <h3>Mais vagas</h3>
          <p>Sezzle Brasil (Remoto) · Kavak.com</p>
        </main></body></html>
        """
        pt_jd, _, _ = extract_job_content_from_html(pt_html, platform=SourcePlatform.LINKEDIN)
        self.assertIn("Sobre a vaga", pt_jd)
        self.assertIn("APIs REST em Golang", pt_jd)
        self.assertIn("Híbrido", pt_jd)
        for noise in (
            "Mais de 100 pessoas clicaram",
            "Use a IA para avaliar",
            "Pessoas que você pode contatar",
            "Ative um alerta",
            "Concorrentes",
            "766.244 seguidores",
            "Mais vagas",
            "Kavak.com",
        ):
            self.assertNotIn(noise, pt_jd)

        en_html = """
        <html><body><main>
          <div>Acme Corp</div>
          <h1>Junior Backend Engineer</h1>
          <div>Brazil</div>
          <div>Posted 3 days ago</div>
          <div>Over 100 applicants</div>
          <div>Remote</div>
          <div>Full-time</div>
          <button>Easy Apply</button><button>Save</button>
          <div>People you can contact</div>
          <h2>About the job</h2>
          <p>Build reliable Python and Go microservices, REST APIs, and PostgreSQL data pipelines in a collaborative agile team.</p>
          <h3>Set alert for similar jobs</h3>
          <h3>Applicant insights</h3>
          <p>50% have a Bachelor's degree</p>
          <h3>Company insights</h3>
          <p>Competitors and hiring trends</p>
          <h3>More jobs</h3>
          <p>OtherCompany Senior Staff Role</p>
        </main></body></html>
        """
        en_jd, _, _ = extract_job_content_from_html(en_html, platform=SourcePlatform.LINKEDIN)
        self.assertIn("About the job", en_jd)
        self.assertIn("Python and Go microservices", en_jd)
        self.assertIn("Remote", en_jd)
        for noise in (
            "Over 100 applicants",
            "People you can contact",
            "Set alert for similar jobs",
            "Applicant insights",
            "Company insights",
            "More jobs",
            "OtherCompany",
        ):
            self.assertNotIn(noise, en_jd)

        # JSON-LD JobPosting deve ter precedência sobre <main> ruidoso.
        jsonld_html = """
        <html><head>
        <script type="application/ld+json">
        {"@type": "JobPosting", "title": "Go Dev", "hiringOrganization": {"name": "CleanCo"},
         "description": "<p>Clean JSON-LD job description covering Golang, REST APIs, Docker, PostgreSQL, observability and automated tests.</p>"}
        </script>
        </head><body><main><p>Menu bar noise and lots of unrelated sidebar widgets that exceed 80 chars easily in practice.</p></main></body></html>
        """
        ld_jd, ld_title, ld_company = extract_job_content_from_html(
            jsonld_html, platform=SourcePlatform.LINKEDIN
        )
        self.assertEqual(ld_title, "Go Dev")
        self.assertEqual(ld_company, "CleanCo")
        self.assertIn("Clean JSON-LD job description", ld_jd)
        self.assertNotIn("unrelated sidebar widgets", ld_jd)

        # Limpeza direta no texto também funciona como utilitário puro.
        self.assertNotIn("Mais vagas", clean_linkedin_jd_text("Sobre a vaga\nDesc " * 15 + "\nMais vagas\nX"))

    def test_detect_auth_block_bilingual_cloudflare_without_blocking_real_jds(self) -> None:
        pt_cf = (
            "Verificação adicional necessária\n"
            "Seu Ray ID desta solicitação é a66d9b93ae00f61e\n"
            "Verificação bem-sucedida. Esperando a resposta de co.indeed.com\n"
            "Como resolver erros da Cloudflare"
        )
        self.assertIsNotNone(
            detect_auth_block(
                final_url="https://co.indeed.com/viewjob?jk=3207dc15331f4c04",
                page_title="Verificação adicional necessária",
                visible_text=pt_cf,
                extracted_jd_len=len(pt_cf),
            )
        )
        self.assertIsNotNone(
            detect_auth_block(
                final_url="https://example.com/job",
                page_title="Just a moment...",
                visible_text="Verify you are human before continuing.",
                extracted_jd_len=42,
            )
        )
        # Página de vaga real com widget reCAPTCHA embutido (ex.: InHire) não deve ser bloqueada.
        self.assertIsNone(
            detect_auth_block(
                final_url="https://jump.inhire.app/vagas/123",
                page_title="Desenvolvedor(a) Backend",
                visible_text="Descrição da vaga " * 40,
                has_captcha_widget=True,
                extracted_jd_len=1200,
            )
        )


class TestTriageClassifierSeniorityAndYears(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.profile = CandidateProfile.model_validate(
            {
                **json.loads(Path("/home/dnxx/projects/job-agent/data/perfil.json").read_text()),
                "personal": {
                    "full_name": "Alex Dev",
                    "email": "alex@example.com",
                    "phone": "+5511999999999",
                    "city": "São Paulo",
                    "state": "SP",
                    "country": "Brasil",
                    "zip_code": "01001-000",
                },
                "tech_stack": {
                    "primary_role": "Backend Software Engineer",
                    "seniority": "mid",
                    "total_years_of_experience": 3,
                    "skills": [
                        {"name": "Python", "years_of_experience": 3, "level": "advanced"},
                        {"name": "SQL", "years_of_experience": 3, "level": "intermediate"},
                    ],
                },
            }
        )

    def test_hard_disqualifiers_title_and_jd_years(self) -> None:
        # Títulos eliminatórios:
        for bad_title in (
            "Desenvolvedor Python Sênior",
            "Software Engineer Sr.",
            "Tech Lead Backend",
            "Especialista Python",
            "Staff Engineer",
            "Principal Engineer",
            "Estágio em Desenvolvimento",
            "Analista de Suporte",
        ):
            self.assertIsNotNone(check_hard_disqualifiers(bad_title, self.profile), bad_title)

        # JD exigindo > 4 anos:
        for bad_jd in (
            "Requisitos: 5+ anos de experiência com Python e APIs REST.",
            "Buscamos profissional com experiência mínima de 6 anos em desenvolvimento.",
            "Mais de 4 anos de experiência em engenharia de software.",
            "Requirements: 5+ years of backend software experience.",
            "Senioridade: Especialista",
        ):
            self.assertIsNotNone(
                check_hard_disqualifiers("Software Engineer", self.profile, raw_jd=bad_jd),
                bad_jd,
            )

        # JDs válidas (<= 4 anos, empresa antiga, ou label "Pleno-sênior" do LinkedIn):
        for ok_jd in (
            "Somos uma empresa com mais de 15 anos de atuação no mercado financeiro. Requisitos: 3+ anos de experiência com Python.",
            "Experiência de 2 a 4 anos em desenvolvimento web. Nível de experiência: Pleno-sênior.",
            "4 anos de experiência com Python, Django e PostgreSQL.",
        ):
            self.assertIsNone(
                check_hard_disqualifiers("Desenvolvedor Python Pleno", self.profile, raw_jd=ok_jd),
                ok_jd,
            )

    async def test_llm_triage_overrides_high_stack_score_when_over_4_years_or_senior(self) -> None:
        live = get_settings()

        class FakeCompletions:
            def __init__(self, payloads: list[dict]) -> None:
                self._payloads = list(payloads)

            async def create(self, **kwargs):
                msg = SimpleNamespace(content=json.dumps(self._payloads.pop(0), ensure_ascii=False))
                return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=FakeCompletions(
                    [
                        # Caso 1: vaga Pleno aderente -> TRIAGED_IN
                        {
                            "title": "Desenvolvedor Python Pleno",
                            "company": "Acme",
                            "match_score": 85,
                            "decision": "APPROVE",
                            "missing_requirements": [],
                            "reasoning": "Aderente ao nível Pleno e stack Python.",
                            "required_seniority": "Pleno",
                            "min_years_required": 3,
                        },
                        # Caso 2: LLM deu score alto de stack (90), mas detectou 6 anos exigidos -> trava força REJECT!
                        {
                            "title": "Software Engineer",
                            "company": "BigCorp",
                            "match_score": 90,
                            "decision": "APPROVE",
                            "missing_requirements": [],
                            "reasoning": "Stack idêntica.",
                            "required_seniority": "Senior",
                            "min_years_required": 6,
                        },
                    ]
                )
            ),
            close=lambda: asyncio.sleep(0),
        )

        with tempfile.TemporaryDirectory() as tmp, JobRepository(Path(tmp) / "triage.db") as repo:
            j_ok = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/700001")
            j_over = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/700002")
            j_pre_sr = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/700003")
            repo.insert_jobs([j_ok, j_over, j_pre_sr])
            repo.save_extracted_jd(j_ok.id, raw_jd="Vaga remota Python Pleno 3 anos " * 5, title="Dev Python Pleno")
            repo.save_extracted_jd(j_over.id, raw_jd="Software Engineer Python " * 5, title="Software Engineer")
            repo.save_extracted_jd(j_pre_sr.id, raw_jd="Vaga Python " * 5, title="Tech Lead Python")

            clf = JobTriageClassifier(
                live.model_copy(update={"TRIAGE_MIN_JD_CHARS_HITL": 0}),
                self.profile,
                client=fake_client,  # type: ignore[arg-type]
            )
            rep = await clf.run(repo)

            self.assertEqual(rep.jobs_evaluated, 3)
            self.assertEqual(rep.jobs_approved, 1)
            self.assertEqual(rep.jobs_rejected, 2)
            self.assertEqual(rep.auto_rejected_rules, 2)

            self.assertEqual(repo.get_job(j_ok.id).status, JobStatus.TRIAGED_IN)  # type: ignore[union-attr]
            self.assertEqual(repo.get_job(j_over.id).status, JobStatus.TRIAGED_OUT)  # type: ignore[union-attr]
            self.assertEqual(repo.get_job(j_pre_sr.id).status, JobStatus.TRIAGED_OUT)  # type: ignore[union-attr]


class TestResumeMatcherBridgeAndCLI(unittest.IsolatedAsyncioTestCase):
    async def test_docx_packaging_and_local_pdf_fallback(self) -> None:
        docx_bytes = markdown_to_docx_bytes("# Alex Dev\n## Experiência\n- Python Pleno")
        with zipfile.ZipFile(BytesIO(docx_bytes)) as archive:
            self.assertTrue({"[Content_Types].xml", "word/document.xml"}.issubset(archive.namelist()))

        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            base_cv = tmp_path / "base_cv.md"
            base_cv.write_text("# Alex Dev\n## Experiência\n- Python Developer\n", encoding="utf-8")
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "BASE_CV_PATH": base_cv,
                    "RESUMES_DIR": tmp_path / "resumes",
                }
            )

            def handler(req: httpx.Request) -> httpx.Response:
                p = req.url.path
                if p == "/api/v1/health":
                    return httpx.Response(200, json={"status": "healthy"})
                if p == "/api/v1/status":
                    return httpx.Response(200, json={"llm_configured": True, "has_master_resume": False})
                if p == "/api/v1/resumes/list":
                    return httpx.Response(200, json={"request_id": "1", "data": []})
                if p == "/api/v1/resumes/upload":
                    return httpx.Response(200, json={"resume_id": "m1", "processing_status": "ready"})
                if p == "/api/v1/jobs/upload":
                    return httpx.Response(200, json={"job_id": ["j1"]})
                if p == "/api/v1/resumes/improve":
                    return httpx.Response(
                        200,
                        json={
                            "request_id": "2",
                            "data": {
                                "resume_id": "t1",
                                "job_id": "j1",
                                "resume_preview": {
                                    "personalInfo": {"name": "Alex Dev", "title": "Python Developer"},
                                    "summary": "Desenvolvedor Python Pleno.",
                                    "workExperience": [],
                                    "education": [],
                                    "additional": {"technicalSkills": ["Python", "SQL"]},
                                },
                            },
                        },
                    )
                if p == "/api/v1/resumes/t1/pdf":
                    return httpx.Response(503, json={"detail": "Frontend offline"})
                if p in (
                    "/api/v1/resumes",
                    "/api/v1/jobs/j1",
                    "/api/v1/resumes/t1/ats-score",
                    "/api/v1/config/llm-api-key",
                    "/api/v1/config/features",
                    "/api/v1/config/prompts",
                    "/api/v1/config/language",
                ):
                    return httpx.Response(404, json={"detail": "Not mocked"})
                raise AssertionError(p)

            client = httpx.AsyncClient(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(handler))
            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/800001",
                    raw_jd="Python Pleno " * 10,
                    status=JobStatus.TRIAGED_IN,
                )
                repo.insert_job(job)
                bridge = ResumeMatcherBridge(cfg, http_client=client)
                try:
                    rep = await bridge.run(repo)
                finally:
                    await bridge.aclose()
                    await client.aclose()

                self.assertEqual(rep.cvs_built, 1)
                saved = repo.get_job(job.id)
                assert saved is not None and saved.pdf_path is not None
                self.assertEqual(saved.status, JobStatus.CV_READY)
                self.assertGreater(saved.pdf_path.stat().st_size, 500)

    def test_cli_parser_subcommands(self) -> None:
        parser = build_parser()
        for cmd in ("ingest", "fetch-jd", "triage", "build-cv", "pipeline"):
            ns = parser.parse_args([cmd])
            self.assertEqual(ns.command, cmd)

    def test_sanitize_headline_title_and_pdf_query_params(self) -> None:
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor Pleno Backend"),
            "Desenvolvedor Pleno Backend",
        )
        self.assertEqual(
            sanitize_headline_title("[Job-32900] Mid-Level Kotlin/Spring Boot/Golang, Brazil"),
            "Mid-Level Kotlin/Spring Boot/Golang",
        )
        self.assertEqual(
            sanitize_headline_title("Desenvolvedor Backend Python Pleno - Remoto | PJ"),
            "Desenvolvedor Backend Python Pleno",
        )
        self.assertEqual(
            sanitize_headline_title("Vaga: Engenheiro de Software Júnior (100% Remoto) - São Paulo/SP"),
            "Engenheiro de Software Júnior",
        )
        self.assertIsNone(sanitize_headline_title("Desenvolvedor Python Sênior"))
        self.assertIsNone(sanitize_headline_title("Tech Lead Backend"))
        self.assertIsNone(sanitize_headline_title("Analista de Suporte Junior"))
        self.assertIsNone(
            sanitize_headline_title(
                "Venha fazer parte do nosso time incrível de engenharia de software hoje!"
            )
        )
        self.assertIsNone(sanitize_headline_title("Dev Python https://example.com"))

        params = build_pdf_query_params(
            {
                "template": "swiss-single",
                "pageSize": "A4",
                "margins": {"top": 8, "bottom": 8, "left": 8, "right": 8},
                "spacing": {"section": 3, "item": 2, "lineHeight": 3},
                "fontSize": {
                    "base": 2,
                    "headerScale": 3,
                    "headerFont": "serif",
                    "bodyFont": "sans-serif",
                },
                "compactMode": True,
                "showContactIcons": True,
                "accentColor": "blue",
                "linkStyle": "chip",
                "listStyle": {
                    "skills": "comma",
                    "languages": "comma",
                    "certifications": "pills",
                    "awards": "pills",
                },
                "photoSide": "right",
            },
            lang="pt",
        )
        self.assertEqual(params["fontSize"], "2")
        self.assertEqual(params["compactMode"], "true")
        self.assertEqual(params["showContactIcons"], "true")
        self.assertEqual(params["marginTop"], "8")
        self.assertEqual(params["marginBottom"], "8")
        self.assertEqual(params["marginLeft"], "8")
        self.assertEqual(params["marginRight"], "8")
        self.assertEqual(params["headerFont"], "serif")
        self.assertEqual(params["linkStyle"], "chip")
        self.assertEqual(params["listSkills"], "comma")
        self.assertEqual(params["listLanguages"], "comma")
        self.assertEqual(params["listCertifications"], "pills")
        self.assertEqual(params["listAwards"], "pills")
        self.assertEqual(params["photoSide"], "right")
        self.assertEqual(params["lang"], "pt")
        self.assertEqual(params["contentLang"], "pt")

        defaults_en = build_pdf_query_params(None, lang="en")
        self.assertEqual(defaults_en["template"], "swiss-single")
        self.assertEqual(defaults_en["marginTop"], "8")
        self.assertEqual(defaults_en["marginBottom"], "8")
        self.assertEqual(defaults_en["marginLeft"], "8")
        self.assertEqual(defaults_en["marginRight"], "8")
        self.assertEqual(defaults_en["fontSize"], "2")
        self.assertEqual(defaults_en["compactMode"], "true")
        self.assertEqual(defaults_en["showContactIcons"], "true")
        self.assertEqual(defaults_en["accentColor"], "blue")
        self.assertEqual(defaults_en["linkStyle"], "chip")
        self.assertEqual(defaults_en["listSkills"], "comma")
        self.assertEqual(defaults_en["listLanguages"], "comma")
        self.assertEqual(defaults_en["listCertifications"], "pills")
        self.assertEqual(defaults_en["listAwards"], "pills")
        self.assertEqual(defaults_en["photoSide"], "right")
        self.assertEqual(defaults_en["lang"], "en")
        self.assertEqual(defaults_en["contentLang"], "en")

        explicit_false = build_pdf_query_params(
            {
                "compactMode": False,
                "showContactIcons": False,
                "linkStyle": "url",
                "listStyle": {"skills": "pills", "awards": "comma"},
                "photoSide": "left",
            },
            lang="pt",
            content_lang="en",
        )
        self.assertEqual(explicit_false["compactMode"], "false")
        self.assertEqual(explicit_false["showContactIcons"], "false")
        self.assertEqual(explicit_false["linkStyle"], "url")
        self.assertEqual(explicit_false["listSkills"], "pills")
        self.assertEqual(explicit_false["listAwards"], "comma")
        self.assertEqual(explicit_false["photoSide"], "left")
        self.assertEqual(explicit_false["contentLang"], "en")

        self.assertEqual(
            detect_job_language(
                "Desenvolvedor Backend Python",
                "Buscamos pessoa desenvolvedora para atuar com Python, FastAPI, Docker e AWS. Requisitos: experiência com APIs REST.",
            ),
            "pt",
        )
        self.assertEqual(
            detect_job_language(
                "Software Engineer (Backend)",
                "We are looking for a strong Software Engineer to join our remote team. Responsibilities: design and build scalable APIs with Python and PostgreSQL.",
            ),
            "en",
        )
        self.assertEqual(
            detect_job_language(
                "Software Engineer (Backend)",
                "Estamos buscando desenvolvedor para atuar com Python, FastAPI e AWS. Requisitos: experiência com Docker e PostgreSQL.",
            ),
            "pt",
        )

    def test_db_migration_adds_ats_columns_and_preserves_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY,
                    canonical_url TEXT NOT NULL UNIQUE,
                    source_platform TEXT NOT NULL,
                    title TEXT,
                    company TEXT,
                    raw_jd TEXT,
                    status TEXT NOT NULL DEFAULT 'NEW',
                    match_score REAL,
                    missing_requirements TEXT,
                    triage_reasoning TEXT,
                    pdf_path TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            legacy_job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/900001",
                title="Desenvolvedor Pleno Backend",
                status=JobStatus.TRIAGED_IN,
            )
            conn.execute(
                """
                INSERT INTO jobs (
                    id, canonical_url, source_platform, title, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    legacy_job.id,
                    legacy_job.canonical_url,
                    legacy_job.source_platform.value,
                    legacy_job.title,
                    legacy_job.status.value,
                    legacy_job.created_at.isoformat(),
                    legacy_job.created_at.isoformat(),
                ),
            )
            conn.commit()
            conn.close()

            with JobRepository(db_path) as repo:
                migrated = repo.get_job(legacy_job.id)
                assert migrated is not None
                self.assertIsNone(migrated.ats_score)
                self.assertIsNone(migrated.ats_details)
                repo.update_status(
                    legacy_job.id,
                    JobStatus.CV_READY,
                    ats_score=84.5,
                    ats_details={"overall_score": 84.5, "sub_scores": {"title_match": 100.0}},
                )
                updated = repo.get_job(legacy_job.id)
                assert updated is not None
                self.assertEqual(updated.ats_score, 84.5)
                self.assertEqual(updated.ats_details["sub_scores"]["title_match"], 100.0)

    def test_clean_jd_for_tailoring_removes_company_boilerplate_and_benefits(self) -> None:
        raw_ciandt = """Na CI&T , ajudamos grandes empresas a transformar o potencial da AI em impacto real nos negócios com AI Deployment.
Com 30 anos de experiência em transformação tecnológica, aceleramos inovação com expertise em agentic SDLC, application modernization, Data & AI, martech e business strategy.
Somos 8.000 CI&Ters em mais de 25 países, colaborando para construir soluções com impacto real.
Importante
: se você reside na Região Metropolitana de Campinas, sua presença nos escritórios será obrigatória.
A CI&T busca uma pessoa desenvolvedora Pleno Backend para atuar na Squad de Pix Experience. Se você tem sólidos conhecimentos em Kotlin + Spring Boot e Golang, essa é a sua oportunidade.
Requisitos para este desafio:
Sólidos conhecimentos em Kotlin e Spring Boot.
Conhecimentos em Golang.
Experiência com Cloud AWS.
[Opcional] Diferenciais:
Conhecimentos em outras linguagens backend: Java, Python.
#LI-DJ1
#LI-midsenior
Nossos benefícios:
Plano de saúde e odontológico;
Vale alimentação e refeição;
Mais detalhes sobre os nossos benefícios aqui: https://ciandt.com/br/pt-br/carreiras
Na CI&T, a inclusão começa no primeiro contato. Se você é pessoa com deficiência..."""

        cleaned = clean_jd_for_tailoring(raw_ciandt)
        self.assertIn("Squad de Pix Experience", cleaned)
        self.assertIn("Conhecimentos em Golang.", cleaned)
        self.assertIn("Conhecimentos em outras linguagens backend: Java, Python.", cleaned)
        self.assertNotIn("martech", cleaned)
        self.assertNotIn("business strategy", cleaned)
        self.assertNotIn("Plano de saúde", cleaned)
        self.assertNotIn("#LI-DJ1", cleaned)
        self.assertNotIn("inclusão começa", cleaned)

        short_jd = "Backend Go e Python Pleno com PostgreSQL e Docker."
        self.assertEqual(clean_jd_for_tailoring(short_jd), short_jd)

    def test_fallback_html_preserves_skill_categories(self) -> None:
        html_doc = render_resume_data_to_html(
            {
                "personalInfo": {"name": "Alex", "title": "Engenheiro de Software"},
                "additional": {
                    "technicalSkills": [
                        "Linguagens: Go, Python",
                        "---",
                        "Backend: FastAPI, Gin",
                    ]
                },
            }
        )
        self.assertIn("<strong>Linguagens:</strong> Go, Python", html_doc)
        self.assertIn("<strong>Backend:</strong> FastAPI, Gin", html_doc)

    async def test_backend_pdf_export_headline_patch_template_settings_and_ats(self) -> None:
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            base_cv = tmp_path / "base_cv.md"
            base_cv.write_text("<!-- template only -->", encoding="utf-8")
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "BASE_CV_PATH": base_cv,
                    "RESUMES_DIR": tmp_path / "resumes",
                    "RESUMEMATCHER_MODEL": "qwen/qwen3.5-plus-02-15",
                }
            )

            captured: dict[str, object] = {}
            template_settings = {
                "template": "swiss-single",
                "pageSize": "A4",
                "margins": {"top": 10, "bottom": 10, "left": 10, "right": 10},
                "spacing": {"section": 3, "item": 2, "lineHeight": 3},
                "fontSize": {
                    "base": 3,
                    "headerScale": 3,
                    "headerFont": "serif",
                    "bodyFont": "sans-serif",
                },
                "compactMode": True,
                "showContactIcons": True,
                "accentColor": "blue",
            }
            tailored_data = {
                "personalInfo": {"name": "Alex Dev", "title": "Engenheiro de Software"},
                "summary": "Desenvolvedor backend.",
                "workExperience": [],
                "education": [],
                "additional": {"technicalSkills": ["Linguagens: Go, Python"]},
            }

            def handler(req: httpx.Request) -> httpx.Response:
                p = req.url.path
                if p == "/api/v1/health":
                    return httpx.Response(200, json={"status": "healthy"})
                if p == "/api/v1/status":
                    return httpx.Response(200, json={"llm_configured": True, "has_master_resume": True})
                if p == "/api/v1/config/llm-api-key" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={
                            "provider": "openrouter",
                            "model": "meta-llama/llama-3.3-70b-instruct",
                            "api_key": "sk-o****c0",
                        },
                    )
                if p == "/api/v1/config/llm-api-key" and req.method == "PUT":
                    captured["updated_llm"] = json.loads(req.content.decode("utf-8"))
                    return httpx.Response(
                        200,
                        json={
                            "provider": "openrouter",
                            "model": captured["updated_llm"]["model"],  # type: ignore[index]
                            "api_key": "sk-o****c0",
                        },
                    )
                if p == "/api/v1/config/features" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={
                            "enable_cover_letter": False,
                            "enable_outreach_message": False,
                            "enable_interview_prep": True,
                        },
                    )
                if p == "/api/v1/config/features" and req.method == "PUT":
                    captured["updated_features"] = json.loads(req.content.decode("utf-8"))
                    return httpx.Response(
                        200,
                        json={
                            "enable_cover_letter": False,
                            "enable_outreach_message": False,
                            "enable_interview_prep": False,
                        },
                    )
                if p == "/api/v1/config/prompts" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={
                            "default_prompt_id": "full",
                            "prompt_options": [
                                {"id": "nudge", "label": "Light nudge"},
                                {"id": "keywords", "label": "Keywords"},
                                {"id": "full", "label": "Full"},
                                {"id": "heavy", "label": "Heavy"},
                            ],
                        },
                    )
                if p == "/api/v1/config/prompts" and req.method == "PUT":
                    captured["updated_prompt"] = json.loads(req.content.decode("utf-8"))
                    return httpx.Response(
                        200,
                        json={
                            "default_prompt_id": captured["updated_prompt"]["default_prompt_id"],  # type: ignore[index]
                            "prompt_options": [],
                        },
                    )
                if p == "/api/v1/resumes/list":
                    return httpx.Response(
                        200,
                        json={
                            "request_id": "1",
                            "data": [
                                {
                                    "resume_id": "m1",
                                    "is_master": True,
                                    "is_default_master": True,
                                    "processing_status": "ready",
                                    "template_settings": template_settings,
                                }
                            ],
                        },
                    )
                if p == "/api/v1/config/language":
                    return httpx.Response(200, json={"ui_language": "pt", "content_language": "pt"})
                if p == "/api/v1/jobs/upload":
                    captured["uploaded_jd"] = json.loads(req.content.decode("utf-8"))["job_descriptions"][0]
                    return httpx.Response(200, json={"job_id": ["j1"]})
                if p == "/api/v1/resumes/improve":
                    captured["improve_body"] = json.loads(req.content.decode("utf-8"))
                    return httpx.Response(
                        200,
                        json={
                            "request_id": "2",
                            "data": {
                                "resume_id": "t1",
                                "job_id": "j1",
                                "resume_preview": tailored_data,
                                "ats_score": {
                                    "overall_score": 69.2,
                                    "sub_scores": {"title_match": 0.0, "keyword_match": 76.5},
                                    "missing_keywords": ["Kafka"],
                                    "injectable_keywords": [],
                                    "recommendations": ["Use the exact job title..."],
                                },
                            },
                        },
                    )
                if p == "/api/v1/resumes" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={
                            "request_id": "3",
                            "data": {
                                "resume_id": "t1",
                                "processed_resume": tailored_data,
                                "template_settings": template_settings,
                            },
                        },
                    )
                if p == "/api/v1/jobs/j1":
                    return httpx.Response(
                        200,
                        json={
                            "job_id": "j1",
                            "role": "Pleno Backend",
                            "job_keywords": {"role": "Pleno Backend"},
                        },
                    )
                if p == "/api/v1/resumes/t1" and req.method == "PATCH":
                    captured["patched_body"] = json.loads(req.content.decode("utf-8"))
                    return httpx.Response(200, json={"request_id": "4", "data": {}})
                if p == "/api/v1/resumes/t1/ats-score" and req.method == "POST":
                    return httpx.Response(
                        200,
                        json={
                            "calculated_at": "2026-12-04T20:30:00Z",
                            "score": {
                                "overall_score": 84.2,
                                "sub_scores": {"title_match": 100.0, "keyword_match": 76.5},
                                "missing_keywords": ["Kafka"],
                                "injectable_keywords": [],
                                "recommendations": [],
                            },
                        },
                    )
                if p == "/api/v1/resumes/t1/pdf":
                    captured["pdf_params"] = dict(req.url.params)
                    return httpx.Response(
                        200,
                        content=b"%PDF-1.4\n%mocked-resume-matcher-pdf\n",
                        headers={"content-type": "application/pdf"},
                    )
                raise AssertionError(f"Unexpected request: {req.method} {p}")

            def fe_handler(req: httpx.Request) -> httpx.Response:
                return httpx.Response(200, text="<html>Resume Matcher</html>")

            client = httpx.AsyncClient(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(handler))
            fe_client = httpx.AsyncClient(base_url="http://127.0.0.1:3000", transport=httpx.MockTransport(fe_handler))

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/800002",
                    title="Desenvolvedor Pleno Backend (PJ)",
                    raw_jd=(
                        "Na Acme, ajudamos empresas com martech e business strategy.\n"
                        "A Acme busca uma pessoa desenvolvedora Pleno Backend para atuar com Go e Python.\n"
                        "Requisitos: Go, Python, PostgreSQL, Docker, AWS, APIs REST, testes unitários.\n"
                        "Nossos benefícios:\nPlano de saúde e odontológico.\n"
                    ),
                    status=JobStatus.TRIAGED_IN,
                )
                repo.insert_job(job)
                bridge = ResumeMatcherBridge(
                    cfg, http_client=client, frontend_http_client=fe_client
                )
                try:
                    rep = await bridge.run(repo)
                finally:
                    await bridge.aclose()
                    await client.aclose()
                    await fe_client.aclose()

                self.assertEqual(rep.cvs_built, 1)
                self.assertEqual(rep.exported_via_backend_pdf, 1)
                self.assertEqual(rep.rendered_locally_pdf, 0)
                self.assertEqual(
                    captured["updated_llm"],  # type: ignore[index]
                    {"provider": "openrouter", "model": "qwen/qwen3.5-plus-02-15"},
                )
                self.assertEqual(
                    captured["updated_features"],  # type: ignore[index]
                    {"enable_interview_prep": False},
                )
                self.assertEqual(
                    captured["updated_prompt"],  # type: ignore[index]
                    {"default_prompt_id": "nudge"},
                )
                improve_body = captured["improve_body"]  # type: ignore[index]
                self.assertEqual(
                    {k: improve_body[k] for k in ("resume_id", "job_id", "prompt_id")},
                    {"resume_id": "m1", "job_id": "j1", "prompt_id": "nudge"},
                )
                if "forbidden_skills" in improve_body:
                    self.assertIsInstance(improve_body["forbidden_skills"], list)
                self.assertNotIn("martech", str(captured["uploaded_jd"]))
                self.assertNotIn("Plano de saúde", str(captured["uploaded_jd"]))
                self.assertEqual(
                    captured["patched_body"]["personalInfo"]["title"],  # type: ignore[index]
                    "Desenvolvedor Pleno Backend",
                )
                self.assertEqual(captured["pdf_params"]["compactMode"], "true")  # type: ignore[index]
                self.assertEqual(captured["pdf_params"]["showContactIcons"], "true")  # type: ignore[index]
                self.assertEqual(captured["pdf_params"]["lang"], "pt")  # type: ignore[index]

                saved = repo.get_job(job.id)
                assert saved is not None and saved.pdf_path is not None
                self.assertEqual(saved.status, JobStatus.CV_READY)
                self.assertEqual(saved.ats_score, 84.2)
                assert saved.ats_details is not None
                self.assertEqual(saved.ats_details["headline_applied"], "Desenvolvedor Pleno Backend")
                self.assertEqual(saved.ats_details["sub_scores"]["title_match"], 100.0)
                self.assertTrue(saved.pdf_path.read_bytes().startswith(b"%PDF-1.4"))

    async def test_ensure_frontend_running_handles_healthy_and_missing_dir(self) -> None:
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            missing_dir = Path(tmp) / "no-frontend"
            cfg = live.model_copy(
                update={
                    "DATA_DIR": Path(tmp),
                    "RESUMEMATCHER_FRONTEND_DIR": missing_dir,
                }
            )
            ok_fe = httpx.AsyncClient(
                base_url="http://127.0.0.1:3000",
                transport=httpx.MockTransport(lambda _: httpx.Response(200, text="ok")),
            )
            down_fe = httpx.AsyncClient(
                base_url="http://127.0.0.1:3000",
                transport=httpx.MockTransport(lambda _: httpx.Response(503, text="down")),
            )
            bridge_ok = ResumeMatcherBridge(cfg, frontend_http_client=ok_fe)
            bridge_down = ResumeMatcherBridge(cfg, frontend_http_client=down_fe)
            try:
                self.assertFalse(await bridge_ok.ensure_frontend_running())
                self.assertFalse(await bridge_down.ensure_frontend_running())
            finally:
                await bridge_ok.aclose()
                await bridge_down.aclose()
                await ok_fe.aclose()
                await down_fe.aclose()

    async def test_sync_prompt_config_and_improve_prompt_id_variants(self) -> None:
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "RESUMES_DIR": tmp_path / "resumes",
                    "RESUMEMATCHER_PROMPT_ID": "nudge",
                }
            )

            # 1) Already matches desired -> no PUT issued
            calls_match: list[tuple[str, str]] = []

            def match_handler(req: httpx.Request) -> httpx.Response:
                calls_match.append((req.method, req.url.path))
                if req.url.path == "/api/v1/config/prompts" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={"default_prompt_id": "nudge", "prompt_options": []},
                    )
                raise AssertionError(f"Unexpected request: {req.method} {req.url.path}")

            c_match = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(match_handler),
            )
            b_match = ResumeMatcherBridge(cfg, http_client=c_match)
            try:
                await b_match._sync_prompt_config()
            finally:
                await b_match.aclose()
                await c_match.aclose()
            self.assertEqual(calls_match, [("GET", "/api/v1/config/prompts")])

            # 2) Different backend value -> PUTs {"default_prompt_id": "nudge"}
            put_bodies: list[dict[str, object]] = []

            def diff_handler(req: httpx.Request) -> httpx.Response:
                if req.url.path == "/api/v1/config/prompts" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={"default_prompt_id": "heavy", "prompt_options": []},
                    )
                if req.url.path == "/api/v1/config/prompts" and req.method == "PUT":
                    put_bodies.append(json.loads(req.content.decode("utf-8")))
                    return httpx.Response(
                        200,
                        json={"default_prompt_id": "nudge", "prompt_options": []},
                    )
                raise AssertionError(f"Unexpected request: {req.method} {req.url.path}")

            c_diff = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(diff_handler),
            )
            b_diff = ResumeMatcherBridge(cfg, http_client=c_diff)
            try:
                await b_diff._sync_prompt_config()
            finally:
                await b_diff.aclose()
                await c_diff.aclose()
            self.assertEqual(put_bodies, [{"default_prompt_id": "nudge"}])

            # 3) 404 or HTTPError on GET -> gracefully ignored
            def err_handler(req: httpx.Request) -> httpx.Response:
                raise httpx.ConnectError("connection refused", request=req)

            c_404 = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(lambda _: httpx.Response(404)),
            )
            c_err = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(err_handler),
            )
            b_404 = ResumeMatcherBridge(cfg, http_client=c_404)
            b_err = ResumeMatcherBridge(cfg, http_client=c_err)
            try:
                await b_404._sync_prompt_config()
                await b_err._sync_prompt_config()
            finally:
                await b_404.aclose()
                await b_err.aclose()
                await c_404.aclose()
                await c_err.aclose()

            # 4) build_tailored_resume sends configured RESUMEMATCHER_PROMPT_ID in /resumes/improve
            cfg_kw = cfg.model_copy(update={"RESUMEMATCHER_PROMPT_ID": "keywords"})
            improve_payloads: list[dict[str, object]] = []

            def improve_handler(req: httpx.Request) -> httpx.Response:
                p = req.url.path
                if p == "/api/v1/jobs/upload":
                    return httpx.Response(200, json={"job_id": ["j9"]})
                if p == "/api/v1/resumes/improve":
                    improve_payloads.append(json.loads(req.content.decode("utf-8")))
                    return httpx.Response(
                        200,
                        json={
                            "request_id": "r1",
                            "data": {
                                "resume_id": "t9",
                                "job_id": "j9",
                                "resume_preview": {
                                    "personalInfo": {"name": "Alex Dev", "title": "Backend Dev"},
                                    "summary": "Backend engineer.",
                                    "workExperience": [],
                                    "education": [],
                                    "additional": {"technicalSkills": ["Python"]},
                                },
                            },
                        },
                    )
                if p == "/api/v1/resumes/t9/pdf":
                    return httpx.Response(
                        200,
                        content=b"%PDF-1.4\n%mocked\n",
                        headers={"content-type": "application/pdf"},
                    )
                if p in ("/api/v1/resumes", "/api/v1/jobs/j9", "/api/v1/resumes/t9/ats-score", "/api/v1/config/language"):
                    return httpx.Response(404, json={"detail": "Not mocked"})
                raise AssertionError(f"Unexpected request: {req.method} {p}")

            c_imp = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(improve_handler),
            )
            b_imp = ResumeMatcherBridge(cfg_kw, http_client=c_imp)
            try:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/800099",
                    title="Backend Dev",
                    raw_jd="Python backend role with FastAPI and PostgreSQL " * 4,
                    status=JobStatus.TRIAGED_IN,
                )
                await b_imp.build_tailored_resume(job, master_resume_id="m9")
            finally:
                await b_imp.aclose()
                await c_imp.aclose()
            self.assertEqual(len(improve_payloads), 1)
            self.assertEqual(
                {k: improve_payloads[0][k] for k in ("resume_id", "job_id", "prompt_id")},
                {"resume_id": "m9", "job_id": "j9", "prompt_id": "keywords"},
            )

    async def test_ensure_proxy_running_and_startup_order_before_backend(self) -> None:
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            script_file = tmp_path / "scripts" / "openrouter_nothink_proxy.py"
            script_file.parent.mkdir(parents=True, exist_ok=True)
            script_file.write_text("# dummy proxy\n", encoding="utf-8")

            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "RESUMES_DIR": tmp_path / "resumes",
                    "OPENROUTER_PROXY_AUTOSTART": True,
                    "OPENROUTER_PROXY_URL": "http://127.0.0.1:8787/api/v1",
                    "OPENROUTER_PROXY_SCRIPT": script_file,
                    "OPENROUTER_PROXY_REASONING_MODE": "enabled_false",
                    "OPENROUTER_PROXY_STARTUP_TIMEOUT_SECONDS": 3.0,
                }
            )

            # 1) Proxy já online -> não inicia novo processo.
            ok_proxy = httpx.AsyncClient(
                base_url="http://127.0.0.1:8787",
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(200, json={"status": "ok"})
                    if req.url.path == "/health"
                    else httpx.Response(404)
                ),
            )
            b_ok = ResumeMatcherBridge(cfg, proxy_http_client=ok_proxy)
            try:
                with patch("asyncio.create_subprocess_exec", new=AsyncMock()) as mock_exec:
                    self.assertFalse(await b_ok.ensure_proxy_running())
                    mock_exec.assert_not_called()
            finally:
                await b_ok.aclose()
                await ok_proxy.aclose()

            # 2) Proxy offline -> inicia processo, aguarda /health e retorna True.
            health_calls = {"n": 0}

            def boot_handler(req: httpx.Request) -> httpx.Response:
                self.assertEqual(req.url.path, "/health")
                health_calls["n"] += 1
                if health_calls["n"] == 1:
                    raise httpx.ConnectError("connection refused", request=req)
                return httpx.Response(200, json={"status": "ok"})

            boot_proxy = httpx.AsyncClient(
                base_url="http://127.0.0.1:8787",
                transport=httpx.MockTransport(boot_handler),
            )
            fake_proc = SimpleNamespace(pid=4242, returncode=None)
            b_boot = ResumeMatcherBridge(cfg, proxy_http_client=boot_proxy)
            try:
                with patch(
                    "asyncio.create_subprocess_exec",
                    new=AsyncMock(return_value=fake_proc),
                ) as mock_exec:
                    spawned = await b_boot.ensure_proxy_running()
                    self.assertTrue(spawned)
                    mock_exec.assert_awaited_once()
                    args = mock_exec.call_args.args
                    self.assertEqual(
                        args,
                        (
                            sys.executable,
                            str(script_file),
                            "--host",
                            "127.0.0.1",
                            "--port",
                            "8787",
                            "--reasoning-mode",
                            "enabled_false",
                            "--usage-log",
                            str(tmp_path / "openrouter_proxy_usage.jsonl"),
                        ),
                    )
            finally:
                await b_boot.aclose()
                await boot_proxy.aclose()

            # 3) Script ausente quando proxy está offline -> ResumeMatcherError.
            down_proxy = httpx.AsyncClient(
                base_url="http://127.0.0.1:8787",
                transport=httpx.MockTransport(
                    lambda req: (_ for _ in ()).throw(httpx.ConnectError("down", request=req))
                ),
            )
            cfg_missing = cfg.model_copy(update={"OPENROUTER_PROXY_SCRIPT": tmp_path / "missing.py"})
            b_missing = ResumeMatcherBridge(cfg_missing, proxy_http_client=down_proxy)
            try:
                with self.assertRaises(ResumeMatcherError):
                    await b_missing.ensure_proxy_running()
            finally:
                await b_missing.aclose()
                await down_proxy.aclose()

            # 4) Ordem garantida em run(): proxy inicia ANTES do backend do Resume-Matcher.
            order: list[str] = []
            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/800100",
                    title="Backend Dev",
                    raw_jd="Python backend role with FastAPI and PostgreSQL " * 4,
                    status=JobStatus.TRIAGED_IN,
                )
                repo.insert_job(job)

                b_order = ResumeMatcherBridge(cfg)
                try:
                    async def _mock_proxy() -> bool:
                        order.append("proxy")
                        return True

                    async def _mock_backend() -> bool:
                        order.append("backend")
                        return True

                    async def _mock_frontend() -> bool:
                        order.append("frontend")
                        return False

                    async def _mock_llm() -> None:
                        order.append("llm")

                    async def _mock_master() -> str:
                        order.append("master")
                        return "m1"

                    pdf_out = cfg.RESUMES_DIR / f"{job.id}.pdf"
                    pdf_out.parent.mkdir(parents=True, exist_ok=True)
                    pdf_out.write_bytes(b"%PDF-1.4\n%ok\n")

                    with (
                        patch.object(b_order, "ensure_proxy_running", side_effect=_mock_proxy),
                        patch.object(b_order, "ensure_backend_running", side_effect=_mock_backend),
                        patch.object(b_order, "ensure_frontend_running", side_effect=_mock_frontend),
                        patch.object(b_order, "ensure_llm_configured", side_effect=_mock_llm),
                        patch.object(b_order, "resolve_master_resume_id", side_effect=_mock_master),
                        patch.object(
                            b_order,
                            "build_tailored_resume",
                            new=AsyncMock(
                                return_value=SimpleNamespace(
                                    pdf_path=pdf_out,
                                    ats_score=80.0,
                                    ats_details={"overall_score": 80.0},
                                    used_backend_pdf=True,
                                    title="Backend Dev",
                                    headline_applied="Backend Dev",
                                )
                            ),
                        ),
                    ):
                        rep = await b_order.run(repo)

                    self.assertTrue(rep.proxy_spawned)
                    self.assertTrue(rep.backend_spawned)
                    self.assertEqual(order[:4], ["proxy", "backend", "frontend", "llm"])
                finally:
                    await b_order.aclose()

    async def test_selects_pt_and_en_master_resumes_by_job_language(self) -> None:
        live = get_settings()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            base_cv = tmp_path / "base_cv.md"
            base_cv.write_text("<!-- template only -->", encoding="utf-8")
            pt_id = "f9fec116-0bd8-4859-b7a0-7834cfcff57f"
            en_id = "226ff60d-28a5-4c6c-b6e2-50147ff13055"
            cfg = live.model_copy(
                update={
                    "DATA_DIR": tmp_path,
                    "DB_PATH": tmp_path / "jobs.db",
                    "BASE_CV_PATH": base_cv,
                    "RESUMES_DIR": tmp_path / "resumes",
                    "RESUMEMATCHER_MASTER_RESUME_ID_PT": pt_id,
                    "RESUMEMATCHER_MASTER_RESUME_ID_EN": en_id,
                    "BUILD_CV_PRECHECK_EXPIRED": False,
                }
            )
            ts_v2 = {
                "template": "swiss-single",
                "pageSize": "A4",
                "margins": {"top": 10, "bottom": 10, "left": 10, "right": 10},
                "spacing": {"section": 3, "item": 2, "lineHeight": 3},
                "fontSize": {
                    "base": 2,
                    "headerScale": 3,
                    "headerFont": "serif",
                    "bodyFont": "sans-serif",
                },
                "compactMode": True,
                "showContactIcons": True,
                "accentColor": "blue",
            }
            improve_calls: list[dict[str, object]] = []
            pdf_calls: list[dict[str, str]] = []
            counter = 0

            def handler(req: httpx.Request) -> httpx.Response:
                nonlocal counter
                p = req.url.path
                if p == "/api/v1/health":
                    return httpx.Response(200, json={"status": "healthy"})
                if p == "/api/v1/status":
                    return httpx.Response(200, json={"llm_configured": True, "has_master_resume": True})
                if p == "/api/v1/config/llm-api-key":
                    return httpx.Response(200, json={"provider": "openrouter", "model": cfg.RESUMEMATCHER_MODEL or "m"})
                if p == "/api/v1/config/features":
                    return httpx.Response(200, json={"enable_interview_prep": False})
                if p == "/api/v1/config/prompts":
                    return httpx.Response(200, json={"default_prompt_id": cfg.RESUMEMATCHER_PROMPT_ID})
                if p == "/api/v1/resumes/list":
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {
                                    "resume_id": pt_id,
                                    "title": "Alexander_Software_Engineer_v2",
                                    "is_master": True,
                                    "is_default_master": True,
                                    "processing_status": "ready",
                                    "template_settings": ts_v2,
                                },
                                {
                                    "resume_id": en_id,
                                    "title": "EN_Alexander_Software_Engineer_v2",
                                    "is_master": True,
                                    "is_default_master": False,
                                    "processing_status": "ready",
                                    "template_settings": ts_v2,
                                },
                            ]
                        },
                    )
                if p == "/api/v1/config/language":
                    return httpx.Response(200, json={"ui_language": "pt", "content_language": "pt"})
                if p == "/api/v1/jobs/upload":
                    counter += 1
                    return httpx.Response(200, json={"job_id": [f"j{counter}"]})
                if p == "/api/v1/resumes/improve":
                    body = json.loads(req.content.decode("utf-8"))
                    improve_calls.append(body)
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "resume_id": f"t{counter}",
                                "job_id": body["job_id"],
                                "resume_preview": {"personalInfo": {"name": "Alex", "title": "Engineer"}},
                            }
                        },
                    )
                if p == "/api/v1/resumes" and req.method == "GET":
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "resume_id": req.url.params.get("resume_id"),
                                "processed_resume": {"personalInfo": {"name": "Alex", "title": "Engineer"}},
                                "template_settings": None,
                            }
                        },
                    )
                if p.startswith("/api/v1/resumes/") and req.method == "PATCH":
                    return httpx.Response(200, json={"data": {}})
                if p.endswith("/ats-score"):
                    return httpx.Response(200, json={"score": {"overall_score": 80.0}})
                if p.endswith("/pdf"):
                    pdf_calls.append(dict(req.url.params))
                    return httpx.Response(200, content=b"%PDF-1.4\n%ok\n")
                raise AssertionError(f"Unexpected request: {req.method} {p}")

            client = httpx.AsyncClient(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(handler))
            fe_client = httpx.AsyncClient(
                base_url="http://127.0.0.1:3000",
                transport=httpx.MockTransport(lambda _: httpx.Response(200, text="ok")),
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_job(
                    JobPosting(
                        canonical_url="https://www.linkedin.com/jobs/view/900001",
                        title="Desenvolvedor Backend Python Pleno",
                        raw_jd="Buscamos desenvolvedor para atuar com Python, FastAPI e PostgreSQL. Requisitos: experiência com Docker e AWS.",
                        status=JobStatus.TRIAGED_IN,
                    )
                )
                repo.insert_job(
                    JobPosting(
                        canonical_url="https://www.linkedin.com/jobs/view/900002",
                        title="Backend Software Engineer",
                        raw_jd="We are looking for a strong Software Engineer to join our remote team. Responsibilities: design and build scalable APIs with Python, Docker, and PostgreSQL.",
                        status=JobStatus.TRIAGED_IN,
                    )
                )
                bridge = ResumeMatcherBridge(cfg, http_client=client, frontend_http_client=fe_client)
                try:
                    rep = await bridge.run(repo)
                finally:
                    await bridge.aclose()
                    await client.aclose()
                    await fe_client.aclose()

                self.assertEqual(rep.cvs_built, 2)
                self.assertEqual([c["resume_id"] for c in improve_calls], [pt_id, en_id])
                self.assertEqual([c["lang"] for c in pdf_calls], ["pt", "en"])
                self.assertTrue(all(c["fontSize"] == "2" for c in pdf_calls))
                self.assertTrue(all(c["compactMode"] == "true" for c in pdf_calls))
                self.assertTrue(all(c["showContactIcons"] == "true" for c in pdf_calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
