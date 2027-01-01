"""Testes unitários e de integração do motor nativo de currículos (FUT-1: 1A, 1B e 1C)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.config import JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.resume.engine import (
    DEFAULT_TEMPLATE_SETTINGS,
    NativePdfRenderer,
    NativeResumeEngine,
    NativeResumeLLMClient,
    ResumeChange,
    ResumeData,
    apply_diffs,
    ats_keyword_in_text,
    compute_ats_score,
    compute_title_match,
    finalize_ai_resume,
    group_skills,
    keyword_in_text,
    migrate_from_resume_matcher_db,
    normalize_resume_data,
    preserve_original_skills,
    remove_ai_phrases,
    render_swiss_single_html,
    resolve_pdf_options,
    restore_original_dates,
    tailor_resume,
    validate_master_alignment,
)
from src.server.services import check_services_health


def _sample_master_resume(*, lang: str = "pt") -> dict[str, Any]:
    if lang == "en":
        return {
            "personalInfo": {
                "name": "Alex Silva",
                "title": "Software Engineer",
                "email": "alex@example.com",
                "phone": "+55 11 99999-0000",
                "location": "São Paulo, Brazil",
                "linkedin": "linkedin.com/in/alexsilva",
                "github": "github.com/alexsilva",
            },
            "summary": "Backend software engineer with 4 years building Python and Go APIs.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Backend Developer",
                    "company": "Acme Tech",
                    "location": "Remote",
                    "years": "Jan 2022 - Present",
                    "description": [
                        "Built REST APIs with Python, FastAPI, and PostgreSQL.",
                        "Containerized microservices using Docker and CI/CD pipelines.",
                    ],
                    "descriptionStyles": ["bullet", "bullet"],
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "State University",
                    "degree": "B.S. Computer Science",
                    "years": "Jan 2018 - Dec 2021",
                }
            ],
            "personalProjects": [
                {
                    "id": 1,
                    "name": "Resume CLI",
                    "role": "Creator",
                    "years": "Jan 2024 - Dec 2024",
                    "github": "github.com/alexsilva/resume-cli",
                    "description": ["Built automation tooling in Python."],
                    "descriptionStyles": ["bullet"],
                }
            ],
            "additional": {
                "technicalSkills": [
                    "Languages: Python, Go, SQL",
                    "Backend: FastAPI, PostgreSQL, Docker",
                ],
                "languages": ["Portuguese (Native)", "English (Advanced)"],
                "certificationsTraining": ["AWS Cloud Practitioner"],
                "awards": [],
            },
        }
    return {
        "personalInfo": {
            "name": "Alex Silva",
            "title": "Engenheiro de Software",
            "email": "alex@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, SP",
            "linkedin": "linkedin.com/in/alexsilva",
            "github": "github.com/alexsilva",
        },
        "summary": "Engenheiro de software backend com 4 anos desenvolvendo APIs em Python e Go.",
        "workExperience": [
            {
                "id": 1,
                "title": "Desenvolvedor Backend",
                "company": "Acme Tech",
                "location": "Remoto",
                "years": "Jan 2022 - Atual",
                "description": [
                    "Desenvolvi APIs REST com Python, FastAPI e PostgreSQL.",
                    "Estruturei microsserviços em Docker com pipelines de CI/CD.",
                ],
                "descriptionStyles": ["bullet", "bullet"],
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "Universidade Estadual",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "Jan 2018 - Dez 2021",
            }
        ],
        "personalProjects": [
            {
                "id": 1,
                "name": "CLI Automação",
                "role": "Criador",
                "years": "Jan 2024 - Dez 2024",
                "github": "github.com/alexsilva/cli",
                "description": ["Ferramenta de automação em Python."],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {
            "technicalSkills": [
                "Linguagens: Python, Go, SQL",
                "Backend: FastAPI, PostgreSQL, Docker",
            ],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": ["AWS Cloud Practitioner"],
            "awards": [],
        },
    }


def _make_settings(tmp_dir: Path) -> Settings:
    return Settings(
        _env_file=None,
        OPENROUTER_API_KEY="sk-test-key",
        BROWSER_AGENT_MODEL="test/browser-model",
        CHROMIUM_USER_DATA_DIR=tmp_dir / "chromium",
        DATA_DIR=tmp_dir,
        DB_PATH=tmp_dir / "jobs.db",
        PROFILE_PATH=tmp_dir / "perfil.json",
        RESUMES_DIR=tmp_dir / "resumes",
        BUILD_CV_PRECHECK_EXPIRED=False,
        TAILORING_MODEL="anthropic/claude-haiku-5.5",
        TAILORING_REASONING_MODE="effort_none",
    )


class _FakeCompletions:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        payload = self._responses.pop(0)
        return SimpleNamespace(
            id=f"gen-native-{len(self.calls)}",
            model=kwargs.get("model", "anthropic/claude-haiku-5.5"),
            provider="openrouter",
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))
                )
            ],
            usage={
                "prompt_tokens": 900,
                "completion_tokens": 300,
                "cost": 0.0015,
                "prompt_tokens_details": {"cached_tokens": 100},
            },
        )


class _FakeAsyncOpenAI:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(responses))

    async def close(self) -> None:
        return None


class _FakePdfRenderer(NativePdfRenderer):
    def __init__(self) -> None:
        super().__init__()
        self.rendered_html: list[str] = []

    async def render_html_to_pdf_bytes(
        self,
        html_doc: str,
        *,
        template_settings: dict[str, Any] | None = None,
    ) -> bytes:
        self.rendered_html.append(html_doc)
        return b"%PDF-1.4\n%fake-native-swiss-single\n" + (b"0" * 512) + b"\n%%EOF\n"


class TestSubfase1ARenderer(unittest.TestCase):
    def test_swiss_single_html_parity_pt_and_en(self) -> None:
        data = _sample_master_resume(lang="pt")
        data["workExperience"].append(
            {
                "id": 2,
                "title": "Estagiário TI",
                "company": "OldCorp",
                "years": "2020 - 2021",
                "description": ["Suporte"],
                "condensed": True,
            }
        )
        data["workExperience"][0]["description"].append(
            'Usou <strong>FastAPI</strong> e <script>alert(1)</script><a href="https://example.com">link</a>'
        )
        html_pt = render_swiss_single_html(data, lang="pt")
        self.assertIn("Experiência", html_pt)
        self.assertIn("Habilidades Técnicas:", html_pt)
        self.assertIn("Experiência anterior", html_pt)
        self.assertIn("Estagiário TI, OldCorp, 2020 - 2021", html_pt)
        self.assertIn("<strong>FastAPI</strong>", html_pt)
        self.assertNotIn("<script>", html_pt)
        self.assertIn('data-list-skills="pills"', html_pt)
        self.assertIn('data-list-languages="pills"', html_pt)
        self.assertIn('data-link-style="url"', html_pt)
        self.assertIn("@top-right", html_pt)

        html_en = render_swiss_single_html(_sample_master_resume(lang="en"), lang="en")
        self.assertIn("Experience", html_en)
        self.assertIn("Technical Skills:", html_en)

    def test_skill_groups_and_pdf_options(self) -> None:
        rows = group_skills(
            ["Backend: Python, PostgreSQL (JSONB, SQL)", "---", "Docker", "Linux"]
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].label, "Backend")
        self.assertEqual(rows[0].items, ["Python", "PostgreSQL (JSONB, SQL)"])
        self.assertIsNone(rows[1].label)
        self.assertEqual(rows[1].items, ["Docker", "Linux"])

        opts = resolve_pdf_options({"pageSize": "LETTER", "margins": {"top": 12, "bottom": 9}})
        self.assertEqual(opts["format"], "Letter")
        self.assertEqual(opts["margin"]["top"], "12mm")
        self.assertEqual(opts["margin"]["bottom"], "9mm")


class TestSubfase1BTailoringAndGuards(unittest.IsolatedAsyncioTestCase):
    def test_text_match_d5_d6_and_ats(self) -> None:
        self.assertTrue(keyword_in_text("Nest.js", "Built APIs with NestJS"))
        self.assertFalse(keyword_in_text("Java", "Experienced in JavaScript"))
        self.assertTrue(ats_keyword_in_text("JavaScript/TypeScript", "Strong TypeScript skills"))
        self.assertFalse(ats_keyword_in_text("CI/CD", "Experience with CD only"))

        master = _sample_master_resume(lang="pt")
        master["personalInfo"]["title"] = "Desenvolvedor Backend Pleno"
        self.assertEqual(
            compute_title_match(master, {"role": "Dev Back-End Pl. (a)"}),
            100.0,
        )
        ats = compute_ats_score(
            master,
            {
                "role": "Desenvolvedor Backend Pleno",
                "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                "preferred_skills": ["Docker", "Kubernetes"],
                "keywords": ["REST"],
            },
            keyword_match_percentage=83.3,
            missing_keywords=["Kubernetes"],
            injectable_keywords=[],
        )
        self.assertGreater(ats["overall_score"], 80.0)
        self.assertEqual(ats["sub_scores"]["title_match"], 100.0)

    def test_preservation_and_safety_nets_block_hallucinations(self) -> None:
        source = _sample_master_resume(lang="pt")
        # Diff tentando inventar skill proibida (Kubernetes) e alterar campo protegido (years)
        changes = [
            ResumeChange(
                path="workExperience[0].years",
                action="replace",
                original="Jan 2022 - Atual",
                value="2019 - Atual",
                reason="blocked field",
            ),
            ResumeChange(
                path="workExperience[0].description[0]",
                action="replace",
                original="Desenvolvi APIs REST com Python, FastAPI e PostgreSQL.",
                value="Desenvolvi APIs REST com Python, FastAPI, PostgreSQL e Kubernetes.",
                reason="hallucinated skill",
            ),
            ResumeChange(
                path="summary",
                action="replace",
                original=source["summary"],
                value="Engenheiro de software backend focado em APIs REST com Python e Go.",
                reason="grounded alignment",
            ),
        ]
        result, applied, rejected = apply_diffs(
            source,
            changes,
            unsupported_skills=["Kubernetes"],
            forbidden_skills=["Kubernetes"],
        )
        self.assertEqual(len(applied), 1)
        self.assertEqual(len(rejected), 2)
        self.assertEqual(result["workExperience"][0]["years"], "Jan 2022 - Atual")
        self.assertNotIn("Kubernetes", result["workExperience"][0]["description"][0])

        # Safety nets restauram datas truncadas e skills removidas
        mutated = json.loads(json.dumps(source))
        mutated["workExperience"][0]["years"] = "2022 - Atual"
        mutated["additional"]["technicalSkills"] = []
        restored = preserve_original_skills(source, restore_original_dates(source, mutated))
        self.assertEqual(restored["workExperience"][0]["years"], "Jan 2022 - Atual")
        self.assertEqual(len(restored["additional"]["technicalSkills"]), 2)

        # Finalize bloqueia métrica inventada (50%)
        hallucinated_metric = json.loads(json.dumps(source))
        hallucinated_metric["workExperience"][0]["description"][0] = (
            "Desenvolvi APIs REST com Python aumentando performance em 50%."
        )
        finalized = finalize_ai_resume(source, hallucinated_metric)
        self.assertNotIn("50%", finalized["workExperience"][0]["description"][0])

        # AI phrase removal protege vocabulário da JD e remove buzzwords da LLM
        buzz = {"summary": "Spearheaded robust APIs using Python."}
        cleaned, removed = remove_ai_phrases(buzz, job_description="Looking for robust APIs")
        self.assertIn("Led", cleaned["summary"])
        self.assertIn("robust", cleaned["summary"])
        self.assertIn("spearheaded", removed)

        # Alignment detecta empresa/certificação fabricada
        fab = json.loads(json.dumps(source))
        fab["additional"]["certificationsTraining"].append("Fake Cert")
        report = validate_master_alignment(fab, source)
        self.assertFalse(report.is_aligned)

    async def test_tailor_resume_direct_openrouter_and_cost_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://example.com/jobs/native-1",
                    title="Desenvolvedor Backend Python Pleno",
                    company="BetaCo",
                    raw_jd="Buscamos Desenvolvedor Backend Python Pleno com FastAPI, PostgreSQL e Docker.",
                    status=JobStatus.TRIAGED_IN,
                )
                repo.insert_job(job)

                master = _sample_master_resume(lang="pt")
                fake_openai = _FakeAsyncOpenAI(
                    [
                        {
                            "company": "BetaCo",
                            "role": "Desenvolvedor Backend Python Pleno",
                            "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                            "preferred_skills": ["Docker"],
                            "keywords": ["REST"],
                            "experience_years": 3,
                            "seniority_level": "Pleno",
                        },
                        {
                            "changes": [
                                {
                                    "path": "summary",
                                    "action": "replace",
                                    "original": master["summary"],
                                    "value": "Desenvolvedor Backend Python com 4 anos criando APIs REST em FastAPI, PostgreSQL e Docker.",
                                    "reason": "alinha resumo aos requisitos da vaga",
                                }
                            ],
                            "strategy_notes": "nudge focado em FastAPI/Docker",
                        },
                    ]
                )
                llm = NativeResumeLLMClient(
                    cfg,
                    openai_client=fake_openai,  # type: ignore[arg-type]
                    repository=repo,
                    job_id=job.id,
                )
                res = await tailor_resume(
                    master_resume=master,
                    job_description=job.raw_jd or "",
                    llm_client=llm,
                    language="pt",
                    prompt_id="nudge",
                    forbidden_skills=("Ruby",),
                    headline_override="Desenvolvedor Backend Python Pleno",
                )

                self.assertEqual(res.headline_applied, "Desenvolvedor Backend Python Pleno")
                self.assertEqual(
                    res.tailored_resume["personalInfo"]["title"],
                    "Desenvolvedor Backend Python Pleno",
                )
                self.assertGreaterEqual(res.ats_score.overall_score, 85.0)
                self.assertEqual(len(res.llm_usage), 2)
                # Verifica extra_body.reasoning enviado nativamente (sem proxy :8787)
                first_call = fake_openai.chat.completions.calls[0]
                self.assertEqual(first_call["extra_body"]["reasoning"], {"effort": "none"})
                # Verifica persistência direta em llm_usage_events no jobs.db
                events_page = repo.list_llm_usage_events(limit=10)
                events = events_page["items"] if isinstance(events_page, dict) else events_page
                self.assertEqual(len(events), 2)
                self.assertTrue(all(e["stage"] == "build-cv" for e in events))
                self.assertAlmostEqual(sum(e["cost_usd"] for e in events), 0.0030, places=6)


class TestSubfase1CDbMigrationAndEngine(unittest.IsolatedAsyncioTestCase):
    async def test_migration_dry_run_and_apply_from_legacy_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_db = tmp_path / "resume_matcher.db"
            target_db = tmp_path / "jobs.db"

            # Popula banco legado simulado
            con = sqlite3.connect(legacy_db)
            con.execute(
                """
                CREATE TABLE resumes (
                    resume_id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    filename TEXT,
                    is_master BOOLEAN NOT NULL,
                    is_default_master BOOLEAN NOT NULL,
                    parent_id TEXT,
                    processed_data JSON,
                    processing_status VARCHAR NOT NULL,
                    title VARCHAR,
                    template_settings JSON,
                    created_at VARCHAR NOT NULL,
                    updated_at VARCHAR NOT NULL
                )
                """
            )
            pt_master = _sample_master_resume(lang="pt")
            en_master = _sample_master_resume(lang="en")
            tailored_doc = json.loads(json.dumps(pt_master))
            tailored_doc["personalInfo"]["title"] = "Desenvolvedor Python"
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "m-pt-v2",
                    "raw pt",
                    "md",
                    "Alex_v2_PT.json",
                    1,
                    0,
                    None,
                    json.dumps(pt_master),
                    "ready",
                    "Alex_v2",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-20T00:00:00",
                    "2026-12-21T00:00:00",
                ),
            )
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "m-en-v2",
                    "raw en",
                    "md",
                    "EN_Alex_v2.json",
                    1,
                    1,
                    None,
                    json.dumps(en_master),
                    "ready",
                    "EN_Alex_v2",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-20T00:00:00",
                    "2026-12-22T00:00:00",
                ),
            )
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "tailored-legacy-1",
                    "raw t1",
                    "md",
                    None,
                    0,
                    0,
                    "m-pt-v2",
                    json.dumps(tailored_doc),
                    "ready",
                    "Tailored 1",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-23T00:00:00",
                    "2026-12-23T00:00:00",
                ),
            )
            con.commit()
            con.close()

            with JobRepository(target_db) as repo:
                job = JobPosting(
                    canonical_url="https://example.com/jobs/legacy-1",
                    title="Desenvolvedor Python",
                    company="Acme",
                    raw_jd="Python FastAPI",
                    status=JobStatus.CV_READY,
                    ats_score=88.0,
                    ats_details={"tailored_resume_id": "tailored-legacy-1"},
                )
                repo.insert_job(job)

            dry = migrate_from_resume_matcher_db(
                source_db_path=legacy_db,
                target_db_path=target_db,
                dry_run=True,
            )
            self.assertEqual(dry.masters_found, {"pt": "m-pt-v2", "en": "m-en-v2"})
            self.assertEqual(dry.tailored_matched_jobs, 1)
            self.assertEqual(dry.tailored_imported, 1)
            self.assertIsNone(dry.backup_path)

            with JobRepository(target_db) as repo:
                self.assertEqual(repo.list_master_resumes(), [])

            applied = migrate_from_resume_matcher_db(
                source_db_path=legacy_db,
                target_db_path=target_db,
                dry_run=False,
            )
            self.assertIsNotNone(applied.backup_path)
            self.assertTrue(Path(applied.backup_path).is_file())  # type: ignore[arg-type]
            self.assertEqual(applied.masters_imported, ["en", "pt"])
            self.assertEqual(applied.tailored_imported, 1)

            with JobRepository(target_db) as repo:
                self.assertIsNotNone(repo.get_master_resume("pt"))
                self.assertIsNotNone(repo.get_master_resume("en"))
                tr = repo.get_tailored_resume_by_job(job.id)
                self.assertIsNotNone(tr)
                assert tr is not None
                self.assertEqual(tr["id"], "tailored-legacy-1")

    async def test_native_engine_end_to_end_build_reexport_and_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_settings(Path(tmp))
            pt_master = _sample_master_resume(lang="pt")
            en_master = _sample_master_resume(lang="en")

            with JobRepository(cfg.DB_PATH) as repo:
                repo.upsert_master_resume(
                    "pt",
                    language="pt",
                    title="Master PT",
                    structured_data=pt_master,
                    template_settings=DEFAULT_TEMPLATE_SETTINGS,
                )
                repo.upsert_master_resume(
                    "en",
                    language="en",
                    title="Master EN",
                    structured_data=en_master,
                    template_settings=DEFAULT_TEMPLATE_SETTINGS,
                )
                job = JobPosting(
                    canonical_url="https://example.com/jobs/e2e-1",
                    title="Desenvolvedor Python Pleno",
                    company="Gamma",
                    raw_jd="Vaga para Desenvolvedor Python Pleno com FastAPI, PostgreSQL e Docker.",
                    status=JobStatus.TRIAGED_IN,
                )
                repo.insert_job(job)

                fake_openai = _FakeAsyncOpenAI(
                    [
                        {
                            "company": "Gamma",
                            "role": "Desenvolvedor Python Pleno",
                            "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                            "preferred_skills": ["Docker"],
                            "keywords": ["REST"],
                        },
                        {
                            "changes": [],
                            "strategy_notes": "already aligned",
                        },
                    ]
                )
                fake_renderer = _FakePdfRenderer()
                engine = NativeResumeEngine(
                    cfg,
                    openai_client=fake_openai,  # type: ignore[arg-type]
                    pdf_renderer=fake_renderer,
                )
                try:
                    report = await engine.run(repo)
                    self.assertEqual(report.cvs_built, 1)
                    self.assertEqual(report.rendered_locally_pdf, 1)
                    self.assertFalse(report.proxy_spawned)
                    self.assertFalse(report.backend_spawned)
                    self.assertFalse(report.frontend_spawned)

                    updated_job = repo.get_job(job.id)
                    assert updated_job is not None
                    self.assertEqual(updated_job.status, JobStatus.CV_READY)
                    self.assertIsNotNone(updated_job.pdf_path)
                    assert updated_job.pdf_path is not None
                    self.assertTrue(updated_job.pdf_path.is_file())
                    self.assertIsNotNone(repo.get_tailored_resume_by_job(job.id))

                    # Re-exporta PDF nativamente sem chamar LLM novamente
                    calls_before = len(fake_openai.chat.completions.calls)
                    reexport_res = await engine.reexport_job_pdf(updated_job, repository=repo)
                    self.assertTrue(reexport_res["ok"])
                    self.assertFalse(reexport_res["used_backend_pdf"])
                    self.assertEqual(len(fake_openai.chat.completions.calls), calls_before)
                    self.assertEqual(len(fake_renderer.rendered_html), 2)
                finally:
                    await engine.aclose()

            health = await check_services_health(cfg)
            self.assertIn("native_resume_engine", health)
            self.assertTrue(health["native_resume_engine"]["healthy"])
            self.assertEqual(health["native_resume_engine"]["master_slots"], ["pt", "en"])
            self.assertEqual(health["native_resume_engine"]["tailored_count"], 1)


if __name__ == "__main__":
    unittest.main()
