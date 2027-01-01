"""Testes para controle de serviços locais (stop/restart) e re-exportação de PDF."""

from __future__ import annotations

import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from starlette.testclient import TestClient

from src.config import JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.resume.matcher_bridge import ResumeMatcherBridge, ResumeMatcherError
from src.server.app import create_app
from src.server.services import (
    _MANAGED_SERVICE_PIDS,
    restart_local_service,
    stop_local_service,
)


def _make_settings(tmp_dir: Path) -> Settings:
    return Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-test-key",
        BROWSER_AGENT_MODEL="test/browser-model",
        CHROMIUM_USER_DATA_DIR=tmp_dir / "chromium",
        DATA_DIR=tmp_dir,
        DB_PATH=tmp_dir / "jobs.db",
        PROFILE_PATH=tmp_dir / "perfil.json",
        BASE_CV_PATH=tmp_dir / "base_cv.md",
        RESUMES_DIR=tmp_dir / "resumes",
        RESUMEMATCHER_AUTOSTART_FRONTEND=False,
    )


class TestStopAndRestartLocalServices(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        _MANAGED_SERVICE_PIDS.clear()

    def tearDown(self) -> None:
        _MANAGED_SERVICE_PIDS.clear()

    async def test_stop_rejects_unknown_or_removed_legacy_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            for svc in (
                "arbitrary_shell_cmd",
                "openrouter_proxy",
                "resumematcher_backend",
                "resumematcher_frontend",
            ):
                with self.assertRaises(ValueError):
                    await stop_local_service(cfg, svc)

    async def test_stop_when_already_stopped_returns_clean_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with patch("src.server.services._find_listening_pids_for_port", return_value=[]):
                res = await stop_local_service(cfg, "ollama")
            self.assertTrue(res["ok"])
            self.assertFalse(res["stopped"])
            self.assertEqual(res["killed_pids"], [])

    async def test_stop_sends_sigterm_and_clears_managed_pids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            fake_pid = 998877
            _MANAGED_SERVICE_PIDS["ollama"] = {fake_pid}
            alive_state = {"alive": True}
            signals_sent: list[tuple[int, int]] = []

            def fake_send(pid: int, sig: int) -> bool:
                signals_sent.append((pid, sig))
                alive_state["alive"] = False
                return True

            with (
                patch(
                    "src.server.services._find_listening_pids_for_port",
                    side_effect=lambda _port: [fake_pid] if alive_state["alive"] else [],
                ),
                patch(
                    "src.server.services._is_pid_alive",
                    side_effect=lambda pid: alive_state["alive"] and pid == fake_pid,
                ),
                patch("src.server.services._send_signal_to_pid", side_effect=fake_send),
            ):
                res = await stop_local_service(cfg, "ollama", grace_seconds=0.5)

            self.assertTrue(res["ok"])
            self.assertTrue(res["stopped"])
            self.assertFalse(res["forced"])
            self.assertEqual(res["killed_pids"], [fake_pid])
            self.assertEqual(signals_sent, [(fake_pid, signal.SIGTERM)])
            self.assertNotIn("ollama", _MANAGED_SERVICE_PIDS)

    async def test_stop_escalates_to_sigkill_when_process_ignores_sigterm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            fake_pid = 887766
            state = {"alive": True}
            signals_sent: list[tuple[int, int]] = []

            def fake_send(pid: int, sig: int) -> bool:
                signals_sent.append((pid, sig))
                if sig == signal.SIGKILL:
                    state["alive"] = False
                return True

            with (
                patch(
                    "src.server.services._find_listening_pids_for_port",
                    side_effect=lambda _port: [fake_pid] if state["alive"] else [],
                ),
                patch(
                    "src.server.services._is_pid_alive",
                    side_effect=lambda pid: state["alive"] and pid == fake_pid,
                ),
                patch("src.server.services._send_signal_to_pid", side_effect=fake_send),
            ):
                res = await stop_local_service(cfg, "ollama", grace_seconds=0.5)

            self.assertTrue(res["ok"])
            self.assertTrue(res["stopped"])
            self.assertTrue(res["forced"])
            self.assertEqual(
                signals_sent,
                [(fake_pid, signal.SIGTERM), (fake_pid, signal.SIGKILL)],
            )

    async def test_stop_never_targets_current_server_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            self_pid = os.getpid()
            _MANAGED_SERVICE_PIDS["ollama"] = {self_pid}
            with (
                patch(
                    "src.server.services._find_listening_pids_for_port",
                    return_value=[self_pid],
                ),
                patch("src.server.services._send_signal_to_pid") as mock_send,
            ):
                res = await stop_local_service(cfg, "ollama")
            self.assertTrue(res["ok"])
            self.assertFalse(res["stopped"])
            mock_send.assert_not_called()

    async def test_restart_chains_stop_then_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with (
                patch(
                    "src.server.services.stop_local_service",
                    new=AsyncMock(
                        return_value={
                            "ok": True,
                            "service": "ollama",
                            "stopped": True,
                            "killed_pids": [4242],
                            "forced": False,
                            "message": "encerrado",
                        }
                    ),
                ) as mock_stop,
                patch(
                    "src.server.services.start_local_service",
                    new=AsyncMock(
                        return_value={
                            "ok": True,
                            "service": "ollama",
                            "started": True,
                            "pid": 5353,
                            "message": "iniciado",
                            "command": "ollama serve",
                        }
                    ),
                ) as mock_start,
            ):
                res = await restart_local_service(cfg, "ollama")

            mock_stop.assert_awaited_once()
            mock_start.assert_awaited_once()
            self.assertTrue(res["ok"])
            self.assertTrue(res["stopped"])
            self.assertTrue(res["started"])
            self.assertEqual(res["killed_pids"], [4242])
            self.assertEqual(res["pid"], 5353)


class TestReexportJobPdf(unittest.IsolatedAsyncioTestCase):
    async def test_bridge_reexport_downloads_official_pdf_and_updates_db(self) -> None:
        pdf_payload = b"%PDF-1.4\n" + (b"0" * 1200) + b"\n%%EOF\n"
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/900101",
                    title="Desenvolvedor Python",
                    company="Acme",
                    raw_jd="Desenvolvimento backend com Python e FastAPI.",
                    status=JobStatus.CV_READY,
                    ats_score=64.5,
                    ats_details={"tailored_resume_id": "tailored-abc"},
                )
                repo.insert_job(job)

                captured_pdf_params: dict[str, str] = {}

                def handler(req: httpx.Request) -> httpx.Response:
                    if req.url.path == "/api/v1/health":
                        return httpx.Response(200, json={"status": "healthy"})
                    if req.url.path == "/api/v1/resumes" and req.url.params.get("resume_id") == "tailored-abc":
                        return httpx.Response(
                            200,
                            json={
                                "data": {
                                    "resume_id": "tailored-abc",
                                    "template_settings": {"template": "swiss-single", "pageSize": "A4"},
                                    "processed_resume": {"summary": "ok"},
                                }
                            },
                        )
                    if req.url.path == "/api/v1/resumes/tailored-abc/pdf":
                        captured_pdf_params.update(dict(req.url.params))
                        return httpx.Response(
                            200,
                            content=pdf_payload,
                            headers={"content-type": "application/pdf"},
                        )
                    raise AssertionError(f"Unexpected request: {req.method} {req.url}")

                client = httpx.AsyncClient(
                    base_url="http://127.0.0.1:8000",
                    transport=httpx.MockTransport(handler),
                )
                bridge = ResumeMatcherBridge(cfg, http_client=client)
                try:
                    res = await bridge.reexport_job_pdf(job, repository=repo)
                finally:
                    await bridge.aclose()
                    await client.aclose()

                self.assertTrue(res["ok"])
                self.assertTrue(res["used_backend_pdf"])
                self.assertEqual(res["tailored_resume_id"], "tailored-abc")
                self.assertEqual(captured_pdf_params["marginTop"], "8")
                self.assertEqual(captured_pdf_params["marginBottom"], "8")
                self.assertEqual(captured_pdf_params["marginLeft"], "8")
                self.assertEqual(captured_pdf_params["marginRight"], "8")
                self.assertEqual(captured_pdf_params["linkStyle"], "chip")
                self.assertEqual(captured_pdf_params["listSkills"], "comma")
                self.assertEqual(captured_pdf_params["listLanguages"], "comma")
                self.assertEqual(captured_pdf_params["listCertifications"], "pills")
                self.assertEqual(captured_pdf_params["listAwards"], "pills")
                self.assertEqual(captured_pdf_params["photoSide"], "right")
                self.assertEqual(captured_pdf_params["lang"], "pt")
                self.assertEqual(captured_pdf_params["contentLang"], "pt")
                out_pdf = Path(res["pdf_path"])
                self.assertTrue(out_pdf.is_file())
                self.assertEqual(out_pdf.read_bytes(), pdf_payload)

                refreshed = repo.get_job(job.id)
                assert refreshed is not None
                self.assertEqual(refreshed.pdf_path, out_pdf)

    async def test_bridge_reexport_requires_tailored_resume_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/900102",
                title="Dev",
                company="Acme",
                status=JobStatus.CV_READY,
                ats_details={},
            )
            client = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={})),
            )
            bridge = ResumeMatcherBridge(cfg, http_client=client)
            try:
                with self.assertRaises(ValueError):
                    await bridge.reexport_job_pdf(job)
            finally:
                await bridge.aclose()
                await client.aclose()

    async def test_bridge_reexport_raises_on_503_without_local_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/900103",
                title="Dev",
                company="Acme",
                raw_jd="Python backend",
                status=JobStatus.CV_READY,
                ats_details={"tailored_resume_id": "tailored-503"},
            )

            def handler(req: httpx.Request) -> httpx.Response:
                if req.url.path == "/api/v1/health":
                    return httpx.Response(200, json={"status": "healthy"})
                if req.url.path == "/api/v1/resumes":
                    return httpx.Response(
                        200,
                        json={"data": {"resume_id": "tailored-503", "processed_resume": {}}},
                    )
                if req.url.path == "/api/v1/resumes/tailored-503/pdf":
                    return httpx.Response(503, json={"detail": "Frontend offline"})
                raise AssertionError(req.url.path)

            client = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(handler),
            )
            bridge = ResumeMatcherBridge(cfg, http_client=client)
            try:
                with self.assertRaises(ResumeMatcherError):
                    await bridge.reexport_job_pdf(job, allow_local_fallback=False)
            finally:
                await bridge.aclose()
                await client.aclose()


