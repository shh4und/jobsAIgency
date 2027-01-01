"""Testes da FUT-3 — Geração de perfil.json a partir do Currículo Master + até 2 docs + texto livre."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from starlette.testclient import TestClient

from src.config import CandidateProfile, Settings
from src.db import JobRepository
from src.onboarding.profile_extractor import (
    evaluate_essential_profile_fields,
    verify_and_sanitize_profile_draft,
)
from src.resume.engine.ingestion import MAX_RESUME_UPLOAD_BYTES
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
            id=f"gen-profile-{len(self.calls)}",
            model=kwargs.get("model", "google/gemini-2.5-flash"),
            provider="openrouter",
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage={
                "prompt_tokens": 1100,
                "completion_tokens": 620,
                "cost": 0.0042,
            },
        )

    async def close(self) -> None:
        return None


def _sample_profile_dict(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": 2,
        "target_seniority": ["Pleno", "Mid-Level"],
        "personal": {
            "full_name": "Marina Costa",
            "preferred_name": "Marina",
            "email": "marina.costa@devmail.org",
            "phone": "+5511977776666",
            "date_of_birth": None,
            "nationality": "Brasileira",
            "pronouns": None,
            "cpf": None,
            "national_id": None,
            "city": "Campinas",
            "state": "SP",
            "country": "Brasil",
            "zip_code": "13010-100",
        },
        "links": {
            "github": "https://github.com/marinacosta",
            "linkedin": "https://linkedin.com/in/marinacosta",
            "portfolio": None,
            "other": {},
        },
        "tech_stack": {
            "primary_role": "Backend Python Engineer",
            "seniority": "mid",
            "total_years_of_experience": 4.0,
            "skills": [
                {
                    "name": "Python",
                    "years_of_experience": 4.0,
                    "level": "advanced",
                    "last_used_year": 2026,
                    "professional": True,
                },
                {
                    "name": "FastAPI",
                    "years_of_experience": 3.0,
                    "level": "advanced",
                    "last_used_year": 2026,
                    "professional": True,
                },
            ],
            "familiar_concepts": ["Kubernetes"],
            "certifications": ["AWS Cloud Practitioner"],
        },
        "experience": [
            {
                "role": "Backend Engineer",
                "company": "NuvemPay",
                "employment_type": "CLT",
                "location": "Remoto",
                "start_date": "2022-03",
                "end_date": None,
                "current": True,
                "highlights": ["Desenvolveu APIs Python/FastAPI com alta disponibilidade."],
            }
        ],
        "education": [
            {
                "institution": "UNICAMP",
                "degree": "Bacharelado",
                "field_of_study": "Ciência da Computação",
                "start_date": "2018",
                "end_date": "2021",
                "status": "Concluído",
                "focus_areas": [],
                "gpa_local": None,
                "gpa_local_scale": 10.0,
                "gpa_us": None,
            }
        ],
        "projects": [],
        "languages": [
            {"language": "Português", "proficiency": "native"},
            {"language": "Inglês", "proficiency": "advanced"},
        ],
        "salary": {
            "currency": "BRL",
            "period": "monthly",
            "contract_types": ["CLT", "PJ"],
            "minimum": 11000.0,
            "target": 13500.0,
            "pj_minimum": None,
            "pj_target": None,
            "has_active_cnpj": None,
            "has_pj_experience": None,
            "negotiable": True,
            "usd_minimum": None,
            "usd_target": None,
            "usd_period": "monthly",
            "usd_brl_rate": None,
            "eur_minimum": None,
            "eur_target": None,
            "eur_period": "monthly",
            "eur_brl_rate": None,
            "accept_min_offer_above": None,
            "last_remuneration": None,
            "last_benefits": None,
            "prefer_not_disclose_last_salary": True,
            "max_salary_multiplier_hitl": None,
        },
        "location": {
            "current_location": "Campinas, SP, Brasil",
            "work_models": ["remote", "hybrid"],
            "hybrid_cities": ["Campinas"],
            "onsite_cities": [],
            "willing_to_relocate": False,
            "willing_to_travel": False,
            "require_explicit_work_model_for_remote": False,
            "relocation_targets": [],
            "accepted_timezones": ["America/Sao_Paulo"],
            "work_authorization": [
                {"country": "Brasil", "authorized": True, "requires_sponsorship": False}
            ],
            "notice_period_days": 30,
            "available_from": None,
        },
        "diversity": {
            "is_pcd": False,
            "pcd_types": [],
            "pcd_has_medical_report": None,
            "biological_sex": None,
            "gender_identity": None,
            "sexual_orientation": None,
            "race_ethnicity": None,
        },
        "summary": "Engenheira Backend especializada em Python e FastAPI.",
        "open_questions": {},
        "strict_constraints": {
            "unknown_answer_policy": "leave_blank_and_flag_hitl",
            "never_claim_skills": ["Java"],
            "require_human_review_for": [],
            "forbidden_actions": [],
            "fixed_answers": {},
            "rules": [],
        },
    }
    base.update(overrides)
    return base


class TestProfileGroundingAndChecklist(unittest.TestCase):
    def test_strips_placeholders_and_ungrounded_sensitive_fields(self) -> None:
        source_text = (
            "Marina Costa\n"
            "marina.costa@devmail.org | github.com/marinacosta\n"
            "Campinas, SP\n"
            "Experiência: Backend Engineer na NuvemPay (2022-03 - atual). Python, FastAPI.\n"
        )
        hallucinated = _sample_profile_dict()
        hallucinated["personal"]["phone"] = "+5511999999999"  # placeholder
        hallucinated["personal"]["zip_code"] = "00000-000"  # placeholder
        hallucinated["personal"]["cpf"] = "123.456.789-00"  # ungrounded/placeholder
        hallucinated["salary"]["minimum"] = 12000.0  # not in source
        hallucinated["salary"]["target"] = 15000.0  # not in source
        hallucinated["diversity"]["is_pcd"] = True  # not mentioned in source
        hallucinated["diversity"]["race_ethnicity"] = "parda"
        hallucinated["tech_stack"]["skills"].append(
            {
                "name": "Rust",
                "years_of_experience": 2.0,
                "level": "intermediate",
                "last_used_year": 2025,
                "professional": True,
            }
        )

        sanitized, report, warnings = verify_and_sanitize_profile_draft(
            source_text, hallucinated
        )

        self.assertFalse(report.strict_checks_passed)
        self.assertEqual(sanitized["personal"]["email"], "marina.costa@devmail.org")
        self.assertEqual(sanitized["personal"]["phone"], "")
        self.assertEqual(sanitized["personal"]["zip_code"], "")
        self.assertIsNone(sanitized["personal"]["cpf"])
        self.assertIsNone(sanitized["salary"]["minimum"])
        self.assertIsNone(sanitized["salary"]["target"])
        self.assertFalse(sanitized["diversity"]["is_pcd"])
        self.assertIsNone(sanitized["diversity"]["race_ethnicity"])
        self.assertEqual(
            [s["name"] for s in sanitized["tech_stack"]["skills"]],
            ["Python", "FastAPI"],
        )
        self.assertIn("Rust", report.ungrounded_skills_removed)
        self.assertTrue(any("anti-alucinação" in w.lower() for w in warnings))

        missing, checks = evaluate_essential_profile_fields(sanitized)
        self.assertIn("personal.phone", missing)
        self.assertIn("personal.zip_code", missing)
        self.assertNotIn("personal.email", missing)
        self.assertGreaterEqual(len(checks), 10)

    def test_preserves_operational_data_grounded_in_context_notes(self) -> None:
        source_text = (
            "Marina Costa - marina.costa@devmail.org - (11) 97777-6666\n"
            "CEP 13010-100, Campinas/SP. github.com/marinacosta linkedin.com/in/marinacosta\n"
            "Backend Engineer na NuvemPay (2022-03 - atual) com Python e FastAPI.\n"
            "Pretensão CLT entre 11k e 13,5k mensal. Aceito PJ. Aviso prévio de 30 dias.\n"
            "Não sou PcD."
        )
        candidate = _sample_profile_dict()
        sanitized, report, _warnings = verify_and_sanitize_profile_draft(
            source_text, candidate
        )

        self.assertTrue(report.strict_checks_passed)
        self.assertEqual(sanitized["personal"]["phone"], "+5511977776666")
        self.assertEqual(sanitized["personal"]["zip_code"], "13010-100")
        self.assertEqual(sanitized["salary"]["minimum"], 11000.0)
        self.assertEqual(sanitized["salary"]["target"], 13500.0)
        missing, _checks = evaluate_essential_profile_fields(sanitized)
        self.assertEqual(missing, [])


class TestOnboardingProfileApi(unittest.TestCase):
    def _make_settings(self, tmp: Path) -> Settings:
        return Settings(
            DATA_DIR=tmp,
            DB_PATH=tmp / "jobs.db",
            PROFILE_PATH=tmp / "perfil.json",
            OPENROUTER_API_KEY="sk-or-test-key",
            TAILORING_MODEL="anthropic/claude-haiku-5.5",
            TRIAGE_MODEL="deepseek/deepseek-chat",
        )

    def test_recommended_models_profile_extraction_reflects_refactored_scope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = self._make_settings(Path(td))
            app = create_app(settings_provider=lambda: settings)
            with TestClient(app) as client:
                resp = client.get(
                    "/api/onboarding/recommended-models",
                    params={"task": "profile_extraction"},
                )
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertEqual(data["task"], "profile_extraction")
                all_text = json.dumps(data, ensure_ascii=False).lower()
                self.assertNotIn("3 currículos", all_text)
                self.assertNotIn("2–3 cvs", all_text)
                self.assertIn("currículo master", all_text)

    def test_extract_profile_from_master_slot_two_docs_and_free_text_never_writes_disk(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            settings = self._make_settings(tmp)
            with JobRepository(settings.DB_PATH) as repo:
                repo.upsert_master_resume(
                    "pt",
                    language="pt-BR",
                    title="CV Master Marina",
                    source_filename="marina_master_pt.pdf",
                    raw_text=(
                        "Marina Costa\n"
                        "marina.costa@devmail.org | (11) 97777-6666 | Campinas, SP\n"
                        "github.com/marinacosta | linkedin.com/in/marinacosta\n"
                        "Backend Engineer na NuvemPay (2022-03 - Atual) — Python, FastAPI.\n"
                        "UNICAMP — Bacharelado em Ciência da Computação (2018-2021).\n"
                    ),
                    structured_data={
                        "personalInfo": {
                            "name": "Marina Costa",
                            "email": "marina.costa@devmail.org",
                            "phone": "(11) 97777-6666",
                            "location": "Campinas, SP",
                            "github": "https://github.com/marinacosta",
                            "linkedin": "https://linkedin.com/in/marinacosta",
                        },
                        "workExperience": [
                            {
                                "id": 1,
                                "title": "Backend Engineer",
                                "company": "NuvemPay",
                                "years": "2022-03 - Atual",
                                "description": ["Desenvolveu APIs Python e FastAPI."],
                            }
                        ],
                        "education": [
                            {
                                "id": 1,
                                "institution": "UNICAMP",
                                "degree": "Bacharelado em Ciência da Computação",
                                "years": "2018 - 2021",
                            }
                        ],
                        "additional": {
                            "technicalSkills": ["Python", "FastAPI"],
                            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
                            "certificationsTraining": ["AWS Cloud Practitioner"],
                        },
                    },
                    is_reviewed=True,
                )

            fake_client = _FakeAsyncOpenAI(
                [json.dumps({"profile": _sample_profile_dict(), "extraction_warnings": []})]
            )
            app = create_app(settings_provider=lambda: settings)
            app.state.onboarding_openai_client = fake_client

            with TestClient(app) as client:
                resp = client.post(
                    "/api/onboarding/extract-profile",
                    data={
                        "master_slot": "pt",
                        "context_text": (
                            "CEP 13010-100. Pretensão CLT 11000 a 13500 mensal, aceito PJ. "
                            "Aviso prévio de 30 dias. Nunca declarar Java."
                        ),
                        "model": "google/gemini-2.5-flash",
                    },
                    files=[
                        (
                            "context_files",
                            (
                                "linkedin_notes.md",
                                b"Perfil LinkedIn: foco em arquitetura Python/FastAPI e Kubernetes.",
                                "text/markdown",
                            ),
                        ),
                        (
                            "context_files",
                            (
                                "preferencias.txt",
                                b"Modelo remoto ou hibrido em Campinas. Autorizada a trabalhar no Brasil.",
                                "text/plain",
                            ),
                        ),
                    ],
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                body = resp.json()

            # Nunca grava perfil.json em disco durante a extração
            self.assertFalse(settings.PROFILE_PATH.exists())

            # Validação de schema + fontes + custo registrado em jobs.db
            CandidateProfile.model_validate(body["draft_profile"])
            self.assertEqual(body["missing_essential_fields"], [])
            self.assertEqual(len(body["sources_used"]), 4)
            self.assertEqual(
                [s["kind"] for s in body["sources_used"]],
                ["primary_resume", "context_document", "context_document", "context_text"],
            )
            self.assertEqual(body["model"], "google/gemini-2.5-flash")
            self.assertEqual(len(fake_client.calls), 1)
            sent_prompt = fake_client.calls[0]["messages"][1]["content"]
            self.assertIn("marina_master_pt.pdf", sent_prompt)
            self.assertIn("linkedin_notes.md", sent_prompt)
            self.assertIn("preferencias.txt", sent_prompt)
            self.assertIn("CEP 13010-100", sent_prompt)

            with JobRepository(settings.DB_PATH) as repo:
                events = repo.list_llm_usage_events(stage="onboarding-profile")
                self.assertEqual(events["total"], 1)
                self.assertEqual(events["items"][0]["stage"], "onboarding-profile")

    def test_rejects_more_than_two_context_documents_and_oversized_upload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = self._make_settings(Path(td))
            app = create_app(settings_provider=lambda: settings)
            app.state.onboarding_openai_client = _FakeAsyncOpenAI([])

            with TestClient(app) as client:
                too_many = client.post(
                    "/api/onboarding/extract-profile",
                    data={"context_text": "Contexto livre suficiente para teste de limite."},
                    files=[
                        ("context_files", ("doc1.txt", b"Nota 1", "text/plain")),
                        ("context_files", ("doc2.txt", b"Nota 2", "text/plain")),
                        ("context_files", ("doc3.txt", b"Nota 3", "text/plain")),
                    ],
                )
                self.assertEqual(too_many.status_code, 400)
                self.assertIn("máximo 2", too_many.json()["error"])

                oversized = client.post(
                    "/api/onboarding/extract-profile",
                    files=[
                        (
                            "context_files",
                            (
                                "grande.txt",
                                b"a" * (MAX_RESUME_UPLOAD_BYTES + 10),
                                "text/plain",
                            ),
                        )
                    ],
                )
                self.assertEqual(oversized.status_code, 413)

    def test_empty_master_slot_returns_409_and_standalone_retries_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = self._make_settings(Path(td))
            fake_client = _FakeAsyncOpenAI(
                [
                    "not valid json at all",
                    json.dumps({"profile": _sample_profile_dict(), "extraction_warnings": []}),
                ]
            )
            app = create_app(settings_provider=lambda: settings)
            app.state.onboarding_openai_client = fake_client

            with TestClient(app) as client:
                conflict = client.post(
                    "/api/onboarding/extract-profile",
                    json={"master_slot": "pt"},
                )
                self.assertEqual(conflict.status_code, 409)

                standalone = client.post(
                    "/api/onboarding/extract-profile",
                    json={
                        "resume_text": (
                            "Marina Costa | marina.costa@devmail.org | +5511977776666\n"
                            "CEP 13010-100 Campinas, SP | github.com/marinacosta\n"
                            "Backend Engineer na NuvemPay (2022-03 - atual) com Python e FastAPI.\n"
                            "Pretensão CLT 11000 a 13500."
                        ),
                    },
                )
                self.assertEqual(standalone.status_code, 200, standalone.text)
                self.assertEqual(len(fake_client.calls), 2)
                self.assertEqual(
                    standalone.json()["draft_profile"]["personal"]["full_name"],
                    "Marina Costa",
                )

    def test_put_profile_creates_automatic_backup_on_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            settings = self._make_settings(tmp)
            app = create_app(settings_provider=lambda: settings)

            with TestClient(app) as client:
                first = _sample_profile_dict()
                r1 = client.put("/api/config/profile", json=first)
                self.assertEqual(r1.status_code, 200)
                backups_dir = tmp / "backups"
                self.assertFalse(backups_dir.exists())

                second = _sample_profile_dict()
                second["personal"]["preferred_name"] = "Mari"
                r2 = client.put("/api/config/profile", json=second)
                self.assertEqual(r2.status_code, 200)
                self.assertTrue(backups_dir.is_dir())
                backups = list(backups_dir.glob("perfil_*.json"))
                self.assertEqual(len(backups), 1)
                old_saved = json.loads(backups[0].read_text(encoding="utf-8"))
                self.assertEqual(old_saved["personal"]["preferred_name"], "Marina")


if __name__ == "__main__":
    unittest.main()
