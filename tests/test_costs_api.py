"""Testes unitários para endpoints de custos LLM, datas de vagas, duplicatas e parâmetros."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from starlette.testclient import TestClient

from src.config import (
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
    compute_job_id,
)
from src.db import JobRepository
from src.server.app import create_app


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    resumes_dir = data_dir / "resumes"
    logs_dir = data_dir / "logs" / "sessions"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-key-1234567890",
        "BROWSER_AGENT_MODEL": "google/gemma-4-31b-it",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": resumes_dir,
        "SESSION_LOGS_DIR": logs_dir,
        "GMAIL_CREDENTIALS_PATH": tmp_path / "credentials.json",
        "GMAIL_TOKEN_PATH": tmp_path / "token.json",
        "SESSION_LOGS_ENABLED": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _minimal_profile_payload() -> dict[str, object]:
    return {
        "schema_version": 2,
        "target_seniority": ["Junior", "Pleno"],
        "personal": {
            "full_name": "Pessoa Teste",
            "email": "teste@example.com",
            "phone": "+5511999999999",
            "city": "São Paulo",
            "state": "SP",
            "zip_code": "01310-100",
        },
        "links": {},
        "tech_stack": {
            "primary_role": "Backend Engineer",
            "seniority": "mid",
            "total_years_of_experience": 3.0,
            "skills": [],
        },
        "salary": {
            "currency": "BRL",
            "period": "monthly",
            "contract_types": ["CLT"],
            "minimum": 6000,
            "target": 9000,
        },
        "location": {
            "current_location": "São Paulo, SP, Brasil",
            "work_models": ["remote"],
        },
    }


class TestCostsAndDatesAPI(unittest.TestCase):
    def test_costs_summary_and_events_filters_and_grouping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            now = datetime.now(UTC)
            today_iso = now.isoformat()
            two_days_ago_iso = (now - timedelta(days=2)).isoformat()
            twenty_days_ago_iso = (now - timedelta(days=20)).isoformat()

            with JobRepository(settings.DB_PATH) as repo:
                repo.record_llm_usage(
                    ts=today_iso,
                    session_id="20261219_100000_triage_1",
                    stage="triage",
                    event_name="triagem Stage 2 LLM resposta",
                    model="deepseek/deepseek-chat",
                    provider="openrouter",
                    input_tokens=1000,
                    output_tokens=200,
                    cost_usd=0.0025,
                    source_key="evt:1",
                )
                repo.record_llm_usage(
                    ts=two_days_ago_iso,
                    session_id="20261217_100000_apply_2",
                    stage="apply",
                    event_name="apply: custo passo",
                    model="google/gemma-4-31b-it",
                    provider="openrouter",
                    input_tokens=2500,
                    output_tokens=400,
                    cost_usd=0.005,
                    source_key="evt:2",
                )
                repo.record_llm_usage(
                    ts=twenty_days_ago_iso,
                    session_id="20261129_100000_build-cv_3",
                    stage="build-cv",
                    event_name="Resume-Matcher LLM custo",
                    model="deepseek/deepseek-chat",
                    provider="openrouter",
                    input_tokens=3000,
                    output_tokens=800,
                    cost_usd=0.01,
                    source_key="evt:3",
                )

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                summary = client.get("/api/costs/summary", params={"group_by": "day"})
                self.assertEqual(summary.status_code, 200)
                body = summary.json()
                self.assertAlmostEqual(body["total_usd"], 0.0175, places=6)
                self.assertAlmostEqual(body["today_usd"], 0.0025, places=6)
                self.assertAlmostEqual(body["week_usd"], 0.0075, places=6)
                self.assertAlmostEqual(body["month_usd"], 0.0175, places=6)
                self.assertEqual(body["total_calls"], 3)
                self.assertEqual(body["total_input_tokens"], 6500)
                self.assertEqual(body["total_output_tokens"], 1400)
                self.assertEqual(
                    body["available_models"],
                    ["deepseek/deepseek-chat", "google/gemma-4-31b-it"],
                )
                self.assertEqual(
                    set(body["available_stages"]),
                    {"apply", "build-cv", "triage"},
                )

                # Filter by stage + group_by=month
                stage_filtered = client.get(
                    "/api/costs/summary",
                    params={"stage": "triage", "group_by": "month"},
                )
                self.assertEqual(stage_filtered.status_code, 200)
                sf_body = stage_filtered.json()
                self.assertEqual(sf_body["total_calls"], 1)
                self.assertAlmostEqual(sf_body["total_usd"], 0.0025, places=6)
                self.assertEqual(len(sf_body["series"]), 1)
                self.assertRegex(sf_body["series"][0]["bucket"], r"^\d{4}-\d{2}$")

                # Invalid group_by returns 400
                bad_group = client.get("/api/costs/summary", params={"group_by": "hour"})
                self.assertEqual(bad_group.status_code, 400)

                # Events endpoint with model and session filters + pagination
                events_all = client.get("/api/costs/events", params={"limit": 2, "offset": 0})
                self.assertEqual(events_all.status_code, 200)
                self.assertEqual(events_all.json()["total"], 3)
                self.assertEqual(len(events_all.json()["items"]), 2)

                events_sess = client.get(
                    "/api/costs/events",
                    params={"session_id": "20261217_100000_apply_2"},
                )
                self.assertEqual(events_sess.status_code, 200)
                self.assertEqual(events_sess.json()["total"], 1)
                self.assertEqual(events_sess.json()["items"][0]["stage"], "apply")
                self.assertAlmostEqual(events_sess.json()["items"][0]["cost_usd"], 0.005, places=6)

                bad_limit = client.get("/api/costs/events", params={"limit": "abc"})
                self.assertEqual(bad_limit.status_code, 400)

    def test_costs_backfill_idempotent_and_sessions_cost_usd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))

            sess1_dir = settings.SESSION_LOGS_DIR / "20261218_120000_triage_10"
            sess1_dir.mkdir(parents=True)
            (sess1_dir / "session.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"ts": "2026-12-18T12:00:00+00:00", "level": "INFO", "event": "sessão iniciada"}),
                        json.dumps(
                            {
                                "ts": "2026-12-18T12:00:05+00:00",
                                "level": "INFO",
                                "event": "triagem Stage 2 LLM resposta",
                                "model": "deepseek/deepseek-chat",
                                "usage": {"prompt_tokens": 500, "completion_tokens": 100, "cost": 0.0012},
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            sess2_dir = settings.SESSION_LOGS_DIR / "20261219_130000_apply_20"
            sess2_dir.mkdir(parents=True)
            (sess2_dir / "session.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "ts": "2026-12-19T13:00:02+00:00",
                                "level": "INFO",
                                "event": "apply: custo passo",
                                "job_id": "job-1",
                                "model": "google/gemma-4-31b-it",
                                "cost_usd": 0.0031,
                            }
                        ),
                        json.dumps(
                            {
                                "ts": "2026-12-19T13:00:09+00:00",
                                "level": "INFO",
                                "event": "apply: resumo da execução do agente",
                                "job_id": "job-1",
                                "cost_usd": 0.0031,
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                # Even BEFORE backfill, /api/sessions computes fallback cost_usd from jsonl without double-counting
                sessions_before = client.get("/api/sessions").json()["items"]
                by_id_before = {s["session_id"]: s for s in sessions_before}
                self.assertAlmostEqual(
                    by_id_before["20261218_120000_triage_10"]["cost_usd"], 0.0012, places=6
                )
                self.assertAlmostEqual(
                    by_id_before["20261219_130000_apply_20"]["cost_usd"], 0.0031, places=6
                )

                # First backfill inserts both events
                bf1 = client.post("/api/costs/backfill")
                self.assertEqual(bf1.status_code, 200)
                bf1_data = bf1.json()
                self.assertEqual(bf1_data["sessions_scanned"], 2)
                self.assertEqual(bf1_data["inserted"], 2)

                # Second backfill is idempotent
                bf2 = client.post("/api/costs/backfill")
                self.assertEqual(bf2.status_code, 200)
                bf2_data = bf2.json()
                self.assertEqual(bf2_data["inserted"], 0)
                self.assertEqual(bf2_data["skipped"], 2)

                # /api/sessions reflects DB cost_usd cleanly
                sessions_after = client.get("/api/sessions").json()["items"]
                by_id_after = {s["session_id"]: s for s in sessions_after}
                self.assertAlmostEqual(
                    by_id_after["20261218_120000_triage_10"]["cost_usd"], 0.0012, places=6
                )
                self.assertAlmostEqual(
                    by_id_after["20261219_130000_apply_20"]["cost_usd"], 0.0031, places=6
                )

    def test_openrouter_credits_endpoint_graceful_and_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Unconfigured key -> graceful response, HTTP 200
            settings_no_key = _make_settings(Path(tmp), OPENROUTER_API_KEY="")
            app_no_key = create_app(settings_provider=lambda: settings_no_key)
            with TestClient(app_no_key) as client:
                r = client.get("/api/costs/openrouter-credits")
                self.assertEqual(r.status_code, 200)
                self.assertFalse(r.json()["configured"])
                self.assertFalse(r.json()["available"])

            # Configured key + mocked HTTP 200
            settings_ok = _make_settings(Path(tmp))
            app_ok = create_app(settings_provider=lambda: settings_ok)

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "data": {"total_credits": 15.0, "total_usage": 3.25}
            }
            mock_client_instance = AsyncMock()
            mock_client_instance.__aenter__.return_value = mock_client_instance
            mock_client_instance.__aexit__.return_value = None
            mock_client_instance.get.return_value = mock_resp

            with (
                patch("src.server.services.httpx.AsyncClient", return_value=mock_client_instance),
                TestClient(app_ok) as client,
            ):
                r_ok = client.get("/api/costs/openrouter-credits")
                self.assertEqual(r_ok.status_code, 200)
                payload = r_ok.json()
                self.assertTrue(payload["configured"])
                self.assertTrue(payload["available"])
                self.assertAlmostEqual(payload["total_credits"], 15.0)
                self.assertAlmostEqual(payload["total_usage"], 3.25)
                self.assertAlmostEqual(payload["remaining_credits"], 11.75)

            # Configured key + network failure -> graceful available: False
            mock_client_err = AsyncMock()
            mock_client_err.__aenter__.return_value = mock_client_err
            mock_client_err.__aexit__.return_value = None
            mock_client_err.get.side_effect = httpx.ConnectError("offline")

            with (
                patch("src.server.services.httpx.AsyncClient", return_value=mock_client_err),
                TestClient(app_ok) as client,
            ):
                r_err = client.get("/api/costs/openrouter-credits")
                self.assertEqual(r_err.status_code, 200)
                payload = r_err.json()
                self.assertTrue(payload["configured"])
                self.assertFalse(payload["available"])
                self.assertIn("offline", payload["error"])

    def test_jobs_dates_and_possible_duplicate_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            with JobRepository(settings.DB_PATH) as repo:
                j_applied = JobPosting(
                    id=compute_job_id("https://www.linkedin.com/jobs/view/111/"),
                    canonical_url="https://www.linkedin.com/jobs/view/111/",
                    source_platform=SourcePlatform.LINKEDIN,
                    title="Desenvolvedor Python Sênior",
                    company="Empresa Ação",
                    status=JobStatus.APPLIED,
                    posted_at="2026-12-10",
                    posted_at_source="json_ld",
                    expires_at="2027-01-10",
                )
                j_new_dup = JobPosting(
                    id=compute_job_id("https://www.gupy.io/jobs/222/"),
                    canonical_url="https://www.gupy.io/jobs/222/",
                    source_platform=SourcePlatform.GUPY,
                    title="  desenvolvedor  python senior ",
                    company="empresa acao!",
                    status=JobStatus.NEW,
                    posted_at="2026-12-12",
                    posted_at_source="dom_relative",
                )
                j_cv_ready_dup = JobPosting(
                    id=compute_job_id("https://www.indeed.com/viewjob?jk=333"),
                    canonical_url="https://www.indeed.com/viewjob?jk=333",
                    source_platform=SourcePlatform.INDEED,
                    title="Desenvolvedor Python Senior",
                    company="Empresa Acao",
                    status=JobStatus.CV_READY,
                )
                j_unique = JobPosting(
                    id=compute_job_id("https://www.linkedin.com/jobs/view/444/"),
                    canonical_url="https://www.linkedin.com/jobs/view/444/",
                    source_platform=SourcePlatform.LINKEDIN,
                    title="Engenheiro de Dados",
                    company="Outra Empresa",
                    status=JobStatus.TRIAGED_IN,
                )
                for j in (j_applied, j_new_dup, j_cv_ready_dup, j_unique):
                    repo.insert_job(j)

            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                listing = client.get("/api/jobs").json()["items"]
                by_id = {item["id"]: item for item in listing}

                # Dates exposed cleanly
                self.assertEqual(by_id[j_applied.id]["posted_at"], "2026-12-10")
                self.assertEqual(by_id[j_applied.id]["posted_at_source"], "json_ld")
                self.assertEqual(by_id[j_applied.id]["expires_at"], "2027-01-10")

                # Duplicate prefers APPLIED over CV_READY for j_new_dup
                dup_for_new = by_id[j_new_dup.id]["possible_duplicate_of"]
                self.assertIsNotNone(dup_for_new)
                self.assertEqual(dup_for_new["id"], j_applied.id)
                self.assertEqual(dup_for_new["status"], "APPLIED")

                # For j_applied itself, prefers CV_READY over NEW
                dup_for_applied = by_id[j_applied.id]["possible_duplicate_of"]
                self.assertIsNotNone(dup_for_applied)
                self.assertEqual(dup_for_applied["id"], j_cv_ready_dup.id)
                self.assertEqual(dup_for_applied["status"], "CV_READY")

                # Unique job has None
                self.assertIsNone(by_id[j_unique.id]["possible_duplicate_of"])

                # Detail endpoint also includes dates + possible_duplicate_of
                detail = client.get(f"/api/jobs/{j_new_dup.id}").json()
                self.assertEqual(detail["posted_at"], "2026-12-12")
                self.assertEqual(detail["posted_at_source"], "dom_relative")
                self.assertEqual(detail["possible_duplicate_of"]["id"], j_applied.id)

    def test_pipeline_run_passes_all_parameters_and_profile_validates_diversity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            captured_calls: dict[str, dict[str, object]] = {}

            class _FakeRep:
                aborted_by_auth_block = False
                auth_block_reason = None

                def as_dict(self) -> dict[str, object]:
                    return {"ok": True}

            async def fake_ingest(**kwargs):
                captured_calls["ingest"] = kwargs
                return _FakeRep()

            async def fake_fetch(**kwargs):
                captured_calls["fetch"] = kwargs
                return _FakeRep()

            async def fake_triage(**kwargs):
                captured_calls["triage"] = kwargs
                return _FakeRep()

            async def fake_cv(**kwargs):
                captured_calls["cv"] = kwargs
                return _FakeRep()

            async def fake_apply(**kwargs):
                captured_calls["apply"] = kwargs
                return _FakeRep()

            app = create_app(settings_provider=lambda: settings)
            with (
                patch("src.server.runner.ingest_job_alerts", new=AsyncMock(side_effect=fake_ingest)),
                patch("src.server.runner.fetch_pending_jds", new=AsyncMock(side_effect=fake_fetch)),
                patch("src.server.runner.triage_fetched_jobs", new=AsyncMock(side_effect=fake_triage)),
                patch("src.server.runner.build_resumes_for_triaged_jobs", new=AsyncMock(side_effect=fake_cv)),
                patch("src.server.runner.apply_for_ready_jobs", new=AsyncMock(side_effect=fake_apply)),
                TestClient(app) as client,
            ):
                # 1. Pipeline run with mark_as_read=False, headless=False, max_emails, max_jobs, concurrency
                r_pipe = client.post(
                    "/api/pipeline/run",
                    json={
                        "step": "pipeline",
                        "mark_as_read": False,
                        "headless": False,
                        "max_emails": 15,
                        "max_jobs": 7,
                        "concurrency": 4,
                    },
                )
                self.assertEqual(r_pipe.status_code, 202)
                # Poll briefly until runner finishes
                for _ in range(50):
                    if not client.get("/api/pipeline/status").json()["running"]:
                        break

                self.assertEqual(captured_calls["ingest"]["mark_as_read"], False)
                self.assertEqual(captured_calls["ingest"]["max_emails"], 15)
                self.assertEqual(captured_calls["fetch"]["headless"], False)
                self.assertEqual(captured_calls["fetch"]["max_jobs"], 7)
                self.assertEqual(captured_calls["triage"]["concurrency"], 4)

                # 2. Apply run with auto_submit, dry_run, retry_hitl, retry_errors
                r_apply = client.post(
                    "/api/pipeline/run",
                    json={
                        "step": "apply",
                        "max_jobs": 3,
                        "dry_run": True,
                        "auto_submit": True,
                        "retry_hitl": True,
                        "retry_errors": True,
                    },
                )
                self.assertEqual(r_apply.status_code, 202)
                for _ in range(50):
                    if not client.get("/api/pipeline/status").json()["running"]:
                        break

                self.assertEqual(captured_calls["apply"]["max_jobs"], 3)
                self.assertEqual(captured_calls["apply"]["dry_run"], True)
                self.assertEqual(captured_calls["apply"]["auto_submit"], True)
                self.assertEqual(captured_calls["apply"]["retry_hitl"], True)
                self.assertEqual(captured_calls["apply"]["retry_errors"], True)

                # 3. PUT /api/config/profile validates diversity fields
                profile = _minimal_profile_payload()
                profile["diversity"] = {
                    "is_pcd": True,
                    "pcd_types": ["fisica", "tea"],
                    "pcd_has_medical_report": True,
                    "biological_sex": "masculino",
                    "gender_identity": "homem_cis",
                    "sexual_orientation": "heterossexual",
                    "race_ethnicity": "parda",
                }
                put_ok = client.put("/api/config/profile", json=profile)
                self.assertEqual(put_ok.status_code, 200)
                saved_div = put_ok.json()["diversity"]
                self.assertTrue(saved_div["is_pcd"])
                self.assertEqual(saved_div["pcd_types"], ["fisica", "tea"])
                self.assertEqual(saved_div["race_ethnicity"], "parda")

                # Invalid diversity literal -> 422
                bad_profile = _minimal_profile_payload()
                bad_profile["diversity"] = {
                    "is_pcd": False,
                    "pcd_types": [],
                    "race_ethnicity": "invalido_xyz",
                }
                put_bad = client.put("/api/config/profile", json=bad_profile)
                self.assertEqual(put_bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
