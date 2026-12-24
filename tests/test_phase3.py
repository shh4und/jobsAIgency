"""Testes automatizados da Fase 3 (JobApplicator, HITL, MCPServer e CLI)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from PIL import Image

from main import build_parser, format_status_table
from src.agent.applicator import (
    _ULTRAFAST_SYSTEM_EXTENSION,
    ApplicationReport,
    JobApplicator,
    _apply_pt_br_locale_cdp,
    _create_chromium_browser,
    _create_openrouter_llm,
    _serialize_agent_history,
    build_application_prompt,
    detect_submission_confirmation,
)
from src.logging_utils import close_session_logging, start_session_logging
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    utcnow,
)
from src.db import JobRepository
from src.llm import JevClient
from src.mcp_server import (
    configure_mcp_settings,
    get_pipeline_summary,
    list_hitl_jobs,
    mark_job_status,
    mcp,
    trigger_pipeline_step,
)


def _sample_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    resumes_dir = data_dir / "resumes"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-1234567890",
        "BROWSER_AGENT_MODEL": "google/gemini-3.1-pro-preview",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": Path("/home/dnxx/projects/job-agent/data/perfil.json"),
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": resumes_dir,
        "MAX_DAILY_APPLICATIONS": 10,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _sample_profile() -> CandidateProfile:
    raw = json.loads(Path("/home/dnxx/projects/job-agent/data/perfil.json").read_text(encoding="utf-8"))
    return CandidateProfile.model_validate(raw)


def _make_pdf(path: Path, content: bytes = b"%PDF-1.4\n%test-cv\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


class TestPhase3DatabaseMigrationAndMethods(unittest.TestCase):
    def test_legacy_db_migration_adds_hitl_and_applied_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy_p2.db"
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
                    ats_score REAL,
                    ats_details TEXT,
                    missing_requirements TEXT,
                    triage_reasoning TEXT,
                    pdf_path TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            j1 = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/910001",
                title="Desenvolvedor Go Pleno",
                company="Acme",
                status=JobStatus.CV_READY,
            )
            conn.execute(
                """
                INSERT INTO jobs (id, canonical_url, source_platform, title, company, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    j1.id,
                    j1.canonical_url,
                    j1.source_platform.value,
                    j1.title,
                    j1.company,
                    j1.status.value,
                    j1.created_at.isoformat(),
                    j1.created_at.isoformat(),
                ),
            )
            conn.commit()
            conn.close()

            with JobRepository(db_path) as repo:
                migrated = repo.get_job(j1.id)
                assert migrated is not None
                self.assertIsNone(migrated.hitl_reason)
                self.assertIsNone(migrated.hitl_url)
                self.assertIsNone(migrated.applied_at)

                ready = repo.list_ready_to_apply(limit=5)
                self.assertEqual([j.id for j in ready], [j1.id])
                self.assertEqual([j.id for j in repo.list_ready_to_apply(limit=5, job_id=j1.id)], [j1.id])
                self.assertEqual(repo.list_ready_to_apply(limit=5, job_id="inexistente"), [])

                self.assertTrue(
                    repo.mark_hitl_pending(j1.id, "CAPTCHA detectado", "https://acme.gupy.io/apply")
                )
                hitl = repo.get_job(j1.id)
                assert hitl is not None
                self.assertEqual(hitl.status, JobStatus.HITL_PENDING)
                self.assertEqual(hitl.hitl_reason, "CAPTCHA detectado")
                self.assertEqual(hitl.hitl_url, "https://acme.gupy.io/apply")
                self.assertEqual(repo.count_applied_today(), 0)

                self.assertTrue(repo.mark_applied(j1.id))
                applied = repo.get_job(j1.id)
                assert applied is not None
                self.assertEqual(applied.status, JobStatus.APPLIED)
                self.assertIsNotNone(applied.applied_at)
                self.assertIsNone(applied.hitl_reason)
                self.assertEqual(repo.count_applied_today(), 1)

                # Vaga aplicada ontem não deve entrar na contagem de hoje.
                j_old = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/910002",
                    status=JobStatus.APPLIED,
                    applied_at=utcnow() - timedelta(days=1),
                )
                repo.insert_job(j_old)
                self.assertEqual(repo.count_applied_today(), 1)

    def test_mark_already_applied_avoids_expired_clears_hitl_and_preserves_daily_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "already_applied.db"
            with JobRepository(db_path) as repo:
                j1 = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/123",
                    title="Desenvolvedor Júnior",
                    company="Empresa X",
                    status=JobStatus.CV_READY,
                    triage_reasoning="Aderência Python/Go",
                )
                repo.insert_job(j1)
                repo.mark_hitl_pending(j1.id, "HITL antigo", "https://www.glassdoor.com.br/job-listing/123")

                self.assertTrue(
                    repo.mark_already_applied(
                        j1.id,
                        reason="Página exibe 'Candidatou-se'",
                        current_url="https://smartapply.indeed.com/beta/indeedapply/123",
                    )
                )
                saved = repo.get_job(j1.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)
                self.assertNotEqual(saved.status, JobStatus.EXPIRED)
                self.assertIsNone(saved.applied_at)
                self.assertIsNone(saved.hitl_reason)
                self.assertIsNone(saved.hitl_url)
                self.assertIsNone(saved.last_error)
                self.assertIn("[already_applied]", saved.triage_reasoning or "")
                self.assertIn("Aderência Python/Go", saved.triage_reasoning or "")
                self.assertEqual(repo.count_applied_today(), 0)
                self.assertEqual(
                    repo.list_ready_to_apply(include_hitl=True, include_errors=True),
                    [],
                )

                # Idempotência: segunda chamada não duplica a nota.
                self.assertTrue(
                    repo.mark_already_applied(
                        j1.id,
                        reason="Página exibe 'Candidatou-se'",
                        current_url="https://smartapply.indeed.com/beta/indeedapply/123",
                    )
                )
                saved_again = repo.get_job(j1.id)
                assert saved_again is not None
                self.assertEqual((saved_again.triage_reasoning or "").count("[already_applied]"), 1)


