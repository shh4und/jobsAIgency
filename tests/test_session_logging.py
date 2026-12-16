"""Testes para logging DEBUG em sessão (.jsonl) e captura estrutural de páginas (.json)."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main as cli_main
from src.agent.applicator import JobApplicator, _PAGE_CATALOG_JS, _serialize_agent_history
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    LocationPreferences,
    PersonalInfo,
    ProfessionalLinks,
    SalaryExpectation,
    Settings,
    SkillItem,
    SourcePlatform,
    TechStack,
    compute_job_id,
)
from src.db import JobRepository
from src.logging_utils import (
    attach_session_file_handler,
    close_session_logging,
    configure_logging,
    get_active_session,
    sanitize_log_payload,
    save_session_artifact,
    start_session_logging,
)


def _dummy_settings(tmp: Path) -> Settings:
    return Settings(
        OPENROUTER_API_KEY="sk-or-test-secret",
        BROWSER_AGENT_MODEL="google/gemma-4-test",
        CHROMIUM_USER_DATA_DIR=tmp / "chrome-profile",
        DATA_DIR=tmp / "data",
        DB_PATH=tmp / "data" / "jobs.db",
        PROFILE_PATH=tmp / "data" / "perfil.json",
        BASE_CV_PATH=tmp / "data" / "base_cv.md",
        RESUMES_DIR=tmp / "data" / "resumes",
        SESSION_LOGS_DIR=tmp / "data" / "logs" / "sessions",
        JEV_ENABLED=False,
    )


def _dummy_profile() -> CandidateProfile:
    return CandidateProfile(
        personal=PersonalInfo(
            full_name="Candidato Teste",
            email="cand@example.com",
            phone="+5511999999999",
            city="São Paulo",
            state="SP",
            zip_code="01310-100",
        ),
        links=ProfessionalLinks(github="https://github.com/test"),
        tech_stack=TechStack(
            primary_role="Backend Engineer",
            seniority="junior",
            total_years_of_experience=2.0,
            skills=[SkillItem(name="Python", years_of_experience=2.0, level="intermediate")],
        ),
        salary=SalaryExpectation(minimum=4000.0, target=5000.0),
        location=LocationPreferences(current_location="São Paulo, SP, Brasil"),
        target_seniority=["Junior", "Pleno"],
    )


class TestSessionLoggingUtils(unittest.TestCase):
    def tearDown(self) -> None:
        close_session_logging()
        configure_logging("INFO", "text")

    def test_sanitize_payload_redacts_secrets_and_images_keeps_token_counts(self) -> None:
        raw = {
            "authorization": "Bearer sk-or-super-secret-value-123456",
            "api_key": "secret-key",
            "input_tokens": 1200,
            "output_tokens": 350,
            "screenshot": b"\x89PNG\r\n\x1a\nfake",
            "content": [
                {"type": "text", "text": "Bearer sk-or-inline-secret-99999"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }
        cleaned = sanitize_log_payload(raw)
        self.assertEqual(cleaned["authorization"], "[redacted]")
        self.assertEqual(cleaned["api_key"], "[redacted]")
        self.assertEqual(cleaned["input_tokens"], 1200)
        self.assertEqual(cleaned["output_tokens"], 350)
        self.assertIn("image omitted", cleaned["screenshot"])
        self.assertEqual(cleaned["content"][0]["text"], "Bearer [redacted]")
        self.assertIn("image omitted", cleaned["content"][1]["image_url"]["url"])

    def test_sanitize_payload_redacts_oauth2_tokens_and_suppresses_oauth_loggers(self) -> None:
        raw = (
            "Authorization: Basic MzIzMjAwMzY0NTc3OnNlY3JldA== "
            "access_token=ya29.a0AUAcZibHNqstNVajXwvZ72nLe "
            "refresh_token=1//0hu9NryyVE7kwCgYIARAAGBESSQF "
            "code_verifier=pUc8Mq0VoXCUc8T0IPo4TxcWuTodFBJvi"
        )
        cleaned = sanitize_log_payload(raw)
        self.assertNotIn("MzIzMjAwMzY0NTc3", cleaned)
        self.assertNotIn("ya29.a0AUAcZib", cleaned)
        self.assertNotIn("1//0hu9Nryy", cleaned)
        self.assertNotIn("pUc8Mq0VoXCUc8", cleaned)

        configure_logging("DEBUG", "text")
        for noisy in ("requests_oauthlib", "oauthlib", "google_auth_oauthlib", "google.auth"):
            self.assertEqual(logging.getLogger(noisy).level, logging.WARNING)

    def test_start_session_logging_writes_debug_jsonl_and_pages_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            logs_dir = Path(td) / "sessions"
            ctx = start_session_logging(
                "apply",
                logs_dir,
                stderr_level="INFO",
                stderr_fmt="text",
                file_level="DEBUG",
            )
            self.addCleanup(close_session_logging)

            self.assertIsNotNone(get_active_session())
            self.assertTrue(ctx.pages_dir.is_dir())

            test_logger = logging.getLogger("src.test_session")
            test_logger.debug(
                "evento debug detalhado",
                extra={"model": "gemma-4", "input_tokens": 42, "api_key": "should-hide"},
            )
            test_logger.info("evento info")

            artifact = save_session_artifact(
                "abc123_post_smartapply.indeed.com.json",
                {
                    "url": "https://smartapply.indeed.com/form/1",
                    "controls": [{"tag": "input", "id": "q1"}],
                },
            )
            self.assertIsNotNone(artifact)
            assert artifact is not None
            self.assertTrue(artifact.exists())
            self.assertEqual(artifact.parent, ctx.pages_dir)

            close_session_logging()
            self.assertIsNone(get_active_session())

            lines = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            events = {entry["event"]: entry for entry in lines}
            self.assertIn("evento debug detalhado", events)
            self.assertIn("evento info", events)
            self.assertEqual(events["evento debug detalhado"]["level"], "DEBUG")
            self.assertEqual(events["evento debug detalhado"]["input_tokens"], 42)
            self.assertEqual(events["evento debug detalhado"]["api_key"], "[redacted]")

    def test_http_transport_noise_suppressed_below_warning_while_app_debug_kept(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            logs_dir = Path(td) / "sessions"
            ctx = start_session_logging(
                "triage",
                logs_dir,
                stderr_level="INFO",
                stderr_fmt="text",
                file_level="DEBUG",
            )
            self.addCleanup(close_session_logging)

            logging.getLogger("httpcore.connection").debug("connect_tcp.started host='openrouter.ai'")
            logging.getLogger("httpcore.http11").debug("send_request_headers.started")
            logging.getLogger("httpcore2.connection").debug("connect_tcp.started host='openrouter.ai'")
            logging.getLogger("httpcore2.http11").debug("receive_response_headers.complete set-cookie=abc")
            logging.getLogger("httpx").info("HTTP Request: POST https://example.com")
            logging.getLogger("httpx2").info("HTTP Request: POST https://openrouter.ai")
            logging.getLogger("openai._base_client").debug("Building HTTP request: method=POST")
            logging.getLogger("cdp_use.client").debug("Sec-WebSocket-Key: xyz")
            logging.getLogger("httpcore2.http11").warning("httpcore2 warning mantido")
            logging.getLogger("httpx2").warning("httpx2 warning mantido")
            logging.getLogger("openai._base_client").warning("openai warning mantido")
            logging.getLogger("cdp_use.client").warning("cdp warning mantido")

            logging.getLogger("src.llm.jev_client").debug("jev decision request")
            logging.getLogger("src.triage.classifier").debug("triagem debug")
            logging.getLogger("asyncio").debug("Using selector: EpollSelector")
            logging.getLogger("job_agent.cli").info("sessão iniciada")

            close_session_logging()

            records = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            events = [(r["logger"], r["level"], r["event"]) for r in records]
            self.assertNotIn(("httpcore.connection", "DEBUG", "connect_tcp.started host='openrouter.ai'"), events)
            self.assertNotIn(("httpcore.http11", "DEBUG", "send_request_headers.started"), events)
            self.assertNotIn(("httpcore2.connection", "DEBUG", "connect_tcp.started host='openrouter.ai'"), events)
            self.assertNotIn(("httpcore2.http11", "DEBUG", "receive_response_headers.complete set-cookie=abc"), events)
            self.assertNotIn(("httpx", "INFO", "HTTP Request: POST https://example.com"), events)
            self.assertNotIn(("httpx2", "INFO", "HTTP Request: POST https://openrouter.ai"), events)
            self.assertNotIn(("openai._base_client", "DEBUG", "Building HTTP request: method=POST"), events)
            self.assertNotIn(("cdp_use.client", "DEBUG", "Sec-WebSocket-Key: xyz"), events)

            self.assertIn(("httpcore2.http11", "WARNING", "httpcore2 warning mantido"), events)
            self.assertIn(("httpx2", "WARNING", "httpx2 warning mantido"), events)
            self.assertIn(("openai._base_client", "WARNING", "openai warning mantido"), events)
            self.assertIn(("cdp_use.client", "WARNING", "cdp warning mantido"), events)
            self.assertIn(("src.llm.jev_client", "DEBUG", "jev decision request"), events)
            self.assertIn(("src.triage.classifier", "DEBUG", "triagem debug"), events)
            self.assertIn(("asyncio", "DEBUG", "Using selector: EpollSelector"), events)
            self.assertIn(("job_agent.cli", "INFO", "sessão iniciada"), events)

    def test_browser_use_logs_not_duplicated_when_propagating_to_root(self) -> None:
        bu_logger = logging.getLogger("browser_use")
        orig_handlers = list(bu_logger.handlers)
        orig_propagate = bu_logger.propagate
        orig_level = bu_logger.level
        self.addCleanup(
            lambda: (
                bu_logger.handlers.__setitem__(slice(None), orig_handlers),
                setattr(bu_logger, "propagate", orig_propagate),
                bu_logger.setLevel(orig_level),
            )
        )
        bu_logger.handlers.clear()
        bu_logger.propagate = True
        bu_logger.setLevel(logging.NOTSET)

        stderr_buf = StringIO()
        with tempfile.TemporaryDirectory() as td, patch("sys.stderr", stderr_buf):
            ctx = start_session_logging(
                "apply",
                Path(td) / "sessions",
                stderr_level="INFO",
                stderr_fmt="text",
                file_level="DEBUG",
            )
            self.addCleanup(close_session_logging)

            attach_session_file_handler("browser_use")
            attach_session_file_handler("browser_use")

            logging.getLogger("browser_use.telemetry.service").info("telemetry line")
            logging.getLogger("browser_use.agent.service").info("Task: test")
            logging.getLogger("browser_use.agent.loop").info("step 1: bu.click(528)")

            close_session_logging()

            records = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        step_events = [r for r in records if r["logger"] == "browser_use.agent.loop"]
        self.assertEqual(len(step_events), 1)
        self.assertEqual(step_events[0]["event"], "step 1: bu.click(528)")
        self.assertEqual(
            sum(1 for r in records if r["logger"] == "browser_use.telemetry.service"),
            1,
        )
        self.assertEqual(
            sum(1 for r in records if r["logger"] == "browser_use.agent.service"),
            1,
        )
        self.assertEqual(stderr_buf.getvalue().count("step 1: bu.click(528)"), 1)

    def test_browser_use_logs_written_once_when_isolated_with_propagate_false(self) -> None:
        bu_logger = logging.getLogger("browser_use")
        orig_handlers = list(bu_logger.handlers)
        orig_propagate = bu_logger.propagate
        orig_level = bu_logger.level
        self.addCleanup(
            lambda: (
                bu_logger.handlers.__setitem__(slice(None), orig_handlers),
                setattr(bu_logger, "propagate", orig_propagate),
                bu_logger.setLevel(orig_level),
            )
        )

        bu_stderr_buf = StringIO()
        bu_stream = logging.StreamHandler(bu_stderr_buf)
        bu_logger.handlers[:] = [bu_stream]
        bu_logger.propagate = False
        bu_logger.setLevel(logging.INFO)

        root_stderr_buf = StringIO()
        with tempfile.TemporaryDirectory() as td, patch("sys.stderr", root_stderr_buf):
            ctx = start_session_logging(
                "apply",
                Path(td) / "sessions",
                stderr_level="INFO",
                stderr_fmt="text",
                file_level="DEBUG",
            )
            self.addCleanup(close_session_logging)

            attach_session_file_handler("browser_use")
            logging.getLogger("browser_use.agent.loop").info("step 1: isolated")

            # Mesmo se propagate voltar para True depois, o filtro evita duplicação no JSONL.
            bu_logger.propagate = True
            logging.getLogger("browser_use.agent.loop").info("step 2: flipped propagate")

            close_session_logging()

            records = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        loop_events = [r["event"] for r in records if r["logger"] == "browser_use.agent.loop"]
        self.assertEqual(loop_events, ["step 1: isolated", "step 2: flipped propagate"])
        self.assertEqual(bu_stderr_buf.getvalue().count("step 1: isolated"), 1)
        self.assertEqual(root_stderr_buf.getvalue().count("step 1: isolated"), 0)


class TestSessionLoggingCLIAndApplicator(unittest.IsolatedAsyncioTestCase):
    def tearDown(self) -> None:
        close_session_logging()
        configure_logging("INFO", "text")

    def test_cli_creates_session_jsonl_unless_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            settings = _dummy_settings(tmp)
            settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
            settings.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            with JobRepository(settings.DB_PATH):
                pass
            settings.PROFILE_PATH.write_text(
                _dummy_profile().model_dump_json(), encoding="utf-8"
            )

            with patch.object(cli_main, "get_settings", return_value=settings):
                rc_no_log = cli_main.main(["--no-session-log", "triage", "--max-jobs", "1"])
                self.assertEqual(rc_no_log, 0)
                self.assertFalse(settings.SESSION_LOGS_DIR.exists())

                rc_with_log = cli_main.main(["triage", "--max-jobs", "1"])
                self.assertEqual(rc_with_log, 0)

            session_files = list(settings.SESSION_LOGS_DIR.glob("*/session.jsonl"))
            self.assertEqual(len(session_files), 1)
            records = [
                json.loads(line)
                for line in session_files[0].read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            event_names = [r["event"] for r in records]
            self.assertIn("sessão iniciada", event_names)
            self.assertIn("sessão finalizada", event_names)

    async def test_applicator_saves_sanitized_transcript_and_guard_page(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            settings = _dummy_settings(tmp)
            settings.JEV_ENABLED = True
            settings.JEV_BROWSER_GUARD_ENABLED = True
            settings.RESUMES_DIR.mkdir(parents=True, exist_ok=True)
            pdf_path = settings.RESUMES_DIR / "cv.pdf"
            pdf_path.write_bytes(b"%PDF-1.4\n%fake")

            url = "https://www.glassdoor.com.br/job-listing/dev-123"
            job = JobPosting(
                id=compute_job_id(url),
                canonical_url=url,
                source_platform=SourcePlatform.GLASSDOOR,
                title="Dev Backend",
                company="Empresa X",
                status=JobStatus.CV_READY,
                pdf_path=pdf_path,
            )

            ctx = start_session_logging("apply", settings.SESSION_LOGS_DIR)
            self.addCleanup(close_session_logging)

            class FakeMsg:
                def model_dump(self, mode: str = "json") -> dict[str, object]:
                    return {
                        "role": "user",
                        "parts": [
                            {"text": "step 1"},
                            {"image_url": {"url": "data:image/png;base64,SECRETIMG"}},
                        ],
                    }

            class FakeResult:
                status = "completed"
                success = True
                steps = 2
                duration_s = 1.25
                cost_usd = 0.0012
                usage = {"input_tokens": 500, "output_tokens": 120}
                text = "Candidatura concluída"
                partial = None
                error = None
                messages = [FakeMsg()]

            class FakeAgent:
                def __init__(self, **kwargs: object) -> None:
                    self.kwargs = kwargs

                async def run(self, max_steps: int = 35) -> FakeResult:
                    return FakeResult()

            class FakeJev:
                async def choice(self, *args: object, **kwargs: object) -> SimpleNamespace:
                    return SimpleNamespace(
                        choice="job_open",
                        confidence=0.95,
                        probabilities={"job_open": 0.95, "expired": 0.05},
                    )

            applicator = JobApplicator(
                settings,
                _dummy_profile(),
                auto_submit=True,
                browser_factory=lambda s: SimpleNamespace(stop=lambda: None),
                llm_factory=lambda s: object(),
                agent_factory=FakeAgent,
                jev_client=FakeJev(),
                guard_snapshot_fn=lambda b, j, navigate=True: {
                    "url": "https://smartapply.indeed.com/beta/indeedapply/form/questions/1",
                    "title": "Candidatar-se",
                    "visible_text": "Pergunta 1",
                    "screenshot": b"\x89PNG\r\n\x1a\nfake",
                },
            )

            with JobRepository(settings.DB_PATH) as repo:
                repo.insert_jobs([job])
                outcome = await applicator.apply_job(job, repo)
                self.assertEqual(outcome, JobStatus.APPLIED)

            guard_files = list(ctx.pages_dir.glob(f"{job.id[:12]}_guard_*.json"))
            transcript_files = list(ctx.pages_dir.glob(f"{job.id[:12]}_transcript.json"))
            self.assertEqual(len(guard_files), 1)
            self.assertEqual(len(transcript_files), 1)

            guard_data = json.loads(guard_files[0].read_text(encoding="utf-8"))
            self.assertIn("smartapply.indeed.com", guard_data["current_url"])
            self.assertEqual(guard_data["guard_choice"], "job_open")

            transcript_data = json.loads(transcript_files[0].read_text(encoding="utf-8"))
            self.assertEqual(transcript_data["steps"], 2)
            self.assertEqual(transcript_data["usage"]["input_tokens"], 500)
            self.assertIn("image omitted", transcript_data["messages"][0]["parts"][1]["image_url"]["url"])
            self.assertNotIn(".value", _PAGE_CATALOG_JS)
            self.assertIsInstance(_serialize_agent_history(FakeResult(), None), dict)
