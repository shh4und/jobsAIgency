"""Testes da Fase FUT-2 (Fluxo 2 — Extração Estruturada via LLM & Sugestão de Modelos)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from starlette.testclient import TestClient

from src.config import Settings
from src.db import JobRepository
from src.resume.engine.extractor import verify_and_sanitize_extraction
from src.resume.engine.model_recommendations import get_recommended_models
from src.server.app import create_app


_SAMPLE_PT_RAW_TEXT = """# Maria Silva
Engenheira de Software Backend
maria@example.com | +55 (11) 99999-0000 | São Paulo, Brasil
linkedin.com/in/mariasilva | github.com/mariasilva

## Resumo
Engenheira de software com 5 anos de experiência em Python, Go e sistemas distribuídos.

## Experiência
### Engenheira de Software — Acme Tecnologia — Jan 2022 - Atual
São Paulo, Brasil
- Desenvolveu APIs REST em Python e FastAPI atendendo 50k requisições por dia.
- Reduziu latência p95 em 35% com otimização de consultas PostgreSQL e cache Redis.

## Formação
- Bacharelado em Ciência da Computação — Universidade de São Paulo — 2017 - 2021

## Projetos
### OpenMonitor — Criadora — 2023 - 2024
github.com/mariasilva/openmonitor
- Painel de observabilidade em TypeScript, Node.js e Go.

## Habilidades Técnicas
Linguagens: Python, TypeScript, Go, C++
Dados: PostgreSQL, Redis

## Idiomas
Português (Nativo), Inglês (Avançado)

