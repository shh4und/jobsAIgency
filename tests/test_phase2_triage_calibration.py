"""Testes unitários da Fase 2 — Calibração Evidence-First da Triagem & Reasoning-Off."""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from openai import BadRequestError

from src.config import CandidateProfile, JobPosting, Settings, SourcePlatform
from src.triage.classifier import (
    JobTriageClassifier,
    RequirementAuditItem,
    TriageResult,
    _profile_for_prompt,
    build_system_prompt,
)


def _make_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "schema_version": 2,
            "target_seniority": ["Junior", "Pleno", "Mid-Level"],
            "personal": {
                "full_name": "Candidato Teste",
                "email": "teste@example.com",
                "phone": "+5579999999999",
                "city": "Aracaju",
                "state": "SE",
                "country": "Brasil",
                "zip_code": "49000-000",
            },
            "links": {"github": "https://github.com/teste"},
            "summary": "Desenvolvedor Backend Python/Go. Inglês intermediário.",
            "tech_stack": {
                "primary_role": "Backend Engineer",
                "seniority": "mid",
                "total_years_of_experience": 3,
                "skills": [
                    {
                        "name": "Python",
                        "years_of_experience": 3,
                        "level": "advanced",
                        "professional": True,
                    },
                    {
                        "name": "AWS (EC2)",
                        "years_of_experience": 1,
                        "level": "intermediate",
                        "professional": True,
                    },
                ],
                "familiar_concepts": ["AWS Lambda", "API Gateway", "Terraform"],
                "certifications": [],
            },
            "experience": [],
            "education": [],
            "projects": [],
            "languages": [
                {"language": "Português", "proficiency": "native"},
                {"language": "Inglês", "proficiency": "intermediate"},
            ],
            "salary": {
                "currency": "BRL",
                "period": "monthly",
                "contract_types": ["CLT", "PJ"],
                "minimum": 4500,
                "target": 6500,
            },
            "location": {
                "current_location": "Aracaju, SE, Brasil",
                "work_models": ["remote"],
                "willing_to_relocate": False,
                "require_explicit_work_model_for_remote": True,
            },
            "strict_constraints": {
                "never_claim_skills": ["Azure", "Django", "Kubernetes", "RAG"],
            },
        }
    )


def _make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "OPENROUTER_API_KEY": "sk-or-test",
        "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
        "TRIAGE_MODEL": "anthropic/claude-haiku-5.5",
        "BROWSER_AGENT_MODEL": "openai/gpt-5.4-nano",
        "CHROMIUM_USER_DATA_DIR": Path("/tmp/chromium-test-profile"),
        "JEV_ENABLED": False,
        "TRIAGE_MIN_JD_CHARS_HITL": 0,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _make_bad_request(message: str) -> BadRequestError:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(400, request=req, json={"error": {"message": message}})
    return BadRequestError(message, response=resp, body={"error": {"message": message}})


