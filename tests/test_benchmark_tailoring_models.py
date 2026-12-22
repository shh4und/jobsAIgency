"""Testes unitários offline para o benchmark isolado de Tailoring (Fase 3)."""

from __future__ import annotations

import copy
import unittest

from scripts.benchmark_tailoring_models import (
    DEFAULT_AUDIT_NUMS,
    DEFAULT_MODELS,
    audit_tailored_resume,
    compute_combo_summary,
    render_markdown_summary,
)


def _sample_master_pt() -> dict:
    return {
        "personalInfo": {"name": "Candidato", "title": "Desenvolvedor Backend Python e Go"},
        "summary": (
            "Engenheiro de Software com experiência em Python, Go, Docker, AWS e GCP, "
            "2 anos de PIBIC/CNPq e estágio no TJ/SE."
        ),
        "workExperience": [
            {
                "title": "Estagiário de TI",
                "company": "TJ/SE - Tribunal de Justiça de Sergipe",
                "years": "09/2025 - 08/2026",
                "description": [
                    "Troubleshooting backend no InterSystems IRIS e eproc (PHP).",
                    "Manutenção no WEBINSIDE5 com JavaScript, HTML, jQuery, SQL e DBeaver.",
                ],
            },
            {
                "title": "Pesquisador PIBIC/CNPq",
                "company": "UFS",
                "years": "09/2023 - 08/2025",
                "description": [
                    "Desenvolvimento de CLI modular em Python com NumPy e SciPy para reconstrução 3D."
                ],
            },
        ],
        "personalProjects": [
            {
                "name": "e-Clin",
                "description": [
                    "API RESTful em Python/FastAPI com MySQL, Alembic, OAuth2 e frontend Next.js."
                ],
            },
            {
                "name": "Telebot",
                "description": [
                    "Serviço único em Go com Docker, whisper.cpp e LibreTranslate no Orange Pi."
                ],
            },
            {
                "name": "Jobs AI-gency",
                "description": [
                    "Pipeline multi-agente em Python com MCP, Playwright e Pydantic v2."
                ],
            },
        ],
        "additional": {
            "technicalSkills": [
                "Linguagens: Python, Go, TypeScript, JavaScript, SQL",
                "Backend & APIs: FastAPI, NestJS, RESTful APIs",
                "Pessoais: Comunicação, Resolução de Problemas",
            ]
        },
    }


