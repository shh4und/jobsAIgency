"""Testes da FUT-5 — Cover Letter & Interview Prep nativos (motor, persistência e API)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from starlette.testclient import TestClient

from src.config import JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.resume.engine.cover_letter import sanitize_cover_letter_text
from src.resume.engine.model_recommendations import get_recommended_models
from src.resume.engine.renderer import render_cover_letter_html
from src.server.app import create_app


class _FakeAsyncOpenAI:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create),
        )

    async def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        content = self._responses.pop(0) if self._responses else "{}"
        return SimpleNamespace(
            id=f"gen-career-kit-{len(self.calls)}",
            model=kwargs.get("model", "google/gemini-2.5-flash"),
            provider="openrouter",
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage={
                "prompt_tokens": 950,
                "completion_tokens": 410,
                "cost": 0.0028,
            },
        )

    async def close(self) -> None:
        return None


class _FakeCoverLetterPdfRenderer:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def render_cover_letter_pdf_bytes(
        self,
        cover_letter: str,
        **kwargs: Any,
    ) -> bytes:
        self.calls.append({"cover_letter": cover_letter, **kwargs})
        return b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"

    async def aclose(self) -> None:
        return None


def _sample_tailored_resume() -> dict[str, Any]:
    return {
        "personalInfo": {
            "name": "Marina Costa",
            "title": "Engenheira Backend Python",
            "email": "marina.costa@devmail.org",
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
                    "Desenvolveu APIs de conciliação em FastAPI reduzindo latência p95 em 35%.",
                    "Implementou filas assíncronas com PostgreSQL e Redis para 120k eventos/dia.",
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
        "personalProjects": [
            {
                "id": 1,
                "name": "LedgerGuard",
                "role": "Autora",
                "years": "2024",
                "description": ["Ferramenta CLI de auditoria de webhooks financeiros em Python."],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {
            "technicalSkills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Redis"],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": [],
            "awards": [],
        },
    }


def _sample_interview_prep_json() -> str:
    return json.dumps(
        {
            "role_fit_analysis": [
                "Experiência comprovada em APIs FastAPI com redução de latência p95 em 35% na NuvemPay.",
                "Domínio prático de PostgreSQL e Redis em alta vazão (120k eventos/dia).",
            ],
            "resume_questions": [
                {
                    "question": "Como você diagnosticou e reduziu a latência p95 em 35% nas APIs de conciliação?",
                    "focus_area": "Performance em FastAPI e bancos relacionais",
                    "suggested_answer_points": [
                        "Explique o gargalo medido antes da otimização na NuvemPay.",
                        "Detalhe os ajustes de queries PostgreSQL e paralelismo assíncrono.",
                    ],
                }
            ],
            "project_follow_ups": [
                {
                    "question": "No LedgerGuard, como você lidou com idempotência e retentativas de webhooks?",
                    "focus_area": "Projeto pessoal LedgerGuard",
                    "suggested_answer_points": [
                        "Descreva a validação de assinaturas e o registro de eventos processados.",
                    ],
                }
            ],
            "skill_gaps": [
                {
                    "skill": "Kubernetes",
                    "why_it_matters": "A vaga menciona orquestração de serviços em Kubernetes.",
                    "preparation_suggestion": "Revise conceitos de Deployment, Probes e HPA e explique sua base atual em Docker sem afirmar produção em Kubernetes.",
                }
            ],
            "talking_points": [
                "Trajetória focada em confiabilidade financeira com Python, FastAPI e PostgreSQL.",
            ],
        },
        ensure_ascii=False,
    )


class TestCoverLetterAndInterviewPrep(unittest.TestCase):
    def _make_settings(self, tmpdir: Path, *, api_key: str = "sk-test-key") -> Settings:
        return Settings(
            DB_PATH=tmpdir / "jobs.db",
            RESUMES_DIR=tmpdir / "resumes",
            PROFILE_PATH=tmpdir / "perfil.json",
            OPENROUTER_API_KEY=api_key,
            TAILORING_MODEL="google/gemini-2.5-flash",
            TRIAGE_MODEL="google/gemini-2.5-flash-lite",
        )

    def _seed_job(
        self,
        repo: JobRepository,
        *,
        slug: str,
        with_tailored: bool = True,
        raw_jd: str = "Procuramos Engenheira Backend Python (FastAPI, PostgreSQL, Kubernetes) para evoluir plataforma de pagamentos.",
    ) -> str:
        url = f"https://example.com/jobs/{slug}"
        job_id = hashlib.sha256(url.encode("utf-8")).hexdigest()
        repo.upsert_job(
            JobPosting(
                id=job_id,
                title="Engenheira Backend Python Pleno",
                company="FinScale",
                url=url,
                canonical_url=url,
                source_platform="linkedin",
                status=JobStatus.CV_READY if with_tailored else JobStatus.TRIAGED_IN,
                raw_jd=raw_jd,
                ats_score=84.5 if with_tailored else None,
                ats_details=(
                    {"overall_score": 84.5, "missing_keywords": ["Kubernetes", "Kafka"]}
                    if with_tailored
                    else None
                ),
            )
        )
        if with_tailored:
            repo.upsert_tailored_resume(
                job_id=job_id,
                master_slot="pt",
                language="pt",
                structured_data=_sample_tailored_resume(),
                ats_score=84.5,
                ats_details={"overall_score": 84.5, "missing_keywords": ["Kubernetes", "Kafka"]},
            )
        return job_id

    def test_sanitize_cover_letter_and_html_render(self) -> None:
        raw = "```text\nOlá equipe FinScale — tenho grande interesse.\n\n\n\nAtenciosamente,\nMarina Costa\n```"
        cleaned = sanitize_cover_letter_text(raw)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("—", cleaned)
        self.assertNotIn("\n\n\n", cleaned)
        self.assertIn("Marina Costa", cleaned)

        html_doc = render_cover_letter_html(
            cleaned,
            personal_info=_sample_tailored_resume()["personalInfo"],
            job_title="Engenheira Backend Python",
            company="FinScale",
            lang="pt",
        )
        self.assertIn("Marina Costa", html_doc)
        self.assertIn("FinScale", html_doc)
        self.assertIn("marina.costa@devmail.org", html_doc)

    def test_recommended_models_cover_letter_and_interview_prep(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = self._make_settings(Path(td))
            cl = get_recommended_models(settings, task="cover_letter")
            ip = get_recommended_models(settings, task="interview_prep")
            self.assertEqual(cl["task"], "cover_letter")
            self.assertTrue(len(cl["models"]) >= 3)
            self.assertEqual(ip["task"], "interview_prep")
            self.assertTrue(len(ip["models"]) >= 3)

    def test_db_idempotent_migration_and_preservation_on_retailor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy.db"
            # Cria tabela tailored_resumes no formato antigo (sem colunas de cover_letter / interview_prep)
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                CREATE TABLE tailored_resumes (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL UNIQUE,
                    master_slot TEXT NOT NULL CHECK (master_slot IN ('pt', 'en')),
                    language TEXT NOT NULL,
                    prompt_id TEXT,
                    model TEXT,
                    headline_applied TEXT,
                    structured_json TEXT NOT NULL,
                    template_settings TEXT,
                    job_keywords_json TEXT,
                    ats_score REAL,
                    ats_details_json TEXT,
                    warnings_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO tailored_resumes (
                    id, job_id, master_slot, language, structured_json, created_at, updated_at
                ) VALUES ('tr-1', 'job-legacy', 'pt', 'pt', '{}', '2026-12-28T00:00:00Z', '2026-12-28T00:00:00Z')
                """
            )
            conn.commit()
            conn.close()

            with JobRepository(db_path) as repo:
                rec = repo.get_tailored_resume_by_job("job-legacy")
                self.assertIsNotNone(rec)
                assert rec is not None
                self.assertIsNone(rec["cover_letter"])
                self.assertIsNone(rec["interview_prep"])

                repo.save_tailored_cover_letter("job-legacy", "Olá equipe!", model="google/gemini-2.5-flash")
                repo.save_tailored_interview_prep(
                    "job-legacy",
                    {"role_fit_analysis": ["Forte aderência"]},
                    model="anthropic/claude-sonnet-4.5",
                )

                # Re-tailor não deve apagar cover_letter nem interview_prep já salvos
                repo.upsert_tailored_resume(
                    job_id="job-legacy",
                    master_slot="pt",
                    language="pt",
                    structured_data={"summary": "Atualizado"},
                )
                after = repo.get_tailored_resume_by_job("job-legacy")
                assert after is not None
                self.assertEqual(after["cover_letter"], "Olá equipe!")
                self.assertEqual(after["interview_prep"], {"role_fit_analysis": ["Forte aderência"]})

    def test_career_kit_api_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmpdir = Path(td)
            settings = self._make_settings(tmpdir)
            with JobRepository(settings.DB_PATH) as repo:
                job_ok = self._seed_job(repo, slug="fut5-ok", with_tailored=True)
                job_no_cv = self._seed_job(repo, slug="fut5-no-cv", with_tailored=False)

            app = create_app(settings_provider=lambda: settings)
            fake_llm = _FakeAsyncOpenAI(
                responses=[
                    "Olá equipe FinScale,\n\nA evolução da plataforma de pagamentos chamou minha atenção — especialmente pela escala.\n\nNa NuvemPay, reduzi a latência p95 em 35% com FastAPI e PostgreSQL.\n\nAtenciosamente,\nMarina Costa",
                    "not valid json at all",
                    _sample_interview_prep_json(),
                ]
            )
            fake_pdf = _FakeCoverLetterPdfRenderer()
            app.state.career_kit_openai_client = fake_llm
            app.state.career_kit_pdf_renderer = fake_pdf

            with TestClient(app) as client:
                # 1. Recommended models endpoints
                r_models = client.get("/api/onboarding/recommended-models?task=cover_letter")
                self.assertEqual(r_models.status_code, 200)
                self.assertEqual(r_models.json()["task"], "cover_letter")

                # 2. 404 para vaga inexistente
                r_404 = client.get("/api/jobs/does-not-exist/career-kit")
                self.assertEqual(r_404.status_code, 404)

                # 3. 409 quando vaga não tem currículo adaptado
                r_conflict = client.post(f"/api/jobs/{job_no_cv}/cover-letter/generate", json={})
                self.assertEqual(r_conflict.status_code, 409)

                # 4. GET inicial sem cover letter / interview prep
                r_get = client.get(f"/api/jobs/{job_ok}/career-kit")
                self.assertEqual(r_get.status_code, 200)
                body = r_get.json()
                self.assertTrue(body["has_tailored_resume"])
                self.assertEqual(body["language"], "pt")
                self.assertIsNone(body["cover_letter"])
                self.assertIsNone(body["interview_prep"])

                # 5. Gerar Cover Letter (remove em-dash, persiste e grava custo)
                r_cl = client.post(
                    f"/api/jobs/{job_ok}/cover-letter/generate",
                    json={
                        "model": "google/gemini-2.5-flash",
                        "custom_instructions": "Destacar experiência com sistemas financeiros.",
                    },
                )
                self.assertEqual(r_cl.status_code, 200)
                cl_data = r_cl.json()
                self.assertIn("NuvemPay", cl_data["cover_letter"])
                self.assertNotIn("—", cl_data["cover_letter"])
                self.assertGreater(cl_data["cover_letter_word_count"], 15)
                self.assertEqual(cl_data["cover_letter_model"], "google/gemini-2.5-flash")
                self.assertIn("Destacar experiência com sistemas financeiros.", fake_llm.calls[0]["messages"][1]["content"])

                # 6. Salvar edição manual da Cover Letter
                r_put = client.put(
                    f"/api/jobs/{job_ok}/cover-letter",
                    json={"cover_letter": "Olá FinScale,\n\nVersão revisada manualmente — pronta.\n\nMarina Costa"},
                )
                self.assertEqual(r_put.status_code, 200)
                self.assertIn("Versão revisada manualmente, pronta.", r_put.json()["cover_letter"])

                # 7. Exportar PDF da Cover Letter
                r_pdf = client.post(f"/api/jobs/{job_ok}/cover-letter/pdf", json={})
                self.assertEqual(r_pdf.status_code, 200)
                self.assertEqual(r_pdf.headers["content-type"], "application/pdf")
                self.assertTrue(r_pdf.content.startswith(b"%PDF-"))
                self.assertEqual(len(fake_pdf.calls), 1)

                # 8. Gerar Interview Prep (com retry automático de JSON inválido + missing_keywords no prompt)
                r_ip = client.post(
                    f"/api/jobs/{job_ok}/interview-prep/generate",
                    json={"model": "anthropic/claude-sonnet-4.5"},
                )
                self.assertEqual(r_ip.status_code, 200)
                ip_data = r_ip.json()
                self.assertIsNotNone(ip_data["interview_prep"])
                self.assertEqual(len(ip_data["interview_prep"]["resume_questions"]), 1)
                self.assertEqual(ip_data["interview_prep"]["skill_gaps"][0]["skill"], "Kubernetes")
                self.assertEqual(ip_data["interview_prep_model"], "anthropic/claude-sonnet-4.5")
                # Verifica que missing_keywords da ATS entraram no prompt
                self.assertIn("Kubernetes", fake_llm.calls[1]["messages"][1]["content"])

            # 9. Verifica registro de custo em llm_usage_events
            with JobRepository(settings.DB_PATH) as repo:
                rows = repo.conn.execute("SELECT stage FROM llm_usage_events").fetchall()
                stages = {row["stage"] for row in rows}
                self.assertIn("cover-letter", stages)
                self.assertIn("interview-prep", stages)


if __name__ == "__main__":
    unittest.main()
