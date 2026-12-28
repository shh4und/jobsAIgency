"""Testes unitários para Wave 1: DiversityInfo, datas em jobs, custos LLM e proxy OpenRouter."""

from __future__ import annotations

import json
import logging
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError
from starlette.testclient import TestClient

from scripts.openrouter_nothink_proxy import (
    create_app,
    extract_usage_record,
    rewrite_chat_payload,
)
from src.config import (
    CandidateProfile,
    DiversityInfo,
    JobPosting,
    JobStatus,
    PCD_TYPES,
    Settings,
    SourcePlatform,
    utcnow,
)
from src.db import JobRepository, record_usage_best_effort
from src.llm.jev_client import JevClient
from src.resume.matcher_bridge import ResumeMatcherBridge


def _minimal_profile_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": 2,
        "personal": {
            "full_name": "Ana Silva",
            "email": "ana@example.com",
            "phone": "+5511999999999",
            "city": "São Paulo",
            "state": "SP",
            "country": "Brasil",
            "zip_code": "01000-000",
        },
        "links": {"github": "https://github.com/ana"},
        "tech_stack": {
            "primary_role": "Backend Engineer",
            "seniority": "mid",
            "total_years_of_experience": 3.0,
            "skills": [],
        },
        "salary": {"currency": "BRL", "period": "monthly", "contract_types": ["CLT"]},
        "location": {"current_location": "São Paulo, SP, Brasil", "work_models": ["remote"]},
    }
    payload.update(overrides)
    return payload


def _sample_settings(tmp_path: Path, **overrides: Any) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, Any] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-secret-0000",
        "BROWSER_AGENT_MODEL": "google/gemini-3.1-pro-preview",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": data_dir / "perfil.json",
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": data_dir / "resumes",
    }
    defaults.update(overrides)
    return Settings(**defaults)