class TestServerRoutesForServicesAndReexport(unittest.TestCase):
    def test_services_stop_and_restart_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                r_bad = client.post("/api/services/stop", json={})
                self.assertEqual(r_bad.status_code, 400)

                r_unknown = client.post("/api/services/restart", json={"service": "nope"})
                self.assertEqual(r_unknown.status_code, 400)

                with patch(
                    "src.server.app.stop_local_service",
                    new=AsyncMock(
                        return_value={
                            "ok": True,
                            "service": "ollama",
                            "stopped": True,
                            "killed_pids": [1111],
                            "forced": False,
                            "message": "Ollama encerrado",
                        }
                    ),
                ):
                    r_stop = client.post(
                        "/api/services/stop",
                        json={"service": "ollama", "force": True},
                    )
                self.assertEqual(r_stop.status_code, 200)
                self.assertEqual(r_stop.json()["killed_pids"], [1111])

                with patch(
                    "src.server.app.restart_local_service",
                    new=AsyncMock(
                        return_value={
                            "ok": True,
                            "service": "ollama",
                            "stopped": True,
                            "killed_pids": [2222],
                            "forced": False,
                            "started": True,
                            "pid": 3333,
                            "message": "Ollama reiniciado",
                            "command": "ollama serve",
                        }
                    ),
                ):
                    r_restart = client.post(
                        "/api/services/restart",
                        json={"service": "ollama"},
                    )
                self.assertEqual(r_restart.status_code, 200)
                self.assertEqual(r_restart.json()["pid"], 3333)

    def test_reexport_pdf_endpoint_errors_and_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                with patch(
                    "src.server.app.reexport_job_pdf_service",
                    new=AsyncMock(side_effect=FileNotFoundError("Vaga não encontrada")),
                ):
                    r404 = client.post("/api/jobs/missing-id/pdf/reexport", json={})
                self.assertEqual(r404.status_code, 404)

                with patch(
                    "src.server.app.reexport_job_pdf_service",
                    new=AsyncMock(side_effect=ResumeMatcherError("Frontend offline")),
                ):
                    r503 = client.post("/api/jobs/job-1/pdf/reexport", json={})
                self.assertEqual(r503.status_code, 503)

                with patch(
                    "src.server.app.reexport_job_pdf_service",
                    new=AsyncMock(
                        return_value={
                            "ok": True,
                            "job_id": "job-1",
                            "tailored_resume_id": "rm-1",
                            "pdf_path": "/tmp/job-1.pdf",
                            "bytes": 93100,
                            "used_backend_pdf": True,
                            "updated_at": "2026-12-23T05:45:00+00:00",
                            "summary": {"total": 1, "by_status": {"CV_READY": 1}},
                        }
                    ),
                ):
                    r200 = client.post("/api/jobs/job-1/pdf/reexport", json={})
                self.assertEqual(r200.status_code, 200)
                body = r200.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["bytes"], 93100)
                self.assertNotIn("summary", body)


if __name__ == "__main__":
    unittest.main()
