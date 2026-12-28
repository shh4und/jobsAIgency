"""Testes de eventos de alerta em tempo real para F6 (runner + expiring jobs + WS hello)."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.testclient import TestClient

from src.config import JobPosting, JobStatus, Settings, SourcePlatform
from src.db import JobRepository
from src.server.app import create_app
from src.server.events import EventHub
from src.server.runner import PipelineRunner
from src.server.services import list_expiring_jobs


def _make_settings(tmp: Path, *, max_daily: int = 2) -> Settings:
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
        MAX_DAILY_APPLICATIONS=max_daily,
        SESSION_LOGS_ENABLED=False,
    )


class AlertEventsTests(unittest.TestCase):
    def test_list_expiring_jobs_filters_status_and_48h_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)

            j_soon_cv = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9001",
                source_platform=SourcePlatform.LINKEDIN,
                title="Expiring CV Ready",
                company="Acme",
                status=JobStatus.CV_READY,
                expires_at=(now + timedelta(hours=18)).isoformat(),
            )
            j_soon_hitl = JobPosting(
                canonical_url="https://acme.gupy.io/jobs/9002",
                source_platform=SourcePlatform.GUPY,
                title="Expiring HITL",
                company="Beta",
                status=JobStatus.HITL_PENDING,
                expires_at=(now + timedelta(hours=36)).isoformat(),
            )
            j_far = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9003",
                source_platform=SourcePlatform.LINKEDIN,
                title="Far Future",
                company="Gamma",
                status=JobStatus.CV_READY,
                expires_at=(now + timedelta(hours=72)).isoformat(),
            )
            j_past = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9004",
                source_platform=SourcePlatform.LINKEDIN,
                title="Already Past",
                company="Delta",
                status=JobStatus.CV_READY,
                expires_at=(now - timedelta(hours=2)).isoformat(),
            )
            j_applied = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9005",
                source_platform=SourcePlatform.LINKEDIN,
                title="Already Applied",
                company="Eps",
                status=JobStatus.APPLIED,
                expires_at=(now + timedelta(hours=10)).isoformat(),
            )

            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_soon_cv, j_soon_hitl, j_far, j_past, j_applied])
                found = list_expiring_jobs(repo, within_hours=48, now=now)

            self.assertEqual([item["id"] for item in found], [j_soon_cv.id, j_soon_hitl.id])
            self.assertEqual(found[0]["hours_remaining"], 18.0)
            self.assertEqual(found[1]["hours_remaining"], 36.0)

    def test_runner_publishes_hitl_question_daily_limit_and_expiring_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp), max_daily=1)
            soon_iso = (datetime.now(UTC) + timedelta(hours=12)).isoformat()
            j_apply = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9101",
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev Python",
                company="Acme",
                status=JobStatus.CV_READY,
            )
            j_hitl = JobPosting(
                canonical_url="https://acme.gupy.io/jobs/9102",
                source_platform=SourcePlatform.GUPY,
                title="Dev Backend",
                company="Beta",
                status=JobStatus.CV_READY,
                expires_at=soon_iso,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_jobs([j_apply, j_hitl])

            hub = EventHub()
            runner = PipelineRunner(hub, settings_provider=lambda: cfg)

            async def _fake_execute_steps(settings, display_step, atomic_steps, params):
                with JobRepository(settings.DB_PATH) as repo:
                    repo.mark_applied(j_apply.id)
                    repo.mark_hitl_pending(j_hitl.id, "Pergunta aberta obrigatória", j_hitl.canonical_url)
                    repo.record_form_question(
                        "Qual sua pretensão salarial em CLT?",
                        job_id=j_hitl.id,
                        company="Beta",
                    )
                return {"applied": 1, "hitl_pending": 1}

            runner._execute_steps = _fake_execute_steps  # type: ignore[method-assign]

            async def _run() -> None:
                await runner.start_step("apply")
                assert runner._active_task is not None
                await runner._active_task

            asyncio.run(_run())

            events = hub.recent_events(100)
            by_type: dict[str, list[dict]] = {}
            for ev in events:
                by_type.setdefault(ev["type"], []).append(ev["payload"])

            self.assertIn("hitl_pending", by_type)
            self.assertEqual(by_type["hitl_pending"][0]["job_id"], j_hitl.id)
            self.assertEqual(by_type["hitl_pending"][0]["source_platform"], "gupy")

            self.assertIn("question_pending", by_type)
            self.assertEqual(by_type["question_pending"][0]["count"], 1)
            self.assertIn("pretensão salarial", by_type["question_pending"][0]["latest_question"])

            self.assertIn("daily_limit_reached", by_type)
            self.assertEqual(by_type["daily_limit_reached"][0]["applied_today"], 1)
            self.assertEqual(by_type["daily_limit_reached"][0]["max_daily_applications"], 1)

            self.assertIn("expiring_jobs_alert", by_type)
            self.assertEqual(by_type["expiring_jobs_alert"][0]["count"], 1)
            self.assertEqual(by_type["expiring_jobs_alert"][0]["jobs"][0]["id"], j_hitl.id)

            self.assertIn("task_finished", by_type)
            self.assertIn("duration_seconds", by_type["task_finished"][0])
            self.assertEqual(by_type["task_finished"][0]["new_hitl_count"], 1)
            self.assertEqual(by_type["task_finished"][0]["new_questions_count"], 1)

    def test_ws_hello_includes_expiring_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            soon_iso = (datetime.now(UTC) + timedelta(hours=10)).isoformat()
            j_exp = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/9201",
                source_platform=SourcePlatform.LINKEDIN,
                title="Expiring Soon",
                company="Acme",
                status=JobStatus.CV_READY,
                expires_at=soon_iso,
            )
            with JobRepository(cfg.DB_PATH) as repo:
                repo.insert_job(j_exp)

            app = create_app(settings_provider=lambda: cfg)
            with TestClient(app) as client:
                with client.websocket_connect("/ws/events") as ws:
                    hello = ws.receive_json()
                    self.assertEqual(hello["type"], "hello")
                    expiring = hello["payload"]["expiring_jobs"]
                    self.assertEqual(len(expiring), 1)
                    self.assertEqual(expiring[0]["id"], j_exp.id)


if __name__ == "__main__":
    unittest.main()
