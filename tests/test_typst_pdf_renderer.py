"""Testes da FUT-5 — Motor de PDF instantâneo via Typst (Rust) integrado ao NativePdfRenderer."""

from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from starlette.testclient import TestClient

from src.config import Settings
from src.resume.engine.renderer import NativePdfRenderer, resolve_typst_pdf_bin
from src.server.app import create_app


def _sample_resume() -> dict[str, Any]:
    return {
        "personalInfo": {
            "name": "Marina Costa",
            "title": "Engenheira Backend Python",
            "email": "marina@devmail.org",
            "phone": "+55 11 97777-6666",
            "location": "Campinas, SP",
            "linkedin": "linkedin.com/in/marinacosta",
            "github": "github.com/marinacosta",
        },
        "summary": "Engenheira backend com 4 anos de experiência em Python, FastAPI e PostgreSQL.",
        "workExperience": [
            {
                "id": 1,
                "title": "Engenheira Backend Pleno",
                "company": "NuvemPay",
                "location": "Remoto",
                "years": "Jan 2023 - Presente",
                "description": [
                    "Reduziu latência p95 em 35% nas APIs de conciliação financeira.",
                    "Implementou filas assíncronas com Redis e PostgreSQL para 120k eventos/dia.",
                ],
                "descriptionStyles": ["bullet", "bullet"],
            }
        ],
        "education": [
            {
                "id": 1,
                "institution": "UNICAMP",
                "degree": "Bacharelado em Ciência da Computação",
                "years": "2018 - 2022",
                "description": "",
            }
        ],
        "personalProjects": [],
        "additional": {
            "technicalSkills": ["Backend: Python, FastAPI", "Dados: PostgreSQL, Redis"],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": ["AWS Cloud Practitioner"],
            "awards": [],
        },
    }


class TestTypstPdfRenderer(unittest.TestCase):
    def test_typst_engine_missing_binary_behavior(self) -> None:
        missing = Path("/tmp/nonexistent-job-agent-typst-pdf-binary")
        renderer_strict = NativePdfRenderer(pdf_engine="typst", typst_pdf_bin=missing)

        async def _run_strict() -> None:
            try:
                # Patch resolve to simulate missing binary everywhere
                with self.assertRaises(RuntimeError):
                    renderer_strict._typst_worker = None
                    # Direct check via invalid binary path override
                    orig_resolve = __import__(
                        "src.resume.engine.renderer", fromlist=["resolve_typst_pdf_bin"]
                    ).resolve_typst_pdf_bin
                    import src.resume.engine.renderer as rmod

                    rmod.resolve_typst_pdf_bin = lambda _cfg=None: None
                    try:
                        await renderer_strict.render_resume_pdf_bytes(_sample_resume(), lang="pt")
                    finally:
                        rmod.resolve_typst_pdf_bin = orig_resolve
            finally:
                await renderer_strict.aclose()

        asyncio.run(_run_strict())

    def test_typst_worker_real_resume_and_cover_letter_pdf(self) -> None:
        typst_bin = resolve_typst_pdf_bin()
        if typst_bin is None:
            self.skipTest("Binário job-agent-typst-pdf não compilado neste ambiente.")

        async def _run() -> tuple[bytes, bytes, float | None]:
            renderer = NativePdfRenderer(pdf_engine="typst", typst_pdf_bin=typst_bin)
            try:
                resume_pdf = await renderer.render_resume_pdf_bytes(
                    _sample_resume(), lang="pt"
                )
                self.assertEqual(renderer.last_engine_used, "typst")

                cl_pdf = await renderer.render_cover_letter_pdf_bytes(
                    "Olá equipe FinScale,\n\nMinha experiência na NuvemPay com FastAPI e PostgreSQL conecta diretamente com a vaga.\n\nAtenciosamente,\nMarina Costa",
                    personal_info=_sample_resume()["personalInfo"],
                    job_title="Engenheira Backend Python",
                    company="FinScale",
                    lang="pt",
                )
                self.assertEqual(renderer.last_engine_used, "typst")
                return resume_pdf, cl_pdf, renderer.last_render_ms
            finally:
                await renderer.aclose()

        resume_pdf, cl_pdf, warm_ms = asyncio.run(_run())
        self.assertTrue(resume_pdf.startswith(b"%PDF-"))
        self.assertTrue(cl_pdf.startswith(b"%PDF-"))
        self.assertIsNotNone(warm_ms)

        resume_reader = PdfReader(io.BytesIO(resume_pdf))
        resume_text = "\n".join(p.extract_text() or "" for p in resume_reader.pages)
        self.assertIn("Marina Costa", resume_text)
        self.assertIn("NuvemPay", resume_text)

        cl_reader = PdfReader(io.BytesIO(cl_pdf))
        cl_text = "\n".join(p.extract_text() or "" for p in cl_reader.pages)
        self.assertIn("FinScale", cl_text)
        self.assertIn("Marina Costa", cl_text)

    def test_settings_and_services_health_expose_pdf_engine(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmpdir = Path(td)
            settings = Settings(
                DB_PATH=tmpdir / "jobs.db",
                RESUMES_DIR=tmpdir / "resumes",
                PROFILE_PATH=tmpdir / "perfil.json",
                PDF_ENGINE="auto",
            )
            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                r_cfg = client.get("/api/config/settings")
                self.assertEqual(r_cfg.status_code, 200)
                self.assertEqual(r_cfg.json()["PDF_ENGINE"], "auto")

                r_svc = client.get("/api/services/status")
                self.assertEqual(r_svc.status_code, 200)
                engine_info = r_svc.json()["native_resume_engine"]
                self.assertEqual(engine_info["pdf_engine"], "auto")
                self.assertIn("typst_available", engine_info)
                if resolve_typst_pdf_bin() is not None:
                    self.assertTrue(engine_info["typst_available"])
                    self.assertEqual(engine_info["renderer"], "typst_swiss_single")


if __name__ == "__main__":
    unittest.main()