class TestPhase2EvidenceFirstPromptAndSchema(unittest.TestCase):
    def test_build_system_prompt_uses_evidence_first_json_order(self) -> None:
        prompt = build_system_prompt(["Junior", "Pleno", "Mid-Level"], max_required_years=4)
        self.assertIn('target_seniority: ["Junior", "Pleno", "Mid-Level"]', prompt)

        idx_audit = prompt.index('"mandatory_requirements_audit"')
        idx_lang = prompt.index('"language_required"')
        idx_work = prompt.index('"work_model_stated"')
        idx_missing = prompt.index('"missing_requirements"')
        idx_reasoning = prompt.index('"reasoning"')
        idx_score = prompt.index('"match_score"')
        idx_decision = prompt.index('"decision"')

        self.assertLess(idx_lang, idx_work)
        self.assertLess(idx_work, idx_audit)
        self.assertLess(idx_audit, idx_missing)
        self.assertLess(idx_missing, idx_reasoning)
        self.assertLess(idx_reasoning, idx_score)
        self.assertLess(idx_score, idx_decision)
        self.assertIn("MET | PARTIAL | ADJACENT | MISSING", prompt)
        self.assertIn("familiar_concepts", prompt)
        self.assertIn("never_claim_skills", prompt)

    def test_profile_for_prompt_exposes_familiar_concepts_and_never_claim(self) -> None:
        profile = _make_profile()
        serialized = _profile_for_prompt(profile)
        self.assertEqual(
            serialized["familiar_concepts"],
            ["AWS Lambda", "API Gateway", "Terraform"],
        )
        self.assertEqual(
            serialized["never_claim_skills"],
            ["Azure", "Django", "Kubernetes", "RAG"],
        )

    def test_triage_result_syncs_missing_and_partial_from_audit_without_duplicates(self) -> None:
        result = TriageResult.model_validate(
            {
                "title": "Dev Python",
                "company": "Empresa X",
                "required_seniority": "Pleno",
                "min_years_required": 3,
                "language_required": "Inglês fluente obrigatório",
                "work_model_stated": "remote",
                "mandatory_requirements_audit": [
                    {
                        "requirement": "Python",
                        "status": "MET",
                        "profile_evidence": "Python 3y advanced",
                    },
                    {
                        "requirement": "AWS Lambda",
                        "status": "ADJACENT",
                        "profile_evidence": "familiar_concepts: AWS Lambda",
                    },
                    {
                        "requirement": "Django",
                        "status": "ausente",
                        "profile_evidence": None,
                    },
                    {
                        "requirement": "Inglês fluente",
                        "status": "MISSING",
                        "profile_evidence": None,
                    },
                    {
                        "requirement": "Node.js backend principal",
                        "status": "parcial",
                        "profile_evidence": "Sem foco backend principal",
                    },
                ],
                "missing_requirements": ["Django"],
                "reasoning": "Faltam Django e inglês fluente.",
                "match_score": 41,
                "decision": "REJECT",
            }
        )
        self.assertEqual(len(result.mandatory_requirements_audit), 5)
        self.assertEqual(result.mandatory_requirements_audit[2].status, "MISSING")
        self.assertEqual(result.mandatory_requirements_audit[4].status, "PARTIAL")
        self.assertEqual(
            result.missing_requirements,
            ["Django", "Inglês fluente", "Node.js backend principal"],
        )

    def test_triage_result_preserves_backward_compatibility_with_legacy_payload(self) -> None:
        legacy = TriageResult.model_validate(
            {
                "title": "Backend Python Pleno",
                "company": "Acme",
                "match_score": 78,
                "decision": "APPROVE",
                "missing_requirements": [],
                "reasoning": "Bom alinhamento.",
            }
        )
        self.assertEqual(legacy.mandatory_requirements_audit, [])
        self.assertIsNone(legacy.language_required)
        self.assertIsNone(legacy.work_model_stated)
        self.assertEqual(legacy.decision, "APPROVE")

    def test_requirement_audit_item_normalizes_status_aliases(self) -> None:
        item = RequirementAuditItem.model_validate(
            {"requirement": "RAG", "status": "not_met", "profile_evidence": "   "}
        )
        self.assertEqual(item.status, "MISSING")
        self.assertIsNone(item.profile_evidence)

    def test_settings_defaults_reflect_phase2_calibrated_triage_winner(self) -> None:
        self.assertEqual(
            Settings.model_fields["TRIAGE_MODEL"].default,
            "deepseek/deepseek-v4.1-flash-1214",
        )
        self.assertEqual(Settings.model_fields["TRIAGE_MAX_TOKENS"].default, 1600)
        self.assertEqual(Settings.model_fields["TRIAGE_REASONING_MODE"].default, "effort_none")