class TestPhase3JobApplicator(unittest.IsolatedAsyncioTestCase):
    async def test_daily_application_limit_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path, MAX_DAILY_APPLICATIONS=1)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "cv.pdf")

            with JobRepository(cfg.DB_PATH) as repo:
                j_done = JobPosting(canonical_url="https://www.linkedin.com/jobs/view/920001")
                j_next = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920002",
                    title="Backend Go",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_jobs([j_done, j_next])
                repo.mark_applied(j_done.id)

                browser_called = False

                def fail_browser(_: Settings):
                    nonlocal browser_called
                    browser_called = True
                    raise AssertionError("Browser não deveria abrir após atingir limite diário")

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    browser_factory=fail_browser,
                )
                rep = await applicator.run(repo)

                self.assertFalse(browser_called)
                self.assertTrue(rep.daily_limit_reached)
                self.assertEqual(rep.applied_today_start, 1)
                self.assertEqual(rep.skipped_daily_limit, 1)
                self.assertEqual(rep.applied, 0)
                still_ready = repo.get_job(j_next.id)
                assert still_ready is not None
                self.assertEqual(still_ready.status, JobStatus.CV_READY)

    async def test_missing_or_empty_pdf_marks_error_without_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            empty_pdf = _make_pdf(cfg.RESUMES_DIR / "empty.pdf", content=b"")

            with JobRepository(cfg.DB_PATH) as repo:
                j_empty = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920010",
                    status=JobStatus.CV_READY,
                    pdf_path=empty_pdf,
                )
                j_missing = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920011",
                    status=JobStatus.CV_READY,
                    pdf_path=cfg.RESUMES_DIR / "missing.pdf",
                )
                repo.insert_jobs([j_empty, j_missing])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=True,
                    browser_factory=lambda _: (_ for _ in ()).throw(AssertionError("no browser")),
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.jobs_failed, 2)
                self.assertEqual(rep.dry_run_count, 0)
                self.assertEqual(repo.get_job(j_empty.id).status, JobStatus.ERROR)  # type: ignore[union-attr]
                self.assertEqual(repo.get_job(j_missing.id).status, JobStatus.ERROR)  # type: ignore[union-attr]

    async def test_dry_run_builds_complete_prompt_without_browser_or_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "candidate_cv.pdf")

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920020",
                    title="Desenvolvedor Pleno Backend",
                    company="CI&T",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=True,
                    auto_submit=False,
                    browser_factory=lambda _: (_ for _ in ()).throw(AssertionError("browser chamado")),
                    llm_factory=lambda _: (_ for _ in ()).throw(AssertionError("llm chamado")),
                    agent_factory=lambda **_: (_ for _ in ()).throw(AssertionError("agent chamado")),
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.dry_run_count, 1)
                self.assertEqual(rep.jobs_failed, 0)
                self.assertEqual(len(rep.dry_run_plans), 1)
                prompt = rep.dry_run_plans[0]["prompt"]
                self.assertIn(str(pdf.resolve()), prompt)
                self.assertIn("strict_constraints", prompt)
                self.assertIn("experience", prompt)
                self.assertIn("education", prompt)
                self.assertIn("projects", prompt)
                self.assertIn("request_human_review", prompt)
                self.assertEqual(repo.get_job(job.id).status, JobStatus.CV_READY)  # type: ignore[union-attr]

    async def test_request_human_review_action_records_hitl_and_halts_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "hitl_cv.pdf")

            fake_browser = SimpleNamespace(stop=AsyncMock())
            captured_tools: dict[str, object] = {}

            class FakeAgent:
                def __init__(self, *, task, llm, browser, tools, judge=False) -> None:
                    captured_tools["tools"] = tools
                    captured_tools["task"] = task

                async def run(self, max_steps: int = 35):
                    tools_obj = captured_tools["tools"]
                    fn = next(t.function for t in tools_obj.functions if t.name == "request_human_review")  # type: ignore[attr-defined]
                    fn(
                        reason="Tela final de envio requer revisão humana",
                        current_url="https://ciandt.gupy.io/jobs/123/review",
                    )
                    # Aguarda para deixar o cancelamento da task encerrar o agente.
                    await asyncio.sleep(5.0)
                    return SimpleNamespace(status="completed")

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://ciandt.gupy.io/jobs/123",
                    title="Desenvolvedor Pleno Backend",
                    company="CI&T",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeAgent,
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.hitl_pending, 1)
                self.assertEqual(rep.applied, 0)
                self.assertEqual(rep.jobs_failed, 0)
                # Browser não deve ser encerrado em HITL para permitir intervenção manual.
                fake_browser.stop.assert_not_called()

                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.HITL_PENDING)
                self.assertEqual(saved.hitl_reason, "Tela final de envio requer revisão humana")
                self.assertEqual(saved.hitl_url, "https://ciandt.gupy.io/jobs/123/review")

    async def test_auto_submit_marks_applied_and_stops_browser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "auto_cv.pdf")

            fake_browser = SimpleNamespace(stop=AsyncMock())

            class FakeSuccessAgent:
                def __init__(self, **kwargs) -> None:
                    pass

                async def run(self, max_steps: int = 35):
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920030",
                    title="Backend Engineer",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeSuccessAgent,
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.applied, 1)
                self.assertEqual(rep.hitl_pending, 0)
                fake_browser.stop.assert_awaited_once()
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)
                self.assertIsNotNone(saved.applied_at)

    def test_browser_use_1x_factories_construct_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            env_snapshot = {**os.environ, "BH_HOME": str(tmp_path / "bh-home")}
            with patch.dict(os.environ, env_snapshot, clear=True):
                browser = _create_chromium_browser(cfg)
                self.assertEqual(browser.kind, "chromium")
                self.assertFalse(browser.headless)
                self.assertTrue(browser.keep_alive)

                llm = _create_openrouter_llm(cfg)
                pydantic_model = llm.pydantic_model()
                self.assertEqual(pydantic_model.model_name, cfg.BROWSER_AGENT_MODEL)

    async def test_request_human_review_from_worker_thread_avoids_sqlite_thread_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "threaded_hitl.pdf")
            fake_browser = SimpleNamespace(stop=AsyncMock())

            class FakeThreadedAgent:
                def __init__(self, *, tools, **kwargs) -> None:
                    self._tools = tools

                async def run(self, max_steps: int = 35):
                    fn = next(t.function for t in self._tools.functions if t.name == "request_human_review")
                    await asyncio.to_thread(
                        fn,
                        "Cloudflare Turnstile encontrado",
                        "https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=123",
                    )
                    await asyncio.sleep(5.0)
                    return SimpleNamespace(status="completed")

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=123",
                    title="Backend Engineer",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeThreadedAgent,
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.hitl_pending, 1)
                self.assertEqual(rep.jobs_failed, 0)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.HITL_PENDING)
                self.assertEqual(saved.hitl_reason, "Cloudflare Turnstile encontrado")

    async def test_agent_error_is_never_masked_as_hitl_and_browser_is_reused_across_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf1 = _make_pdf(cfg.RESUMES_DIR / "j1.pdf")
            pdf2 = _make_pdf(cfg.RESUMES_DIR / "j2.pdf")

            fake_browser = SimpleNamespace(stop=AsyncMock())
            browser_factory_calls = 0

            def make_browser(_cfg):
                nonlocal browser_factory_calls
                browser_factory_calls += 1
                return fake_browser

            browsers_seen: list[object] = []

            class FakeMultiJobAgent:
                def __init__(self, *, task, browser, tools, **kwargs) -> None:
                    self._task = task
                    self._tools = tools
                    browsers_seen.append(browser)

                async def run(self, max_steps: int = 35):
                    if "920101" in self._task:
                        fn = next(t.function for t in self._tools.functions if t.name == "request_human_review")
                        await asyncio.to_thread(fn, "CAPTCHA", "https://example.com/1")
                        await asyncio.sleep(5.0)
                        return SimpleNamespace(status="completed")
                    return SimpleNamespace(
                        status="error",
                        error="chromium exited at start (code 0)",
                    )

            with JobRepository(cfg.DB_PATH) as repo:
                j1 = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920101",
                    title="Backend Go",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf1,
                )
                j2 = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920102",
                    title="Backend Python",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf2,
                )
                repo.insert_jobs([j1, j2])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=make_browser,  # type: ignore[arg-type]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeMultiJobAgent,
                )
                rep = await applicator.run(repo, max_jobs=2)

                self.assertEqual(browser_factory_calls, 1)
                self.assertEqual(len(browsers_seen), 2)
                self.assertIs(browsers_seen[0], fake_browser)
                self.assertIs(browsers_seen[1], fake_browser)
                self.assertEqual(rep.hitl_pending, 1)
                self.assertEqual(rep.jobs_failed, 1)
                fake_browser.stop.assert_not_called()

                saved1 = repo.get_job(j1.id)
                saved2 = repo.get_job(j2.id)
                assert saved1 is not None and saved2 is not None
                self.assertEqual(saved1.status, JobStatus.HITL_PENDING)
                self.assertEqual(saved2.status, JobStatus.ERROR)
                self.assertIn("chromium exited at start", saved2.last_error or "")

    async def test_interactive_captcha_pause_resumes_and_completes_or_falls_back_to_hitl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "captcha_resume.pdf")
            fake_browser = SimpleNamespace(stop=AsyncMock())

            class FakeInteractiveAgent:
                def __init__(self, *, tools, **kwargs) -> None:
                    self._tools = tools

                async def run(self, max_steps: int = 35):
                    fn = next(t.function for t in self._tools.functions if t.name == "request_human_review")
                    res = await asyncio.to_thread(
                        fn,
                        "Cloudflare Turnstile ('Verify you are human') encontrado",
                        "https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=777",
                    )
                    self.tool_output = res.extracted_content
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=777",
                    title="Backend Go",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                pause_calls: list[str] = []

                def confirm_captcha(_job, reason: str, _url: str) -> bool:
                    pause_calls.append(reason)
                    return True

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    interactive=True,
                    human_pause_handler=confirm_captcha,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeInteractiveAgent,
                )
                rep = await applicator.run(repo)

                self.assertEqual(len(pause_calls), 1)
                self.assertEqual(rep.applied, 1)
                self.assertEqual(rep.hitl_pending, 0)
                fake_browser.stop.assert_awaited_once()
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)

                # Quando usuário digita 'h' (handler retorna False), vai para HITL_PENDING normalmente.
                repo.mark_hitl_pending(job.id, "old", "https://old")
                repo.update_status(job.id, JobStatus.CV_READY)
                fake_browser2 = SimpleNamespace(stop=AsyncMock())

                class FakeDeclinedAgent:
                    def __init__(self, *, tools, **kwargs) -> None:
                        self._tools = tools

                    async def run(self, max_steps: int = 35):
                        fn = next(t.function for t in self._tools.functions if t.name == "request_human_review")
                        await asyncio.to_thread(fn, "CAPTCHA persistente", "https://example.com")
                        await asyncio.sleep(5.0)
                        return SimpleNamespace(status="completed")

                applicator2 = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    interactive=True,
                    human_pause_handler=lambda *_args: False,
                    browser_factory=lambda _: fake_browser2,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeDeclinedAgent,
                )
                rep2 = await applicator2.run(repo)
                self.assertEqual(rep2.hitl_pending, 1)
                fake_browser2.stop.assert_not_called()

    async def test_mark_job_expired_and_retry_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf1 = _make_pdf(cfg.RESUMES_DIR / "exp.pdf")
            pdf2 = _make_pdf(cfg.RESUMES_DIR / "retry_hitl.pdf")
            pdf3 = _make_pdf(cfg.RESUMES_DIR / "retry_err.pdf")
            fake_browser = SimpleNamespace(stop=AsyncMock())

            class FakeExpiredOrRetryAgent:
                def __init__(self, *, task, tools, **kwargs) -> None:
                    self._task = task
                    self._tools = tools

                async def run(self, max_steps: int = 35):
                    if "920201" in self._task:
                        fn = next(t.function for t in self._tools.functions if t.name == "mark_job_expired")
                        await asyncio.to_thread(
                            fn,
                            "Esta vaga não está mais disponível",
                            "https://example.com/expired",
                        )
                        await asyncio.sleep(5.0)
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

            with JobRepository(cfg.DB_PATH) as repo:
                j_exp = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920201",
                    title="Expired Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf1,
                )
                j_hitl = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920202",
                    title="Hitl Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf2,
                )
                j_err = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920203",
                    title="Error With Pdf",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf3,
                )
                j_err_no_pdf = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920204",
                    title="Error Without Pdf",
                    status=JobStatus.ERROR,
                    pdf_path=None,
                )
                repo.insert_jobs([j_exp, j_hitl, j_err, j_err_no_pdf])
                repo.mark_hitl_pending(j_hitl.id, "CAPTCHA", "https://example.com/2")
                repo.update_status(j_err.id, JobStatus.ERROR, error="chromium crash")

                # Sem flags, só j_exp é elegível; j_err_no_pdf nunca entra nem com retry_errors.
                ready_default = repo.list_ready_to_apply()
                self.assertEqual([j.id for j in ready_default], [j_exp.id])
                ready_all = repo.list_ready_to_apply(include_hitl=True, include_errors=True)
                self.assertEqual([j.id for j in ready_all], [j_exp.id, j_hitl.id, j_err.id])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeExpiredOrRetryAgent,
                )
                rep = await applicator.run(repo, retry_hitl=True, retry_errors=True)

                self.assertEqual(rep.jobs_ready, 3)
                self.assertEqual(rep.expired, 1)
                self.assertEqual(rep.applied, 2)
                fake_browser.stop.assert_awaited_once()
                self.assertEqual(repo.get_job(j_exp.id).status, JobStatus.EXPIRED)  # type: ignore[union-attr]
                self.assertEqual(repo.get_job(j_hitl.id).status, JobStatus.APPLIED)  # type: ignore[union-attr]
                self.assertEqual(repo.get_job(j_err.id).status, JobStatus.APPLIED)  # type: ignore[union-attr]
                self.assertEqual(repo.get_job(j_err_no_pdf.id).status, JobStatus.ERROR)  # type: ignore[union-attr]

    async def test_default_agent_instantiation_passes_mode_ultrafast_and_factory_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "ultrafast_cv.pdf")
            fake_browser = SimpleNamespace(keep_alive=True, stop=AsyncMock())

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920301",
                    title="Backend Go",
                    company="Acme",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                captured_kwargs: dict[str, object] = {}

                class MockAgentCtor:
                    def __init__(self, **kwargs) -> None:
                        captured_kwargs.update(kwargs)

                    async def run(self, max_steps: int = 35):
                        return SimpleNamespace(
                            status="completed",
                            is_done=lambda: True,
                            is_successful=lambda: True,
                        )

                    async def close(self) -> None:
                        pass

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                )
                with patch("browser_use.Agent", side_effect=lambda **kw: MockAgentCtor(**kw)):
                    status = await applicator.apply_job(job, repo)

                self.assertEqual(status, JobStatus.APPLIED)
                self.assertEqual(captured_kwargs.get("mode"), "ultrafast")
                self.assertFalse(captured_kwargs.get("judge"))
                self.assertTrue(bool(captured_kwargs.get("extend_system_message")))

                # Settings com BROWSER_AGENT_MODE customizado é respeitado.
                captured_custom: dict[str, object] = {}
                custom_settings = SimpleNamespace(
                    PROFILE_PATH=cfg.PROFILE_PATH,
                    BROWSER_AGENT_MODE="default",
                )
                applicator_custom = JobApplicator(
                    custom_settings,  # type: ignore[arg-type]
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                )
                with patch("browser_use.Agent", side_effect=lambda **kw: (captured_custom.update(kw), MockAgentCtor(**kw))[1]):
                    await applicator_custom.apply_job(job, repo)
                self.assertEqual(captured_custom.get("mode"), "default")

                # Factory explícita só com `mode` (sem `extend_system_message` nem `**kwargs`) funciona.
                mode_only_seen: dict[str, object] = {}

                class ModeOnlyAgent:
                    def __init__(self, *, task, llm, browser, tools, judge=False, mode=None) -> None:
                        mode_only_seen["mode"] = mode

                    async def run(self, max_steps: int = 35):
                        return SimpleNamespace(
                            status="completed",
                            is_done=lambda: True,
                            is_successful=lambda: True,
                        )

                applicator_mode_only = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=ModeOnlyAgent,
                )
                await applicator_mode_only.apply_job(job, repo)
                self.assertEqual(mode_only_seen.get("mode"), "ultrafast")

    def test_prompt_contains_ultrafast_bu_rules_local_file_block_and_glassdoor_playbook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "prompt_cv.pdf")
            job = JobPosting(
                canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=555",
                source_platform=SourcePlatform.GLASSDOOR,
                title="Desenvolvedor Júnior",
                company="Empresa Glassdoor",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )

            prompt = build_application_prompt(job, profile, auto_submit=False)
            combined = f"{_ULTRAFAST_SYSTEM_EXTENSION}\n\n{prompt}"
            for snippet in (
                "bu.state(max=3000)",
                "bu.click(",
                "bu.type(",
                "import browser_harness",
                "goto(...)",
                "span[textContent*=",
                "/home/dnxx/",
                "data/jobs.db",
                ".env",
                "src/",
                "Candidatura rápida",
                "Salvar vaga",
                "list_tabs()",
                "switch_tab(",
                "Você se candidatou",
                "Candidatou-se",
                "mark_already_applied",
            ):
                self.assertIn(snippet, combined)
            # Via A: playbook específico do Glassdoor injetado na task
            self.assertIn("[PLAYBOOK ATS: Glassdoor (glassdoor)]", prompt)

    async def test_mark_already_applied_tool_from_worker_thread_preserves_daily_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path, MAX_DAILY_APPLICATIONS=1)
            profile = _sample_profile()
            pdf1 = _make_pdf(cfg.RESUMES_DIR / "already1.pdf")
            pdf2 = _make_pdf(cfg.RESUMES_DIR / "new2.pdf")
            fake_browser = SimpleNamespace(keep_alive=True, stop=AsyncMock())

            class FakeAlreadyThenSubmitAgent:
                def __init__(self, *, task, tools, **kwargs) -> None:
                    self._task = task
                    self._tools = tools

                async def run(self, max_steps: int = 35):
                    if "920401" in self._task:
                        fn = next(
                            t.function for t in self._tools.functions if t.name == "mark_already_applied"
                        )
                        await asyncio.to_thread(
                            fn,
                            "Página exibe 'Candidatou-se' / 'Você se candidatou'",
                        )
                        await asyncio.sleep(5.0)
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

            with JobRepository(cfg.DB_PATH) as repo:
                j_prev = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=920401",
                    title="Dev Python Jr",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf1,
                )
                j_new = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920402",
                    title="Dev Go Pleno",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf2,
                )
                repo.insert_jobs([j_prev, j_new])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeAlreadyThenSubmitAgent,
                )
                rep = await applicator.run(repo, max_jobs=2)

                self.assertEqual(rep.jobs_ready, 2)
                self.assertEqual(rep.already_applied, 1)
                self.assertEqual(rep.applied, 1)
                self.assertEqual(rep.expired, 0)
                self.assertEqual(rep.jobs_failed, 0)
                self.assertFalse(rep.daily_limit_reached)
                self.assertEqual(rep.skipped_daily_limit, 0)
                self.assertEqual(repo.count_applied_today(), 1)

                saved_prev = repo.get_job(j_prev.id)
                saved_new = repo.get_job(j_new.id)
                assert saved_prev is not None and saved_new is not None
                self.assertEqual(saved_prev.status, JobStatus.APPLIED)
                self.assertIsNone(saved_prev.applied_at)
                self.assertEqual((saved_prev.triage_reasoning or "").count("[already_applied]"), 1)
                self.assertEqual(saved_new.status, JobStatus.APPLIED)
                self.assertIsNotNone(saved_new.applied_at)

    async def test_shared_browser_keep_alive_closes_repl_and_drains_daemon_between_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf1 = _make_pdf(cfg.RESUMES_DIR / "seq1.pdf")
            pdf2 = _make_pdf(cfg.RESUMES_DIR / "seq2.pdf")

            fake_browser = SimpleNamespace(
                keep_alive=True,
                name="bu_test999",
                _env={"BU_NAME": "bu_test999", "BU_OWN_BROWSER": "1"},
                stop=AsyncMock(),
                remember_tab=MagicMock(),
            )
            created_agents: list[object] = []

            class FakeSequentialAgent:
                def __init__(self, *, task, tools, mode=None, **kwargs) -> None:
                    self._task = task
                    self._tools = tools
                    self.mode = mode
                    self.close = AsyncMock()
                    created_agents.append(self)

                async def run(self, max_steps: int = 35):
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

            daemon_requests: list[tuple[str, dict[str, object]]] = []
            cdp_calls: list[tuple[str, str, dict[str, object]]] = []

            def fake_daemon_request(name: str, req: dict[str, object], timeout: float = 30):
                daemon_requests.append((name, req))
                if req.get("meta") == "pending_dialog":
                    return {"dialog": None}
                if req.get("meta") == "drain_events":
                    return {"events": [{"method": "Network.requestWillBeSent"}]}
                return {"session_id": "sid_blank"}

            def fake_daemon_cdp(name: str, method: str, session_id=None, **params):
                cdp_calls.append((name, method, params))
                if method == "Target.createTarget":
                    return {"targetId": "blank_tab"}
                if method == "Target.attachToTarget":
                    return {"sessionId": "sid_blank"}
                if method == "Target.getTargets":
                    return {
                        "targetInfos": [
                            {"targetId": "old_glassdoor", "type": "page", "url": "https://glassdoor.com.br"},
                            {"targetId": "old_smartapply", "type": "page", "url": "https://smartapply.indeed.com"},
                            {"targetId": "blank_tab", "type": "page", "url": "about:blank"},
                        ]
                    }
                return {}

            with (
                JobRepository(cfg.DB_PATH) as repo,
                patch("browser_use.browser.browser._daemon_request", side_effect=fake_daemon_request),
                patch("browser_use.browser.browser._daemon_cdp", side_effect=fake_daemon_cdp),
            ):
                j1 = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=920501",
                    title="Dev 1",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf1,
                )
                j2 = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=920502",
                    title="Dev 2",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf2,
                )
                repo.insert_jobs([j1, j2])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeSequentialAgent,
                )
                rep = await applicator.run(repo, max_jobs=2)

            self.assertEqual(rep.applied, 2)
            self.assertEqual(len(created_agents), 2)
            for ag in created_agents:
                ag.close.assert_awaited_once()  # type: ignore[attr-defined]
            fake_browser.stop.assert_awaited_once()
            self.assertEqual(fake_browser.remember_tab.call_count, 2)

            drain_calls = [req for _, req in daemon_requests if req.get("meta") == "drain_events"]
            self.assertEqual(len(drain_calls), 2)
            closed_targets = [
                params["targetId"]
                for _, method, params in cdp_calls
                if method == "Target.closeTarget"
            ]
            self.assertEqual(closed_targets.count("old_glassdoor"), 2)
            self.assertEqual(closed_targets.count("old_smartapply"), 2)
            self.assertNotIn("blank_tab", closed_targets)

            # Em HITL, as abas do usuário devem ser preservadas (sem Target.closeTarget), mas o buffer ainda é drenado.
            cdp_calls.clear()
            daemon_requests.clear()
            with (
                patch("browser_use.browser.browser._daemon_request", side_effect=fake_daemon_request),
                patch("browser_use.browser.browser._daemon_cdp", side_effect=fake_daemon_cdp),
            ):
                await JobApplicator._reset_shared_browser_between_jobs(
                    fake_browser,
                    preserve_tabs=True,
                )
            self.assertFalse(any(m == "Target.closeTarget" for _, m, _ in cdp_calls))
            self.assertTrue(any(r.get("meta") == "drain_events" for _, r in daemon_requests))

        # Verifica com Agent real do browser-use 1.0.9 que keep_alive=True + close() fecha apenas _repl.
        from browser_use import Agent, Browser, ChatOpenAI

        real_browser = Browser("chromium", headless=False, keep_alive=True)
        real_browser.stop = AsyncMock()  # type: ignore[method-assign]
        real_llm = ChatOpenAI(model="google/gemini-3.1-pro-preview", api_key="sk-test")
        real_agent = Agent(
            task="test",
            llm=real_llm,
            browser=real_browser,
            mode="ultrafast",
            judge=False,
        )
        fake_repl = SimpleNamespace(close=AsyncMock())
        real_agent._repl = fake_repl  # type: ignore[assignment]
        await JobApplicator._close_agent_repl(real_agent, real_browser)
        fake_repl.close.assert_awaited_once()
        real_browser.stop.assert_not_called()

    async def test_jev_multimodal_guardrail_routes_expired_already_applied_captcha_and_open(
        self,
    ) -> None:
        buf = io.BytesIO()
        Image.new("RGB", (100, 80), color=(20, 120, 220)).save(buf, format="PNG")
        tiny_png = buf.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path, MAX_DAILY_APPLICATIONS=5)
            profile = _sample_profile()
            pdfs = [
                _make_pdf(cfg.RESUMES_DIR / f"g_{i}.pdf")
                for i in range(4)
            ]

            seen_payloads: list[dict[str, object]] = []
            choices_by_url = {
                "expired": ("expired", 0.96),
                "already": ("already_applied", 0.94),
                "captcha": ("captcha_cloudflare", 0.93),
                "open": ("job_open", 0.91),
            }

            async def handler(request: httpx.Request) -> httpx.Response:
                payload = json.loads(request.content.decode("utf-8"))
                seen_payloads.append(payload)
                state = payload["state"]
                text_block = state[0]["text"] if isinstance(state, list) else str(state)
                matched = ("job_open", 0.90)
                for key, val in choices_by_url.items():
                    if key in text_block:
                        matched = val
                        break
                label, conf = matched
                return httpx.Response(
                    200,
                    json={
                        "id": "gen-guard-1",
                        "model": "typesafe/jev-1.14",
                        "provider": "TypeSafe",
                        "answers": {
                            "decision": {
                                "type": "choice",
                                "choice": label,
                                "probabilities": {label: conf},
                                "confidence": conf,
                            }
                        },
                    },
                )

            transport = httpx.MockTransport(handler)
            fake_browser = SimpleNamespace(keep_alive=True, stop=AsyncMock())
            agent_tasks_run: list[str] = []

            class FakeOpenOnlyAgent:
                def __init__(self, *, task, **kwargs) -> None:
                    agent_tasks_run.append(task)

                async def run(self, max_steps: int = 35):
                    return SimpleNamespace(
                        status="completed",
                        is_done=lambda: True,
                        is_successful=lambda: True,
                    )

                async def close(self) -> None:
                    pass

            async def fake_snapshot(_browser, job: JobPosting, navigate: bool = True):
                return {
                    "url": job.canonical_url,
                    "title": f"Page {job.title}",
                    "visible_text": f"Snapshot content for {job.canonical_url}",
                    "screenshot": tiny_png,
                }

            with JobRepository(cfg.DB_PATH) as repo:
                j_exp = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/expired-1",
                    title="Expired Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdfs[0],
                )
                j_already = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/already-2",
                    title="Already Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdfs[1],
                )
                j_cap = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/captcha-3",
                    title="Captcha Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdfs[2],
                )
                j_open = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/open-4",
                    title="Open Role",
                    status=JobStatus.CV_READY,
                    pdf_path=pdfs[3],
                )
                repo.insert_jobs([j_exp, j_already, j_cap, j_open])

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=True,
                    interactive=False,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=FakeOpenOnlyAgent,
                    jev_client_factory=lambda s: JevClient(s, transport=transport),
                    guard_snapshot_fn=fake_snapshot,
                )
                rep = await applicator.run(repo, max_jobs=4)

            self.assertEqual(rep.jobs_ready, 4)
            self.assertEqual(rep.expired, 1)
            self.assertEqual(rep.already_applied, 1)
            self.assertEqual(rep.hitl_pending, 1)
            self.assertEqual(rep.applied, 1)
            self.assertEqual(rep.jobs_failed, 0)
            # Apenas j_open chegou ao Agent (os 3 bloqueios/estados terminais não gastaram passos).
            self.assertEqual(len(agent_tasks_run), 1)
            self.assertIn("open-4", agent_tasks_run[0])
            # Browser permaneceu aberto pois houve HITL pendente.
            fake_browser.stop.assert_not_called()

            # Verifica contrato multimodal + dict criteria com os 7 rótulos esperados.
            self.assertEqual(len(seen_payloads), 4)
            first_payload = seen_payloads[0]
            state_parts = first_payload["state"]
            assert isinstance(state_parts, list)
            self.assertEqual(state_parts[0]["type"], "text")
            self.assertEqual(state_parts[1]["type"], "image_url")
            self.assertTrue(state_parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))
            choice_spec = first_payload["questions"]["decision"]  # type: ignore[index]
            self.assertEqual(choice_spec["type"], "choice")
            self.assertIsInstance(choice_spec["criteria"], dict)
            self.assertEqual(
                set(choice_spec["criteria"].keys()),
                {
                    "job_open",
                    "already_applied",
                    "expired",
                    "captcha_cloudflare",
                    "login_required",
                    "form_in_progress",
                    "final_review",
                },
            )

            with JobRepository(cfg.DB_PATH) as repo:
                self.assertEqual(repo.count_applied_today(), 1)
                self.assertEqual(repo.get_job(j_exp.id).status, JobStatus.EXPIRED)  # type: ignore[union-attr]
                saved_already = repo.get_job(j_already.id)
                assert saved_already is not None
                self.assertEqual(saved_already.status, JobStatus.APPLIED)
                self.assertIsNone(saved_already.applied_at)
                self.assertEqual(repo.get_job(j_cap.id).status, JobStatus.HITL_PENDING)  # type: ignore[union-attr]
                saved_open = repo.get_job(j_open.id)
                assert saved_open is not None
                self.assertEqual(saved_open.status, JobStatus.APPLIED)
                self.assertIsNotNone(saved_open.applied_at)

    async def test_jev_guardrail_login_interactive_pause_and_fail_open_behaviors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "guard_edge.pdf")

            # 1) login_required com pausa interativa resolvida -> re-inspeciona (navigate=False) -> already_applied.
            calls: list[tuple[bool, str]] = []

            async def snapshot_seq(_browser, job: JobPosting, navigate: bool = True):
                calls.append((navigate, job.canonical_url))
                return {
                    "url": job.canonical_url,
                    "title": "Login" if navigate else "Candidatou-se",
                    "visible_text": "Sign in" if navigate else "Você já se candidatou",
                    "screenshot": None,
                }

            seq_responses = iter(
                [
                    ("login_required", 0.92),
                    ("already_applied", 0.95),
                ]
            )

            async def handler_seq(_request: httpx.Request) -> httpx.Response:
                label, conf = next(seq_responses)
                return httpx.Response(
                    200,
                    json={
                        "model": "typesafe/jev-1.14",
                        "answers": {
                            "decision": {
                                "type": "choice",
                                "choice": label,
                                "probabilities": {label: conf},
                                "confidence": conf,
                            }
                        },
                    },
                )

            with JobRepository(cfg.DB_PATH) as repo:
                j1 = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/job-listing/login-then-applied",
                    title="Dev Python",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(j1)
                fake_browser = SimpleNamespace(keep_alive=True, stop=AsyncMock())
                pause_hits: list[str] = []

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=True,
                    interactive=True,
                    human_pause_handler=lambda _j, reason, _u: (pause_hits.append(reason), True)[1],
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: (_ for _ in ()).throw(AssertionError("llm não deveria rodar")),
                    agent_factory=lambda **_: (_ for _ in ()).throw(AssertionError("Agent não deveria rodar")),
                    jev_client_factory=lambda s: JevClient(s, transport=httpx.MockTransport(handler_seq)),
                    guard_snapshot_fn=snapshot_seq,
                )
                rep = await applicator.run(repo)

                self.assertEqual(rep.already_applied, 1)
                self.assertEqual(rep.hitl_pending, 0)
                self.assertEqual(len(pause_hits), 1)
                self.assertEqual([nav for nav, _ in calls], [True, False])
                self.assertEqual(repo.count_applied_today(), 0)
                fake_browser.stop.assert_awaited_once()

            # 2) Fail-open em baixa confiança OU erro de rede do Jev -> segue para o Agent normal.
            for mode_case in ("low_confidence", "http_500", "guard_disabled"):
                sub_dir = tmp_path / mode_case
                sub_dir.mkdir(parents=True, exist_ok=True)
                cfg_case = _sample_settings(
                    sub_dir,
                    JEV_BROWSER_GUARD_ENABLED=(mode_case != "guard_disabled"),
                )

                async def fail_open_handler(_request: httpx.Request) -> httpx.Response:
                    if mode_case == "http_500":
                        return httpx.Response(500, json={"error": {"message": "upstream down"}})
                    return httpx.Response(
                        200,
                        json={
                            "model": "typesafe/jev-1.14",
                            "answers": {
                                "decision": {
                                    "type": "choice",
                                    "choice": "expired",
                                    "probabilities": {"expired": 0.45, "job_open": 0.40},
                                    "confidence": 0.45,
                                }
                            },
                        },
                    )

                agent_called = 0

                class FailOpenAgent:
                    def __init__(self, **kwargs) -> None:
                        nonlocal agent_called
                        agent_called += 1

                    async def run(self, max_steps: int = 35):
                        return SimpleNamespace(
                            status="completed",
                            is_done=lambda: True,
                            is_successful=lambda: True,
                        )

                with JobRepository(cfg_case.DB_PATH) as repo:
                    jc = JobPosting(
                        canonical_url=f"https://www.linkedin.com/jobs/view/{mode_case}",
                        title="Backend Dev",
                        status=JobStatus.CV_READY,
                        pdf_path=pdf,
                    )
                    repo.insert_job(jc)
                    fb = SimpleNamespace(keep_alive=True, stop=AsyncMock())
                    applicator_fo = JobApplicator(
                        cfg_case,
                        profile,
                        auto_submit=True,
                        browser_factory=lambda _: fb,  # type: ignore[arg-type,return-value]
                        llm_factory=lambda _: SimpleNamespace(model="test"),
                        agent_factory=FailOpenAgent,
                        jev_client_factory=lambda s: JevClient(
                            s,
                            transport=httpx.MockTransport(fail_open_handler),
                            max_retries=0,
                        ),
                        guard_snapshot_fn=lambda _b, job, **_kw: {
                            "url": job.canonical_url,
                            "title": "Job",
                            "visible_text": "Apply now",
                            "screenshot": None,
                        },
                    )
                    rep_fo = await applicator_fo.run(repo)
                    self.assertEqual(rep_fo.applied, 1, msg=mode_case)
                    self.assertEqual(agent_called, 1, msg=mode_case)

    async def test_jev_guardrail_reuses_shared_browser_cdp_without_second_browser(self) -> None:
        buf = io.BytesIO()
        Image.new("RGB", (320, 320), color=(240, 240, 240)).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "cdp_guard.pdf")

            browser_factory_calls = 0

            def make_shared_browser(_cfg):
                nonlocal browser_factory_calls
                browser_factory_calls += 1
                b = SimpleNamespace(
                    keep_alive=True,
                    name="bu_guard1",
                    _env={"BU_NAME": "bu_guard1"},
                    stop=AsyncMock(),
                    remember_tab=MagicMock(),
                    _screenshot=MagicMock(return_value=png_bytes),
                )

                async def start_browser():
                    return b._env

                b.start = AsyncMock(side_effect=start_browser)
                return b

            def fake_daemon_request(name: str, req: dict[str, object], timeout: float = 30):
                if req.get("meta") == "current_tab":
                    return {"targetId": "tab_0", "url": "about:blank", "title": ""}
                if req.get("meta") == "pending_dialog":
                    return {"dialog": None}
                if req.get("meta") == "drain_events":
                    return {"events": []}
                return {"session_id": "sid_1"}

            navigated_urls: list[str] = []

            def fake_daemon_cdp(name: str, method: str, session_id=None, **params):
                if method == "Page.navigate":
                    navigated_urls.append(str(params.get("url")))
                    return {"frameId": "f1"}
                if method == "Runtime.evaluate":
                    return {
                        "result": {
                            "type": "string",
                            "value": json.dumps(
                                {
                                    "url": "https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=888",
                                    "title": "Just a moment...",
                                    "ready": "complete",
                                    "text": "Verify you are human Cloudflare Turnstile challenge",
                                }
                            ),
                        }
                    }
                if method == "Target.createTarget":
                    return {"targetId": "blank_next"}
                if method == "Target.attachToTarget":
                    return {"sessionId": "sid_next"}
                return {}

            async def captcha_handler(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "model": "typesafe/jev-1.14",
                        "answers": {
                            "decision": {
                                "type": "choice",
                                "choice": "captcha_cloudflare",
                                "probabilities": {"captcha_cloudflare": 0.97},
                                "confidence": 0.97,
                            }
                        },
                    },
                )

            with (
                JobRepository(cfg.DB_PATH) as repo,
                patch("browser_use.browser.browser._daemon_request", side_effect=fake_daemon_request),
                patch("browser_use.browser.browser._daemon_cdp", side_effect=fake_daemon_cdp),
            ):
                job = JobPosting(
                    canonical_url="https://www.glassdoor.com.br/partner/jobListing.htm?jobListingId=888",
                    title="Backend Go",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    interactive=False,
                    browser_factory=make_shared_browser,  # type: ignore[arg-type]
                    llm_factory=lambda _: (_ for _ in ()).throw(AssertionError("llm não deveria rodar")),
                    agent_factory=lambda **_: (_ for _ in ()).throw(AssertionError("Agent não deveria rodar")),
                    jev_client_factory=lambda s: JevClient(s, transport=httpx.MockTransport(captcha_handler)),
                )
                rep = await applicator.run(repo)

                self.assertEqual(browser_factory_calls, 1)
                self.assertEqual(navigated_urls, [job.canonical_url])
                self.assertEqual(rep.hitl_pending, 1)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.HITL_PENDING)
                self.assertIn("captcha_cloudflare", saved.hitl_reason or "")

    async def test_hitl_cancellation_preserves_partial_transcript_and_usage_with_real_agent(self) -> None:
        from browser_use import Agent, Browser
        from pydantic_ai import BinaryContent
        from pydantic_ai.messages import (
            ModelMessage,
            ModelRequest,
            ModelResponse,
            TextPart,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )
        from pydantic_ai.models.function import AgentInfo, FunctionModel
        from pydantic_ai.usage import RequestUsage

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(
                tmp_path,
                JEV_ENABLED=False,
                JEV_BROWSER_GUARD_ENABLED=False,
                SESSION_LOGS_DIR=tmp_path / "sessions",
            )
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "partial_hitl.pdf")
            ctx = start_session_logging("apply", cfg.SESSION_LOGS_DIR)
            self.addCleanup(close_session_logging)

            class FakeRepl:
                def __init__(self, workspace, env, **kwargs) -> None:
                    self.workspace = workspace
                    self.env = env
                    self.mode = kwargs.get("mode", "ultrafast")
                    self.secrets = kwargs.get("secrets") or {}
                    self.search = None
                    self.state = workspace / ".browser-use"
                    self.state.mkdir(parents=True, exist_ok=True)
                    self.start_ns = 0

                async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                    return {
                        "output": "[state] InHire | https://agtaxtech.inhire.app\n[1578] button \"Iniciar\"\n[/state]",
                        "error": None,
                        "images": [],
                        "stats": {},
                    }

                async def close(self) -> None:
                    pass

            turn = 0

            def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                nonlocal turn
                turn += 1
                if turn == 1:
                    return ModelResponse(
                        parts=[ToolCallPart("python", {"code": "print(bu.state(max=3000))"}, "call_1")],
                        usage=RequestUsage(input_tokens=120, output_tokens=30, cache_read_tokens=20),
                        model_name="google/gemma-4-31b-it",
                    )
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            "request_human_review",
                            {
                                "reason": "Iframe form-app.inhire.app exige intervenção humana",
                                "current_url": "https://agtaxtech.inhire.app/vagas/1",
                            },
                            "call_2",
                        )
                    ],
                    usage=RequestUsage(input_tokens=180, output_tokens=45, cache_read_tokens=40),
                    model_name="google/gemma-4-31b-it",
                )

            real_browser = Browser("chromium", headless=False, keep_alive=True)
            real_browser.start = AsyncMock(return_value={"BU_NAME": "bu_mock_partial"})  # type: ignore[method-assign]
            real_browser.remember_tab = MagicMock()  # type: ignore[method-assign]
            real_browser.note_downloads = MagicMock()  # type: ignore[method-assign]
            real_browser.stop = AsyncMock()  # type: ignore[method-assign]

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920701",
                    title="Dev Python",
                    company="Grupo AG Capital",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=lambda _: real_browser,
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                with (
                    patch("browser_use.agent.service.Repl", FakeRepl),
                    patch("browser_use.agent.service.provider_preflight", return_value=None),
                    patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                    patch("src.agent.applicator.JobApplicator._capture_page_catalog", new=AsyncMock(return_value=None)),
                ):
                    outcome = await applicator.apply_job(job, repo)

                self.assertEqual(outcome, JobStatus.HITL_PENDING)

            transcript_file = ctx.pages_dir / f"{job.id[:12]}_transcript.json"
            self.assertTrue(transcript_file.exists())
            data = json.loads(transcript_file.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "cancelled")
            self.assertTrue(data["hitl_state"]["triggered"])
            self.assertEqual(data["steps"], 2)
            self.assertIsNotNone(data["duration_s"])
            self.assertEqual(data["usage"]["input"], 300)
            self.assertEqual(data["usage"]["output"], 75)
            self.assertEqual(data["usage"]["cache_read"], 60)
            self.assertEqual(data["usage"]["requests"], 2)
            self.assertGreaterEqual(len(data["messages"]), 4)
            self.assertTrue(all(isinstance(m, dict) for m in data["messages"]))

            # Garante que BinaryContent em ModelRequest é sanitizado sem blobs base64.
            sample_msgs = [
                ModelRequest(
                    parts=[
                        UserPromptPart(content="hi"),
                        ToolReturnPart(
                            tool_name="python",
                            content=[BinaryContent(data=b"\x89PNG\r\n\x1a\n" * 20, media_type="image/png")],
                            tool_call_id="c1",
                        ),
                    ]
                ),
                ModelResponse(
                    parts=[TextPart(content="ok")],
                    usage=RequestUsage(input_tokens=50, output_tokens=10),
                ),
            ]
            fake_rec = SimpleNamespace(
                steps=[SimpleNamespace(inp=99, out=11, cached=5)],
                attempts=1,
                t0=0,
            )
            serialized_binary = _serialize_agent_history(
                None,
                SimpleNamespace(
                    _partial_messages=sample_msgs,
                    _partial_session=None,
                    _reports=SimpleNamespace(rec=fake_rec),
                    _model_ref="",
                ),
            )
            self.assertEqual(serialized_binary["status"], "cancelled")
            self.assertEqual(serialized_binary["steps"], 1)
            self.assertEqual(serialized_binary["usage"]["input"], 50)
            binary_part = serialized_binary["messages"][0]["parts"][1]["content"][0]
            self.assertEqual(binary_part["kind"], "binary")
            self.assertIn("binary omitted", binary_part["data"])

            # Fallback via RunRecorder quando _partial_messages não existe.
            serialized_rec_only = _serialize_agent_history(
                None,
                SimpleNamespace(
                    _partial_messages=[],
                    _partial_session=None,
                    _reports=SimpleNamespace(rec=fake_rec),
                ),
            )
            self.assertEqual(serialized_rec_only["status"], "cancelled")
            self.assertEqual(serialized_rec_only["steps"], 1)
            self.assertEqual(serialized_rec_only["usage"]["input"], 99)
            self.assertEqual(serialized_rec_only["usage"]["output"], 11)
            self.assertEqual(serialized_rec_only["usage"]["cache_read"], 5)

    async def test_external_cancellation_saves_partial_transcript_and_stops_browser(self) -> None:
        from pydantic_ai.messages import ModelResponse, TextPart
        from pydantic_ai.usage import RequestUsage

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(
                tmp_path,
                JEV_ENABLED=False,
                JEV_BROWSER_GUARD_ENABLED=False,
                SESSION_LOGS_DIR=tmp_path / "sessions",
            )
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "kb_interrupt.pdf")
            ctx = start_session_logging("apply", cfg.SESSION_LOGS_DIR)
            self.addCleanup(close_session_logging)

            fake_browser = SimpleNamespace(stop=AsyncMock())
            agent_started = asyncio.Event()

            class SlowCancellableAgent:
                def __init__(self, **kwargs) -> None:
                    self._partial_messages = [
                        ModelResponse(
                            parts=[TextPart(content="step 1 partial")],
                            usage=RequestUsage(input_tokens=210, output_tokens=40),
                        )
                    ]
                    self._partial_started = 0.0

                async def run(self, max_steps: int = 35):
                    agent_started.set()
                    await asyncio.sleep(10.0)
                    return SimpleNamespace(status="completed")

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/920702",
                    title="Dev Python",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    browser_factory=lambda _: fake_browser,  # type: ignore[arg-type,return-value]
                    llm_factory=lambda _: SimpleNamespace(model="test"),
                    agent_factory=SlowCancellableAgent,
                )
                apply_task = asyncio.create_task(applicator.apply_job(job, repo))
                await agent_started.wait()
                apply_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await apply_task

            fake_browser.stop.assert_awaited_once()
            transcript_file = ctx.pages_dir / f"{job.id[:12]}_transcript.json"
            self.assertTrue(transcript_file.exists())
            data = json.loads(transcript_file.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "cancelled")
            self.assertEqual(data["steps"], 1)
            self.assertEqual(data["usage"]["input"], 210)
            self.assertEqual(data["usage"]["output"], 40)

    async def test_chromium_browser_configures_pt_br_preferences_and_cdp_locale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            prefs_path = cfg.CHROMIUM_USER_DATA_DIR / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(json.dumps({"browser": {"show_home_button": True}}), encoding="utf-8")

            seen_cdp: list[tuple[str, str, dict[str, object]]] = []
            seen_language_during_start: list[str | None] = []

            async def fake_orig_start(self_browser):
                seen_language_during_start.append(os.environ.get("LANGUAGE"))
                self_browser.name = "bu_locale_test"
                self_browser._env = {"BU_NAME": "bu_locale_test"}
                return self_browser._env

            def fake_daemon_cdp(name: str, method: str, session_id=None, **params):
                seen_cdp.append((name, method, params))
                if method == "Browser.getVersion":
                    return {"userAgent": "Mozilla/5.0 Chrome/131.0.0.0"}
                return {}

            with (
                patch.dict(
                    os.environ,
                    {"LANGUAGE": "en_US", "BH_HOME": str(tmp_path / "bh-home")},
                    clear=False,
                ),
                patch("browser_use.Browser.start", new=fake_orig_start),
                patch("browser_use.browser.browser._daemon_cdp", side_effect=fake_daemon_cdp),
            ):
                browser = _create_chromium_browser(cfg)
                self.assertEqual(browser.kind, "chromium")
                self.assertFalse(browser.headless)
                self.assertTrue(browser.keep_alive)

                env = await browser.start()
                self.assertEqual(env, {"BU_NAME": "bu_locale_test"})
                self.assertEqual(seen_language_during_start, ["pt_BR:pt"])
                self.assertEqual(os.environ.get("LANGUAGE"), "en_US")

                saved_prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
                self.assertEqual(saved_prefs["browser"]["show_home_button"], True)
                self.assertEqual(saved_prefs["intl"]["accept_languages"], "pt-BR,pt")
                self.assertEqual(saved_prefs["intl"]["selected_languages"], "pt-BR,pt")
                self.assertEqual(saved_prefs["session"]["restore_on_startup"], 1)

                self.assertIn(
                    ("bu_locale_test", "Emulation.setLocaleOverride", {"locale": "pt-BR"}),
                    seen_cdp,
                )
                self.assertIn(
                    (
                        "bu_locale_test",
                        "Emulation.setUserAgentOverride",
                        {"userAgent": "Mozilla/5.0 Chrome/131.0.0.0", "acceptLanguage": "pt-BR,pt;q=0.9"},
                    ),
                    seen_cdp,
                )

                # Verifica também reaplicação de locale após reset entre vagas.
                seen_cdp.clear()
                _apply_pt_br_locale_cdp(browser)
                self.assertTrue(any(m == "Emulation.setLocaleOverride" for _, m, _ in seen_cdp))

    def test_prompt_and_extension_enforce_phone_ddi_zip_and_oopif_playbook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "inhire_cv.pdf")
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/4496645733",
                source_platform=SourcePlatform.LINKEDIN,
                title="Desenvolvedor de Software - Python",
                company="Grupo AG Capital",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )

            prompt = build_application_prompt(job, profile, auto_submit=False)
            combined = f"{_ULTRAFAST_SYSTEM_EXTENSION}\n\n{prompt}"
            for snippet in (
                "Brasil (+55)",
                "+55",
                "+1",
                "zip_code",
                "Português [BR]",
                "iframe_target",
                "target_id=tid",
                "click_at_xy",
                "Target.attachToTarget",
                "CDP -32000: No node with given id found",
                "request_human_review",
                "bu.state(max=30000)",
                "cut here",
                "Target hidden",
                "disabled",
            ):
                self.assertIn(snippet, combined)

            for ext_snippet in (
                "Brasil (+55)",
                "+1",
                "zip_code",
                "iframe_target",
                "target_id=tid",
                "click_at_xy",
                "request_human_review",
                "bu.state(max=30000)",
                "Target hidden",
                "disabled",
            ):
                self.assertIn(ext_snippet, _ULTRAFAST_SYSTEM_EXTENSION)

    def test_detect_submission_confirmation_bilingual(self) -> None:
        self.assertEqual(
            detect_submission_confirmation(
                {"visible_text": "Sua candidatura foi enviada para Dexian. Candidatura enviada agora."}
            ),
            "sua candidatura foi enviada",
        )
        self.assertEqual(
            detect_submission_confirmation(
                {"visible_text": "Your application was sent to Acme Corp!"}
            ),
            "your application was sent",
        )
        self.assertIsNone(
            detect_submission_confirmation(
                {"visible_text": "Candidate-se à empresa Dexian. 5 de 5 páginas. Enviar candidatura."}
            )
        )
        self.assertIsNone(detect_submission_confirmation(None))

    async def test_post_hitl_confirmation_promotes_job_to_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "dexian.pdf")
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/4497576152",
                source_platform=SourcePlatform.LINKEDIN,
                title="Desenvolvedor full stack",
                company="Dexian",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )

            class FakeAgent:
                def __init__(self, *, task, llm, browser, tools, **kwargs) -> None:
                    self._tools = tools

                async def run(self, max_steps: int = 35):
                    fn = next(
                        t.function for t in self._tools.functions if t.name == "request_human_review"
                    )
                    fn(reason="Pronto para envio", current_url=job.canonical_url)
                    await asyncio.sleep(5.0)
                    return SimpleNamespace(status="completed")
            class FakeBrowser:
                async def stop(self) -> None:
                    return None

            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_job(job)
                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _cfg: FakeBrowser(),
                    llm_factory=lambda _cfg: object(),
                    agent_factory=FakeAgent,
                    guard_snapshot_fn=lambda *_args, **_kw: None,
                )
                with patch.object(
                    JobApplicator,
                    "_capture_page_catalog",
                    new=AsyncMock(
                        return_value={
                            "url": job.canonical_url,
                            "title": "Desenvolvedor full stack | Dexian | LinkedIn",
                            "visible_text": "Sua candidatura foi enviada para Dexian. Candidatura enviada agora.",
                            "controls": [],
                        }
                    ),
                ):
                    outcome = await applicator.apply_job(job, repo)

                self.assertEqual(outcome, JobStatus.APPLIED)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.APPLIED)
                self.assertIsNotNone(saved.applied_at)
                self.assertIsNone(saved.hitl_reason)