class TestBenchmarkTailoringModels(unittest.TestCase):
    def test_defaults_cover_8_jobs_and_4_models(self) -> None:
        self.assertEqual(len(DEFAULT_AUDIT_NUMS), 8)
        self.assertEqual(len(DEFAULT_MODELS), 4)

    def test_audit_clean_tailored_resume_passes(self) -> None:
        master = _sample_master_pt()
        tailored = copy.deepcopy(master)
        tailored["summary"] = (
            "Engenheiro de Software Backend com Python, Go, Docker, AWS, GCP, "
            "PIBIC/CNPq e experiência no TJ/SE."
        )
        audit = audit_tailored_resume(
            master,
            tailored,
            lang="pt",
            never_claim_skills=["Azure", "Kubernetes", "Django", "RAG"],
        )
        self.assertFalse(audit.has_factual_violation)
        self.assertEqual(audit.never_claim_violations, [])
        self.assertEqual(audit.cross_attribution_violations, [])
        self.assertEqual(audit.language_leak_markers, [])
        self.assertTrue(audit.skills_order_ok)
        self.assertEqual(audit.anchors_lost_from_summary, [])

    def test_audit_detects_never_claim_cross_attr_and_skills_inversion(self) -> None:
        master = _sample_master_pt()
        tailored = copy.deepcopy(master)
        tailored["summary"] = "Engenheiro com Azure e Kubernetes."
        tailored["workExperience"][0]["description"][0] = (
            "Desenvolvimento Python e SQL Server no TJ/SE."
        )
        tailored["personalProjects"][0]["description"][0] = (
            "Microsserviços em Node.js e AWS Lambda no e-Clin."
        )
        tailored["personalProjects"][1]["description"][0] = "Pipeline LLMOps no Telebot."
        tailored["personalProjects"][2]["description"][0] = "Busca semântica com RAG."
        # Inversão D2: Pessoais antes de Linguagens
        tailored["additional"]["technicalSkills"] = [
            "Pessoais: Comunicação",
            "Linguagens: Python, Go",
        ]

        audit = audit_tailored_resume(
            master,
            tailored,
            lang="pt",
            never_claim_skills=["Azure", "Kubernetes", "RAG", "SQL Server"],
        )
        self.assertTrue(audit.has_factual_violation)
        self.assertIn("Azure", audit.never_claim_violations)
        self.assertIn("Kubernetes", audit.never_claim_violations)
        self.assertIn("RAG", audit.never_claim_violations)
        self.assertIn("TJ/SE:python", audit.cross_attribution_violations)
        self.assertIn("e-Clin:node.js", audit.cross_attribution_violations)
        self.assertIn("Telebot:llmops", audit.cross_attribution_violations)
        self.assertIn("Jobs AI-gency:rag", audit.cross_attribution_violations)
        self.assertFalse(audit.skills_order_ok)
        self.assertIn("Go", audit.anchors_lost_from_summary)

    def test_audit_detects_pt_leak_in_en_resume(self) -> None:
        master = {
            "summary": "Backend engineer experienced with Python, Go, Docker, AWS and GCP.",
            "workExperience": [],
            "personalProjects": [],
            "additional": {"technicalSkills": ["Languages: Python, Go"]},
        }
        tailored = copy.deepcopy(master)
        tailored["summary"] += " Atuacao em equipes remotas e desenvolvimento de sistemas."

        audit = audit_tailored_resume(master, tailored, lang="en", never_claim_skills=[])
        self.assertTrue(audit.has_factual_violation)
        self.assertTrue(any(m.startswith("pt_in_en:") for m in audit.language_leak_markers))

    def test_compute_combo_summary_and_markdown(self) -> None:
        rows = [
            {
                "ok": True,
                "elapsed_s": 5.2,
                "llm_calls": 2,
                "reasoning_tokens": 0,
                "cost_usd": 0.0012,
                "ats_overall": 78.0,
                "ats_keyword_match": 70.0,
                "ats_skills_coverage": 75.0,
                "ats_title_match": 100.0,
                "applied_changes_count": 4,
                "rejected_changes_count": 0,
                "audit": {
                    "has_factual_violation": False,
                    "never_claim_violations": [],
                    "cross_attribution_violations": [],
                    "language_leak_markers": [],
                    "skills_order_ok": True,
                    "anchors_lost_from_summary": [],
                },
            },
            {
                "ok": True,
                "elapsed_s": 7.8,
                "llm_calls": 3,
                "reasoning_tokens": 0,
                "cost_usd": 0.0018,
                "ats_overall": 82.0,
                "ats_keyword_match": 80.0,
                "ats_skills_coverage": 85.0,
                "ats_title_match": 100.0,
                "applied_changes_count": 6,
                "rejected_changes_count": 1,
                "audit": {
                    "has_factual_violation": False,
                    "never_claim_violations": [],
                    "cross_attribution_violations": [],
                    "language_leak_markers": [],
                    "skills_order_ok": True,
                    "anchors_lost_from_summary": ["Docker"],
                },
            },
        ]
        summary = compute_combo_summary("openai/gpt-6-luna", "keywords", rows)
        self.assertEqual(summary["n_ok"], 2)
        self.assertEqual(summary["factual_violation_runs"], 0)
        self.assertEqual(summary["ats_overall_avg"], 80.0)
        self.assertEqual(summary["anchors_lost_summary"], 1)
        self.assertAlmostEqual(summary["cost_per_100_cvs_usd"], 0.15, places=4)

        md = render_markdown_summary([summary])
        self.assertIn("openai/gpt-6-luna", md)
        self.assertIn("`keywords`", md)


if __name__ == "__main__":
    unittest.main()