class TestDiversitySchema(unittest.TestCase):
    def test_legacy_profile_without_diversity_defaults_cleanly(self) -> None:
        profile = CandidateProfile.model_validate(_minimal_profile_payload())
        self.assertIsInstance(profile.diversity, DiversityInfo)
        self.assertFalse(profile.diversity.is_pcd)
        self.assertEqual(profile.diversity.pcd_types, [])
        self.assertIsNone(profile.diversity.pcd_has_medical_report)
        self.assertIsNone(profile.diversity.biological_sex)
        self.assertIsNone(profile.diversity.gender_identity)
        self.assertIsNone(profile.diversity.sexual_orientation)
        self.assertIsNone(profile.diversity.race_ethnicity)

        profile_null = CandidateProfile.model_validate(
            _minimal_profile_payload(diversity=None)
        )
        self.assertFalse(profile_null.diversity.is_pcd)

    def test_diversity_normalization_and_validation(self) -> None:
        self.assertIn("reabilitado_inss", PCD_TYPES)
        profile = CandidateProfile.model_validate(
            _minimal_profile_payload(
                diversity={
                    "is_pcd": True,
                    "pcd_types": [" Fisica ", "TEA", "fisica", ""],
                    "pcd_has_medical_report": True,
                    "biological_sex": " Feminino ",
                    "gender_identity": "mulher_cis",
                    "sexual_orientation": "   ",
                    "race_ethnicity": "parda",
                }
            )
        )
        div = profile.diversity
        self.assertTrue(div.is_pcd)
        self.assertEqual(div.pcd_types, ["fisica", "tea"])
        self.assertTrue(div.pcd_has_medical_report)
        self.assertEqual(div.biological_sex, "feminino")
        self.assertEqual(div.gender_identity, "mulher_cis")
        self.assertIsNone(div.sexual_orientation)
        self.assertEqual(div.race_ethnicity, "parda")

        with self.assertRaises(ValidationError):
            DiversityInfo(biological_sex="invalido")  # type: ignore[arg-type]

        with self.assertRaises(ValidationError):
            DiversityInfo(unknown_field="x")  # type: ignore[call-arg]

    def test_phase0_operational_preferences_and_familiar_concepts(self) -> None:
        legacy = CandidateProfile.model_validate(_minimal_profile_payload())
        self.assertEqual(legacy.tech_stack.familiar_concepts, [])
        self.assertIs(legacy.location.willing_to_travel, False)
        self.assertIs(legacy.location.require_explicit_work_model_for_remote, False)
        self.assertIsNone(legacy.salary.max_salary_multiplier_hitl)

        enriched_payload = _minimal_profile_payload()
        enriched_payload["tech_stack"]["familiar_concepts"] = [
            "AWS Lambda",
            "API Gateway",
            "Terraform",
        ]
        enriched_payload["location"]["willing_to_travel"] = "occasional"
        enriched_payload["location"]["require_explicit_work_model_for_remote"] = True
        enriched_payload["salary"]["max_salary_multiplier_hitl"] = 2.5

        enriched = CandidateProfile.model_validate(enriched_payload)
        self.assertEqual(
            enriched.tech_stack.familiar_concepts,
            ["AWS Lambda", "API Gateway", "Terraform"],
        )
        self.assertEqual(enriched.location.willing_to_travel, "occasional")
        self.assertTrue(enriched.location.require_explicit_work_model_for_remote)
        self.assertEqual(enriched.salary.max_salary_multiplier_hitl, 2.5)

        bad_multiplier = _minimal_profile_payload()
        bad_multiplier["salary"]["max_salary_multiplier_hitl"] = 1.0
        with self.assertRaises(ValidationError):
            CandidateProfile.model_validate(bad_multiplier)

    def test_personal_cpf_and_national_id_validation(self) -> None:
        legacy = CandidateProfile.model_validate(_minimal_profile_payload())
        self.assertIsNone(legacy.personal.cpf)
        self.assertIsNone(legacy.personal.national_id)

        with_ids = _minimal_profile_payload()
        with_ids["personal"]["cpf"] = "12345678900"
        with_ids["personal"]["national_id"] = "  RG 1234567 SSP/SE  "
        parsed = CandidateProfile.model_validate(with_ids)
        self.assertEqual(parsed.personal.cpf, "123.456.789-00")
        self.assertEqual(parsed.personal.national_id, "RG 1234567 SSP/SE")

        # Suporte a CPF alfanumérico (11 caracteres [A-Z0-9])
        alnum_cpf = _minimal_profile_payload()
        alnum_cpf["personal"]["cpf"] = "12a.456.b89-00"
        parsed_alnum = CandidateProfile.model_validate(alnum_cpf)
        self.assertEqual(parsed_alnum.personal.cpf, "12A.456.B89-00")

        blank_ids = _minimal_profile_payload()
        blank_ids["personal"]["cpf"] = "   "
        blank_ids["personal"]["national_id"] = ""
        parsed_blank = CandidateProfile.model_validate(blank_ids)
        self.assertIsNone(parsed_blank.personal.cpf)
        self.assertIsNone(parsed_blank.personal.national_id)

        bad_cpf = _minimal_profile_payload()
        bad_cpf["personal"]["cpf"] = "12345"
        with self.assertRaises(ValidationError):
            CandidateProfile.model_validate(bad_cpf)

        invalid_chars_cpf = _minimal_profile_payload()
        invalid_chars_cpf["personal"]["cpf"] = "123@456#789-00"
        with self.assertRaises(ValidationError):
            CandidateProfile.model_validate(invalid_chars_cpf)