## Certificações
AWS Certified Developer
"""


def _valid_extracted_payload() -> dict[str, Any]:
    return {
        "personalInfo": {
            "name": "Maria Silva",
            "title": "Engenheira de Software Backend",
            "email": "maria@example.com",
            "phone": "+55 11 99999-0000",
            "location": "São Paulo, Brasil",
            "website": None,
            "linkedin": "https://linkedin.com/in/mariasilva",
            "github": "https://github.com/mariasilva",
        },
        "summary": "Engenheira de software com 5 anos de experiência em Python, Go e sistemas distribuídos.",
        "workExperience": [
            {
                "id": 1,
                "title": "Engenheira de Software",
                "company": "Acme Tecnologia",
                "location": "São Paulo, Brasil",
                "years": "Jan 2022 - Atual",
                "description": [
                    "Desenvolveu APIs REST em Python e FastAPI atendendo 50k requisições por dia.",
                    "Reduziu latência p95 em 35% com otimização de consultas PostgreSQL e cache Redis.",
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
                "description": [
                    "Painel de observabilidade em TypeScript, Node.js e Go.",
                ],
                "descriptionStyles": ["bullet"],
            }
        ],
        "additional": {
            "technicalSkills": [
                "Linguagens: Python, TypeScript, Go, C++",
                "Dados: PostgreSQL, Redis",
            ],
            "languages": ["Português (Nativo)", "Inglês (Avançado)"],
            "certificationsTraining": ["AWS Certified Developer"],
            "awards": [],
        },
        "customSections": {},
    }


class _SequentialFakeAsyncOpenAI:
    def __init__(self, responses: list[str | dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    async def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        payload = self._responses[idx]
        content = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False)
        )
        return SimpleNamespace(
            id=f"gen-extract-{len(self.calls):03d}",
            model=kwargs.get("model", "google/gemini-2.5-flash"),
            provider="openrouter",
            usage={
                "prompt_tokens": 510,
                "completion_tokens": 420,
                "cost": 0.0018,
            },
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        )

    async def close(self) -> None:
        return None


class TestRecommendedModelsCatalog(unittest.TestCase):
    def _make_settings(self, **overrides: Any) -> Settings:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            params: dict[str, Any] = {
                "_env_file": None,
                "DATA_DIR": root,
                "DB_PATH": root / "jobs.db",
                "CHROMIUM_USER_DATA_DIR": root / "chromium",
                "OPENROUTER_API_KEY": "sk-or-test",
            }
            params.update(overrides)
            return Settings(**params)

    def test_returns_presets_for_all_tasks_and_deduplicates_configured_models(self) -> None:
        settings = self._make_settings(
            TAILORING_MODEL="google/gemini-2.5-flash",
            TRIAGE_MODEL="deepseek/deepseek-v4.1-flash-1214",
        )
        for task in (
            "resume_extraction",
            "resume_translation",
            "profile_extraction",
            "question_drafting",
        ):
            payload = get_recommended_models(settings, task=task)
            self.assertEqual(payload["task"], task)
            self.assertTrue(payload["default_model"])
            models = payload["models"]
            self.assertGreaterEqual(len(models), 3)
            model_ids = [m["model"] for m in models]
            # Sem duplicatas quando TAILORING_MODEL já está na lista padrão
            self.assertEqual(len(model_ids), len(set(model_ids)))
            self.assertIn("deepseek/deepseek-v4.1-flash-1214", model_ids)
            self.assertEqual(sum(1 for m in models if m["is_default"]), 1)

    def test_includes_custom_tailoring_model_when_distinct(self) -> None:
        settings = self._make_settings(TAILORING_MODEL="anthropic/claude-haiku-5.5")
        payload = get_recommended_models(settings, task="resume_extraction")
        by_id = {m["id"]: m for m in payload["models"]}
        self.assertIn("configured_tailoring", by_id)
        self.assertEqual(by_id["configured_tailoring"]["model"], "anthropic/claude-haiku-5.5")

    def test_rejects_unknown_task(self) -> None:
        settings = self._make_settings()
        with self.assertRaises(ValueError):
            get_recommended_models(settings, task="unknown_task")


class TestAntiHallucinationVerification(unittest.TestCase):
    def test_passes_cleanly_for_fully_grounded_extraction(self) -> None:
        final, report, warnings = verify_and_sanitize_extraction(
            _SAMPLE_PT_RAW_TEXT,
            _valid_extracted_payload(),
            target_slot="pt",
        )
        self.assertTrue(report.strict_checks_passed)
        self.assertEqual(warnings, [])
        self.assertEqual(final["personalInfo"]["email"], "maria@example.com")
        self.assertEqual(final["personalInfo"]["phone"], "+55 11 99999-0000")
        self.assertEqual(
            final["personalInfo"]["linkedin"],
            "https://linkedin.com/in/mariasilva",
        )
        self.assertEqual(
            final["additional"]["technicalSkills"],
            [
                "Linguagens: Python, TypeScript, Go, C++",
                "Dados: PostgreSQL, Redis",
            ],
        )
        meta_by_key = {m["key"]: m["displayName"] for m in final["sectionMeta"]}
        self.assertEqual(meta_by_key["workExperience"], "Experiência")
        self.assertEqual(meta_by_key["education"], "Formação")

    def test_strips_invented_contacts_urls_skills_and_flags_dates_and_entities(self) -> None:
        hallucinated = _valid_extracted_payload()
        hallucinated["personalInfo"]["email"] = "invented@hallucination.io"
        hallucinated["personalInfo"]["phone"] = "+1 555 010-9999"
        hallucinated["personalInfo"]["website"] = "https://invented-portfolio.dev"
        hallucinated["personalInfo"]["title"] = "N/A"
        hallucinated["workExperience"][0]["id"] = 0
        hallucinated["workExperience"][0]["company"] = "MegaCorp Inventada"
        hallucinated["workExperience"][0]["years"] = "Jan 2018 - Atual"
        hallucinated["education"][0]["institution"] = "MIT Fictício"
        hallucinated["education"][0]["years"] = "2014 - 2018"
        hallucinated["personalProjects"][0]["website"] = "https://fake-demo.app"
        hallucinated["additional"]["technicalSkills"] = [
            "Linguagens: Python, Rust, TypeScript, Go",
            "---",
            "DevOps: Kubernetes, Terraform",
            "Dados: PostgreSQL, Redis, MongoDB",
        ]

        final, report, warnings = verify_and_sanitize_extraction(
            _SAMPLE_PT_RAW_TEXT,
            hallucinated,
            target_slot="pt",
        )

        self.assertFalse(report.strict_checks_passed)
        # Contatos e URLs inventados são removidos
        self.assertEqual(final["personalInfo"]["email"], "")
        self.assertEqual(final["personalInfo"]["phone"], "")
        self.assertIsNone(final["personalInfo"]["website"])
        self.assertEqual(final["personalInfo"]["title"], "")
        self.assertIsNone(final["personalProjects"][0]["website"])
        self.assertGreaterEqual(len(report.stripped_ungrounded_contacts), 5)

        # IDs sequenciais restaurados
        self.assertEqual(final["workExperience"][0]["id"], 1)

        # Skills inventadas (Rust, Kubernetes, Terraform, MongoDB) removidas;
        # categoria DevOps vazia e separador "---" redundante eliminados
        self.assertEqual(
            final["additional"]["technicalSkills"],
            [
                "Linguagens: Python, TypeScript, Go",
                "---",
                "Dados: PostgreSQL, Redis",
            ],
        )
        self.assertEqual(
            set(report.removed_ungrounded_skills),
            {"Rust", "Kubernetes", "Terraform", "MongoDB"},
        )

        # Datas e entidades não encontradas no texto fonte são sinalizadas
        self.assertEqual(len(report.ungrounded_dates), 2)
        self.assertEqual(len(report.ungrounded_entities), 2)
        self.assertTrue(any("2018" in w for w in warnings))
        self.assertTrue(any("MegaCorp Inventada" in w for w in warnings))
        self.assertTrue(any("MIT Fictício" in w for w in warnings))


class TestMasterResumeExtractionApi(unittest.TestCase):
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
            RESUMEMATCHER_BACKEND_DIR=root / "nonexistent_rm_backend",
        )
        with JobRepository(self._db_path):
            pass

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_client(
        self,
        *,
        openai_client: Any = None,
        settings: Settings | None = None,
    ) -> TestClient:
        app = create_app(settings_provider=lambda: settings or self._settings)
        app.state.master_resume_openai_client = openai_client
        return TestClient(app)

    def test_recommended_models_endpoint_and_master_list_metadata(self) -> None:
        client = self._make_client()

        resp = client.get("/api/onboarding/recommended-models?task=resume_extraction")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["task"], "resume_extraction")
        self.assertEqual(body["default_model"], "google/gemini-2.5-flash")
        self.assertGreaterEqual(len(body["models"]), 3)

        bad = client.get("/api/onboarding/recommended-models?task=invalid")
        self.assertEqual(bad.status_code, 400)

        listing = client.get("/api/master-resumes").json()
        self.assertEqual(listing["default_extraction_model"], "google/gemini-2.5-flash")
        self.assertGreaterEqual(len(listing["recommended_extraction_models"]), 3)

    def test_extract_endpoint_conflict_when_empty_and_success_after_paste(self) -> None:
        fake_llm = _SequentialFakeAsyncOpenAI(
            [
                # 1ª tentativa retorna JSON inválido para testar auto-reparo
                "not valid json at all",
                # 2ª tentativa retorna ResumeData embrulhado em {"resume": ...}
                {"resume": _valid_extracted_payload()},
            ]
        )
        client = self._make_client(openai_client=fake_llm)

        # Sem texto bruto no slot -> 409 Conflict
        conflict = client.post("/api/master-resumes/pt/extract", json={})
        self.assertEqual(conflict.status_code, 409)

        # Slot inválido -> 400
        bad_slot = client.post("/api/master-resumes/fr/extract", json={})
        self.assertEqual(bad_slot.status_code, 400)

        # Carrega texto via Fluxo 1 (paste) -> status raw_only
        paste = client.post(
            "/api/master-resumes/pt/paste",
            json={"text": _SAMPLE_PT_RAW_TEXT, "title": "Master PT Principal"},
        )
        self.assertEqual(paste.status_code, 200)
        self.assertEqual(paste.json()["slot"]["status"], "raw_only")

        # Executa extração via Fluxo 2 com modelo selecionado explicitamente
        extract = client.post(
            "/api/master-resumes/pt/extract",
            json={
                "model": "openai/gpt-4.1-mini",
                "reasoning_mode": "effort_none",
            },
        )
        self.assertEqual(extract.status_code, 200)
        data = extract.json()

        # Slot transiciona de raw_only -> needs_review (aguardando revisão) mantendo raw_text e title
        slot_data = data["slot"]
        self.assertEqual(slot_data["status"], "needs_review")
        self.assertFalse(slot_data["is_reviewed"])
        self.assertEqual(slot_data["title"], "Master PT Principal")
        self.assertEqual(slot_data["source_filename"], "pasted_pt.md")
        self.assertTrue(slot_data["has_raw_text"])
        self.assertTrue(slot_data["has_structured_data"])
        self.assertEqual(
            slot_data["structured_data"]["personalInfo"]["name"],
            "Maria Silva",
        )
        self.assertEqual(slot_data["structured_summary"]["experience_count"], 1)
        self.assertEqual(slot_data["structured_summary"]["languages_count"], 2)
        self.assertEqual(slot_data["structured_summary"]["certifications_count"], 1)

        # Metadados de extração e grounding
        ext_meta = data["extraction"]
        self.assertEqual(ext_meta["slot"], "pt")
        self.assertEqual(ext_meta["model"], "openai/gpt-4.1-mini")
        self.assertTrue(ext_meta["grounding"]["strict_checks_passed"])
        self.assertEqual(ext_meta["warnings"], [])

        # Confirmar que o retry funcionou (2 chamadas LLM feitas) e o modelo escolhido foi enviado
        self.assertEqual(len(fake_llm.calls), 2)
        self.assertEqual(fake_llm.calls[0]["model"], "openai/gpt-4.1-mini")

        # Slot PT está em revisão (needs_review_count=1, ready_count=0); EN já pode traduzir do PT
        listing = client.get("/api/master-resumes").json()
        self.assertEqual(listing["ready_count"], 0)
        self.assertEqual(listing["needs_review_count"], 1)
        en_slot = next(s for s in listing["slots"] if s["slot"] == "en")
        self.assertTrue(en_slot["can_translate_from_other"])

        # Verifica registro de custo em llm_usage_events
        with JobRepository(self._db_path) as repo:
            rows = repo.conn.execute(
                "SELECT stage, event_name, model, cost_usd FROM llm_usage_events"
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r["stage"] == "master-cv" for r in rows))
            self.assertTrue(all(r["event_name"] == "native_cv:extract_master_pt" for r in rows))
            self.assertTrue(all(r["model"] == "openai/gpt-4.1-mini" for r in rows))

    def test_extract_requires_openrouter_api_key_when_no_client_injected(self) -> None:
        settings_no_key = Settings(
            _env_file=None,
            DATA_DIR=self._settings.DATA_DIR,
            DB_PATH=self._db_path,
            CHROMIUM_USER_DATA_DIR=self._settings.CHROMIUM_USER_DATA_DIR,
            OPENROUTER_API_KEY="",
            RESUMEMATCHER_BACKEND_DIR=self._settings.RESUMEMATCHER_BACKEND_DIR,
        )
        client = self._make_client(openai_client=None, settings=settings_no_key)
        client.post(
            "/api/master-resumes/pt/paste",
            json={"text": _SAMPLE_PT_RAW_TEXT},
        )
        resp = client.post("/api/master-resumes/pt/extract", json={})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("OPENROUTER_API_KEY", resp.json()["error"])


if __name__ == "__main__":
    unittest.main()
