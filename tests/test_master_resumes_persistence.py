"""Testes do Fluxo 4 da Fase FUT-2: persistência em ``master_resumes`` e aposentadoria de legados."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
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
    detect_job_language,
)
from src.resume.matcher_bridge import ResumeMatcherError
from src.server.services import patch_env_settings, read_public_settings


def _sample_master(lang: str) -> dict[str, Any]:
    if lang == "en":
        return {
            "personalInfo": {
                "name": "Alex Silva",
                "title": "Backend Software Engineer",
                "email": "alex@example.com",
                "phone": "+55 11 99999-0000",
                "location": "Sao Paulo, Brazil",
            },
            "summary": "Backend engineer specializing in Python, FastAPI, PostgreSQL, and Docker.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Software Engineer",
                    "company": "Acme Global",
                    "location": "Remote",
                    "years": "2022 - Present",
                    "description": [
                        "Built resilient REST APIs in Python and FastAPI serving production traffic.",
                    ],
                }
            ],
            "education": [
                {
                    "id": 1,
                    "institution": "State University",
                    "degree": "B.S. in Computer Science",
                    "years": "2018 - 2022",
                }
            ],
            "personalProjects": [],
            "additional": {
                "technicalSkills": ["Backend: Python, FastAPI, PostgreSQL", "Infra: Docker"],
                "languages": ["Portuguese (Native)", "English (Fluent)"],
                "certificationsTraining": [],
                "awards": [],
            },
        }
    return {
        "personalInfo": {
            "name": "Alex Silva",
            "title": "Engenheiro de Software Backend",
            "email": "alex@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, Brasil",
        },
        "summary": "Engenheiro backend com experiência em Python, FastAPI, PostgreSQL e Docker.",
        "workExperience": [
            {
                "id": 1,
                "title": "Desenvolvedor Backend",
                "company": "Acme Brasil",
                "location": "Remoto",
                "years": "2022 - Atual",
                "description": [
                    "Desenvolveu APIs REST escaláveis em Python e FastAPI com PostgreSQL.",
                ],
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "Universidade Estadual",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "2018 - 2022",
            }
        ],
        "personalProjects": [],
        "additional": {
            "technicalSkills": ["Backend: Python, FastAPI, PostgreSQL", "Infra: Docker"],
            "languages": ["Português (Nativo)", "Inglês (Fluente)"],
            "certificationsTraining": [],
            "awards": [],
        },
    }


def _make_settings(tmp_dir: Path, **overrides: Any) -> Settings:
    payload: dict[str, Any] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-test-key",
        "BROWSER_AGENT_MODEL": "test/browser-model",
        "CHROMIUM_USER_DATA_DIR": tmp_dir / "chromium",
        "DATA_DIR": tmp_dir,
        "DB_PATH": tmp_dir / "jobs.db",
        "PROFILE_PATH": tmp_dir / "perfil.json",
        "RESUMES_DIR": tmp_dir / "resumes",
        "BUILD_CV_PRECHECK_EXPIRED": False,
        "TAILORING_MODEL": "anthropic/claude-haiku-5.5",
        "TAILORING_PROMPT_ID": "nudge",
        "TAILORING_REASONING_MODE": "effort_none",
    }
    payload.update(overrides)
    return Settings(**payload)


class _FakeCompletions:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        payload = self._responses.pop(0)
        return SimpleNamespace(
            id=f"gen-fut2-f4-{len(self.calls)}",
            model=kwargs.get("model", "anthropic/claude-haiku-5.5"),
            provider="openrouter",
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))
                )
            ],
            usage={
                "prompt_tokens": 600,
                "completion_tokens": 200,
                "cost": 0.001,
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
        self.calls: list[dict[str, Any]] = []

    async def render_resume_pdf_bytes(
        self,
        resume_data: dict[str, Any],
        *,
        template_settings: dict[str, Any] | None = None,
        lang: str = "pt",
    ) -> bytes:
        self.calls.append(
            {
                "resume_data": resume_data,
                "template_settings": template_settings,
                "lang": lang,
            }
        )
        return b"%PDF-1.4\n%fake-fut2-f4\n" + (b"0" * 512) + b"\n%%EOF\n"


class TestMasterResumesPersistenceSchemaAndRetiredConfig(unittest.TestCase):
    def test_master_resumes_table_enforces_schema_and_slot_constraint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            with JobRepository(db_path) as repo:
                cols = {
                    row["name"]
                    for row in repo.conn.execute("PRAGMA table_info(master_resumes)").fetchall()
                }
                expected_cols = {
                    "slot",
                    "language",
                    "source_filename",
                    "raw_text",
                    "structured_json",
                    "template_settings",
                    "content_hash",
                    "updated_at",
                    "is_reviewed",
                }
                self.assertTrue(expected_cols.issubset(cols))

                saved = repo.upsert_master_resume(
                    "pt",
                    language="pt-BR",
                    title="Master PT",
                    source_filename="cv_pt.pdf",
                    raw_text="Alex Silva — Engenheiro Backend Python",
                    structured_data=_sample_master("pt"),
                    template_settings={**DEFAULT_TEMPLATE_SETTINGS, "accentColor": "green"},
                    content_hash="abc123",
                    is_reviewed=True,
                )
                self.assertEqual(saved["slot"], "pt")
                self.assertEqual(saved["language"], "pt-br")
                self.assertEqual(saved["source_filename"], "cv_pt.pdf")
                self.assertEqual(saved["raw_text"], "Alex Silva — Engenheiro Backend Python")
                self.assertEqual(saved["content_hash"], "abc123")
                self.assertEqual(saved["template_settings"]["accentColor"], "green")
                self.assertTrue(saved["is_reviewed"])
                self.assertTrue(bool(saved["updated_at"]))

                # CHECK (slot IN ('pt', 'en')) no SQLite rejeita slot inválido
                with self.assertRaises(sqlite3.IntegrityError):
                    repo.conn.execute(
                        """
                        INSERT INTO master_resumes (
                            slot, language, raw_text, structured_json, created_at, updated_at
                        ) VALUES ('es', 'es', '', '{}', '2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z')
                        """
                    )

                with self.assertRaises(ValueError):
                    repo.upsert_master_resume("fr", language="fr", structured_data={})

    def test_retired_settings_removed_and_legacy_env_file_remains_compatible(self) -> None:
        self.assertNotIn("BASE_CV_PATH", Settings.model_fields)
        self.assertNotIn("RESUMEMATCHER_MASTER_RESUME_ID_PT", Settings.model_fields)
        self.assertNotIn("RESUMEMATCHER_MASTER_RESUME_ID_EN", Settings.model_fields)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "OPENROUTER_API_KEY=sk-or-legacy-env",
                        f"CHROMIUM_USER_DATA_DIR={root / 'chromium'}",
                        "BASE_CV_PATH=data/base_cv.md",
                        "RESUMEMATCHER_MASTER_RESUME_ID_PT=legacy-pt-uuid",
                        "RESUMEMATCHER_MASTER_RESUME_ID_EN=legacy-en-uuid",
                        "RESUMEMATCHER_PROMPT_ID=keywords",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            cfg = Settings(_env_file=env_file)
            self.assertFalse(hasattr(cfg, "BASE_CV_PATH"))
            self.assertFalse(hasattr(cfg, "RESUMEMATCHER_MASTER_RESUME_ID_PT"))
            self.assertFalse(hasattr(cfg, "RESUMEMATCHER_MASTER_RESUME_ID_EN"))
            pub = read_public_settings(cfg)
            self.assertEqual(pub["TAILORING_PROMPT_ID"], "keywords")

            patched = patch_env_settings({"TAILORING_PROMPT_ID": "full"}, env_path=env_file)
            self.assertEqual(patched["TAILORING_PROMPT_ID"], "full")
            self.assertIn("TAILORING_PROMPT_ID=full", env_file.read_text(encoding="utf-8"))

    def test_manual_migration_cli_supports_explicit_pt_and_en_ids_without_settings_fields(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_db = root / "resume_matcher.db"
            target_db = root / "jobs.db"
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
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "custom-pt-id",
                    "raw pt",
                    "md",
                    "cv.json",
                    1,
                    0,
                    None,
                    json.dumps(_sample_master("pt")),
                    "ready",
                    "Master One",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-20T00:00:00",
                    "2026-12-21T00:00:00",
                ),
            )
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "custom-en-id",
                    "raw en",
                    "md",
                    "cv2.json",
                    1,
                    0,
                    None,
                    json.dumps(_sample_master("en")),
                    "ready",
                    "Master Two",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-20T00:00:00",
                    "2026-12-21T00:00:00",
                ),
            )
            con.commit()
            con.close()

            with JobRepository(target_db):
                pass

            proc = subprocess.run(
                [
                    sys.executable,
                    "scripts/migrate_resume_matcher_db.py",
                    "--source-db",
                    str(legacy_db),
                    "--target-db",
                    str(target_db),
                    "--pt-id",
                    "custom-pt-id",
                    "--en-id",
                    "custom-en-id",
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["dry_run"])
            self.assertEqual(
                payload["masters_found"],
                {"pt": "custom-pt-id", "en": "custom-en-id"},
            )


class TestNativeBuildCvDirectMasterResumesRouting(unittest.IsolatedAsyncioTestCase):
    async def test_build_cv_routes_pt_and_en_jobs_directly_to_master_resumes_slots(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _make_settings(root)
            pt_tpl = {**DEFAULT_TEMPLATE_SETTINGS, "accentColor": "blue"}
            en_tpl = {**DEFAULT_TEMPLATE_SETTINGS, "accentColor": "green"}

            pt_job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/770001",
                title="Desenvolvedor Backend Python Pleno",
                company="Empresa Brasil",
                raw_jd=(
                    "Buscamos desenvolvedor para atuar com Python, FastAPI e PostgreSQL. "
                    "Requisitos: experiência com APIs REST e Docker."
                ),
                status=JobStatus.TRIAGED_IN,
            )
            en_job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/770002",
                title="Backend Software Engineer",
                company="Global Tech",
                raw_jd=(
                    "We are looking for a strong Software Engineer to join our remote team. "
                    "Responsibilities: design and build scalable APIs with Python, FastAPI, and Docker."
                ),
                status=JobStatus.TRIAGED_IN,
            )
            self.assertEqual(detect_job_language(pt_job.title, pt_job.raw_jd), "pt")
            self.assertEqual(detect_job_language(en_job.title, en_job.raw_jd), "en")

            with JobRepository(cfg.DB_PATH) as repo:
                repo.upsert_master_resume(
                    "pt",
                    language="pt-BR",
                    title="Master PT",
                    source_filename="master_pt.pdf",
                    raw_text="Alex Silva PT",
                    structured_data=_sample_master("pt"),
                    template_settings=pt_tpl,
                    is_reviewed=True,
                )
                repo.upsert_master_resume(
                    "en",
                    language="en",
                    title="Master EN",
                    source_filename="master_en.pdf",
                    raw_text="Alex Silva EN",
                    structured_data=_sample_master("en"),
                    template_settings=en_tpl,
                    is_reviewed=True,
                )
                repo.insert_job(pt_job)
                repo.insert_job(en_job)

                fake_openai = _FakeAsyncOpenAI(
                    [
                        {
                            "company": "Empresa Brasil",
                            "role": "Desenvolvedor Backend Python Pleno",
                            "required_skills": ["Python", "FastAPI", "PostgreSQL"],
                            "preferred_skills": ["Docker"],
                            "keywords": ["REST"],
                        },
                        {"changes": [], "strategy_notes": "aligned pt"},
                        {
                            "company": "Global Tech",
                            "role": "Backend Software Engineer",
                            "required_skills": ["Python", "FastAPI", "Docker"],
                            "preferred_skills": ["PostgreSQL"],
                            "keywords": ["REST"],
                        },
                        {"changes": [], "strategy_notes": "aligned en"},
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
                finally:
                    await engine.aclose()

                self.assertEqual(report.cvs_built, 2)
                self.assertEqual(report.jobs_failed, 0)

                tr_pt = repo.get_tailored_resume_by_job(pt_job.id)
                tr_en = repo.get_tailored_resume_by_job(en_job.id)
                assert tr_pt is not None and tr_en is not None

                self.assertEqual(tr_pt["master_slot"], "pt")
                self.assertEqual(tr_pt["language"], "pt")
                self.assertEqual(tr_pt["template_settings"]["accentColor"], "blue")
                self.assertEqual(
                    tr_pt["structured_data"]["workExperience"][0]["company"],
                    "Acme Brasil",
                )

                self.assertEqual(tr_en["master_slot"], "en")
                self.assertEqual(tr_en["language"], "en")
                self.assertEqual(tr_en["template_settings"]["accentColor"], "green")
                self.assertEqual(
                    tr_en["structured_data"]["workExperience"][0]["company"],
                    "Acme Global",
                )

                langs_rendered = {c["lang"]: c["template_settings"]["accentColor"] for c in fake_renderer.calls}
                self.assertEqual(langs_rendered, {"pt": "blue", "en": "green"})

    async def test_build_cv_never_auto_imports_legacy_resume_matcher_db_and_guides_raw_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Mesmo que exista um resume_matcher.db legado no disco, build-cv lê só jobs.db
            legacy_backend = root / "legacy_rm_backend"
            legacy_data = legacy_backend / "data"
            legacy_data.mkdir(parents=True)
            legacy_db = legacy_data / "resume_matcher.db"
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
            con.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "legacy-pt",
                    "raw pt",
                    "md",
                    "legacy_pt.json",
                    1,
                    1,
                    None,
                    json.dumps(_sample_master("pt")),
                    "ready",
                    "Legacy PT",
                    json.dumps(DEFAULT_TEMPLATE_SETTINGS),
                    "2026-12-20T00:00:00",
                    "2026-12-21T00:00:00",
                ),
            )
            con.commit()
            con.close()

            cfg = _make_settings(root, RESUMEMATCHER_BACKEND_DIR=legacy_backend)
            with JobRepository(cfg.DB_PATH) as repo:
                engine = NativeResumeEngine(cfg, pdf_renderer=_FakePdfRenderer())
                with self.assertRaises(ResumeMatcherError) as empty_ctx:
                    engine._resolve_master_resume(repo, "pt")
                self.assertIn("Currículos Master", str(empty_ctx.exception))
                self.assertEqual(repo.list_master_resumes(), [])

                # Quando há apenas texto bruto (raw_only), orienta a extrair e revisar
                repo.upsert_master_resume(
                    "pt",
                    language="pt-BR",
                    source_filename="cv.pdf",
                    raw_text="Texto extraído do PDF ainda sem ResumeData",
                    structured_data={},
                    is_reviewed=False,
                )
                with self.assertRaises(ResumeMatcherError) as raw_ctx:
                    engine._resolve_master_resume(repo, "pt")
                self.assertIn("ainda não foi extraído", str(raw_ctx.exception))

    async def test_build_cv_falls_back_to_other_ready_slot_when_target_slot_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _make_settings(root)
            with JobRepository(cfg.DB_PATH) as repo:
                repo.upsert_master_resume(
                    "pt",
                    language="pt-BR",
                    title="Master PT",
                    structured_data=_sample_master("pt"),
                    template_settings=DEFAULT_TEMPLATE_SETTINGS,
                    is_reviewed=True,
                )
                engine = NativeResumeEngine(cfg, pdf_renderer=_FakePdfRenderer())
                resolved = engine._resolve_master_resume(repo, "en")
                self.assertEqual(resolved["slot"], "pt")


if __name__ == "__main__":
    unittest.main()
