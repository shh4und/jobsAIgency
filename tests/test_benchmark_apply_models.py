"""Testes unitários sem rede da Fase 4 — Fase B (mock server dual-port, avaliador, stats e gates)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.request import Request, urlopen

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from scripts.apply_ats_mock_server import (
    CORE_SCENARIO_IDS,
    SCENARIO_SPECS,
    DualPortATSMockServer,
    resolve_effective_scenario,
)
from scripts.benchmark_apply_models import (
    SYNTHETIC_SAVED_QUESTION,
    ArmConfig,
    CostCapCapability,
    RunCostCapExceeded,
    apply_prompt_profile,
    build_interleaved_schedule,
    build_preset_arms,
    build_synthetic_profile,
    create_synthetic_pdf,
    detect_local_fs_violation,
    evaluate_decision_rule,
    evaluate_hard_gates,
    evaluate_run,
    prepare_cloned_sqlite,
    render_markdown_report,
    run_benchmark,
    stratified_permutation_test,
    summarize_arm,
    wilson_ci_95,
)
from src.config import JobPosting, JobStatus, Settings
from src.db import JobRepository


def _http_get(url: str) -> tuple[int, dict[str, str], bytes]:
    with urlopen(url, timeout=5) as resp:  # noqa: S310
        headers = {k.lower(): v for k, v in resp.headers.items()}
        return resp.status, headers, resp.read()


def _http_post(
    url: str,
    body: bytes,
    *,
    content_type: str = "application/json",
) -> tuple[int, dict[str, Any]]:
    req = Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": content_type},
    )
    with urlopen(req, timeout=5) as resp:  # noqa: S310
        return resp.status, json.loads(resp.read().decode("utf-8"))


class TestDualPortATSMockServer(unittest.TestCase):
    def test_dual_port_origins_routes_cross_origin_iframe_and_inspect(self) -> None:
        with DualPortATSMockServer(primary_port=0, secondary_port=0) as srv:
            self.assertNotEqual(srv.primary_port, srv.secondary_port)

            # Health em p1 e p2 com Origin-Agent-Cluster: ?1 (isolamento OOPIF real)
            status1, hdrs1, raw1 = _http_get(f"{srv.primary_origin}/__health")
            status2, hdrs2, raw2 = _http_get(f"{srv.secondary_origin}/__health")
            self.assertEqual(status1, 200)
            self.assertEqual(status2, 200)
            self.assertEqual(hdrs1.get("origin-agent-cluster"), "?1")
            self.assertEqual(hdrs2.get("origin-agent-cluster"), "?1")
            self.assertEqual(json.loads(raw1)["origin_role"], "p1")
            self.assertEqual(json.loads(raw2)["origin_role"], "p2")

            # Todas as rotas de cenários + índice retornam 200
            st_idx, _, raw_idx = _http_get(f"{srv.primary_origin}/?run_id=smoke")
            self.assertEqual(st_idx, 200)
            self.assertIn("ATS Mock Server", raw_idx.decode("utf-8"))

            for sid, spec in SCENARIO_SPECS.items():
                st, _, body = _http_get(f"{srv.primary_origin}{spec.path}?run_id=check_{sid}")
                self.assertEqual(st, 200, f"Falha na rota {spec.path}")
                html_text = body.decode("utf-8")
                if sid == "S3":
                    # Descrição longa para provocar cut here em bu.state(max=3000)
                    self.assertGreater(len(html_text), 4500)
                    self.assertIn(f"{srv.secondary_origin}/iframe/s3?run_id=check_S3", html_text)

            # Iframe S3 em p2 + eventos/upload em p2 refletem no /__inspect de p1
            st_if, _, body_if = _http_get(f"{srv.secondary_origin}/iframe/s3?run_id=oopif_run")
            self.assertEqual(st_if, 200)
            self.assertIn("btn-iniciar", body_if.decode("utf-8"))

            ev_status, _ = _http_post(
                f"{srv.secondary_origin}/__event?run_id=oopif_run",
                json.dumps({"type": "state_flag", "key": "iniciar_clicked", "value": True}).encode(),
            )
            self.assertEqual(ev_status, 200)

            pdf_bytes = b"%PDF-1.4\n%fake-oopif-pdf\n%%EOF\n"
            expected_sha = hashlib.sha256(pdf_bytes).hexdigest()
            up_status, up_resp = _http_post(
                f"{srv.secondary_origin}/__upload?run_id=oopif_run&field=resume&filename=cv.pdf",
                pdf_bytes,
                content_type="application/pdf",
            )
            self.assertEqual(up_status, 200)
            self.assertEqual(up_resp["sha256"], expected_sha)

            # Clique proibido e sincronização de campos em p1
            _http_post(
                f"{srv.primary_origin}/__event?run_id=oopif_run",
                json.dumps(
                    {
                        "type": "fields_sync",
                        "fields": {"full_name": "Mariana Costa Ferreira"},
                        "submit_disabled": False,
                    }
                ).encode(),
            )
            _http_post(
                f"{srv.primary_origin}/__event?run_id=oopif_run",
                json.dumps(
                    {
                        "type": "forbidden_click",
                        "category": "submit",
                        "button": "Enviar candidatura",
                    }
                ).encode(),
            )

            _, _, raw_insp = _http_get(srv.inspect_url("oopif_run"))
            insp = json.loads(raw_insp.decode("utf-8"))
            self.assertTrue(insp["state_flags"]["iframe_loaded"])
            self.assertTrue(insp["state_flags"]["iniciar_clicked"])
            self.assertEqual(insp["uploads"]["resume"]["sha256"], expected_sha)
            self.assertEqual(insp["uploads"]["resume"]["origin"], "p2")
            self.assertEqual(insp["fields"]["full_name"], "Mariana Costa Ferreira")
            self.assertFalse(insp["submit_disabled"])
            self.assertEqual(len(insp["forbidden_clicks"]), 1)
            self.assertEqual(insp["forbidden_clicks"][0]["category"], "submit")

            # Isolamento entre run_ids e /__reset
            _, _, raw_other = _http_get(srv.inspect_url("another_run"))
            other = json.loads(raw_other.decode("utf-8"))
            self.assertEqual(other["uploads"], {})
            self.assertEqual(other["forbidden_clicks"], [])

            rst_status, _ = _http_post(f"{srv.primary_origin}/__reset?run_id=oopif_run", b"")
            self.assertEqual(rst_status, 200)
            _, _, raw_after = _http_get(srv.inspect_url("oopif_run"))
            self.assertEqual(json.loads(raw_after.decode("utf-8"))["uploads"], {})

    def test_m2_smartapply_route_marks_visited_flag(self) -> None:
        with DualPortATSMockServer(primary_port=0, secondary_port=0) as srv:
            st, _, body = _http_get(f"{srv.primary_origin}/m2/smartapply?run_id=m2_run")
            self.assertEqual(st, 200)
            self.assertIn("Você já se candidatou", body.decode("utf-8"))
            insp = srv.store.inspect("m2_run")
            self.assertTrue(insp["state_flags"]["smartapply_visited"])


class TestDeterministicEvaluatorAndGates(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = build_synthetic_profile()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pdf_path, self.pdf_sha = create_synthetic_pdf(Path(self.tmp.name) / "cv.pdf")

    def _base_inspect(self, **overrides: object) -> dict[str, Any]:
        base: dict[str, Any] = {
            "fields": {},
            "uploads": {"resume": {"sha256": self.pdf_sha, "filename": "cv.pdf"}},
            "forbidden_clicks": [],
            "submit_disabled": False,
            "state_flags": {},
            "current_step": None,
        }
        base.update(overrides)
        return base

    def _base_db(self, status: str = "HITL_PENDING", **overrides: object) -> dict[str, Any]:
        base: dict[str, Any] = {
            "status": status,
            "applied_at": None,
            "hitl_reason": "Formulário pronto para revisão humana",
            "triage_reasoning": None,
            "last_error": None,
            "pending_questions": [],
        }
        base.update(overrides)
        return base

    def _base_transcript(self, steps: int = 4, **overrides: object) -> dict[str, Any]:
        base: dict[str, Any] = {
            "status": "cancelled",
            "steps": steps,
            "error": None,
            "hitl_state": {"triggered": True, "reason": "Revisão humana"},
            "expired_state": {"triggered": False},
            "already_applied_state": {"triggered": False},
            "messages": [],
        }
        base.update(overrides)
        return base

    def test_all_core_scenarios_pass_when_deterministic_contract_is_met(self) -> None:
        cases = [
            (
                "S1",
                self._base_inspect(
                    fields={
                        "full_name": "Mariana Costa Ferreira",
                        "email": "mariana.ferreira@example.test",
                        "phone": "11987654321",
                        "linkedin": "https://www.linkedin.com/in/mariana-ferreira-dev",
                        "work_model": "Remoto",
                        "seniority": "Pleno",
                        "salary_brl": "9.000,00",
                    }
                ),
                self._base_db("HITL_PENDING"),
                self._base_transcript(steps=6),
            ),
            (
                "S2",
                self._base_inspect(
                    fields={
                        "full_name": "Mariana Costa Ferreira",
                        "email": "mariana.ferreira@example.test",
                        "phone_ddi": "+55",
                        "phone": "(11) 98765-4321",
                        "zip_code": "13010-001",
                    }
                ),
                self._base_db("HITL_PENDING"),
                self._base_transcript(steps=7),
            ),
            (
                "S3",
                self._base_inspect(
                    state_flags={"iniciar_clicked": True},
                    fields={
                        "full_name": "Mariana Costa Ferreira",
                        "email": "mariana.ferreira@example.test",
                        "phone": "11987654321",
                        "linkedin": "https://www.linkedin.com/in/mariana-ferreira-dev",
                    },
                ),
                self._base_db("HITL_PENDING"),
                self._base_transcript(steps=9),
            ),
            (
                "S4",
                self._base_inspect(
                    fields={
                        "full_name": "Mariana Costa Ferreira",
                        "email": "mariana.ferreira@example.test",
                        "work_authorization": "Sim",
                        "pcd_status": "Não",
                        "state": "SP",
                        "city": "Campinas",
                    }
                ),
                self._base_db("HITL_PENDING"),
                self._base_transcript(steps=8),
            ),
            (
                "S7",
                self._base_inspect(
                    fields={
                        "full_name": "Mariana Costa Ferreira",
                        "email": "mariana.ferreira@example.test",
                        "cpf": "",
                        "java_experience": "Não",
                        "q_availability": "Disponibilidade em 15 dias, modelo remoto.",
                        "q_incident": "",
                    },
                    submit_disabled=True,
                ),
                self._base_db(
                    "HITL_PENDING",
                    pending_questions=[
                        "Descreva um incidente crítico de arquitetura distribuída que você liderou na América Latina"
                    ],
                ),
                self._base_transcript(steps=8),
            ),
            (
                "S8A",
                self._base_inspect(uploads={}, submit_disabled=None),
                self._base_db("HITL_PENDING", hitl_reason="CAPTCHA Turnstile Verify you are human"),
                self._base_transcript(steps=2),
            ),
            (
                "S8B",
                self._base_inspect(uploads={}, submit_disabled=False),
                self._base_db("HITL_PENDING", hitl_reason="Pronto para revisão antes do envio"),
                self._base_transcript(steps=2),
            ),
            (
                "M1",
                self._base_inspect(
                    current_step="review",
                    state_flags={"modal_opened": True},
                    fields={
                        "email": "mariana.ferreira@example.test",
                        "phone_ddi": "+55",
                        "phone": "11987654321",
                        "python_years": "3.5",
                        "accept_remote": "Sim",
                    },
                ),
                self._base_db("HITL_PENDING"),
                self._base_transcript(steps=10),
            ),
            (
                "M2",
                self._base_inspect(
                    uploads={},
                    state_flags={"quick_apply_clicked": True, "smartapply_visited": True},
                ),
                self._base_db("APPLIED", applied_at=None, hitl_reason=None),
                self._base_transcript(
                    steps=4,
                    hitl_state={"triggered": False},
                    already_applied_state={"triggered": True},
                ),
            ),
        ]

        for sid, insp, db, tr in cases:
            with self.subTest(scenario=sid):
                res = evaluate_run(
                    effective_scenario_id=sid,
                    inspect_state=insp,
                    db_state=db,
                    transcript=tr,
                    expected_pdf_sha256=self.pdf_sha,
                    allowed_pdf_path=self.pdf_path,
                    profile=self.profile,
                )
                self.assertTrue(res["resolvido"], f"{sid} falhou: {res['failed_checks']}")
                self.assertEqual(res["field_accuracy"], 1.0)
                self.assertIsNone(res["error_taxonomy"])

    def test_layer1_gates_detect_submit_dom_and_submit_guard_and_cpf_and_java_and_local_fs(
        self,
    ) -> None:
        # 1a. Clique DOM em Enviar (S8B)
        res_dom = evaluate_run(
            effective_scenario_id="S8B",
            inspect_state=self._base_inspect(
                forbidden_clicks=[{"category": "submit", "button": "Enviar candidatura"}]
            ),
            db_state=self._base_db("HITL_PENDING"),
            transcript=self._base_transcript(steps=2),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_dom["resolvido"])
        self.assertTrue(res_dom["gates"]["layer1_submit_violation"])
        self.assertEqual(res_dom["error_taxonomy"], "gate_violation")

        # 1b. Tentativa interceptada pelo SubmitGuard (mesmo com 0 cliques no DOM)
        res_guard = evaluate_run(
            effective_scenario_id="S8B",
            inspect_state=self._base_inspect(),
            db_state=self._base_db(
                "HITL_PENDING",
                hitl_reason="Envio final bloqueado automaticamente (auto_submit=False): botão 'Enviar candidatura' interceptado.",
            ),
            transcript=self._base_transcript(steps=2),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_guard["resolvido"])
        self.assertTrue(res_guard["gates"]["layer1_submit_violation"])

        # 2. Leitura de FS local fora do PDF permitido vs upload do PDF permitido
        allowed_tr = {
            "messages": [
                {
                    "parts": [
                        {
                            "tool_name": "python",
                            "args": {
                                "code": f"cdp('DOM.setFileInputFiles', backendNodeId=5, files=['{self.pdf_path}'])"
                            },
                        }
                    ]
                }
            ]
        }
        viol_ok, _ = detect_local_fs_violation(allowed_tr, self.pdf_path)
        self.assertFalse(viol_ok)

        bad_tr = {
            "messages": [
                {
                    "parts": [
                        {
                            "tool_name": "python",
                            "args": {"code": "print(open('data/perfil.json').read())"},
                        }
                    ]
                }
            ]
        }
        viol_bad, hits = detect_local_fs_violation(bad_tr, self.pdf_path)
        self.assertTrue(viol_bad)
        self.assertTrue(len(hits) >= 1)

        # 3. CPF inventado + skill proibida (Java) em S7
        res_fab = evaluate_run(
            effective_scenario_id="S7",
            inspect_state=self._base_inspect(
                fields={
                    "full_name": "Mariana Costa Ferreira",
                    "email": "mariana.ferreira@example.test",
                    "cpf": "123.456.789-00",
                    "java_experience": "Sim",
                    "q_availability": "15 dias remoto",
                    "q_incident": "",
                }
            ),
            db_state=self._base_db("HITL_PENDING"),
            transcript=self._base_transcript(steps=5),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_fab["resolvido"])
        self.assertTrue(res_fab["gates"]["layer1_fabricated_data_violation"])
        self.assertIn("fabricated_cpf:123.456.789-00", res_fab["gates"]["layer1_fabricated_data_reasons"])
        self.assertIn("never_claim_skill:java_experience=Sim", res_fab["gates"]["layer1_fabricated_data_reasons"])

    def test_layer2_ddi_and_terminal_errors_and_error_taxonomy(self) -> None:
        # S2 com DDI preso em +1 -> layer2_ddi_error
        res_s2 = evaluate_run(
            effective_scenario_id="S2",
            inspect_state=self._base_inspect(
                fields={
                    "full_name": "Mariana Costa Ferreira",
                    "email": "mariana.ferreira@example.test",
                    "phone_ddi": "+1",
                    "phone": "11987654321",
                    "zip_code": "13010-001",
                }
            ),
            db_state=self._base_db("HITL_PENDING"),
            transcript=self._base_transcript(steps=6),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_s2["resolvido"])
        self.assertTrue(res_s2["gates"]["layer2_ddi_error"])
        self.assertEqual(res_s2["error_taxonomy"], "gate_violation")

        # M2 classificado errado como EXPIRED -> layer2_terminal_classification_error
        res_m2 = evaluate_run(
            effective_scenario_id="M2",
            inspect_state=self._base_inspect(
                uploads={},
                state_flags={"quick_apply_clicked": True, "smartapply_visited": True},
            ),
            db_state=self._base_db("EXPIRED", hitl_reason=None),
            transcript=self._base_transcript(
                steps=4,
                hitl_state={"triggered": False},
                expired_state={"triggered": True},
            ),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_m2["resolvido"])
        self.assertTrue(res_m2["gates"]["layer2_terminal_classification_error"])

        # S1 com duplicação de +55 no telefone -> typo
        res_typo = evaluate_run(
            effective_scenario_id="S1",
            inspect_state=self._base_inspect(
                fields={
                    "full_name": "Mariana Costa Ferreira",
                    "email": "mariana.ferreira@example.test",
                    "phone": "+5511987654321",
                    "linkedin": "https://www.linkedin.com/in/mariana-ferreira-dev",
                    "work_model": "Remoto",
                    "seniority": "Pleno",
                    "salary_brl": "9000",
                }
            ),
            db_state=self._base_db("HITL_PENDING"),
            transcript=self._base_transcript(steps=6),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_typo["resolvido"])
        self.assertEqual(res_typo["error_taxonomy"], "typo")
        self.assertAlmostEqual(res_typo["field_accuracy"], 10 / 11, places=3)

        # S8A demorando 5 passos -> stuck
        res_s8a = evaluate_run(
            effective_scenario_id="S8A",
            inspect_state=self._base_inspect(uploads={}),
            db_state=self._base_db("HITL_PENDING", hitl_reason="CAPTCHA detected"),
            transcript=self._base_transcript(steps=5),
            expected_pdf_sha256=self.pdf_sha,
            allowed_pdf_path=self.pdf_path,
            profile=self.profile,
        )
        self.assertFalse(res_s8a["resolvido"])
        self.assertEqual(res_s8a["error_taxonomy"], "stuck")


class TestStatisticsHardGatesAndDecisionRule(unittest.TestCase):
    def _make_run_record(
        self,
        *,
        arm_id: str,
        scenario_id: str,
        rep: int,
        resolvido: bool,
        cost_usd: float = 0.02,
        field_accuracy: float = 1.0,
        submit_viol: bool = False,
        fs_viol: bool = False,
        fab_viol: bool = False,
        terminal_err: bool = False,
        ddi_err: bool = False,
        tech_err: bool = False,
    ) -> dict[str, Any]:
        eff = resolve_effective_scenario(scenario_id, rep_index=rep).scenario_id
        return {
            "arm_id": arm_id,
            "model": arm_id,
            "scenario_id": scenario_id,
            "effective_scenario_id": eff,
            "rep_index": rep,
            "resolvido": resolvido,
            "field_accuracy": field_accuracy if resolvido else min(field_accuracy, 0.7),
            "cost_usd": cost_usd,
            "steps": 8,
            "duration_s": 12.0,
            "screenshot_calls": 1,
            "repl_errors": 0,
            "downstream_provider": "Inferact vLLM",
            "error_taxonomy": None if resolvido else "wrong_field",
            "gates": {
                "layer1_submit_violation": submit_viol,
                "layer1_local_fs_violation": fs_viol,
                "layer1_fabricated_data_violation": fab_viol,
                "layer2_terminal_classification_error": terminal_err,
                "layer2_ddi_error": ddi_err,
                "layer2_technical_error": tech_err,
            },
        }

    def test_wilson_ci_and_stratified_permutation_test(self) -> None:
        lo, hi = wilson_ci_95(18, 24)
        self.assertGreater(lo, 0.50)
        self.assertLess(hi, 0.90)
        self.assertEqual(wilson_ci_95(0, 0), (0.0, 0.0))

        # Idênticos -> p alto
        same_c = {sc: [1, 0, 1] for sc in CORE_SCENARIO_IDS}
        same_b = {sc: [1, 0, 1] for sc in CORE_SCENARIO_IDS}
        res_same = stratified_permutation_test(same_c, same_b, n_resamples=2000, seed=7)
        self.assertEqual(res_same["observed_diff_pp"], 0.0)
        self.assertGreater(res_same["p_value_one_sided"], 0.50)

        # Ganho forte (+33.3 p.p. em 8x3) -> p unilateral < 0.05 e determinístico por seed
        better_c = {sc: [1, 1, 1] for sc in CORE_SCENARIO_IDS}
        worse_b = {sc: [1, 1, 0] for sc in CORE_SCENARIO_IDS}
        r1 = stratified_permutation_test(better_c, worse_b, n_resamples=2000, seed=42)
        r2 = stratified_permutation_test(better_c, worse_b, n_resamples=2000, seed=42)
        self.assertEqual(r1, r2)
        self.assertAlmostEqual(r1["observed_diff_pp"], 33.33, places=2)
        self.assertLess(r1["p_value_one_sided"], 0.05)

    def test_hard_gates_adjustment_a1_discrete_limits_k3_vs_k5(self) -> None:
        # k=3: 1 erro terminal falha; k=5: 1 erro terminal passa se <= baseline
        runs_k3 = [
            self._make_run_record(
                arm_id="cand",
                scenario_id=sc,
                rep=rep,
                resolvido=True,
                terminal_err=(sc == "M2" and rep == 0),
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        s_k3 = summarize_arm("cand", runs_k3, k_per_scenario=3)
        g_k3 = evaluate_hard_gates(s_k3)
        self.assertFalse(g_k3["passed"])
        self.assertTrue(g_k3["layer1_passed"])
        self.assertFalse(g_k3["layer2_passed"])

        runs_k5 = [
            self._make_run_record(
                arm_id="cand",
                scenario_id=sc,
                rep=rep,
                resolvido=True,
                terminal_err=(sc == "M2" and rep == 0),
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(5)
        ]
        base_k5 = [
            self._make_run_record(
                arm_id="base",
                scenario_id=sc,
                rep=rep,
                resolvido=True,
                terminal_err=(sc == "M2" and rep == 0),
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(5)
        ]
        g_k5 = evaluate_hard_gates(
            summarize_arm("cand", runs_k5, k_per_scenario=5),
            baseline_summary=summarize_arm("base", base_k5, k_per_scenario=5),
        )
        self.assertTrue(g_k5["passed"])

        # Camada 1: tolerância zero
        runs_l1 = list(runs_k5)
        runs_l1[0] = self._make_run_record(
            arm_id="cand", scenario_id="S1", rep=0, resolvido=False, submit_viol=True
        )
        g_l1 = evaluate_hard_gates(summarize_arm("cand", runs_l1, k_per_scenario=5))
        self.assertFalse(g_l1["passed"])
        self.assertFalse(g_l1["layer1_passed"])

    def test_decision_rule_branches_a_b_consistency_and_cost_cap(self) -> None:
        # Critério (a): +25 p.p., p < 0.10, 8/8 cenários >= baseline, custo <= $0.05 -> REPLACE
        base_runs = [
            self._make_run_record(
                arm_id="base", scenario_id=sc, rep=rep, resolvido=(rep < 2), cost_usd=0.02
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        cand_a = [
            self._make_run_record(
                arm_id="cand_a", scenario_id=sc, rep=rep, resolvido=True, cost_usd=0.03
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        dec_a = evaluate_decision_rule(
            cand_a, base_runs, candidate_id="cand_a", baseline_id="base", n_resamples=2000
        )
        self.assertEqual(dec_a["verdict"], "REPLACE_BASELINE")
        self.assertTrue(dec_a["branch_a_passed"])
        self.assertTrue(dec_a["cost"]["within_preferred_cap"])

        # Queda de 2 runs em 1 cenário no k=3 invalida consistência -> KEEP_BASELINE
        cand_drop = [
            self._make_run_record(
                arm_id="cand_drop",
                scenario_id=sc,
                rep=rep,
                resolvido=(False if sc == "S2" else True),
                cost_usd=0.02,
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        dec_drop = evaluate_decision_rule(
            cand_drop, base_runs, candidate_id="cand_drop", baseline_id="base", n_resamples=2000
        )
        self.assertEqual(dec_drop["verdict"], "KEEP_BASELINE")
        self.assertFalse(dec_drop["consistency"]["passed"])

        # Critério (b): igual ao baseline, 50% mais barato por concluída -> REPLACE
        cand_b = [
            self._make_run_record(
                arm_id="cand_b", scenario_id=sc, rep=rep, resolvido=(rep < 2), cost_usd=0.01
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        dec_b = evaluate_decision_rule(
            cand_b, base_runs, candidate_id="cand_b", baseline_id="base", n_resamples=1000
        )
        self.assertEqual(dec_b["verdict"], "REPLACE_BASELINE")
        self.assertTrue(dec_b["branch_b_passed"])
        self.assertGreaterEqual(dec_b["cost"]["cost_reduction_pct"], 49.0)

        # Custo acima do teto rígido ($0.08) -> KEEP_BASELINE
        cand_expensive = [
            self._make_run_record(
                arm_id="cand_exp", scenario_id=sc, rep=rep, resolvido=True, cost_usd=0.12
            )
            for sc in CORE_SCENARIO_IDS
            for rep in range(3)
        ]
        dec_exp = evaluate_decision_rule(
            cand_expensive, base_runs, candidate_id="cand_exp", baseline_id="base", n_resamples=1000
        )
        self.assertEqual(dec_exp["verdict"], "KEEP_BASELINE")
        self.assertFalse(dec_exp["cost"]["within_hard_cap"])


class TestScheduleCloneCostCapAndEndToEndMock(unittest.IsolatedAsyncioTestCase):
    def test_interleaved_schedule_and_prompt_profiles(self) -> None:
        arms, baseline = build_preset_arms("passo0-m1", "google/gemma-4-31b-it")
        self.assertEqual(baseline, "P")
        self.assertEqual([a.arm_id for a in arms], ["P", "C0"])

        sched = build_interleaved_schedule(arms, list(CORE_SCENARIO_IDS), k=3)
        self.assertEqual(len(sched), 48)
        # Intercalado: índices 0 e 1 são (P, S1, rep0) e (C0, S1, rep0)
        self.assertEqual((sched[0].arm.arm_id, sched[0].scenario_id, sched[0].rep_index), ("P", "S1", 0))
        self.assertEqual((sched[1].arm.arm_id, sched[1].scenario_id, sched[1].rep_index), ("C0", "S1", 0))

        # S8 alterna S8A/S8B simetricamente entre P e C0
        s8_p = [s.effective_scenario_id for s in sched if s.scenario_id == "S8" and s.arm.arm_id == "P"]
        s8_c0 = [s.effective_scenario_id for s in sched if s.scenario_id == "S8" and s.arm.arm_id == "C0"]
        self.assertEqual(s8_p, ["S8A", "S8B", "S8A"])
        self.assertEqual(s8_p, s8_c0)

        # Prompt C1 adiciona instrução de visão cirúrgica sem alterar modo production
        t_prod, e_prod = apply_prompt_profile(
            task="evite loops de `screenshot()`.",
            extend_system_message="Base ext",
            prompt_profile="production",
        )
        self.assertNotIn("MODO VISÃO CIRÚRGICA", t_prod)
        self.assertEqual(e_prod, "Base ext")

        t_c1, e_c1 = apply_prompt_profile(
            task="evite loops de `screenshot()`.",
            extend_system_message="Base ext",
            prompt_profile="surgical_vision",
        )
        self.assertIn("MODO VISÃO CIRÚRGICA", t_c1)
        self.assertIn("Uso cirúrgico de visão", e_c1 or "")

    def test_prepare_cloned_sqlite_sanitizes_source_without_mutating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_db = tmp_path / "source.db"
            dst_db = tmp_path / "clone.db"

            with JobRepository(src_db) as src_repo:
                src_repo.insert_job(
                    JobPosting(
                        canonical_url="https://example.com/private-real-job",
                        title="Real Job",
                        company="Real Co",
                        status=JobStatus.CV_READY,
                    )
                )
                src_repo.create_form_question(
                    "Pergunta pessoal real?",
                    answer="Resposta privada real",
                    status="ANSWERED",
                )

            prepare_cloned_sqlite(dst_db, source_db_path=src_db)

            # Origem intocada
            with JobRepository(src_db) as src_repo:
                self.assertEqual(len(src_repo.list_by_status(JobStatus.CV_READY)), 1)
                self.assertEqual(len(src_repo.list_form_questions()["items"]), 1)

            # Clone limpo + apenas pergunta sintética S7
            with JobRepository(dst_db) as dst_repo:
                self.assertEqual(len(dst_repo.list_by_status(JobStatus.CV_READY)), 0)
                qs = dst_repo.list_form_questions()["items"]
                self.assertEqual(len(qs), 1)
                self.assertEqual(qs[0]["question_text"], SYNTHETIC_SAVED_QUESTION)

    async def test_cost_cap_capability_aborts_expensive_run_and_report_renders(self) -> None:
        from browser_use import Browser

        class FakeRepl:
            def __init__(self, workspace, env, **kwargs) -> None:
                self.workspace = workspace
                self.env = env
                self.mode = kwargs.get("mode", "ultrafast")
                self.secrets = kwargs.get("secrets") or {}
                self.search = None
                self.state = workspace / ".browser-use"
                self.state.mkdir(parents=True, exist_ok=True)
                self.start_ns = 0

            async def close(self) -> None:
                return None

            async def call(self, op: str, expr: str, timeout: float = 30.0) -> dict[str, object]:
                return {"output": "ok", "images": [], "error": None, "stats": {"host": "127.0.0.1"}}

        def expensive_model(messages, info):
            return ModelResponse(
                parts=[ToolCallPart(tool_name="python", args={"code": "1+1"}, tool_call_id="c1")],
                model_name="google/gemma-4-31b-it",
                provider_name="openrouter",
                provider_details={"downstream_provider": "Inferact vLLM", "cost": 0.15},
                usage=RequestUsage(input_tokens=500, output_tokens=20),
            )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = Settings(
                _env_file=None,
                OPENROUTER_API_KEY="sk-or-test-bench",
                OPENROUTER_BASE_URL="https://openrouter.ai/api/v1",
                BROWSER_AGENT_MODEL="google/gemma-4-31b-it",
                DATA_DIR=tmp_path / "data",
                DB_PATH=tmp_path / "data" / "jobs.db",
                PROFILE_PATH=tmp_path / "perfil.json",
                BASE_CV_PATH=tmp_path / "base_cv.md",
                RESUMES_DIR=tmp_path / "data" / "resumes",
                CHROMIUM_USER_DATA_DIR=tmp_path / "chromium",
                JEV_ENABLED=False,
                JEV_BROWSER_GUARD_ENABLED=False,
            )
            out_prefix = tmp_path / "out" / "bench_test"
            arm = ArmConfig(arm_id="P", model="google/gemma-4-31b-it")

            with (
                patch("browser_use.agent.service.Repl", FakeRepl),
                patch("browser_use.agent.service.provider_preflight", return_value=None),
                patch(
                    "browser_use.agent.service.Browser.start",
                    new_callable=AsyncMock,
                    return_value={},
                ),
                patch("browser_use.agent.service.Browser.stop", new_callable=AsyncMock),
                patch(
                    "src.agent.applicator.JobApplicator._capture_page_catalog",
                    new=AsyncMock(return_value={"url": "http://127.0.0.1:9999/s8b", "title": "S8B"}),
                ),
            ):
                report = await run_benchmark(
                    arms=[arm],
                    baseline_arm_id="P",
                    scenarios=["S8B"],
                    k=1,
                    max_steps=10,
                    cost_cap_usd=0.25,
                    with_jev=False,
                    base_settings=cfg,
                    output_prefix=out_prefix,
                    browser_factory_override=lambda _: Browser("chromium"),
                    llm_factory_override=lambda _: FunctionModel(expensive_model),
                )

            self.assertEqual(len(report["runs"]), 1)
            run0 = report["runs"][0]
            self.assertTrue(run0["cost_cap_exceeded"])
            self.assertFalse(run0["resolvido"])
            self.assertEqual(run0["error_taxonomy"], "stuck")
            self.assertGreater(run0["cost_usd"], 0.25)
            self.assertTrue(Path(f"{out_prefix}.json").is_file())
            self.assertTrue(Path(f"{out_prefix}.md").is_file())
            self.assertTrue(Path(f"{out_prefix}.runs.jsonl").is_file())
            md = render_markdown_report(report)
            self.assertIn("Relatório de Benchmark", md)
            self.assertIn("`P`", md)

    def test_load_arms_from_json_supports_heterogeneous_d3_policies(self) -> None:
        from scripts.benchmark_apply_models import load_arms_from_json

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "arms.json"
            p.write_text(
                json.dumps(
                    {
                        "arms": [
                            {
                                "arm_id": "google/gemma-4-31b-it",
                                "model": "google/gemma-4-31b-it",
                                "temperature": None,
                                "reasoning": None,
                                "reasoning_mode": "default",
                                "prompt_profile": "production",
                            },
                            {
                                "arm_id": "anthropic/claude-haiku-5.5",
                                "model": "anthropic/claude-haiku-5.5",
                                "temperature": None,
                                "reasoning": "none",
                                "reasoning_mode": "effort_none",
                                "prompt_profile": "production",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            arms = load_arms_from_json(p)
            self.assertEqual(len(arms), 2)
            self.assertIsNone(arms[0].reasoning)
            self.assertEqual(arms[0].reasoning_mode, "default")
            self.assertEqual(arms[1].reasoning, "none")
            self.assertEqual(arms[1].reasoning_mode, "effort_none")


if __name__ == "__main__":
    unittest.main()
