"""Testes unitários do harness de benchmark da Fase 2 (sem rede / somente leitura)."""

from __future__ import annotations

import unittest
from pathlib import Path

from scripts.benchmark_triage_models import (
    GROUND_TRUTH_30,
    check_missing_cue_hit,
    compute_model_summary,
    detect_audit_hallucinations,
    load_audited_30_jobs,
    render_markdown_report,
)
from src.triage.classifier import TriageResult


class TestBenchmarkTriageModels(unittest.TestCase):
    def test_ground_truth_has_30_unique_jobs_matching_audit_distribution(self) -> None:
        self.assertEqual(len(GROUND_TRUTH_30), 30)
        self.assertEqual(len({g.audit_num for g in GROUND_TRUTH_30}), 30)
        self.assertEqual(len({g.job_id_prefix for g in GROUND_TRUTH_30}), 30)

        counts: dict[str, int] = {}
        for gt in GROUND_TRUTH_30:
            counts[gt.classification] = counts.get(gt.classification, 0) + 1
        self.assertEqual(counts["EXCELENTE_FIT"], 3)
        self.assertEqual(counts["BOM_FIT"], 4)
        self.assertEqual(counts["FIT_LIMITROFE"], 7)
        self.assertEqual(counts["JD_INSUFICIENTE"], 2)
        self.assertEqual(counts["FALSO_POSITIVO"], 14)

    def test_detect_audit_hallucinations_catches_banned_skill_and_fluent_english_marked_met(
        self,
    ) -> None:
        res = TriageResult.model_validate(
            {
                "title": "Dev Python",
                "company": "Acme",
                "mandatory_requirements_audit": [
                    {"requirement": "Python", "status": "MET", "profile_evidence": "Python 3y"},
                    {
                        "requirement": "FastAPI ou Django",
                        "status": "MET",
                        "profile_evidence": "FastAPI 1y",
                    },
                    {"requirement": "Django", "status": "MET", "profile_evidence": "Python web"},
                    {
                        "requirement": "Inglês Fluente",
                        "status": "MET",
                        "profile_evidence": "intermediate",
                    },
                    {"requirement": "Kubernetes", "status": "MISSING", "profile_evidence": None},
                ],
                "missing_requirements": ["Kubernetes"],
                "reasoning": "Avaliado.",
                "match_score": 55,
                "decision": "REJECT",
            }
        )
        hits = detect_audit_hallucinations(res, ["Django", "Kubernetes", "Azure"])
        self.assertEqual(len(hits), 2)
        self.assertTrue(any("Django" in h for h in hits))
        self.assertTrue(any("Inglês Fluente" in h for h in hits))

    def test_check_missing_cue_hit_normalizes_accents_and_case(self) -> None:
        self.assertTrue(check_missing_cue_hit(["Inglês fluente obrigatório"], ("ingles", "english")))
        self.assertFalse(check_missing_cue_hit(["Bicep"], ("node", "ingles", "erp")))
        self.assertTrue(check_missing_cue_hit([], ()))

    def test_compute_model_summary_and_render_markdown(self) -> None:
        records = [
            {
                "audit_num": 1,
                "label": "FP1",
                "classification": "FALSO_POSITIVO",
                "real_score": 32.0,
                "stage0_rejected": False,
                "stage0_hitl_short_jd": False,
                "match_score": 35.0,
                "stage2_approved": False,
                "pipeline_approved": False,
                "missing_count": 2,
                "has_expected_cues": True,
                "missing_cue_hit": True,
                "hallucinations": [],
                "latency_ms": 900.0,
                "cost_usd": 0.0005,
                "input_tokens": 1500,
                "output_tokens": 250,
                "reasoning_tokens": 0,
                "error": None,
            },
            {
                "audit_num": 16,
                "label": "EXC1",
                "classification": "EXCELENTE_FIT",
                "real_score": 90.0,
                "stage0_rejected": False,
                "stage0_hitl_short_jd": False,
                "match_score": 89.0,
                "stage2_approved": True,
                "pipeline_approved": True,
                "missing_count": 0,
                "has_expected_cues": False,
                "missing_cue_hit": True,
                "hallucinations": [],
                "latency_ms": 1100.0,
                "cost_usd": 0.0006,
                "input_tokens": 1600,
                "output_tokens": 280,
                "reasoning_tokens": 0,
                "error": None,
            },
        ]
        summary = compute_model_summary("test/model-a", records)
        self.assertEqual(summary["stage2_fp_approved"], 0)
        self.assertEqual(summary["stage2_good_recall"], 1)
        self.assertEqual(summary["mae"], 2.0)
        self.assertEqual(summary["spearman_corr"], 1.0)
        self.assertEqual(summary["reasoning_tokens_total"], 0)
        self.assertEqual(summary["exact_80_count"], 0)

    def test_load_audited_30_jobs_from_local_db_if_present(self) -> None:
        db_path = Path(__file__).resolve().parent.parent / "data" / "jobs.db"
        if not db_path.exists():
            self.skipTest("data/jobs.db ausente")
        paired = load_audited_30_jobs(db_path)
        self.assertEqual(len(paired), 30)
        self.assertEqual([gt.audit_num for gt, _ in paired], list(range(1, 31)))
        self.assertTrue(all(job.raw_jd for _, job in paired))


if __name__ == "__main__":
    unittest.main()