class TestPhase2CallLlmParametersAndReasoningOff(unittest.IsolatedAsyncioTestCase):
    async def test_call_llm_uses_temp_zero_max_tokens_and_reasoning_effort_none(self) -> None:
        captured: list[dict[str, Any]] = []

        class _FakeCompletions:
            async def create(self, **kwargs: Any) -> Any:
                captured.append(kwargs)
                payload = {
                    "title": "Backend Python",
                    "company": "MixRank",
                    "required_seniority": "Junior",
                    "min_years_required": 2,
                    "language_required": "English intermediate",
                    "work_model_stated": "remote",
                    "mandatory_requirements_audit": [
                        {
                            "requirement": "Python",
                            "status": "MET",
                            "profile_evidence": "Python 3y",
                        }
                    ],
                    "missing_requirements": [],
                    "reasoning": "Excelente fit técnico.",
                    "match_score": 88,
                    "decision": "APPROVE",
                }
                msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))
                usage = {
                    "prompt_tokens": 1200,
                    "completion_tokens": 220,
                    "cost": 0.00023,
                    "completion_tokens_details": {"reasoning_tokens": 0},
                }
                return SimpleNamespace(
                    id="gen-phase2-1",
                    choices=[SimpleNamespace(message=msg)],
                    usage=usage,
                )

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=_FakeCompletions()),
            close=lambda: asyncio.sleep(0),
        )
        settings = _make_settings(TRIAGE_MAX_TOKENS=1500, TRIAGE_REASONING_MODE="effort_none")
        clf = JobTriageClassifier(settings, _make_profile(), client=fake_client)  # type: ignore[arg-type]
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/999001",
            source_platform=SourcePlatform.LINKEDIN,
            title="Junior Software Engineer",
            company="MixRank",
            raw_jd="Remote Python backend engineering role " * 40,
        )

        res = await clf._call_llm(job)
        self.assertEqual(res.match_score, 88.0)
        self.assertEqual(res.work_model_stated, "remote")
        self.assertEqual(len(captured), 1)
        call_kwargs = captured[0]
        self.assertEqual(call_kwargs["temperature"], 0.0)
        self.assertEqual(call_kwargs["max_tokens"], 1500)
        self.assertEqual(call_kwargs["response_format"], {"type": "json_object"})
        self.assertEqual(
            call_kwargs["extra_body"],
            {"usage": {"include": True}, "reasoning": {"effort": "none"}},
        )

    async def test_call_llm_supports_enabled_false_and_off_reasoning_modes(self) -> None:
        captured: list[dict[str, Any]] = []

        class _FakeCompletions:
            async def create(self, **kwargs: Any) -> Any:
                captured.append(kwargs)
                payload = {
                    "title": "Dev Python",
                    "company": "Acme",
                    "missing_requirements": [],
                    "reasoning": "Aderente.",
                    "match_score": 76,
                    "decision": "APPROVE",
                }
                msg = SimpleNamespace(content=json.dumps(payload))
                return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=_FakeCompletions()),
            close=lambda: asyncio.sleep(0),
        )
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/999002",
            title="Dev Python",
            raw_jd="Vaga remota Python " * 40,
        )

        clf_enabled_false = JobTriageClassifier(
            _make_settings(TRIAGE_REASONING_MODE="enabled_false"),
            _make_profile(),
            client=fake_client,  # type: ignore[arg-type]
        )
        await clf_enabled_false._call_llm(job)
        self.assertEqual(
            captured[-1]["extra_body"],
            {"usage": {"include": True}, "reasoning": {"enabled": False}},
        )

        clf_off = JobTriageClassifier(
            _make_settings(TRIAGE_REASONING_MODE="off"),
            _make_profile(),
            client=fake_client,  # type: ignore[arg-type]
        )
        await clf_off._call_llm(job)
        self.assertEqual(captured[-1]["extra_body"], {"usage": {"include": True}})

    async def test_call_llm_falls_back_when_provider_rejects_reasoning_param(self) -> None:
        captured: list[dict[str, Any]] = []

        class _RejectReasoningOnceCompletions:
            async def create(self, **kwargs: Any) -> Any:
                captured.append(kwargs)
                if "reasoning" in kwargs.get("extra_body", {}):
                    raise _make_bad_request("Unsupported parameter: reasoning")
                payload = {
                    "title": "Dev Python",
                    "company": "Acme",
                    "missing_requirements": [],
                    "reasoning": "Fallback bem-sucedido.",
                    "match_score": 74,
                    "decision": "APPROVE",
                }
                msg = SimpleNamespace(content=json.dumps(payload))
                return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=_RejectReasoningOnceCompletions()),
            close=lambda: asyncio.sleep(0),
        )
        clf = JobTriageClassifier(
            _make_settings(TRIAGE_REASONING_MODE="effort_none"),
            _make_profile(),
            client=fake_client,  # type: ignore[arg-type]
        )
        job = JobPosting(
            canonical_url="https://www.linkedin.com/jobs/view/999003",
            title="Dev Python",
            raw_jd="Vaga remota Python " * 40,
        )
        res = await clf._call_llm(job)
        self.assertEqual(res.match_score, 74.0)
        self.assertEqual(len(captured), 2)
        self.assertIn("reasoning", captured[0]["extra_body"])
        self.assertNotIn("reasoning", captured[1]["extra_body"])


if __name__ == "__main__":
    unittest.main()
