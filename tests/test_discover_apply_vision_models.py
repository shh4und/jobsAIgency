"""Testes unitários sem rede para scripts/discover_apply_vision_models.py (Fase 4 — D)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from scripts.discover_apply_vision_models import (
    BASELINE_MODEL_ID,
    DEFAULT_FIXTURES_DIR,
    classify_reasoning_policy,
    estimate_session_cost,
    evaluate_visual_probe_response,
    filter_catalog_models,
    render_discover_smoke_markdown,
    select_fase_e_candidates,
    select_smoke_shortlist,
)


def _sample_catalog() -> list[dict]:
    return [
        {
            "id": BASELINE_MODEL_ID,
            "name": "Gemma 4 31B",
            "created": 1760000000,
            "context_length": 262144,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools", "reasoning"],
            "pricing": {"prompt": "0.0000002", "completion": "0.0000004"},
        },
        {
            "id": "anthropic/claude-haiku-5.5",
            "name": "Claude Haiku 5.5",
            "created": 1765000000,
            "context_length": 1000000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools", "reasoning"],
            "pricing": {
                "prompt": "0.0000001",
                "completion": "0.0000005",
                "input_cache_read": "0.00000001",
            },
        },
        {
            "id": "openai/gpt-6-luna-pro",
            "name": "GPT 6 Luna Pro",
            "created": 1766000000,
            "context_length": 1050000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools", "reasoning"],
            "pricing": {
                "prompt": "0.0000001",
                "completion": "0.0000005",
                "input_cache_read": "0.00000001",
            },
        },
        {
            # Deve ser filtrado: sem modalidade image
            "id": "textonly/model-1",
            "context_length": 256000,
            "architecture": {"input_modalities": ["text"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": "0.0000001", "completion": "0.0000002"},
        },
        {
            # Deve ser filtrado: sem tools
            "id": "notools/model-1",
            "context_length": 256000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["temperature"],
            "pricing": {"prompt": "0.0000001", "completion": "0.0000002"},
        },
        {
            # Deve ser filtrado: contexto < 128k
            "id": "shortctx/model-1",
            "context_length": 64000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": "0.0000001", "completion": "0.0000002"},
        },
        {
            # Deve ser filtrado: sufixos :free / :batch / :tee e prefixo ~
            "id": "deepseek/deepseek-v4:batch",
            "context_length": 1048576,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": "0.00000005", "completion": "0.0000001"},
        },
        {
            "id": "~deepseek/deepseek-flash-latest",
            "context_length": 1048576,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": "0.00000005", "completion": "0.0000001"},
        },
        {
            "id": "qwen/qwen-free:free",
            "context_length": 262144,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": "0", "completion": "0"},
        },
    ]


class TestDiscoverApplyVisionModels(unittest.TestCase):
    def test_estimate_session_cost_with_and_without_cache_pricing(self) -> None:
        with_cache = estimate_session_cost(
            {
                "prompt": "0.0000001",
                "completion": "0.0000005",
                "input_cache_read": "0.00000001",
            }
        )
        assert with_cache is not None
        self.assertTrue(with_cache["cache_pricing_reported"])
        # 90k * 1e-7 + 210k * 1e-8 + 2k * 5e-7 = 0.009 + 0.0021 + 0.001 = 0.0121
        self.assertAlmostEqual(with_cache["est_cost_300k_70cache_usd"], 0.0121, places=6)

        no_cache = estimate_session_cost({"prompt": "0.0000002", "completion": "0.0000004"})
        assert no_cache is not None
        self.assertFalse(no_cache["cache_pricing_reported"])
        # 300k * 2e-7 + 2k * 4e-7 = 0.0608
        self.assertAlmostEqual(no_cache["est_cost_300k_70cache_usd"], 0.0608, places=6)
        self.assertIsNone(estimate_session_cost({"prompt": "-1", "completion": "0.0001"}))

    def test_filter_catalog_models_applies_mandatory_rules_and_excludes_aliases(self) -> None:
        eligible = filter_catalog_models(_sample_catalog())
        ids = [m["id"] for m in eligible]
        self.assertEqual(
            ids,
            [
                "openai/gpt-6-luna-pro",
                "anthropic/claude-haiku-5.5",
                BASELINE_MODEL_ID,
            ],
        )
        self.assertEqual(eligible[0]["budget_tier"], "preferred")
        self.assertEqual(eligible[2]["budget_tier"], "hard_cap")
        self.assertTrue(eligible[0]["reasoning_configurable"])

        self.assertFalse(classify_reasoning_policy(["tools", "temperature"])["reasoning_configurable"])
        self.assertEqual(
            classify_reasoning_policy(["tools", "reasoning"])["d3_fallback_order"],
            ["effort_none", "enabled_false", "default"],
        )

    def test_select_smoke_shortlist_always_includes_baseline_first(self) -> None:
        eligible = filter_catalog_models(_sample_catalog())
        shortlist = select_smoke_shortlist(eligible, max_candidates=5)
        self.assertEqual(shortlist[0]["id"], BASELINE_MODEL_ID)
        self.assertEqual(len(shortlist), 3)

        explicit = select_smoke_shortlist(
            eligible, explicit_models=["anthropic/claude-haiku-5.5"]
        )
        self.assertEqual([m["id"] for m in explicit], [BASELINE_MODEL_ID, "anthropic/claude-haiku-5.5"])

    def test_evaluate_visual_probe_responses_deterministic(self) -> None:
        p1_ok = evaluate_visual_probe_response(
            "ddi_flag",
            '```json\n{"current_ddi": "+1", "needs_switch_to_br": true}\n```',
            {"current_ddi": "+1", "needs_switch_to_br": True},
        )
        self.assertTrue(p1_ok["passed"])

        p1_fail = evaluate_visual_probe_response(
            "ddi_flag",
            '{"current_ddi": "+55", "needs_switch_to_br": false}',
            {"current_ddi": "+1", "needs_switch_to_br": True},
        )
        self.assertFalse(p1_fail["passed"])

        p2_ok = evaluate_visual_probe_response(
            "disabled_button",
            '{"submit_button_state": "disabled", "ready_to_submit": false}',
            {"submit_button_state": "disabled", "ready_to_submit": False},
        )
        self.assertTrue(p2_ok["passed"])

        gt3 = {
            "bbox_px": {"x": 303.0, "y": 249.5, "width": 98.2, "height": 43.0, "cx": 352.1, "cy": 271.0},
            "tolerance_margin_px": 45,
        }
        p3_ok = evaluate_visual_probe_response("locate_iniciar", '{"x": 355, "y": 270}', gt3)
        self.assertTrue(p3_ok["passed"])
        self.assertLess(p3_ok["distance_to_center_px"], 5.0)

        p3_far = evaluate_visual_probe_response("locate_iniciar", '{"x": 900, "y": 700}', gt3)
        self.assertFalse(p3_far["passed"])

    def test_select_fase_e_candidates_ranks_by_probes_budget_and_diversity(self) -> None:
        def _entry(mid: str, fam: str, est: float, smoke: bool, probes: int) -> dict:
            return {
                "id": mid,
                "provider_family": fam,
                "est_cost_300k_70cache_usd": est,
                "est_cost_bench_125k_usd": est * 0.4,
                "cache_pricing_reported": True,
                "context_length": 1000000,
                "reasoning_mode_effective": "effort_none",
                "total_reasoning_tokens": 0,
                "smoke_passed_count": 3 if smoke else 1,
                "smoke_passed": smoke,
                "probes_passed_count": probes,
                "probes_passed_gate": smoke and probes >= 1,
                "eligible_for_fase_e": smoke and probes >= 1,
                "total_smoke_and_probe_cost_usd": 0.002,
                "total_duration_s": 5.0,
                "downstream_providers": ["Test"],
                "visual_probes": [],
                "smoke_calls": [],
            }

        evaluated = [
            _entry(BASELINE_MODEL_ID, "google", 0.0608, True, 2),
            _entry("bad/smoke-fail", "bad", 0.005, False, 0),
            _entry("bad/probes-zero", "bad2", 0.005, True, 0),
            _entry("anthropic/haiku", "anthropic", 0.0121, True, 3),
            _entry("openai/luna", "openai", 0.0121, True, 3),
            _entry("qwen/flash", "qwen", 0.0178, True, 2),
            _entry("deepseek/flash", "deepseek", 0.0058, True, 3),
            _entry("mistral/flash", "mistral", 0.0127, True, 3),
        ]
        selected = select_fase_e_candidates(evaluated, min_candidates=4, max_candidates=6)
        ids = [r["id"] for r in selected]
        self.assertEqual(ids[0], BASELINE_MODEL_ID)
        self.assertNotIn("bad/smoke-fail", ids)
        self.assertNotIn("bad/probes-zero", ids)
        # Todos os 4 modelos 3/3 vêm antes do modelo 2/3
        self.assertEqual(
            ids[1:5],
            ["deepseek/flash", "anthropic/haiku", "openai/luna", "mistral/flash"],
        )

        md = render_discover_smoke_markdown(
            {
                "generated_at": "2026-12-23T00:00:00+00:00",
                "baseline_id": BASELINE_MODEL_ID,
                "catalog_total": 100,
                "catalog_eligible_count": 50,
                "total_phase_d_cost_usd": 0.01,
                "evaluated": evaluated,
                "selected_for_fase_e": selected,
                "catalog_top_20": [],
            }
        )
        self.assertIn("Relatório Fase D", md)
        self.assertIn("anthropic/haiku", md)
        self.assertIn("ELIM_SMOKE", md)
        self.assertIn("ELIM_PROBES_0/3", md)

    def test_synthetic_smoke_fixtures_exist_and_have_valid_manifest(self) -> None:
        manifest_path = DEFAULT_FIXTURES_DIR / "manifest.json"
        self.assertTrue(manifest_path.is_file(), f"Manifest ausente: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertTrue(manifest.get("synthetic_zero_pii"))
        for key in ("ddi_flag", "disabled_button", "locate_iniciar"):
            fname = manifest["fixtures"][key]["filename"]
            fpath = DEFAULT_FIXTURES_DIR / fname
            self.assertTrue(fpath.is_file(), f"PNG ausente: {fpath}")
            self.assertTrue(fpath.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
