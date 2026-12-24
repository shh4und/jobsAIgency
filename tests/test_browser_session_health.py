"""Testes unitários sem Chromium para persistência de sessão e preflight CDP de cookies ATS."""

from __future__ import annotations

import base64
import io
import json
import logging
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from main import _print_apply_summary
from src.agent.applicator import (
    JobApplicator,
    _ensure_chromium_pt_br_preferences,
    apply_for_ready_jobs,
)
from src.browser_cdp import (
    check_ats_session_health,
    detect_session_health_platforms,
)
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
)
from src.db import JobRepository


def _make_jwt(payload: dict[str, Any], *, sig_tag: str = "SYNTHETIC_SIG") -> str:
    header_b64 = (
        base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    payload_b64 = (
        base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    sig_b64 = base64.urlsafe_b64encode(sig_tag.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def _sample_settings(tmp_path: Path, **overrides: Any) -> Settings:
    fake_chromium = tmp_path / "fake-chromium"
    fake_chromium.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    defaults: dict[str, Any] = {
        "OPENROUTER_API_KEY": "sk-or-test-key",
        "DB_PATH": tmp_path / "jobs.db",
        "PROFILE_PATH": tmp_path / "perfil.json",
        "RESUMES_DIR": tmp_path / "resumes",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "CHROMIUM_EXECUTABLE_PATH": fake_chromium,
        "BROWSER_CDP_URL": None,
        "BROWSER_CDP_PORT": 9222,
        "MAX_DAILY_APPLICATIONS": 10,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "personal": {
                "full_name": "Pessoa Teste",
                "email": "teste@example.com",
                "phone": "+55 11 99999-0000",
                "city": "São Paulo",
                "state": "SP",
                "country": "Brasil",
                "zip_code": "01000-000",
            },
            "links": {
                "github": "https://github.com/example",
                "linkedin": "https://linkedin.com/in/example",
            },
            "tech_stack": {
                "primary_role": "Backend Engineer",
                "seniority": "junior",
                "total_years_of_experience": 2,
                "skills": [
                    {"name": "Python", "years_of_experience": 2, "level": "advanced"},
                ],
            },
            "languages": [
                {"language": "Português", "proficiency": "native"},
            ],
            "salary": {
                "currency": "BRL",
                "period": "monthly",
                "contract_types": ["CLT", "PJ"],
                "minimum": 3500,
                "target": 5000,
            },
            "location": {
                "current_location": "São Paulo, SP, Brasil",
                "work_models": ["remote"],
            },
            "strict_constraints": {
                "never_claim_skills": [],
                "forbidden_actions": [],
                "require_human_review_for": [],
            },
        }
    )


class TestChromiumPreferencesSessionRestore(unittest.TestCase):
    def test_creates_preferences_with_pt_br_and_restore_on_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_data_dir = Path(tmp) / "profile"
            _ensure_chromium_pt_br_preferences(user_data_dir)

            prefs_path = user_data_dir / "Default" / "Preferences"
            self.assertTrue(prefs_path.is_file())
            saved = json.loads(prefs_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["intl"]["accept_languages"], "pt-BR,pt")
            self.assertEqual(saved["intl"]["selected_languages"], "pt-BR,pt")
            self.assertEqual(saved["session"]["restore_on_startup"], 1)
            self.assertIs(type(saved["session"]["restore_on_startup"]), int)

    def test_preserves_existing_keys_and_repairs_null_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_data_dir = Path(tmp) / "profile"
            prefs_path = user_data_dir / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(
                json.dumps(
                    {
                        "browser": {"show_home_button": True, "window_placement": {"top": 10}},
                        "profile": {"exit_type": "Crashed", "name": "JobAgent"},
                        "intl": {"accept_languages": "en-US", "custom_flag": "keep-me"},
                        "session": None,
                    }
                ),
                encoding="utf-8",
            )

            _ensure_chromium_pt_br_preferences(user_data_dir)
            saved = json.loads(prefs_path.read_text(encoding="utf-8"))

            self.assertEqual(
                saved["browser"],
                {"show_home_button": True, "window_placement": {"top": 10}},
            )
            self.assertEqual(saved["profile"], {"exit_type": "Crashed", "name": "JobAgent"})
            self.assertEqual(saved["intl"]["custom_flag"], "keep-me")
            self.assertEqual(saved["intl"]["accept_languages"], "pt-BR,pt")
            self.assertEqual(saved["intl"]["selected_languages"], "pt-BR,pt")
            self.assertEqual(saved["session"], {"restore_on_startup": 1})

    def test_preserves_nested_session_keys_and_fixes_bool_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            user_data_dir = Path(tmp) / "profile"
            prefs_path = user_data_dir / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(
                json.dumps(
                    {
                        "intl": {"accept_languages": "pt-BR,pt", "selected_languages": "pt-BR,pt"},
                        "session": {
                            "restore_on_startup": True,
                            "startup_urls": ["https://portal.gupy.io/"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            _ensure_chromium_pt_br_preferences(user_data_dir)
            saved = json.loads(prefs_path.read_text(encoding="utf-8"))

            self.assertEqual(saved["session"]["restore_on_startup"], 1)
            self.assertIs(type(saved["session"]["restore_on_startup"]), int)
            self.assertEqual(saved["session"]["startup_urls"], ["https://portal.gupy.io/"])

            before_mtime_ns = prefs_path.stat().st_mtime_ns
            _ensure_chromium_pt_br_preferences(user_data_dir)
            self.assertEqual(prefs_path.stat().st_mtime_ns, before_mtime_ns)


class TestLaunchBrowserSessionPreferences(unittest.TestCase):
    def test_launch_browser_session_writes_preferences_before_popen(self) -> None:
        from src.server.services import launch_browser_session

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            prefs_path = cfg.CHROMIUM_USER_DATA_DIR / "Default" / "Preferences"
            prefs_path.parent.mkdir(parents=True, exist_ok=True)
            prefs_path.write_text(
                json.dumps({"browser": {"custom": 42}, "session": None}),
                encoding="utf-8",
            )

            observed_prefs_at_launch: dict[str, Any] = {}

            def fake_popen(cmd: list[str], **kwargs: Any) -> MagicMock:
                observed_prefs_at_launch.update(
                    json.loads(prefs_path.read_text(encoding="utf-8"))
                )
                proc = MagicMock()
                proc.pid = 43210
                return proc

            with (
                patch("src.browser_cdp.probe_cdp_url", return_value=None),
                patch("src.server.services.subprocess.Popen", side_effect=fake_popen) as mock_popen,
            ):
                res = launch_browser_session(cfg, url="about:blank", cdp_port=9222)

            self.assertTrue(res["launched"])
            self.assertEqual(res["pid"], 43210)
            self.assertEqual(mock_popen.call_count, 1)
            self.assertEqual(observed_prefs_at_launch["browser"], {"custom": 42})
            self.assertEqual(observed_prefs_at_launch["intl"]["accept_languages"], "pt-BR,pt")
            self.assertEqual(observed_prefs_at_launch["intl"]["selected_languages"], "pt-BR,pt")
            self.assertEqual(observed_prefs_at_launch["session"]["restore_on_startup"], 1)


class TestCheckAtsSessionHealth(unittest.TestCase):
    def test_end_to_end_http_version_and_ws_storage_get_cookies_all_healthy(self) -> None:
        now_ts = 1_800_000_000.0
        gupy_jwt = _make_jwt(
            {"exp": int(now_ts + 86400 * 10), "secret_claim": "GUPY_SECRET_DO_NOT_LEAK"},
            sig_tag="GUPY_SIG_SECRET_999",
        )
        solides_jwt = _make_jwt(
            {"exp": int(now_ts + 7200), "secret_claim": "SOLIDES_SECRET_DO_NOT_LEAK"},
            sig_tag="SOLIDES_SIG_SECRET_888",
        )
        raw_jbsid = "JBSID_RAW_SECRET_VALUE_777"
        raw_infojobs = "INFOJOBS_RAW_SECRET_VALUE_666"

        fake_cookies = [
            {
                "name": "candidate_secure_token",
                "value": gupy_jwt,
                "domain": ".gupy.io",
                "session": True,
                "expires": -1,
            },
            {
                "name": "refreshToken",
                "value": solides_jwt,
                "domain": ".vagas.solides.com.br",
                "session": False,
                "expires": int(now_ts + 7200),
            },
            {
                "name": "JBSID",
                "value": raw_jbsid,
                "domain": "www.jobbol.com.br",
                "session": True,
                "expires": -1,
            },
            {
                "name": "ASP.NET_SessionId",
                "value": raw_infojobs,
                "domain": "www.infojobs.com.br",
                "session": True,
                "expires": -1,
            },
        ]

        fake_http_resp = MagicMock()
        fake_http_resp.status = 200
        fake_http_resp.read.return_value = json.dumps(
            {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/fake-id"}
        ).encode("utf-8")
        fake_http_resp.__enter__.return_value = fake_http_resp
        fake_http_resp.__exit__.return_value = None

        fake_ws = MagicMock()
        fake_ws.__enter__.return_value = fake_ws
        fake_ws.__exit__.return_value = None
        fake_ws.recv.side_effect = [
            json.dumps({"method": "Target.targetCreated", "params": {}}),
            json.dumps({"id": 1, "result": {"cookies": fake_cookies}}),
        ]

        with (
            patch("src.browser_cdp.urlopen", return_value=fake_http_resp),
            patch("websockets.sync.client.connect", return_value=fake_ws) as mock_ws_connect,
        ):
            res = check_ats_session_health("http://127.0.0.1:9222", now=now_ts)

        self.assertEqual(
            mock_ws_connect.call_args.args[0],
            "ws://127.0.0.1:9222/devtools/browser/fake-id",
        )
        sent_payload = json.loads(fake_ws.send.call_args.args[0])
        self.assertEqual(sent_payload["method"], "Storage.getCookies")

        self.assertTrue(res["reachable"])
        self.assertTrue(res["all_healthy"])
        self.assertEqual(res["warnings"], [])
        self.assertIsNone(res["error"])

        self.assertTrue(res["platforms"]["gupy"]["healthy"])
        self.assertEqual(res["platforms"]["gupy"]["status"], "ok")
        self.assertEqual(res["platforms"]["gupy"]["jwt_exp"], int(now_ts + 86400 * 10))
        self.assertTrue(res["platforms"]["gupy"]["is_session_cookie"])

        self.assertTrue(res["platforms"]["solides"]["healthy"])
        self.assertEqual(res["platforms"]["solides"]["status"], "ok")
        self.assertEqual(res["platforms"]["solides"]["seconds_remaining"], 7200)

        self.assertTrue(res["platforms"]["jobbol"]["healthy"])
        self.assertEqual(res["platforms"]["jobbol"]["cookie_name"], "JBSID")

        self.assertTrue(res["platforms"]["infojobs"]["healthy"])
        self.assertEqual(res["platforms"]["infojobs"]["cookie_name"], "ASP.NET_SessionId")

        serialized = json.dumps(res, ensure_ascii=False)
        for secret in (
            gupy_jwt,
            solides_jwt,
            raw_jbsid,
            raw_infojobs,
            "GUPY_SECRET_DO_NOT_LEAK",
            "GUPY_SIG_SECRET_999",
            "SOLIDES_SECRET_DO_NOT_LEAK",
            "SOLIDES_SIG_SECRET_888",
        ):
            self.assertNotIn(secret, serialized)

    def test_expired_expiring_soon_invalid_and_missing_cookies_no_secret_leak(self) -> None:
        now_ts = 1_800_000_000.0
        gupy_expired = _make_jwt(
            {"exp": int(now_ts - 120), "email": "NEVER_LEAK_GUPY_EMAIL"},
            sig_tag="EXPIRED_GUPY_SIG",
        )
        solides_soon = _make_jwt(
            {"exp": int(now_ts + 300), "sub": "NEVER_LEAK_SOLIDES_SUB"},
            sig_tag="SOON_SOLIDES_SIG",
        )
        infojobs_idsrv = "IDSRV_SESSION_SECRET_VAL_123"

        fake_cookies = [
            {
                "name": "candidate_secure_token",
                "value": gupy_expired,
                "domain": ".gupy.io",
                "session": True,
                "expires": -1,
            },
            {
                "name": "refreshToken",
                "value": solides_soon,
                "domain": ".vagas.solides.com.br",
                "session": False,
                "expires": int(now_ts + 300),
            },
            {
                "name": "JBSID",
                "value": "FAKE_DOMAIN_JBSID_SECRET",
                "domain": "eviljobbol.com.br",
                "session": True,
                "expires": -1,
            },
            {
                "name": "idsrv.session",
                "value": infojobs_idsrv,
                "domain": "login.infojobs.com.br",
                "session": True,
                "expires": -1,
            },
        ]

        with patch("src.browser_cdp._fetch_cdp_cookies", return_value=fake_cookies):
            res = check_ats_session_health("http://127.0.0.1:9222", now=now_ts)

        self.assertTrue(res["reachable"])
        self.assertFalse(res["all_healthy"])

        self.assertFalse(res["platforms"]["gupy"]["healthy"])
        self.assertEqual(res["platforms"]["gupy"]["status"], "expired")
        self.assertEqual(res["platforms"]["gupy"]["seconds_remaining"], -120)

        self.assertFalse(res["platforms"]["solides"]["healthy"])
        self.assertEqual(res["platforms"]["solides"]["status"], "expiring_soon")
        self.assertEqual(res["platforms"]["solides"]["seconds_remaining"], 300)

        self.assertFalse(res["platforms"]["jobbol"]["healthy"])
        self.assertEqual(res["platforms"]["jobbol"]["status"], "missing")

        self.assertTrue(res["platforms"]["infojobs"]["healthy"])
        self.assertEqual(res["platforms"]["infojobs"]["status"], "ok")
        self.assertEqual(res["platforms"]["infojobs"]["cookie_name"], "idsrv.session")

        self.assertEqual(len(res["warnings"]), 3)
        serialized = json.dumps(res, ensure_ascii=False)
        for secret in (
            gupy_expired,
            solides_soon,
            infojobs_idsrv,
            "NEVER_LEAK_GUPY_EMAIL",
            "EXPIRED_GUPY_SIG",
            "NEVER_LEAK_SOLIDES_SUB",
            "SOON_SOLIDES_SIG",
            "FAKE_DOMAIN_JBSID_SECRET",
        ):
            self.assertNotIn(secret, serialized)

    def test_malformed_jwt_and_unreachable_cdp_fail_gracefully(self) -> None:
        raw_malformed = "NOT_A_VALID_JWT_SECRET_TOKEN_12345"
        with patch(
            "src.browser_cdp._fetch_cdp_cookies",
            return_value=[
                {
                    "name": "candidate_secure_token",
                    "value": raw_malformed,
                    "domain": ".gupy.io",
                    "session": True,
                }
            ],
        ):
            res = check_ats_session_health("http://127.0.0.1:9222", platforms=["gupy"])

        self.assertTrue(res["reachable"])
        self.assertEqual(res["platforms"]["gupy"]["status"], "invalid_token")
        self.assertFalse(res["platforms"]["gupy"]["healthy"])
        self.assertNotIn(raw_malformed, json.dumps(res, ensure_ascii=False))

        with patch("src.browser_cdp._fetch_cdp_cookies", side_effect=ConnectionRefusedError("refused")):
            down = check_ats_session_health("http://127.0.0.1:9222", platforms=["gupy"])

        self.assertFalse(down["reachable"])
        self.assertFalse(down["all_healthy"])
        self.assertEqual(down["warnings"], [])
        self.assertIn("refused", down["error"] or "")

    def test_detect_session_health_platforms_maps_known_hosts_and_ignores_others(self) -> None:
        found = detect_session_health_platforms(
            [
                "https://empresa.gupy.io/job/abc",
                "https://acme.vagas.solides.com.br/vaga/123",
                "https://www.jobbol.com.br/vaga/999",
                "https://www.infojobs.com.br/vaga__123.aspx",
                "https://job-boards.greenhouse.io/acme/jobs/1",
                "http://127.0.0.1:8765/s1",
            ]
        )
        self.assertEqual(found, ["gupy", "solides", "jobbol", "infojobs"])
        self.assertEqual(detect_session_health_platforms(["http://127.0.0.1:8765/s1"]), [])


class TestApplyBatchSessionPreflight(unittest.IsolatedAsyncioTestCase):
    async def test_apply_batch_logs_non_blocking_warning_without_leaking_cookie(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf_path = cfg.RESUMES_DIR / "cv.pdf"
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(b"%PDF-1.4\n%fake\n")

            secret_gupy_token = _make_jwt(
                {"exp": int(time.time() - 3600), "user": "SUPER_SECRET_CANDIDATE_ID"},
                sig_tag="LEAK_TEST_SIGNATURE",
            )

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://empresa.gupy.io/job/12345",
                    source_platform=SourcePlatform.GUPY,
                    title="Python Developer",
                    company="Empresa Sintética",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf_path,
                )
                repo.upsert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    auto_submit=False,
                    browser_factory=lambda _s: MagicMock(),
                )

                async def fake_apply_job(j: JobPosting, r: JobRepository, **_kw: Any) -> JobStatus:
                    r.mark_hitl_pending(j.id, "revisão", j.canonical_url)
                    return JobStatus.HITL_PENDING

                with (
                    self.assertLogs("src.agent.applicator", level=logging.DEBUG) as log_cm,
                    patch(
                        "src.browser_cdp._fetch_cdp_cookies",
                        return_value=[
                            {
                                "name": "candidate_secure_token",
                                "value": secret_gupy_token,
                                "domain": ".gupy.io",
                                "session": True,
                                "expires": -1,
                            }
                        ],
                    ),
                    patch.object(applicator, "apply_job", side_effect=fake_apply_job) as mock_apply,
                ):
                    report = await applicator.run(repo, cdp_url="http://127.0.0.1:9222")

            self.assertEqual(mock_apply.call_count, 1)
            self.assertEqual(report.hitl_pending, 1)
            self.assertEqual(len(report.session_health_warnings), 1)
            self.assertIn("Gupy", report.session_health_warnings[0])

            all_log_text = "\n".join(
                f"{rec.getMessage()} {getattr(rec, 'warnings', '')} {getattr(rec, 'platform_statuses', '')}"
                for rec in log_cm.records
            )
            self.assertIn(
                "preflight de sessão ATS detectou cookies ausentes ou expirados",
                all_log_text,
            )
            for secret in (secret_gupy_token, "SUPER_SECRET_CANDIDATE_ID", "LEAK_TEST_SIGNATURE"):
                self.assertNotIn(secret, all_log_text)
                self.assertNotIn(secret, json.dumps(report.as_dict(), ensure_ascii=False))

            buf = io.StringIO()
            with redirect_stderr(buf):
                _print_apply_summary(report, dry_run=False)
            self.assertIn("[aviso sessão ATS]", buf.getvalue())

    async def test_apply_batch_skips_cdp_health_check_for_non_monitored_or_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            profile = _sample_profile()
            pdf_path = cfg.RESUMES_DIR / "cv.pdf"
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(b"%PDF-1.4\n%fake\n")

            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="http://127.0.0.1:8765/s1-mock",
                    source_platform=SourcePlatform.OTHER,
                    title="Mock Job",
                    company="Mock Co",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf_path,
                )
                repo.upsert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    dry_run=False,
                    browser_factory=lambda _s: MagicMock(),
                )

                async def fake_apply_job(j: JobPosting, r: JobRepository, **_kw: Any) -> JobStatus:
                    r.mark_hitl_pending(j.id, "mock", j.canonical_url)
                    return JobStatus.HITL_PENDING

                with (
                    patch("src.browser_cdp.check_ats_session_health") as mock_health,
                    patch.object(applicator, "apply_job", side_effect=fake_apply_job),
                ):
                    report = await applicator.run(repo, cdp_url="http://127.0.0.1:9222")

                self.assertEqual(mock_health.call_count, 0)
                self.assertEqual(report.session_health_warnings, [])

                gupy_job = JobPosting(
                    canonical_url="https://empresa.gupy.io/job/999",
                    source_platform=SourcePlatform.GUPY,
                    title="Gupy Dry Run",
                    company="Empresa",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf_path,
                )
                repo.upsert_job(gupy_job)
                with patch("src.browser_cdp.check_ats_session_health") as mock_health_dry:
                    dry_report = await apply_for_ready_jobs(
                        settings=cfg,
                        repository=repo,
                        profile=profile,
                        dry_run=True,
                    )
                self.assertEqual(mock_health_dry.call_count, 0)
                self.assertEqual(dry_report.dry_run_count, 1)


if __name__ == "__main__":
    unittest.main()
