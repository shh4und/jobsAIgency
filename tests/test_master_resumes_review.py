"""Testes da Fase FUT-2 (Fluxo 3 — Adaptação ao Template, Edição & Revisão)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from src.config import Settings
from src.db import JobRepository
from src.resume.engine.renderer import DEFAULT_TEMPLATE_SETTINGS, get_template_presets
from src.resume.engine.service import NativeResumeEngine
from src.resume.matcher_bridge import ResumeMatcherError
from src.server.app import create_app


def _sample_resume_data() -> dict[str, Any]:
    return {
        "personalInfo": {
            "name": "Maria Silva",
            "title": "Engenheira de Software Backend",
            "email": "maria@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, Brasil",
            "website": "https://mariasilva.dev",
            "linkedin": "https://linkedin.com/in/mariasilva",
            "github": "https://github.com/mariasilva",
        },
        "summary": "Engenheira backend com experiência em Python, FastAPI e sistemas distribuídos.",
        "workExperience": [
            {
                "id": 1,
                "title": "Engenheira de Software Sênior",
                "company": "Acme Tecnologia",
                "location": "São Paulo, Brasil",
                "years": "Jan 2022 - Atual",
                "description": [
                    "Desenvolveu APIs REST em Python e FastAPI.",
                    "Reduziu latência p95 em 35% usando PostgreSQL e Redis.",
                ],
                "descriptionStyles": ["bullet", "bullet"],
                "condensed": False,
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "Universidade de São Paulo",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "2017 - 2021",
                "description": None,
            }
        ],
        "personalProjects": [
            {
                "id": 1,
                "name": "OpenMonitor",
                "role": "Criadora",
                "years": "2023 - 2024",
                "github": "https://github.com/mariasilva/openmonitor",
                "website": None,
                "description": ["Dashboard de métricas em TypeScript e Go."],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {
            "technicalSkills": [
                "Linguagens: Python, Go, TypeScript",
                "Dados: PostgreSQL, Redis",
            ],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": ["AWS Certified Developer"],
            "awards": [],
        },
        "sectionMeta": [
            {
                "id": "personalInfo",
                "key": "personalInfo",
                "displayName": "Informações Pessoais",
                "sectionType": "personalInfo",
                "isDefault": True,
                "isVisible": True,
                "order": 0,
            },
            {
                "id": "summary",
                "key": "summary",
                "displayName": "Resumo",
                "sectionType": "text",
                "isDefault": True,
                "isVisible": True,
                "order": 1,
            },
            {
                "id": "workExperience",
                "key": "workExperience",
                "displayName": "Experiência",
                "sectionType": "itemList",
                "isDefault": True,
                "isVisible": True,
                "order": 2,
            },
            {
                "id": "education",
                "key": "education",
                "displayName": "Formação",
                "sectionType": "itemList",
                "isDefault": True,
                "isVisible": True,
                "order": 3,
            },
            {
                "id": "personalProjects",
                "key": "personalProjects",
                "displayName": "Projetos",
                "sectionType": "itemList",
                "isDefault": True,
                "isVisible": True,
                "order": 4,
            },
            {
                "id": "additional",
                "key": "additional",
                "displayName": "Habilidades e Prêmios",
                "sectionType": "stringList",
                "isDefault": True,
                "isVisible": True,
                "order": 5,
            },
        ],
        "customSections": {},
    }


class _FakePdfRenderer:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def render_resume_pdf_bytes(
        self,
        resume_data: dict[str, Any],
        *,
        template_settings: dict[str, Any] | None = None,
        lang: str = "pt",
        photo: str | None = None,
    ) -> bytes:
        self.calls.append(
            {
                "resume_data": resume_data,
                "template_settings": template_settings,
                "lang": lang,
                "photo": photo,
            }
        )
        return b"%PDF-1.4\n%fake-master-preview\n%%EOF\n"

    async def aclose(self) -> None:
        return None


class TestTemplatePresetsAndDbMigration(unittest.TestCase):
    def test_template_presets_catalog_returns_three_normalized_swiss_presets(self) -> None:
        presets = get_template_presets()
        self.assertEqual(len(presets), 3)
        ids = [p["id"] for p in presets]
        self.assertEqual(ids, ["default", "classic_swiss", "modern_sans"])
        self.assertEqual(sum(1 for p in presets if p["is_default"]), 1)
        default_preset = presets[0]
        self.assertEqual(default_preset["label"], "Padrão")
        self.assertEqual(default_preset["settings"]["accentColor"], "neutral")
        self.assertEqual(default_preset["settings"]["linkStyle"], "url")
        self.assertEqual(default_preset["settings"]["listStyle"]["skills"], "pills")
        self.assertEqual(default_preset["settings"]["listStyle"]["languages"], "pills")
        for preset in presets:
            settings = preset["settings"]
            self.assertEqual(settings["template"], "swiss-single")
            self.assertIn(settings["pageSize"], ("A4", "LETTER"))
            self.assertIn(settings["accentColor"], ("blue", "green", "orange", "red", "neutral"))

    def test_legacy_master_resumes_table_migrates_with_is_reviewed_true(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE master_resumes (
                    slot              TEXT PRIMARY KEY CHECK (slot IN ('pt', 'en')),
                    language          TEXT NOT NULL,
                    title             TEXT,
                    source_filename   TEXT,
                    raw_text          TEXT NOT NULL DEFAULT '',
                    structured_json   TEXT NOT NULL,
                    template_settings TEXT,
                    content_hash      TEXT,
                    legacy_resume_id  TEXT,
                    created_at        TEXT NOT NULL,
                    updated_at        TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO master_resumes (
                    slot, language, title, source_filename, raw_text,
                    structured_json, template_settings, content_hash,
                    legacy_resume_id, created_at, updated_at
                ) VALUES ('pt', 'pt-br', 'Migrado', NULL, '', '{"personalInfo":{"name":"Maria"}}',
                          NULL, 'hash1', 'legacy-1', '2026-12-28T00:00:00Z', '2026-12-28T00:00:00Z')
                """
            )
            conn.commit()
            conn.close()

            with JobRepository(db_path) as repo:
                rec = repo.get_master_resume("pt")
                self.assertIsNotNone(rec)
                assert rec is not None
                self.assertTrue(rec["is_reviewed"])


class TestMasterResumesReviewAndPreviewApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._db_path = root / "jobs.db"
        self._settings = Settings(
            _env_file=None,
            DATA_DIR=root,
            DB_PATH=self._db_path,
            CHROMIUM_USER_DATA_DIR=root / "chromium_profile",
            OPENROUTER_API_KEY="sk-or-test-key",
        )
        with JobRepository(self._db_path):
            pass

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_client(self, pdf_renderer: Any | None = None) -> TestClient:
        app = create_app(settings_provider=lambda: self._settings)
        app.state.master_resume_pdf_renderer = pdf_renderer
        return TestClient(app)

    def test_list_exposes_template_presets_and_defaults(self) -> None:
        client = self._make_client()
        resp = client.get("/api/master-resumes")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["ready_count"], 0)
        self.assertEqual(body["needs_review_count"], 0)
        self.assertEqual(len(body["template_presets"]), 3)
        self.assertEqual(
            body["default_template_settings"]["template"],
            DEFAULT_TEMPLATE_SETTINGS["template"],
        )

    def test_put_saves_reordered_sections_template_settings_and_gates_ready_status(self) -> None:
        with JobRepository(self._db_path) as repo:
            repo.upsert_master_resume(
                "pt",
                language="pt-br",
                structured_data=_sample_resume_data(),
                title="Master PT",
                raw_text="Maria Silva",
                is_reviewed=False,
            )

        client = self._make_client()

        # Antes da revisão, status é needs_review e NativeResumeEngine bloqueia build-cv
        detail = client.get("/api/master-resumes/pt").json()
        self.assertEqual(detail["status"], "needs_review")
        self.assertFalse(detail["is_reviewed"])
        self.assertEqual(detail["template_settings"]["template"], "swiss-single")

        with JobRepository(self._db_path) as repo:
            engine = NativeResumeEngine(self._settings)
            with self.assertRaises(ResumeMatcherError) as ctx:
                engine._resolve_master_resume(repo, "pt")
            self.assertIn("aguardando revisão", str(ctx.exception))

        # Reordena seções (Projetos antes de Formação) e aplica preset Moderno Sans como rascunho
        edited = _sample_resume_data()
        edited["personalInfo"]["title"] = "Engenheira Backend Sênior"
        for meta in edited["sectionMeta"]:
            if meta["key"] == "personalProjects":
                meta["order"] = 3
            elif meta["key"] == "education":
                meta["order"] = 4

        modern_settings = next(
            p["settings"] for p in get_template_presets() if p["id"] == "modern_sans"
        )

        draft_resp = client.put(
            "/api/master-resumes/pt",
            json={
                "title": "Master PT Editado",
                "structured_data": edited,
                "template_settings": modern_settings,
                "mark_ready": False,
            },
        )
        self.assertEqual(draft_resp.status_code, 200)
        draft_slot = draft_resp.json()["slot"]
        self.assertEqual(draft_slot["status"], "needs_review")
        self.assertEqual(draft_slot["title"], "Master PT Editado")
        self.assertEqual(draft_slot["template_settings"]["accentColor"], "green")
        self.assertEqual(
            draft_slot["structured_data"]["personalInfo"]["title"],
            "Engenheira Backend Sênior",
        )

        # Agora marca como Pronto
        ready_resp = client.put(
            "/api/master-resumes/pt",
            json={"mark_ready": True},
        )
        self.assertEqual(ready_resp.status_code, 200)
        ready_slot = ready_resp.json()["slot"]
        self.assertEqual(ready_slot["status"], "ready")
        self.assertTrue(ready_slot["is_reviewed"])

        listing = client.get("/api/master-resumes").json()
        self.assertEqual(listing["ready_count"], 1)
        self.assertEqual(listing["needs_review_count"], 0)

        # NativeResumeEngine agora aceita o slot revisado
        with JobRepository(self._db_path) as repo:
            engine = NativeResumeEngine(self._settings)
            resolved = engine._resolve_master_resume(repo, "pt")
            self.assertEqual(resolved["slot"], "pt")
            self.assertTrue(resolved["is_reviewed"])

    def test_preview_html_and_preview_pdf_reflect_unsaved_edits_and_section_order(self) -> None:
        fake_pdf = _FakePdfRenderer()
        client = self._make_client(pdf_renderer=fake_pdf)

        # Slot vazio sem payload retorna 409
        empty_html = client.post("/api/master-resumes/pt/preview-html", json={})
        self.assertEqual(empty_html.status_code, 409)
        empty_pdf = client.get("/api/master-resumes/pt/pdf")
        self.assertEqual(empty_pdf.status_code, 409)

        # Preview HTML com payload unsaved (Projetos antes de Formação + accent red)
        draft = _sample_resume_data()
        for meta in draft["sectionMeta"]:
            if meta["key"] == "personalProjects":
                meta["order"] = 2
            elif meta["key"] == "workExperience":
                meta["order"] = 3
        custom_settings = {
            **DEFAULT_TEMPLATE_SETTINGS,
            "accentColor": "red",
            "compactMode": False,
            "margins": {"top": 12, "bottom": 12, "left": 12, "right": 12},
        }

        html_resp = client.post(
            "/api/master-resumes/pt/preview-html",
            json={
                "structured_data": draft,
                "template_settings": custom_settings,
            },
        )
        self.assertEqual(html_resp.status_code, 200)
        html_body = html_resp.json()
        self.assertEqual(html_body["slot"], "pt")
        self.assertEqual(html_body["template_settings"]["accentColor"], "red")
        rendered_html = html_body["html"]
        self.assertIn("Maria Silva", rendered_html)
        self.assertIn("#DC2626", rendered_html)
        # Ordem reordenada: Projetos aparece antes de Experiência no HTML
        self.assertLess(
            rendered_html.index("OpenMonitor"),
            rendered_html.index("Acme Tecnologia"),
        )

        # Preview PDF POST com payload unsaved
        pdf_resp = client.post(
            "/api/master-resumes/pt/preview-pdf",
            json={
                "structured_data": draft,
                "template_settings": custom_settings,
            },
        )
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp.headers["content-type"], "application/pdf")
        self.assertTrue(pdf_resp.content.startswith(b"%PDF-1.4"))
        self.assertEqual(len(fake_pdf.calls), 1)
        self.assertEqual(fake_pdf.calls[0]["lang"], "pt")
        self.assertEqual(fake_pdf.calls[0]["template_settings"]["accentColor"], "red")

        # Salva e testa GET /api/master-resumes/pt/pdf
        save_resp = client.put(
            "/api/master-resumes/pt",
            json={
                "structured_data": draft,
                "template_settings": custom_settings,
                "mark_ready": True,
            },
        )
        self.assertEqual(save_resp.status_code, 200)

        get_pdf = client.get("/api/master-resumes/pt/pdf")
        self.assertEqual(get_pdf.status_code, 200)
        self.assertEqual(get_pdf.headers["content-type"], "application/pdf")
        self.assertEqual(len(fake_pdf.calls), 2)

    def test_put_rejects_empty_resume_or_invalid_mark_ready(self) -> None:
        client = self._make_client()
        empty_resp = client.put(
            "/api/master-resumes/pt",
            json={"structured_data": {}, "mark_ready": True},
        )
        self.assertEqual(empty_resp.status_code, 400)

        bad_flag = client.put(
            "/api/master-resumes/pt",
            json={"structured_data": _sample_resume_data(), "mark_ready": "yes"},
        )
        self.assertEqual(bad_flag.status_code, 400)


if __name__ == "__main__":
    unittest.main()