class TestJobDatesAndMigration(unittest.TestCase):
    def test_legacy_db_migration_adds_date_columns_and_preserves_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            job = JobPosting(
                canonical_url="https://example.com/jobs/legacy-1",
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev Python Pleno",
                company="Acme",
            )
            now_iso = utcnow().isoformat()
            # Cria tabela jobs no schema anterior (sem posted_at, posted_at_source, expires_at).
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE jobs (
                    id                   TEXT PRIMARY KEY CHECK (length(id) = 64),
                    canonical_url        TEXT NOT NULL UNIQUE,
                    source_platform      TEXT NOT NULL,
                    title                TEXT,
                    company              TEXT,
                    raw_jd               TEXT,
                    status               TEXT NOT NULL DEFAULT 'NEW' CHECK (status IN (
                        'NEW','EXPIRED','JD_FETCHED','TRIAGED_IN','TRIAGED_OUT',
                        'CV_READY','HITL_PENDING','APPLIED','ERROR'
                    )),
                    match_score          REAL,
                    ats_score            REAL,
                    ats_details          TEXT,
                    missing_requirements TEXT,
                    triage_reasoning     TEXT,
                    pdf_path             TEXT,
                    hitl_reason          TEXT,
                    hitl_url             TEXT,
                    applied_at           TEXT,
                    last_error           TEXT,
                    created_at           TEXT NOT NULL,
                    updated_at           TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO jobs (
                    id, canonical_url, source_platform, title, company, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id,
                    job.canonical_url,
                    str(job.source_platform),
                    job.title,
                    job.company,
                    JobStatus.NEW.value,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()
            conn.close()

            with JobRepository(db_path) as repo:
                cols = {
                    row["name"]
                    for row in repo.conn.execute("PRAGMA table_info(jobs)").fetchall()
                }
                self.assertTrue({"posted_at", "posted_at_source", "expires_at"}.issubset(cols))
                loaded = repo.get_job(job.id)
                self.assertIsNotNone(loaded)
                assert loaded is not None
                self.assertEqual(loaded.title, "Dev Python Pleno")
                self.assertIsNone(loaded.posted_at)
                self.assertIsNone(loaded.posted_at_source)
                self.assertIsNone(loaded.expires_at)

            # Reabrir deve ser idempotente e preservar os dados.
            with JobRepository(db_path) as repo:
                self.assertIsNotNone(repo.get_job(job.id))

    def test_posted_at_source_priority_and_date_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            with JobRepository(db_path) as repo:
                job = JobPosting(
                    canonical_url="https://example.com/jobs/date-priority",
                    source_platform=SourcePlatform.GUPY,
                    title="Backend Engineer",
                    company="Beta",
                    posted_at="2026-12-15",
                    posted_at_source="email_date",
                )
                self.assertTrue(repo.insert_job(job))
                loaded = repo.get_job(job.id)
                assert loaded is not None
                self.assertEqual(loaded.posted_at, "2026-12-15")
                self.assertEqual(loaded.posted_at_source, "email_date")

                # Upgrade de email_date -> dom_relative -> json_ld via save_extracted_jd / update_job_dates.
                self.assertTrue(
                    repo.save_extracted_jd(
                        job.id,
                        raw_jd="Descrição completa da vaga Backend Python " * 5,
                        posted_at="2026-12-14",
                        posted_at_source="dom_relative",
                        expires_at="2027-01-15",
                    )
                )
                after_rel = repo.get_job(job.id)
                assert after_rel is not None
                self.assertEqual(after_rel.posted_at, "2026-12-14")
                self.assertEqual(after_rel.posted_at_source, "dom_relative")
                self.assertEqual(after_rel.expires_at, "2027-01-15")

                self.assertTrue(
                    repo.update_job_dates(
                        job.id,
                        posted_at="2026-12-13T10:00:00Z",
                        posted_at_source="json_ld",
                    )
                )
                after_jsonld = repo.get_job(job.id)
                assert after_jsonld is not None
                self.assertEqual(after_jsonld.posted_at, "2026-12-13T10:00:00Z")
                self.assertEqual(after_jsonld.posted_at_source, "json_ld")

                # Tentativa de downgrade para email_date (via update_job_dates, insert_job duplicado ou upsert_job) NÃO sobrescreve.
                self.assertTrue(
                    repo.update_job_dates(
                        job.id,
                        posted_at="2026-12-19",
                        posted_at_source="email_date",
                    )
                )
                dup_email_job = JobPosting(
                    canonical_url="https://example.com/jobs/date-priority",
                    source_platform=SourcePlatform.GUPY,
                    posted_at="2026-12-20",
                    posted_at_source="email_date",
                )
                self.assertFalse(repo.insert_job(dup_email_job))
                self.assertFalse(repo.upsert_job(dup_email_job))

                final = repo.get_job(job.id)
                assert final is not None
                self.assertEqual(final.posted_at, "2026-12-13T10:00:00Z")
                self.assertEqual(final.posted_at_source, "json_ld")
                self.assertEqual(final.expires_at, "2027-01-15")

                # Vaga inexistente retorna False.
                self.assertFalse(
                    repo.update_job_dates("0" * 64, posted_at="2026-12-10", posted_at_source="json_ld")
                )


class TestLlmUsageCostsAndBackfill(unittest.TestCase):
    def test_record_summary_filters_list_and_session_costs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            now = utcnow()
            today_ts = now.isoformat()
            three_days_ago_ts = (now - timedelta(days=3)).isoformat()
            twenty_days_ago_ts = (now - timedelta(days=20)).isoformat()
            forty_days_ago_ts = (now - timedelta(days=40)).isoformat()

            with JobRepository(db_path) as repo:
                self.assertTrue(
                    repo.record_llm_usage(
                        ts=today_ts,
                        session_id="20261220_010000_triage_1",
                        stage="triage",
                        event_name="triagem Stage 2 LLM resposta",
                        job_id="a" * 64,
                        model="deepseek/deepseek-v3.2",
                        provider="openrouter",
                        input_tokens=1000,
                        output_tokens=200,
                        cached_tokens=100,
                        cost_usd=0.01,
                        latency_ms=420.5,
                        source_key="evt:1",
                    )
                )
                # Mesmo source_key deve ser ignorado (idempotente).
                self.assertFalse(
                    repo.record_llm_usage(
                        ts=today_ts,
                        session_id="20261220_010000_triage_1",
                        stage="triage",
                        event_name="triagem Stage 2 LLM resposta",
                        cost_usd=99.0,
                        source_key="evt:1",
                    )
                )
                self.assertTrue(
                    repo.record_llm_usage(
                        ts=three_days_ago_ts,
                        session_id="20261217_010000_build-cv_2",
                        stage="build-cv",
                        event_name="Resume-Matcher LLM custo",
                        job_id="b" * 64,
                        model="deepseek/deepseek-v3.2",
                        input_tokens=2000,
                        output_tokens=800,
                        cost_usd=0.02,
                        source_key="evt:2",
                    )
                )
                self.assertTrue(
                    repo.record_llm_usage(
                        ts=twenty_days_ago_ts,
                        session_id="20261201_010000_apply_3",
                        stage="apply",
                        event_name="apply: resumo da execução do agente",
                        job_id="c" * 64,
                        model="google/gemini-3.1-pro-preview",
                        input_tokens=5000,
                        output_tokens=1000,
                        cost_usd=0.05,
                        source_key="evt:3",
                    )
                )
                self.assertTrue(
                    repo.record_llm_usage(
                        ts=forty_days_ago_ts,
                        session_id="20261110_010000_triage_4",
                        stage="triage",
                        event_name="jev decision response",
                        model="~typesafe/jev-latest",
                        input_tokens=300,
                        output_tokens=10,
                        cost_usd=0.001,
                        source_key="evt:4",
                    )
                )

                summary = repo.get_costs_summary(group_by="day")
                self.assertAlmostEqual(summary["total_usd"], 0.081, places=6)
                self.assertAlmostEqual(summary["today_usd"], 0.01, places=6)
                self.assertAlmostEqual(summary["week_usd"], 0.03, places=6)
                self.assertAlmostEqual(summary["month_usd"], 0.08, places=6)
                self.assertEqual(summary["total_calls"], 4)
                self.assertEqual(summary["total_input_tokens"], 8300)
                self.assertEqual(summary["total_output_tokens"], 2010)
                self.assertEqual(
                    summary["available_models"],
                    ["deepseek/deepseek-v3.2", "google/gemini-3.1-pro-preview", "~typesafe/jev-latest"],
                )
                self.assertEqual(summary["available_stages"], ["apply", "build-cv", "triage"])
                self.assertEqual(summary["by_stage"][0]["stage"], "apply")
                self.assertEqual(summary["by_model"][0]["model"], "google/gemini-3.1-pro-preview")
                self.assertGreaterEqual(len(summary["series"]), 1)

                week_summary = repo.get_costs_summary(group_by="week")
                self.assertTrue(all("-W" in pt["bucket"] for pt in week_summary["series"]))
                month_summary = repo.get_costs_summary(group_by="month")
                self.assertTrue(all(len(pt["bucket"]) == 7 for pt in month_summary["series"]))

                filtered = repo.get_costs_summary(
                    date_from=(now - timedelta(days=5)).date().isoformat(),
                    date_to=now.date().isoformat(),
                    model="deepseek/deepseek-v3.2",
                    stage="build-cv",
                )
                self.assertAlmostEqual(filtered["total_usd"], 0.02, places=6)
                self.assertEqual(filtered["total_calls"], 1)

                listed = repo.list_llm_usage_events(stage="triage", limit=1, offset=0)
                self.assertEqual(listed["total"], 2)
                self.assertEqual(len(listed["items"]), 1)
                self.assertEqual(listed["items"][0]["source_key"], "evt:1")

                self.assertAlmostEqual(
                    repo.get_session_cost("20261220_010000_triage_1"), 0.01, places=6
                )
                self.assertEqual(repo.get_session_cost("missing-session"), 0.0)
                batch = repo.get_sessions_costs(
                    ["20261220_010000_triage_1", "20261201_010000_apply_3", "missing"]
                )
                self.assertEqual(
                    batch,
                    {
                        "20261220_010000_triage_1": 0.01,
                        "20261201_010000_apply_3": 0.05,
                        "missing": 0.0,
                    },
                )

    def test_backfill_from_sessions_is_idempotent_and_deduplicates_live_and_steps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "jobs.db"
            sessions_dir = tmp_path / "sessions"

            # 1) Sessão triage com Jev (já gravado ao vivo!) + Stage 2 LLM.
            s1 = sessions_dir / "20261219_100000_triage_101"
            s1.mkdir(parents=True)
            (s1 / "session.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "ts": "2026-12-19T10:00:01+00:00",
                                "event": "jev decision response",
                                "response_id": "dec-live-1",
                                "model": "typesafe/jev-1.14",
                                "provider": "Typesafe",
                                "latency_ms": 85.2,
                                "usage": {"prompt_tokens": 200, "completion_tokens": 5, "cost": 0.0004},
                                "cost_usd": 0.0004,
                            }
                        ),
                        json.dumps(
                            {
                                "ts": "2026-12-19T10:00:05+00:00",
                                "event": "triagem Stage 2 LLM resposta",
                                "job_id": "1" * 64,
                                "model": "meta-llama/llama-3.3-70b-instruct",
                                "latency_ms": 950.0,
                                "usage": {"prompt_tokens": 1200, "completion_tokens": 180, "cost": 0.0025},
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # 2) Sessão apply com eventos por passo + resumo (não deve duplicar o job!).
            s2 = sessions_dir / "20261219_110000_apply_202"
            s2.mkdir(parents=True)
            (s2 / "session.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "ts": "2026-12-19T11:00:10+00:00",
                                "event": "apply: custo passo",
                                "job_id": "2" * 64,
                                "model": "google/gemini-3.1-pro-preview",
                                "cost_usd": 0.012,
                                "usage": {"input_tokens": 1500, "output_tokens": 300},
                            }
                        ),
                        json.dumps(
                            {
                                "ts": "2026-12-19T11:00:25+00:00",
                                "event": "apply: custo passo",
                                "job_id": "2" * 64,
                                "model": "google/gemini-3.1-pro-preview",
                                "cost_usd": 0.015,
                                "usage": {"input_tokens": 1600, "output_tokens": 350},
                            }
                        ),
                        json.dumps(
                            {
                                "ts": "2026-12-19T11:00:30+00:00",
                                "event": "apply: resumo da execução do agente",
                                "job_id": "2" * 64,
                                "model": "google/gemini-3.1-pro-preview",
                                "cost_usd": 0.027,
                                "duration_s": 20.0,
                                "usage": {"total_prompt_tokens": 3100, "total_completion_tokens": 650},
                            }
                        ),
                        # Outro job sem passos individuais -> deve usar o resumo!
                        json.dumps(
                            {
                                "ts": "2026-12-19T11:02:00+00:00",
                                "event": "apply: resumo da execução do agente",
                                "job_id": "3" * 64,
                                "model": "google/gemini-3.1-pro-preview",
                                "cost_usd": 0.031,
                                "duration_s": 14.5,
                                "usage": {"total_prompt_tokens": 4000, "total_completion_tokens": 700},
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            # 3) Sessão build-cv com evento de custo do Resume-Matcher proxy.
            s3 = sessions_dir / "20261219_120000_build-cv_303"
            s3.mkdir(parents=True)
            (s3 / "session.jsonl").write_text(
                json.dumps(
                    {
                        "ts": "2026-12-19T12:00:12+00:00",
                        "event": "Resume-Matcher LLM custo",
                        "job_id": "4" * 64,
                        "model": "deepseek/deepseek-v3.2",
                        "cost_usd": 0.008,
                        "generation_id": "gen-rm-99",
                        "usage": {"prompt_tokens": 2200, "completion_tokens": 900, "cost": 0.008},
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            with JobRepository(db_path) as repo:
                # Pré-registra evento Jev como gravado ao vivo.
                repo.record_llm_usage(
                    ts="2026-12-19T10:00:01+00:00",
                    session_id="20261219_100000_triage_101",
                    stage="triage",
                    event_name="jev decision response",
                    model="typesafe/jev-1.14",
                    cost_usd=0.0004,
                    source_key="jev:dec-live-1",
                )

                first = repo.backfill_llm_usage_from_sessions(sessions_dir)
                self.assertEqual(first["sessions_scanned"], 3)
                # 1 jev (skipped live) + 1 stage2 + 2 apply steps + 1 apply summary + 1 build-cv = 6 found, 5 inserted, 1 skipped
                self.assertEqual(first["events_found"], 6)
                self.assertEqual(first["inserted"], 5)
                self.assertEqual(first["skipped"], 1)

                # Segunda execução é 100% idempotente.
                second = repo.backfill_llm_usage_from_sessions(sessions_dir)
                self.assertEqual(second["inserted"], 0)
                self.assertEqual(second["skipped"], 6)

                summary = repo.get_costs_summary()
                expected_total = 0.0004 + 0.0025 + 0.012 + 0.015 + 0.031 + 0.008
                self.assertAlmostEqual(summary["total_usd"], expected_total, places=6)
                self.assertEqual(summary["total_calls"], 6)

    def test_record_usage_best_effort_persists_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "best_effort.db"
            ok = record_usage_best_effort(
                db_path,
                stage="triage",
                event_name="jev decision response",
                model="typesafe/jev-latest",
                input_tokens=120,
                output_tokens=4,
                cost_usd=0.0002,
                source_key="jev:be-1",
            )
            self.assertTrue(ok)
            self.assertFalse(
                record_usage_best_effort(
                    db_path,
                    stage="triage",
                    event_name="jev decision response",
                    cost_usd=0.0002,
                    source_key="jev:be-1",
                )
            )
            with JobRepository(db_path) as repo:
                self.assertAlmostEqual(repo.get_costs_summary()["total_usd"], 0.0002, places=6)


class TestJevCostTracking(unittest.IsolatedAsyncioTestCase):
    async def test_jev_client_logs_cost_usd_and_records_to_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            with JobRepository(cfg.DB_PATH):
                pass  # cria jobs.db

            async def handler(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "id": "dec-cost-42",
                        "model": "typesafe/jev-1.14",
                        "provider": "Typesafe",
                        "answers": {"ok": {"type": "noul", "noul": 0.91}},
                        "usage": {
                            "prompt_tokens": 350,
                            "completion_tokens": 6,
                            "cost": 0.00045,
                        },
                    },
                )

            records: list[logging.LogRecord] = []

            class _Capture(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    records.append(record)

            jev_logger = logging.getLogger("src.llm.jev_client")
            prev_level = jev_logger.level
            capture = _Capture()
            jev_logger.addHandler(capture)
            jev_logger.setLevel(logging.DEBUG)
            try:
                async with JevClient(
                    cfg,
                    transport=httpx.MockTransport(handler),
                    stage="triage",
                ) as client:
                    await client.decide(
                        "Vaga Backend Python",
                        {"ok": {"type": "noul", "instructions": "Compatível?"}},
                        job_id="f" * 64,
                    )
            finally:
                jev_logger.removeHandler(capture)
                jev_logger.setLevel(prev_level)

            resp_logs = [r for r in records if r.getMessage() == "jev decision response"]
            self.assertEqual(len(resp_logs), 1)
            self.assertAlmostEqual(getattr(resp_logs[0], "cost_usd"), 0.00045, places=6)

            with JobRepository(cfg.DB_PATH) as repo:
                events = repo.list_llm_usage_events()
                self.assertEqual(events["total"], 1)
                item = events["items"][0]
                self.assertEqual(item["stage"], "triage")
                self.assertEqual(item["job_id"], "f" * 64)
                self.assertEqual(item["source_key"], "jev:dec-cost-42")
                self.assertAlmostEqual(item["cost_usd"], 0.00045, places=6)
                self.assertEqual(item["input_tokens"], 350)
                self.assertEqual(item["output_tokens"], 6)


class TestOpenRouterProxyAndBridgeUsageCapture(unittest.IsolatedAsyncioTestCase):
    def test_proxy_injects_usage_include_and_writes_usage_log_and_recent_endpoint(self) -> None:
        rewritten, _ = rewrite_chat_payload(
            {"model": "deepseek/deepseek-v3.2", "messages": [{"role": "user", "content": "oi"}]}
        )
        self.assertEqual(rewritten["usage"], {"include": True})

        explicit_false, _ = rewrite_chat_payload(
            {
                "model": "deepseek/deepseek-v3.2",
                "usage": {"include": False},
                "messages": [{"role": "user", "content": "oi"}],
            }
        )
        self.assertEqual(explicit_false["usage"], {"include": False})

        with tempfile.TemporaryDirectory() as tmp:
            usage_log = Path(tmp) / "openrouter_proxy_usage.jsonl"
            captured_bodies: list[dict[str, Any]] = []

            def handler(request: httpx.Request) -> httpx.Response:
                captured_bodies.append(json.loads(request.content))
                return httpx.Response(
                    200,
                    json={
                        "id": "gen-or-777",
                        "model": "deepseek/deepseek-v3.2",
                        "provider": "DeepSeek",
                        "choices": [{"message": {"content": "{}"}}],
                        "usage": {
                            "prompt_tokens": 1800,
                            "completion_tokens": 620,
                            "total_tokens": 2420,
                            "prompt_tokens_details": {"cached_tokens": 400},
                            "cost": 0.00314,
                        },
                    },
                )

            app = create_app(
                upstream_base="https://openrouter.ai/api/v1",
                reasoning_mode="enabled_false",
                transport=httpx.MockTransport(handler),
                usage_log_path=usage_log,
            )
            with TestClient(app) as client:
                resp = client.post(
                    "/api/v1/chat/completions",
                    json={
                        "model": "deepseek/deepseek-v3.2",
                        "messages": [{"role": "user", "content": "adapte o cv"}],
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(captured_bodies[0]["usage"], {"include": True})

                recent = client.get("/usage/recent")
                self.assertEqual(recent.status_code, 200)
                items = recent.json()["items"]
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["generation_id"], "gen-or-777")
                self.assertAlmostEqual(items[0]["cost_usd"], 0.00314, places=6)
                self.assertEqual(items[0]["cached_tokens"], 400)

            self.assertTrue(usage_log.is_file())
            lines = [json.loads(line) for line in usage_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["generation_id"], "gen-or-777")
            self.assertEqual(lines[0]["prompt_tokens"], 1800)
            self.assertEqual(lines[0]["completion_tokens"], 620)
            self.assertAlmostEqual(lines[0]["cost_usd"], 0.00314, places=6)

        self.assertIsNone(extract_usage_record(b"not-json"))

    async def test_matcher_bridge_captures_proxy_usage_into_db_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            usage_log = cfg.DATA_DIR / "openrouter_proxy_usage.jsonl"

            # Linha pré-existente de uma execução anterior (NÃO deve ser atribuída à nova vaga).
            usage_log.write_text(
                json.dumps(
                    {
                        "ts": "2026-12-18T10:00:00+00:00",
                        "generation_id": "gen-old-0",
                        "model": "deepseek/deepseek-v3.2",
                        "prompt_tokens": 100,
                        "completion_tokens": 50,
                        "cost_usd": 0.001,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            job = JobPosting(
                canonical_url="https://example.com/jobs/rm-cost-1",
                source_platform=SourcePlatform.LINKEDIN,
                title="Desenvolvedor Python Pleno",
                company="Gamma",
                raw_jd="Requisitos: Python, FastAPI, PostgreSQL, Docker, AWS. " * 10,
                status=JobStatus.TRIAGED_IN,
            )

            def rm_handler(request: httpx.Request) -> httpx.Response:
                path = request.url.path
                if path == "/api/v1/jobs/upload":
                    return httpx.Response(200, json={"job_id": ["rm-job-1"]})
                if path == "/api/v1/resumes/improve":
                    # Simula o proxy gravando uso durante o improve.
                    with usage_log.open("a", encoding="utf-8") as fh:
                        fh.write(
                            json.dumps(
                                {
                                    "ts": "2026-12-20T01:15:00+00:00",
                                    "generation_id": "gen-rm-tailor-1",
                                    "model": "deepseek/deepseek-v3.2",
                                    "provider": "DeepSeek",
                                    "prompt_tokens": 2500,
                                    "completion_tokens": 1100,
                                    "cached_tokens": 500,
                                    "cost_usd": 0.0042,
                                    "latency_ms": 1850.0,
                                    "usage": {
                                        "prompt_tokens": 2500,
                                        "completion_tokens": 1100,
                                        "cost": 0.0042,
                                    },
                                }
                            )
                            + "\n"
                        )
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "resume_id": "rm-tailored-1",
                                "resume_preview": {"personalInfo": {"name": "Ana", "title": "Desenvolvedor Python Pleno"}},
                                "ats_score": {"overall_score": 88.0},
                            }
                        },
                    )
                if path == "/api/v1/resumes":
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "processed_resume": {
                                    "personalInfo": {"name": "Ana", "title": "Desenvolvedor Python Pleno"}
                                }
                            }
                        },
                    )
                if path == "/api/v1/resumes/rm-tailored-1/pdf":
                    return httpx.Response(200, content=b"%PDF-1.4\n%fake-pdf\n")
                return httpx.Response(404)

            http_client = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(rm_handler),
            )
            bridge = ResumeMatcherBridge(cfg, http_client=http_client)
            captured_logs: list[logging.LogRecord] = []

            class _Capture(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    captured_logs.append(record)

            mb_logger = logging.getLogger("src.resume.matcher_bridge")
            capture = _Capture()
            mb_logger.addHandler(capture)
            try:
                with JobRepository(cfg.DB_PATH) as repo:
                    repo.insert_job(job)
                    result = await bridge.build_tailored_resume(
                        job,
                        master_resume_id="master-pt",
                        lang="pt",
                        repository=repo,
                    )
                    self.assertEqual(len(result.llm_usage), 1)
                    self.assertEqual(result.llm_usage[0]["generation_id"], "gen-rm-tailor-1")

                    events = repo.list_llm_usage_events(stage="build-cv")
                    self.assertEqual(events["total"], 1)
                    ev = events["items"][0]
                    self.assertEqual(ev["event_name"], "Resume-Matcher LLM custo")
                    self.assertEqual(ev["job_id"], job.id)
                    self.assertEqual(ev["model"], "deepseek/deepseek-v3.2")
                    self.assertEqual(ev["source_key"], "proxy:gen-rm-tailor-1")
                    self.assertAlmostEqual(ev["cost_usd"], 0.0042, places=6)
                    self.assertEqual(ev["input_tokens"], 2500)
                    self.assertEqual(ev["output_tokens"], 1100)
                    self.assertEqual(ev["cached_tokens"], 500)
            finally:
                mb_logger.removeHandler(capture)
                await bridge.aclose()
                await http_client.aclose()

            cost_logs = [r for r in captured_logs if r.getMessage() == "Resume-Matcher LLM custo"]
            self.assertEqual(len(cost_logs), 1)
            self.assertAlmostEqual(getattr(cost_logs[0], "cost_usd"), 0.0042, places=6)

    async def test_ensure_llm_configured_uses_post_for_api_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp), RESUMEMATCHER_MODEL="deepseek/deepseek-chat-v3-0324")
            calls: list[tuple[str, str, Any]] = []

            def rm_handler(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content.decode("utf-8")) if request.content else None
                calls.append((request.method, request.url.path, body))
                if request.url.path == "/api/v1/status":
                    return httpx.Response(200, json={"llm_configured": False, "agent_mode": False})
                if request.url.path == "/api/v1/config/api-keys":
                    if request.method != "POST":
                        return httpx.Response(405, json={"detail": "Method Not Allowed"})
                    return httpx.Response(200, json={"updated": ["openrouter"]})
                if request.url.path == "/api/v1/config/llm-api-key" and request.method == "PUT":
                    return httpx.Response(200, json={"status": "ok"})
                if request.url.path == "/api/v1/config/features":
                    return httpx.Response(200, json={"enable_interview_prep": False})
                if request.url.path == "/api/v1/config/prompts":
                    return httpx.Response(200, json={"default_prompt_id": "nudge"})
                return httpx.Response(404)

            http_client = httpx.AsyncClient(
                base_url="http://127.0.0.1:8000",
                transport=httpx.MockTransport(rm_handler),
            )
            bridge = ResumeMatcherBridge(cfg, http_client=http_client)
            try:
                await bridge.ensure_llm_configured()
            finally:
                await bridge.aclose()
                await http_client.aclose()

            api_key_calls = [(m, p, b) for m, p, b in calls if p == "/api/v1/config/api-keys"]
            self.assertEqual(len(api_key_calls), 1)
            self.assertEqual(api_key_calls[0][0], "POST")
            self.assertEqual(api_key_calls[0][2], {"openrouter": "sk-or-test-secret-0000"})


if __name__ == "__main__":
    unittest.main()
