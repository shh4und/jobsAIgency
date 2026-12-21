"""Testes unitários da triagem paralela em 2 estágios (Frente C.1: Jev + TRIAGE_MODEL + CLI)."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from main import (
    _cmd_pipeline,
    _cmd_triage,
    _print_apply_summary,
    _print_triage_summary,
    build_parser,
)
from src.agent.applicator import ApplicationReport
from src.config import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    Settings,
    SourcePlatform,
)
from src.db import JobRepository
from src.llm.jev_client import JevClient
from src.triage.classifier import (
    JobTriageClassifier,
    TriageReport,
    _build_jev_triage_state,
    triage_fetched_jobs,
)


def _make_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "target_seniority": ["Junior", "Pleno", "Mid-Level"],
            "personal": {
                "full_name": "Alex Dev",
                "email": "alex.secret@example.com",
                "phone": "+5511999998888",
                "city": "São Paulo",
                "state": "SP",
                "country": "Brasil",
                "zip_code": "01001-000",
            },
            "links": {
                "github": "https://github.com/alexdev",
                "linkedin": "https://linkedin.com/in/alexdev",
            },
            "tech_stack": {
                "primary_role": "Backend Software Engineer",
                "seniority": "mid",
                "total_years_of_experience": 3,
                "skills": [
                    {"name": "Python", "years_of_experience": 3, "level": "advanced"},
                    {"name": "FastAPI", "years_of_experience": 2, "level": "intermediate"},
                    {"name": "PostgreSQL", "years_of_experience": 3, "level": "intermediate"},
                ],
            },
            "languages": [
                {"language": "Português", "proficiency": "native"},
                {"language": "Inglês", "proficiency": "advanced"},
            ],
            "salary": {"currency": "BRL", "period": "monthly", "minimum": 6000, "target": 9000},
            "location": {
                "current_location": "São Paulo, SP, Brasil",
                "work_models": ["remote", "hybrid"],
                "willing_to_relocate": False,
            },
            "summary": "Desenvolvedor Backend Python com 3 anos de experiência em APIs REST.",
            "strict_constraints": {
                "never_claim_skills": ["COBOL", "SAP ABAP"],
            },
        }
    )


def _make_settings(tmp_dir: Path, **overrides: object) -> Settings:
    base = Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-test-key",
        BROWSER_AGENT_MODEL="test/browser-model",
        CHROMIUM_USER_DATA_DIR=tmp_dir / "chrome",
        DATA_DIR=tmp_dir,
        DB_PATH=tmp_dir / "jobs.db",
        PROFILE_PATH=tmp_dir / "perfil.json",
        BASE_CV_PATH=tmp_dir / "base_cv.md",
        TRIAGE_MIN_JD_CHARS_HITL=0,
        RESUMES_DIR=tmp_dir / "resumes",
    )
    if overrides:
        return base.model_copy(update=overrides)
    return base


class _FakeJevClient:
    """Fake compatível com o contrato real do JevClient (score/noul/aclose)."""

    def __init__(
        self,
        outcomes: dict[str, object],
        *,
        delay_s: float = 0.0,
    ) -> None:
        self._outcomes = outcomes
        self._delay_s = delay_s
        self.calls: list[dict[str, object]] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.closed = False

    async def score(
        self,
        state: object,
        query: str,
        image_b64: str | None = None,
        *,
        criteria: object = None,
        question_id: str = "decision",
    ) -> object:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            state_str = str(state)
            self.calls.append(
                {"state": state_str, "query": query, "criteria": criteria, "question_id": question_id}
            )
            for key, outcome in self._outcomes.items():
                if key in state_str:
                    if isinstance(outcome, BaseException):
                        raise outcome
                    return outcome
            return SimpleNamespace(score=0.8, confidence=0.9)
        finally:
            self.in_flight -= 1

    async def aclose(self) -> None:
        self.closed = True


class _FakeStage2OpenAI:
    """Fake AsyncOpenAI para controlar respostas e medir concorrência do Estágio 2."""

    def __init__(
        self,
        responses_by_token: dict[str, dict[str, object]],
        *,
        delay_s: float = 0.0,
    ) -> None:
        self._responses = responses_by_token
        self._delay_s = delay_s
        self.called_prompts: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.closed = False
        outer = self

        class _Completions:
            async def create(self, **kwargs: object) -> object:
                outer.in_flight += 1
                outer.max_in_flight = max(outer.max_in_flight, outer.in_flight)
                try:
                    if outer._delay_s > 0:
                        await asyncio.sleep(outer._delay_s)
                    messages = kwargs["messages"]
                    user_msg = str(messages[1]["content"])  # type: ignore[index]
                    outer.called_prompts.append(user_msg)
                    for token, payload in outer._responses.items():
                        if token in user_msg:
                            if isinstance(payload, BaseException):
                                raise payload
                            content = json.dumps(payload, ensure_ascii=False)
                            msg = SimpleNamespace(content=content)
                            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
                    raise AssertionError(f"Prompt inesperado no Stage 2 mock: {user_msg[:180]}")
                finally:
                    outer.in_flight -= 1

        self.chat = SimpleNamespace(completions=_Completions())

    async def close(self) -> None:
        self.closed = True


def _insert_fetched_job(
    repo: JobRepository,
    slug: str,
    *,
    title: str,
    company: str = "Acme Tech",
    raw_jd: str,
) -> JobPosting:
    job = JobPosting(
        canonical_url=f"https://www.linkedin.com/jobs/view/{slug}",
        source_platform=SourcePlatform.LINKEDIN,
    )
    repo.insert_job(job)
    repo.save_extracted_jd(job.id, raw_jd=raw_jd, title=title, company=company)
    return repo.get_job(job.id) or job


class TestTwoStageTriageWithJev(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.profile = _make_profile()

    async def test_prefilter_rejects_obvious_mismatch_and_fails_open_on_error_and_borderline(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _make_settings(
                tmp_path,
                JEV_ENABLED=True,
                JEV_TRIAGE_MODE="pre_filter",
                JEV_PREFILTER_MIN_SCORE=0.35,
                JEV_CONCURRENCY=4,
                TRIAGE_CONCURRENCY=2,
            )
            jev = _FakeJevClient(
                {
                    "token_jev_reject": SimpleNamespace(score=0.18, confidence=0.91),
                    "token_jev_borderline": SimpleNamespace(score=0.40, confidence=0.55),
                    "token_jev_exact_min": SimpleNamespace(score=0.35, confidence=0.60),
                    "token_jev_error": TimeoutError("Jev timeout"),
                    "token_jev_bad_score": SimpleNamespace(score=None),
                    "token_jev_pass": SimpleNamespace(score=0.90, confidence=0.95),
                }
            )
            openai_client = _FakeStage2OpenAI(
                {
                    "token_jev_borderline": {
                        "title": "Dev Java/Python Pleno",
                        "company": "Borderline SA",
                        "match_score": 72,
                        "decision": "APPROVE",
                        "missing_requirements": ["Kubernetes"],
                        "reasoning": "Aderência suficiente após análise completa.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                    "token_jev_exact_min": {
                        "title": "Dev Python Backend",
                        "company": "Exact SA",
                        "match_score": 52,
                        "decision": "REJECT",
                        "missing_requirements": ["Go"],
                        "reasoning": "Foco principal em Go, Python secundário.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                    "token_jev_error": {
                        "title": "Engenheiro Backend Python",
                        "company": "Resilient Corp",
                        "match_score": 84,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Aprovado após fail-open do Estágio 1.",
                        "required_seniority": "Pleno",
                        "min_years_required": 2,
                    },
                    "token_jev_bad_score": {
                        "title": "Desenvolvedor FastAPI",
                        "company": "Fallback Ltda",
                        "match_score": 78,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Aprovado após score inválido no Estágio 1.",
                        "required_seniority": "Junior",
                        "min_years_required": 2,
                    },
                    "token_jev_pass": {
                        "title": "Backend Python Pleno",
                        "company": "Strong Fit",
                        "match_score": 91,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Match forte com Python/FastAPI.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                }
            )

            with JobRepository(cfg.DB_PATH) as repo:
                j_stage0 = _insert_fetched_job(
                    repo,
                    "1001",
                    title="Desenvolvedor Python Sênior",
                    raw_jd="Python backend Sênior token_stage0 " * 5,
                )
                j_jev_reject = _insert_fetched_job(
                    repo,
                    "1002",
                    title="Desenvolvedor COBOL",
                    raw_jd="Manutenção mainframe COBOL SAP ABAP token_jev_reject " * 5,
                )
                j_borderline = _insert_fetched_job(
                    repo,
                    "1003",
                    title="Dev Backend",
                    raw_jd="Python e microsserviços token_jev_borderline " * 5,
                )
                j_exact = _insert_fetched_job(
                    repo,
                    "1004",
                    title="Dev Backend",
                    raw_jd="Go e Python token_jev_exact_min " * 5,
                )
                j_error = _insert_fetched_job(
                    repo,
                    "1005",
                    title="Engenheiro Backend",
                    raw_jd="Python FastAPI PostgreSQL token_jev_error " * 5,
                )
                j_bad_score = _insert_fetched_job(
                    repo,
                    "1006",
                    title="Dev FastAPI",
                    raw_jd="Python FastAPI token_jev_bad_score " * 5,
                )
                j_pass = _insert_fetched_job(
                    repo,
                    "1007",
                    title="Backend Python Pleno",
                    raw_jd="Python FastAPI PostgreSQL remoto token_jev_pass " * 5,
                )

                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=jev  # type: ignore[arg-type]
                )
                report = await clf.run(repo)

                self.assertEqual(report.jobs_evaluated, 7)
                self.assertEqual(report.jobs_approved, 4)
                self.assertEqual(report.jobs_rejected, 3)
                self.assertEqual(report.jobs_failed, 0)
                self.assertEqual(report.stage0_rejected_rules, 1)
                self.assertEqual(report.auto_rejected_rules, 1)
                self.assertEqual(report.stage1_jev_rejected, 1)
                self.assertEqual(report.stage1_jev_fail_open, 2)
                self.assertEqual(report.stage2_llm_evaluated, 5)

                # Stage 0 não chamou Jev nem Stage 2
                self.assertEqual(len(jev.calls), 6)
                self.assertEqual(len(openai_client.called_prompts), 5)
                self.assertFalse(any("token_stage0" in c["state"] for c in jev.calls))  # type: ignore[operator]
                self.assertFalse(any("token_jev_reject" in p for p in openai_client.called_prompts))

                saved_s0 = repo.get_job(j_stage0.id)
                saved_jev = repo.get_job(j_jev_reject.id)
                saved_border = repo.get_job(j_borderline.id)
                saved_exact = repo.get_job(j_exact.id)
                saved_err = repo.get_job(j_error.id)
                saved_bad = repo.get_job(j_bad_score.id)
                saved_pass = repo.get_job(j_pass.id)

                assert saved_s0 and saved_jev and saved_border and saved_exact and saved_err and saved_bad and saved_pass
                self.assertEqual(saved_s0.status, JobStatus.TRIAGED_OUT)
                self.assertEqual(saved_jev.status, JobStatus.TRIAGED_OUT)
                self.assertTrue((saved_jev.triage_reasoning or "").startswith("[Jev pre-filter]"))
                self.assertLess(saved_jev.match_score or 100.0, 35.0)
                self.assertEqual(saved_border.status, JobStatus.TRIAGED_IN)
                self.assertEqual(saved_exact.status, JobStatus.TRIAGED_OUT)
                self.assertEqual(saved_err.status, JobStatus.TRIAGED_IN)
                self.assertEqual(saved_bad.status, JobStatus.TRIAGED_IN)
                self.assertEqual(saved_pass.status, JobStatus.TRIAGED_IN)

                # Verifica que critérios explícitos do Step 0 foram repassados e PII foi omitida
                self.assertIsNotNone(jev.calls[0]["criteria"])
                self.assertNotIn("alex.secret@example.com", str(jev.calls[0]["state"]))
                self.assertNotIn("+5511999998888", str(jev.calls[0]["state"]))

    async def test_jev_only_mode_skips_stage2_completely_and_marks_error_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(
                Path(tmp),
                JEV_ENABLED=True,
                JEV_TRIAGE_MODE="only",
                JEV_PREFILTER_MIN_SCORE=0.35,
            )
            jev = _FakeJevClient(
                {
                    "token_only_approve": SimpleNamespace(score=0.55, confidence=0.80),
                    "token_only_reject": SimpleNamespace(score=0.20, confidence=0.92),
                    "token_only_error": RuntimeError("OpenRouter 503"),
                }
            )
            openai_client = _FakeStage2OpenAI({})

            with JobRepository(cfg.DB_PATH) as repo:
                j_app = _insert_fetched_job(
                    repo,
                    "2001",
                    title="Dev Python Pleno",
                    raw_jd="Python APIs REST token_only_approve " * 4,
                )
                j_rej = _insert_fetched_job(
                    repo,
                    "2002",
                    title="Dev ERP Legado",
                    raw_jd="SAP ABAP token_only_reject " * 4,
                )
                j_err = _insert_fetched_job(
                    repo,
                    "2003",
                    title="Dev Backend",
                    raw_jd="Python token_only_error " * 4,
                )

                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=jev  # type: ignore[arg-type]
                )
                report = await clf.run(repo)

                self.assertEqual(len(openai_client.called_prompts), 0)
                self.assertEqual(report.stage2_llm_evaluated, 0)
                self.assertEqual(report.jobs_evaluated, 2)
                self.assertEqual(report.jobs_approved, 1)
                self.assertEqual(report.jobs_rejected, 1)
                self.assertEqual(report.stage1_jev_rejected, 1)
                self.assertEqual(report.jobs_failed, 1)

                saved_app = repo.get_job(j_app.id)
                saved_rej = repo.get_job(j_rej.id)
                saved_err = repo.get_job(j_err.id)
                assert saved_app and saved_rej and saved_err
                self.assertEqual(saved_app.status, JobStatus.TRIAGED_IN)
                self.assertEqual(saved_rej.status, JobStatus.TRIAGED_OUT)
                self.assertTrue((saved_rej.triage_reasoning or "").startswith("[Jev pre-filter]"))
                self.assertEqual(saved_err.status, JobStatus.ERROR)
                self.assertIn("triage_jev:", saved_err.last_error or "")

    async def test_post_llm_hard_disqualifiers_still_override_stage2_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(tmp_path := Path(tmp), JEV_ENABLED=True)
            jev = _FakeJevClient({"token_tricky": SimpleNamespace(score=0.80, confidence=0.85)})
            openai_client = _FakeStage2OpenAI(
                {
                    "token_tricky": {
                        "title": "Software Engineer",
                        "company": "BigCorp",
                        "match_score": 93,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Stack idêntica.",
                        "required_seniority": "Senior",
                        "min_years_required": 6,
                    }
                }
            )
            with JobRepository(cfg.DB_PATH) as repo:
                job = _insert_fetched_job(
                    repo,
                    "3001",
                    title="Software Engineer",
                    raw_jd="Python microservices token_tricky " * 5,
                )
                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=jev  # type: ignore[arg-type]
                )
                report = await clf.run(repo)

                self.assertEqual(report.jobs_rejected, 1)
                self.assertEqual(report.auto_rejected_rules, 1)
                self.assertEqual(report.stage0_rejected_rules, 0)
                self.assertEqual(report.stage2_llm_evaluated, 1)
                saved = repo.get_job(job.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.TRIAGED_OUT)
                self.assertLessEqual(saved.match_score or 100.0, 25.0)

    async def test_parallel_concurrency_limits_for_stage1_and_stage2_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(
                Path(tmp),
                JEV_ENABLED=True,
                JEV_CONCURRENCY=3,
                TRIAGE_CONCURRENCY=5,
            )
            jev = _FakeJevClient({}, delay_s=0.04)
            responses = {
                f"token_par_{i}": {
                    "title": f"Dev Python {i}",
                    "company": "Parallel Corp",
                    "match_score": 82,
                    "decision": "APPROVE",
                    "missing_requirements": [],
                    "reasoning": "OK",
                    "required_seniority": "Pleno",
                    "min_years_required": 3,
                }
                for i in range(6)
            }
            openai_client = _FakeStage2OpenAI(responses, delay_s=0.04)

            with JobRepository(cfg.DB_PATH) as repo:
                for i in range(6):
                    _insert_fetched_job(
                        repo,
                        f"400{i}",
                        title=f"Dev Python {i}",
                        raw_jd=f"Python FastAPI token_par_{i} " * 4,
                    )

                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=jev  # type: ignore[arg-type]
                )
                report = await clf.run(repo, concurrency=2)

                self.assertEqual(report.jobs_evaluated, 6)
                self.assertEqual(report.jobs_approved, 6)
                self.assertEqual(report.stage2_llm_evaluated, 6)
                # Estágio 1 deve rodar em paralelo até JEV_CONCURRENCY=3
                self.assertGreater(jev.max_in_flight, 1)
                self.assertLessEqual(jev.max_in_flight, 3)
                # Estágio 2 deve respeitar o override concurrency=2 (mesmo com TRIAGE_CONCURRENCY=5)
                self.assertGreater(openai_client.max_in_flight, 1)
                self.assertLessEqual(openai_client.max_in_flight, 2)

                with self.assertRaises(ValueError):
                    await clf.run(repo, concurrency=0)

    async def test_sqlite_repository_writes_occur_only_on_main_event_loop_thread(self) -> None:
        main_thread_id = threading.get_ident()
        observed_threads: list[tuple[str, int]] = []

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(
                Path(tmp),
                JEV_ENABLED=True,
                JEV_CONCURRENCY=4,
                TRIAGE_CONCURRENCY=3,
            )
            jev = _FakeJevClient(
                {
                    "token_sql_jev_out": SimpleNamespace(score=0.10, confidence=0.95),
                    "token_sql_fail_open": RuntimeError("boom"),
                },
                delay_s=0.02,
            )
            openai_client = _FakeStage2OpenAI(
                {
                    "token_sql_ok_0": {
                        "title": "Python Dev 0",
                        "company": "SQLite Safe",
                        "match_score": 88,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Aderente.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                    "token_sql_fail_open": {
                        "title": "Python Dev FailOpen",
                        "company": "SQLite Safe",
                        "match_score": 75,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "OK após fail-open.",
                        "required_seniority": "Pleno",
                        "min_years_required": 2,
                    },
                    "token_sql_stage2_err": ValueError("Stage 2 simulated error"),
                },
                delay_s=0.02,
            )

            with JobRepository(cfg.DB_PATH) as repo:
                _insert_fetched_job(
                    repo, "5001", title="Dev Python Sênior", raw_jd="token_sql_s0 " * 5
                )
                _insert_fetched_job(
                    repo, "5002", title="Dev Mainframe", raw_jd="token_sql_jev_out " * 5
                )
                _insert_fetched_job(
                    repo, "5003", title="Python Dev 0", raw_jd="token_sql_ok_0 " * 5
                )
                _insert_fetched_job(
                    repo, "5004", title="Python Dev", raw_jd="token_sql_fail_open " * 5
                )
                _insert_fetched_job(
                    repo, "5005", title="Python Dev Err", raw_jd="token_sql_stage2_err " * 5
                )

                orig_save = repo.save_triage_result
                orig_update = repo.update_status
                orig_list = repo.list_by_status

                def spy_save(*args: object, **kwargs: object) -> bool:
                    observed_threads.append(("save_triage_result", threading.get_ident()))
                    return orig_save(*args, **kwargs)  # type: ignore[arg-type]

                def spy_update(*args: object, **kwargs: object) -> bool:
                    observed_threads.append(("update_status", threading.get_ident()))
                    return orig_update(*args, **kwargs)  # type: ignore[arg-type]

                def spy_list(*args: object, **kwargs: object) -> list[JobPosting]:
                    observed_threads.append(("list_by_status", threading.get_ident()))
                    return orig_list(*args, **kwargs)  # type: ignore[arg-type]

                repo.save_triage_result = spy_save  # type: ignore[method-assign]
                repo.update_status = spy_update  # type: ignore[method-assign]
                repo.list_by_status = spy_list  # type: ignore[method-assign]

                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=jev  # type: ignore[arg-type]
                )
                report = await clf.run(repo, concurrency=3)

                self.assertEqual(report.jobs_evaluated, 4)
                self.assertEqual(report.jobs_failed, 1)
                self.assertTrue(observed_threads)
                self.assertTrue(
                    all(tid == main_thread_id for _, tid in observed_threads),
                    f"Chamadas SQLite fora da thread principal: {observed_threads}",
                )

    async def test_duck_typed_noul_fallback_and_jev_disabled_and_aclose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Duck-typed apenas com .noul()
            cfg = _make_settings(Path(tmp), JEV_ENABLED=True, JEV_PREFILTER_MIN_SCORE=0.35)

            class _NoulOnlyJev:
                async def noul(self, state: object, query: str) -> object:
                    return SimpleNamespace(probability=0.12, decision=False)

            openai_client = _FakeStage2OpenAI({})
            with JobRepository(cfg.DB_PATH) as repo:
                j1 = _insert_fetched_job(repo, "6001", title="Dev PHP", raw_jd="PHP legado " * 5)
                clf = JobTriageClassifier(
                    cfg, self.profile, client=openai_client, jev_client=_NoulOnlyJev()  # type: ignore[arg-type]
                )
                rep = await clf.run(repo)
                self.assertEqual(rep.stage1_jev_rejected, 1)
                self.assertEqual(rep.stage2_llm_evaluated, 0)
                saved = repo.get_job(j1.id)
                assert saved is not None
                self.assertEqual(saved.status, JobStatus.TRIAGED_OUT)
                self.assertTrue((saved.triage_reasoning or "").startswith("[Jev pre-filter]"))

            # 2) JEV_ENABLED=False desativa Stage 1 mesmo se jev_client for passado
            cfg_off = _make_settings(Path(tmp), JEV_ENABLED=False)
            jev_unused = _FakeJevClient({"x": SimpleNamespace(score=0.01)})
            openai_client2 = _FakeStage2OpenAI(
                {
                    "token_off": {
                        "title": "Dev Python",
                        "company": "Off Corp",
                        "match_score": 80,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "OK",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    }
                }
            )
            with JobRepository(cfg_off.DB_PATH) as repo:
                _insert_fetched_job(repo, "6002", title="Dev Python", raw_jd="token_off " * 5)
                clf_off = JobTriageClassifier(
                    cfg_off, self.profile, client=openai_client2, jev_client=jev_unused  # type: ignore[arg-type]
                )
                rep_off = await clf_off.run(repo)
                await clf_off.aclose()
                self.assertEqual(len(jev_unused.calls), 0)
                self.assertEqual(rep_off.stage2_llm_evaluated, 1)
                self.assertFalse(jev_unused.closed)

            # 3) JevClient externo não é fechado pelo classificador, mas cliente interno é fechado
            fake_jev_ext = _FakeJevClient({})
            clf_ext = JobTriageClassifier(
                cfg, self.profile, client=openai_client, jev_client=fake_jev_ext  # type: ignore[arg-type]
            )
            await clf_ext.aclose()
            self.assertFalse(fake_jev_ext.closed)

            fake_owned_jev = _FakeJevClient({})
            with patch("src.triage.classifier.JevClient", return_value=fake_owned_jev):
                clf_owned = JobTriageClassifier(cfg, self.profile)
                await clf_owned.aclose()
                self.assertTrue(fake_owned_jev.closed)

    async def test_real_jev_client_with_httpx_mock_transport_end_to_end(self) -> None:
        recorded_payloads: list[dict[str, object]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url, httpx.URL("https://openrouter.ai/api/alpha/decisions"))
            self.assertEqual(request.headers.get("authorization"), "Bearer sk-test-key")
            payload = json.loads(request.content.decode("utf-8"))
            recorded_payloads.append(payload)
            state_str = str(payload["state"])
            if "token_real_err" in state_str:
                return httpx.Response(400, json={"error": {"message": "Bad input", "code": 400}})
            if "token_real_reject" in state_str:
                raw_score = 0.8  # 0.8 / 4.0 = 0.20 < 0.35
            elif "token_real_border" in state_str:
                raw_score = 1.8  # 1.8 / 4.0 = 0.45 >= 0.35 (fail-open para Stage 2)
            else:
                raw_score = 3.6  # 3.6 / 4.0 = 0.90 >= 0.35
            return httpx.Response(
                200,
                json={
                    "id": "dec-1",
                    "model": "typesafe/jev-1.14",
                    "provider": "TypeSafe",
                    "answers": {
                        "decision": {
                            "type": "score",
                            "score": raw_score,
                            "legend": {
                                "0": "Incompatível",
                                "1": "Baixa",
                                "2": "Limítrofe",
                                "3": "Boa",
                                "4": "Excelente",
                            },
                            "probabilities": {"0": 0.1, "1": 0.1, "2": 0.2, "3": 0.3, "4": 0.3},
                            "confidence": 0.86,
                        }
                    },
                },
            )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(
                Path(tmp),
                JEV_ENABLED=True,
                JEV_TRIAGE_MODE="pre_filter",
                JEV_PREFILTER_MIN_SCORE=0.35,
                JEV_CONCURRENCY=3,
                TRIAGE_CONCURRENCY=2,
            )
            jev_client = JevClient(
                cfg,
                transport=httpx.MockTransport(handler),
                max_retries=0,
                retry_base_delay=0.0,
            )
            openai_client = _FakeStage2OpenAI(
                {
                    "token_real_border": {
                        "title": "Dev Backend Python",
                        "company": "Border Corp",
                        "match_score": 70,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Aprovado após análise completa.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                    "token_real_pass": {
                        "title": "Engenheiro Python Pleno",
                        "company": "Pass Corp",
                        "match_score": 90,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Excelente aderência.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    },
                    "token_real_err": {
                        "title": "Dev Python",
                        "company": "Fallback Corp",
                        "match_score": 78,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Stage 2 salvou após HTTP 400 do Jev.",
                        "required_seniority": "Pleno",
                        "min_years_required": 2,
                    },
                }
            )

            try:
                with JobRepository(cfg.DB_PATH) as repo:
                    j_rej = _insert_fetched_job(
                        repo, "9001", title="Dev COBOL", raw_jd="COBOL token_real_reject " * 4
                    )
                    j_border = _insert_fetched_job(
                        repo, "9002", title="Dev Backend", raw_jd="Python token_real_border " * 4
                    )
                    j_pass = _insert_fetched_job(
                        repo, "9003", title="Dev Python", raw_jd="Python FastAPI token_real_pass " * 4
                    )
                    j_err = _insert_fetched_job(
                        repo, "9004", title="Dev Python", raw_jd="Python token_real_err " * 4
                    )

                    clf = JobTriageClassifier(
                        cfg,
                        self.profile,
                        client=openai_client,  # type: ignore[arg-type]
                        jev_client=jev_client,
                    )
                    report = await clf.run(repo, concurrency=2)

                    self.assertEqual(report.jobs_evaluated, 4)
                    self.assertEqual(report.jobs_approved, 3)
                    self.assertEqual(report.jobs_rejected, 1)
                    self.assertEqual(report.stage1_jev_rejected, 1)
                    self.assertEqual(report.stage1_jev_fail_open, 1)
                    self.assertEqual(report.stage2_llm_evaluated, 3)

                    self.assertEqual(len(recorded_payloads), 4)
                    sample_q = recorded_payloads[0]["questions"]["decision"]  # type: ignore[index]
                    self.assertEqual(sample_q["type"], "score")
                    self.assertEqual(len(sample_q["criteria"]), 6)

                    saved_rej = repo.get_job(j_rej.id)
                    saved_border = repo.get_job(j_border.id)
                    saved_pass = repo.get_job(j_pass.id)
                    saved_err = repo.get_job(j_err.id)
                    assert saved_rej and saved_border and saved_pass and saved_err
                    self.assertEqual(saved_rej.status, JobStatus.TRIAGED_OUT)
                    self.assertEqual(saved_rej.match_score, 20.0)
                    self.assertIn("confidence=0.86", saved_rej.triage_reasoning or "")
                    self.assertTrue((saved_rej.triage_reasoning or "").startswith("[Jev pre-filter]"))
                    self.assertEqual(saved_border.status, JobStatus.TRIAGED_IN)
                    self.assertEqual(saved_pass.status, JobStatus.TRIAGED_IN)
                    self.assertEqual(saved_err.status, JobStatus.TRIAGED_IN)
            finally:
                await jev_client.aclose()

    async def test_triage_fetched_jobs_and_classify_job_with_raw_dict_legend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(
                Path(tmp),
                JEV_ENABLED=True,
                JEV_PREFILTER_MIN_SCORE=0.35,
            )

            class _ScoreNoCriteriaJev:
                async def score(self, state: object, query: str) -> object:
                    if "token_dict_reject" in str(state):
                        # Simula resposta crua 0..4 (1.0 / 4.0 = 0.25 < 0.35)
                        return {
                            "type": "score",
                            "score": 1.0,
                            "legend": {"0": "bad", "1": "low", "2": "mid", "3": "good", "4": "great"},
                            "confidence": 0.88,
                        }
                    return {"score": 0.90, "confidence": 0.95}

            openai_client = _FakeStage2OpenAI(
                {
                    "token_dict_pass": {
                        "title": "Dev Python Pleno",
                        "company": "Dict Co",
                        "match_score": 86,
                        "decision": "APPROVE",
                        "missing_requirements": [],
                        "reasoning": "Bom alinhamento.",
                        "required_seniority": "Pleno",
                        "min_years_required": 3,
                    }
                }
            )
            clf = JobTriageClassifier(
                cfg,
                self.profile,
                client=openai_client,  # type: ignore[arg-type]
                jev_client=_ScoreNoCriteriaJev(),
            )
            j_rej = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/8001",
                title="Dev Legado",
                raw_jd="token_dict_reject " * 5,
            )
            res_rej, by_rule = await clf.classify_job(j_rej)
            self.assertFalse(by_rule)
            self.assertEqual(res_rej.decision, "REJECT")
            self.assertEqual(res_rej.match_score, 25.0)
            self.assertTrue(res_rej.reasoning.startswith("[Jev pre-filter]"))

            with JobRepository(cfg.DB_PATH) as repo:
                # Vaga sem raw_jd + vaga aprovada via triage_fetched_jobs
                j_empty = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/8002",
                    title="Sem JD",
                    status=JobStatus.JD_FETCHED,
                )
                repo.insert_job(j_empty)
                _insert_fetched_job(
                    repo,
                    "8003",
                    title="Dev Python Pleno",
                    raw_jd="token_dict_pass " * 5,
                )

                # Testa entrypoint funcional triage_fetched_jobs passando profile, concurrency e jev_client
                with patch("src.triage.classifier.AsyncOpenAI", return_value=openai_client):
                    rep = await triage_fetched_jobs(
                        settings=cfg,
                        repository=repo,
                        profile=self.profile,
                        concurrency=2,
                        jev_client=_ScoreNoCriteriaJev(),
                    )

                self.assertEqual(rep.jobs_failed, 1)
                self.assertEqual(rep.jobs_evaluated, 1)
                self.assertEqual(rep.jobs_approved, 1)
                self.assertEqual(rep.stage2_llm_evaluated, 1)
                saved_empty = repo.get_job(j_empty.id)
                assert saved_empty is not None
                self.assertEqual(saved_empty.status, JobStatus.ERROR)

    def test_compact_state_preserves_head_and_tail_without_pii(self) -> None:
        long_jd = (
            "HEAD_START Requisitos iniciais Python FastAPI. "
            + ("filler text " * 400)
            + " TAIL_END Experiência máxima 3 anos, 100% remoto."
        )
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/7001",
            title="Backend Python Pleno",
            company="Tech Co",
            raw_jd=long_jd,
        )
        state = _build_jev_triage_state(job, self.profile, max_required_years=4)
        self.assertIn("HEAD_START", state)
        self.assertIn("TAIL_END", state)
        self.assertNotIn("alex.secret@example.com", state)
        self.assertNotIn("+5511999998888", state)
        self.assertLess(len(state), 4500)


class TestCLIConcurrencyAndSummary(unittest.IsolatedAsyncioTestCase):
    def test_cli_parser_triage_and_pipeline_concurrency(self) -> None:
        parser = build_parser()
        triage_ns = parser.parse_args(["triage", "--max-jobs", "25", "--concurrency", "6"])
        self.assertEqual(triage_ns.command, "triage")
        self.assertEqual(triage_ns.max_jobs, 25)
        self.assertEqual(triage_ns.concurrency, 6)

        pipe_ns = parser.parse_args(["pipeline", "--max-jobs", "10", "--concurrency", "3"])
        self.assertEqual(pipe_ns.command, "pipeline")
        self.assertEqual(pipe_ns.max_jobs, 10)
        self.assertEqual(pipe_ns.concurrency, 3)

        default_ns = parser.parse_args(["triage"])
        self.assertIsNone(default_ns.concurrency)

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["triage", "--concurrency", "0"])

    async def test_cmd_triage_and_pipeline_pass_concurrency_and_print_stage_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with JobRepository(cfg.DB_PATH) as repo:
                pass  # cria o arquivo SQLite antes

            sample_report = TriageReport(
                jobs_evaluated=10,
                jobs_approved=3,
                jobs_rejected=7,
                jobs_failed=0,
                auto_rejected_rules=3,
                stage0_rejected_rules=2,
                stage1_jev_rejected=4,
                stage1_jev_fail_open=1,
                stage2_llm_evaluated=4,
            )

            buf = io.StringIO()
            with redirect_stderr(buf):
                _print_triage_summary(sample_report)
            summary_text = buf.getvalue()
            self.assertIn("[triage]", summary_text)
            self.assertIn("Stage 0 regras: 2", summary_text)
            self.assertIn("+1 pós-LLM", summary_text)
            self.assertIn("Stage 1 Jev: 4", summary_text)
            self.assertIn("fail-open: 1", summary_text)
            self.assertIn("Stage 2 TRIAGE_MODEL: 4", summary_text)

            triage_args = SimpleNamespace(max_jobs=15, concurrency=7)
            with (
                patch("main.triage_fetched_jobs", new=AsyncMock(return_value=sample_report)) as mock_triage,
                redirect_stderr(io.StringIO()),
            ):
                rc = await _cmd_triage(cfg, triage_args)  # type: ignore[arg-type]
                self.assertEqual(rc, 0)
                mock_triage.assert_awaited_once()
                self.assertEqual(mock_triage.await_args.kwargs["concurrency"], 7)
                self.assertEqual(mock_triage.await_args.kwargs["max_jobs"], 15)

            pipe_args = SimpleNamespace(
                max_emails=5,
                max_jobs=12,
                concurrency=5,
                no_mark_read=True,
                headless=True,
            )
            fake_ingest = SimpleNamespace(
                emails_processed=1,
                emails_found=1,
                emails_marked_read=0,
                emails_failed=0,
                links_extracted=1,
                links_accepted=1,
                links_rejected=0,
                links_failed=0,
                jobs_inserted=1,
                jobs_duplicated=0,
                as_dict=lambda: {},
            )
            fake_fetch = SimpleNamespace(
                jobs_pending=1,
                jobs_fetched=1,
                jobs_triaged_out_title=0,
                jobs_expired=0,
                jobs_failed=0,
                aborted_by_auth_block=False,
                auth_block_reason=None,
                as_dict=lambda: {},
            )
            fake_cv = SimpleNamespace(
                jobs_pending=1,
                cvs_built=1,
                exported_via_backend_pdf=1,
                rendered_locally_pdf=0,
                jobs_failed=0,
                ats_scores=[],
                as_dict=lambda: {},
            )
            with (
                patch("main.ingest_job_alerts", new=AsyncMock(return_value=fake_ingest)),
                patch("main.fetch_pending_jds", new=AsyncMock(return_value=fake_fetch)),
                patch("main.triage_fetched_jobs", new=AsyncMock(return_value=sample_report)) as mock_pipe_triage,
                patch("main.build_resumes_for_triaged_jobs", new=AsyncMock(return_value=fake_cv)),
                redirect_stderr(io.StringIO()),
            ):
                rc_pipe = await _cmd_pipeline(cfg, pipe_args)  # type: ignore[arg-type]
                self.assertEqual(rc_pipe, 0)
                mock_pipe_triage.assert_awaited_once()
                self.assertEqual(mock_pipe_triage.await_args.kwargs["concurrency"], 5)
                self.assertEqual(mock_pipe_triage.await_args.kwargs["max_jobs"], 12)

    def test_print_apply_summary_includes_already_applied(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            _print_apply_summary(
                ApplicationReport(
                    jobs_ready=5,
                    applied=1,
                    already_applied=2,
                    hitl_pending=1,
                    expired=1,
                ),
                dry_run=False,
            )
        out = buf.getvalue()
        self.assertIn("[apply:LIVE]", out)
        self.assertIn("Enviadas (APPLIED): 1", out)
        self.assertIn("Já candidatadas: 2", out)
        self.assertIn("HITL: 1", out)
        self.assertIn("Expiradas: 1", out)

        buf_zero = io.StringIO()
        with redirect_stderr(buf_zero):
            _print_apply_summary(ApplicationReport(jobs_ready=1, applied=1), dry_run=False)
        self.assertNotIn("Já candidatadas:", buf_zero.getvalue())


if __name__ == "__main__":
    unittest.main()