class TestPhase3MCPServerAndCLI(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_tools_summary_hitl_mark_and_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            configure_mcp_settings(cfg)
            try:
                with JobRepository(cfg.DB_PATH) as repo:
                    j1 = JobPosting(
                        canonical_url="https://www.linkedin.com/jobs/view/930001",
                        title="Desenvolvedor Go Pleno",
                        company="Empresa A",
                        match_score=80.0,
                        ats_score=85.0,
                        pdf_path=cfg.RESUMES_DIR / "j1.pdf",
                    )
                    j2 = JobPosting(
                        canonical_url="https://www.linkedin.com/jobs/view/930002",
                        title="Desenvolvedor Python Pleno",
                        company="Empresa B",
                        match_score=70.0,
                        ats_score=75.0,
                    )
                    repo.insert_jobs([j1, j2])
                    repo.mark_hitl_pending(j1.id, "Pergunta dissertativa", "https://empresa-a.com/form")
                    repo.mark_applied(j2.id)

                # Verifica registro no MCPServer 2.x e execução via call_tool + funções diretas.
                tools = await mcp.list_tools()
                tool_names = {t.name for t in tools}
                self.assertTrue(
                    {
                        "get_pipeline_summary",
                        "list_hitl_jobs",
                        "mark_job_status",
                        "trigger_pipeline_step",
                    }.issubset(tool_names)
                )

                summary_res = await mcp.call_tool("get_pipeline_summary", {})
                self.assertFalse(summary_res.is_error)
                summary = get_pipeline_summary()
                self.assertEqual(summary["total_jobs"], 2)
                self.assertEqual(summary["applied_today"], 1)
                self.assertEqual(summary["max_daily_applications"], 10)
                self.assertEqual(summary["avg_match_score"], 75.0)
                self.assertEqual(summary["avg_ats_score"], 80.0)
                self.assertEqual(summary["counts"]["HITL_PENDING"], 1)
                self.assertEqual(summary["counts"]["APPLIED"], 1)

                hitl_list = list_hitl_jobs()
                self.assertEqual(len(hitl_list), 1)
                self.assertEqual(hitl_list[0]["id"], j1.id)
                self.assertEqual(hitl_list[0]["hitl_reason"], "Pergunta dissertativa")
                self.assertEqual(hitl_list[0]["hitl_url"], "https://empresa-a.com/form")

                updated = mark_job_status(j1.id, "APPLIED", "Enviado manualmente")
                self.assertTrue(updated["updated"])
                self.assertEqual(updated["status"], "APPLIED")
                self.assertEqual(list_hitl_jobs(), [])

                with self.assertRaises(ValueError):
                    mark_job_status(j1.id, "INVALID_STATUS")
                with self.assertRaises(ValueError):
                    mark_job_status("nao-existe", "APPLIED")

                fake_triage_report = SimpleNamespace(as_dict=lambda: {"jobs_evaluated": 2, "jobs_approved": 1})
                with patch("src.mcp_server.triage_fetched_jobs", new=AsyncMock(return_value=fake_triage_report)) as mock_triage:
                    trig = await trigger_pipeline_step("triage", limit=3)
                    mock_triage.assert_awaited_once()
                    self.assertEqual(trig["step"], "triage")
                    self.assertEqual(trig["limit"], 3)
                    self.assertEqual(trig["report"]["jobs_approved"], 1)

                with self.assertRaises(ValueError):
                    await trigger_pipeline_step("invalid-step", limit=3)

                with JobRepository(cfg.DB_PATH) as repo:
                    table = format_status_table(cfg, repo, limit=5)
                    self.assertIn("aplicadas hoje=2/10", table)
                    self.assertIn("Desenvolvedor Go Pleno", table)
            finally:
                configure_mcp_settings(None)

    def test_cli_parser_phase3_subcommands(self) -> None:
        parser = build_parser()
        apply_ns = parser.parse_args(
            [
                "apply",
                "--max-jobs",
                "2",
                "--auto-submit",
                "--job-id",
                "abc",
                "--dry-run",
                "--retry-hitl",
                "--retry-errors",
                "--no-interactive",
            ]
        )
        self.assertEqual(apply_ns.command, "apply")
        self.assertEqual(apply_ns.max_jobs, 2)
        self.assertTrue(apply_ns.auto_submit)
        self.assertEqual(apply_ns.job_id, "abc")
        self.assertTrue(apply_ns.dry_run)
        self.assertTrue(apply_ns.retry_hitl)
        self.assertTrue(apply_ns.retry_errors)
        self.assertTrue(apply_ns.no_interactive)

        mcp_ns = parser.parse_args(["mcp"])
        self.assertEqual(mcp_ns.command, "mcp")

        status_ns = parser.parse_args(["status", "--limit", "5"])
        self.assertEqual(status_ns.command, "status")
        self.assertEqual(status_ns.limit, 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
