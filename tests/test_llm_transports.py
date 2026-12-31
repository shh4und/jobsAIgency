"""Testes da FUT-5 Sub-fase 5A — LLMTransport unificado e provedores CLI locais."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from starlette.testclient import TestClient

from src.config import CandidateProfile, JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.llm.transports import (
    AgyCliTransport,
    ClaudeCliTransport,
    CodexCliTransport,
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    OpenCodeCliTransport,
    SubprocessExecutionResult,
    effective_triage_concurrency,
    is_cli_only_mode,
    normalize_provider,
    parse_provider_model_spec,
    probe_cli_providers,
    resolve_stage_provider_and_model,
    validate_stage_provider_ready,
)
from src.resume.engine.cover_letter import generate_cover_letter
from src.resume.engine.interview_prep import generate_interview_prep
from src.resume.engine.llm_client import NativeResumeLLMClient
from src.resume.engine.model_recommendations import get_recommended_models
from src.resume.engine.schemas import ResumeData
from src.server.app import create_app
from src.triage.classifier import JobTriageClassifier


def _make_settings(tmp_dir: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "CHROMIUM_USER_DATA_DIR": tmp_dir / "chromium",
        "DATA_DIR": tmp_dir / "data",
        "DB_PATH": tmp_dir / "data" / "jobs.db",
        "PROFILE_PATH": tmp_dir / "data" / "perfil.json",
        "RESUMES_DIR": tmp_dir / "data" / "resumes",
        "SESSION_LOGS_DIR": tmp_dir / "data" / "logs",
    }
    base.update(overrides)
    return Settings(**base)


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "schema_version": 2,
            "target_seniority": ["Junior", "Pleno"],
            "personal": {
                "full_name": "Maria Teste",
                "email": "maria@example.com",
                "phone": "+5511999999999",
                "city": "São Paulo",
                "state": "SP",
                "country": "Brasil",
                "zip_code": "01000-000",
            },
            "links": {"github": "https://github.com/maria"},
            "tech_stack": {
                "primary_role": "Backend Engineer",
                "seniority": "mid",
                "total_years_of_experience": 3.0,
                "skills": [
                    {
                        "name": "Python",
                        "years_of_experience": 3.0,
                        "level": "advanced",
                    }
                ],
            },
            "salary": {"currency": "BRL", "period": "monthly", "contract_types": ["CLT"]},
            "location": {
                "current_location": "São Paulo, SP, Brasil",
                "work_models": ["remote"],
            },
        }
    )


def _sample_resume() -> dict[str, Any]:
    return ResumeData.model_validate(
        {
            "personalInfo": {
                "name": "Maria Teste",
                "title": "Backend Engineer",
                "email": "maria@example.com",
                "location": "São Paulo, SP",
            },
            "summary": "Desenvolvedora Python com experiência em APIs FastAPI e PostgreSQL.",
            "workExperience": [
                {
                    "id": 1,
                    "title": "Backend Developer",
                    "company": "Acme Tech",
                    "years": "2023 - Presente",
                    "description": ["Construiu APIs REST em Python e FastAPI."],
                }
            ],
            "additional": {"technicalSkills": ["Python", "FastAPI", "PostgreSQL"]},
        }
    ).model_dump(mode="json")


def _make_dummy_executable(tmp_dir: Path, name: str) -> Path:
    bin_path = tmp_dir / name
    bin_path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    bin_path.chmod(bin_path.stat().st_mode | stat.S_IEXEC)
    return bin_path


class TestCliTransportsUnit(unittest.TestCase):
    def test_provider_normalization_and_inline_spec_parsing(self) -> None:
        self.assertEqual(normalize_provider("agy"), "agy_cli")
        self.assertEqual(normalize_provider("claude"), "claude_cli")
        self.assertEqual(normalize_provider("codex"), "codex_cli")
        self.assertEqual(normalize_provider("opencode"), "opencode_cli")
        self.assertEqual(normalize_provider("openrouter"), "openrouter")
        with self.assertRaises(ValueError):
            normalize_provider("unknown_cli")

        self.assertEqual(
            parse_provider_model_spec("claude_cli:sonnet"),
            ("claude_cli", "sonnet"),
        )
        self.assertEqual(
            parse_provider_model_spec("agy_cli"),
            ("agy_cli", None),
        )
        self.assertEqual(
            parse_provider_model_spec("opencode_cli:anthropic/claude-sonnet-4-5"),
            ("opencode_cli", "anthropic/claude-sonnet-4-5"),
        )
        self.assertEqual(
            parse_provider_model_spec("google/gemini-2.5-flash"),
            ("openrouter", "google/gemini-2.5-flash"),
        )

    def test_agy_cli_transport_stream_json_parsing_and_fallback(self) -> None:
        # 1) Modo primário: --input-format stream-json --output-format stream-json (NDJSON via stdin)
        stream_calls: list[tuple[list[str], str]] = []

        async def stream_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            stream_calls.append((list(args), stdin_text))
            ndjson_out = "\n".join(
                [
                    json.dumps(
                        {
                            "event": "init",
                            "conversation_id": "agy-stream-001",
                            "init": {"cwd": str(cwd)},
                        }
                    ),
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "conversation_id": "agy-stream-001",
                                "step_index": 1,
                                "state": "DONE",
                                "step_type": "agent_response",
                                "text_delta": '{"ok": true, "score": 91}\n',
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "conversation_id": "agy-stream-001",
                                "status": "SUCCESS",
                                "response": '{"ok": true, "score": 91}\n',
                                "structured_output": {"ok": True, "score": 91},
                                "usage": {
                                    "input_tokens": 210,
                                    "output_tokens": 45,
                                    "thinking_tokens": 18,
                                    "cache_read_tokens": 30,
                                    "total_tokens": 255,
                                },
                            },
                        }
                    ),
                ]
            )
            return SubprocessExecutionResult(
                returncode=0,
                stdout=ndjson_out,
                stderr="",
                latency_ms=140.5,
            )

        transport = AgyCliTransport(
            model="gemini-4-neon-medium",
            subprocess_runner=stream_runner,
        )
        res = asyncio.run(
            transport.complete_json(
                prompt="Avalie a vaga",
                system_prompt="Responda em JSON",
                operation="triage:test",
                json_schema={"type": "object"},
            )
        )
        self.assertEqual(len(stream_calls), 1)
        args0, stdin0 = stream_calls[0]
        self.assertIn("--input-format", args0)
        self.assertIn("stream-json", args0)
        self.assertIn("--output-format", args0)
        self.assertIn("--disable-slash-commands", args0)
        self.assertIn("--json-schema", args0)
        self.assertNotIn("--print", args0)
        self.assertNotIn("--mode", args0)
        # stdin deve ser uma linha NDJSON válida com event="user"
        stdin_obj = json.loads(stdin0.strip())
        self.assertEqual(stdin_obj["event"], "user")
        self.assertIn("Avalie a vaga", stdin_obj["message"]["content"])
        self.assertEqual(res.provider, "agy_cli")
        self.assertEqual(res.cost_usd, 0.0)
        self.assertEqual(res.parsed_json, {"ok": True, "score": 91})
        self.assertEqual(res.input_tokens, 210)
        self.assertEqual(res.output_tokens, 45)
        self.assertEqual(res.cached_tokens, 30)
        self.assertEqual(res.reasoning_tokens, 18)
        self.assertEqual(res.generation_id, "agy-stream-001")

        # 2) Fallback quando versão antiga do agy rejeita --input-format / flags opcionais:
        #    usa --output-format json --print=<prompt> (sem nunca passar --print antes de --output-format)
        fallback_calls: list[tuple[list[str], str]] = []

        async def fallback_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            fallback_calls.append((list(args), stdin_text))
            if len(fallback_calls) == 1:
                return SubprocessExecutionResult(
                    returncode=2,
                    stdout="",
                    stderr="flag provided but not defined: -input-format",
                    latency_ms=12.0,
                )
            payload = {
                "conversation_id": "agy-conv-123",
                "status": "SUCCESS",
                "model": "gemini-4-neon-medium",
                "response": '{"ok": true, "score": 88}',
                "usage": {"input_tokens": 110, "output_tokens": 25, "cache_read_tokens": 0},
            }
            return SubprocessExecutionResult(
                returncode=0,
                stdout=json.dumps(payload),
                stderr="",
                latency_ms=95.0,
            )

        transport_fb = AgyCliTransport(
            model="gemini-4-neon-medium",
            subprocess_runner=fallback_runner,
        )
        res_fb = asyncio.run(
            transport_fb.complete_json(
                prompt="Avalie a vaga",
                system_prompt="Responda em JSON",
                operation="interview_prep",
                json_schema={"type": "object"},
            )
        )
        self.assertEqual(len(fallback_calls), 2)
        fb_args, fb_stdin = fallback_calls[1]
        self.assertEqual(fb_stdin, "")
        self.assertIn("--output-format", fb_args)
        self.assertIn("json", fb_args)
        self.assertIn("--model", fb_args)
        self.assertNotIn("--print", fb_args)  # nunca bare --print sem '='
        print_flag = [a for a in fb_args if a.startswith("--print=")]
        self.assertEqual(len(print_flag), 1)
        self.assertIn("Avalie a vaga", print_flag[0])
        # --output-format vem antes de --print=...
        self.assertLess(fb_args.index("--output-format"), fb_args.index(print_flag[0]))
        self.assertEqual(res_fb.parsed_json, {"ok": True, "score": 88})
        self.assertEqual(res_fb.cached_tokens, 0)

        # 3) Erro explícito no envelope stream-json (status=ERROR)
        async def err_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            return SubprocessExecutionResult(
                returncode=0,
                stdout=json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "conversation_id": "agy-err-1",
                            "status": "ERROR",
                            "response": "",
                            "error": "daily limit reached on plan",
                        },
                    }
                ),
                stderr="",
                latency_ms=20.0,
            )

        transport_err = AgyCliTransport(subprocess_runner=err_runner)
        with self.assertRaises(LLMQuotaExhaustedError):
            asyncio.run(
                transport_err.complete_text(
                    prompt="Escreva carta",
                    system_prompt="Sistema",
                    operation="cover_letter",
                )
            )

    def test_claude_cli_transport_flags_and_structured_output(self) -> None:
        captured: list[tuple[list[str], str]] = []

        async def fake_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            captured.append((list(args), stdin_text))
            envelope = {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "session_id": "claude-sess-7",
                "model": "claude-sonnet-4-5",
                "structured_output": {"summary": "OK"},
                "usage": {
                    "input_tokens": 300,
                    "output_tokens": 80,
                    "cache_read_input_tokens": 50,
                },
            }
            return SubprocessExecutionResult(
                returncode=0,
                stdout=json.dumps(envelope),
                stderr="",
                latency_ms=220.0,
            )

        transport = ClaudeCliTransport(model="sonnet", subprocess_runner=fake_runner)
        res = asyncio.run(
            transport.complete_json(
                prompt="Extraia dados",
                system_prompt="Sistema estrito",
                operation="extract",
                json_schema={"type": "object", "properties": {"summary": {"type": "string"}}},
            )
        )
        args, stdin_text = captured[0]
        self.assertIn("-p", args)
        self.assertIn("--bare", args)
        self.assertIn("--tools", args)
        self.assertIn("", args)
        self.assertIn("--json-schema", args)
        self.assertEqual(stdin_text, "Extraia dados")
        self.assertEqual(res.provider, "claude_cli")
        self.assertEqual(res.cost_usd, 0.0)
        self.assertEqual(res.parsed_json, {"summary": "OK"})
        self.assertEqual(res.cached_tokens, 50)
        self.assertEqual(res.generation_id, "claude-sess-7")

    def test_codex_cli_transport_reads_output_file_and_jsonl_usage(self) -> None:
        async def fake_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            self.assertEqual(args[1], "exec")
            self.assertIn("--sandbox", args)
            self.assertIn("read-only", args)
            self.assertEqual(args[-1], "-")
            out_idx = args.index("-o") + 1
            Path(args[out_idx]).write_text('{"decision": "APPROVE"}', encoding="utf-8")
            jsonl = "\n".join(
                [
                    json.dumps({"type": "thread.started", "thread_id": "thr_abc"}),
                    json.dumps(
                        {
                            "type": "turn.completed",
                            "usage": {
                                "input_tokens": 500,
                                "output_tokens": 90,
                                "cached_input_tokens": 120,
                            },
                        }
                    ),
                ]
            )
            return SubprocessExecutionResult(
                returncode=0, stdout=jsonl, stderr="", latency_ms=310.0
            )

        transport = CodexCliTransport(model="gpt-5.4-mini", subprocess_runner=fake_runner)
        res = asyncio.run(
            transport.complete_json(
                prompt="Classifique",
                system_prompt="JSON",
                operation="triage",
                json_schema={"type": "object"},
            )
        )
        self.assertEqual(res.provider, "codex_cli")
        self.assertEqual(res.cost_usd, 0.0)
        self.assertEqual(res.parsed_json, {"decision": "APPROVE"})
        self.assertEqual(res.input_tokens, 500)
        self.assertEqual(res.output_tokens, 90)
        self.assertEqual(res.cached_tokens, 120)
        self.assertEqual(res.generation_id, "thr_abc")

    def test_opencode_cli_transport_parses_jsonl_chunks_and_tokens(self) -> None:
        async def fake_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            self.assertEqual(args[1], "run")
            self.assertIn("--format", args)
            self.assertIn("json", args)
            jsonl = "\n".join(
                [
                    json.dumps(
                        {
                            "type": "text",
                            "sessionID": "oc_sess_1",
                            "part": {"type": "text", "text": '{"hello": '},
                        }
                    ),
                    json.dumps(
                        {
                            "type": "text",
                            "sessionID": "oc_sess_1",
                            "part": {"type": "text", "text": '"world"}'},
                        }
                    ),
                    json.dumps(
                        {
                            "type": "step_finish",
                            "sessionID": "oc_sess_1",
                            "part": {
                                "type": "step-finish",
                                "tokens": {
                                    "input": 180,
                                    "output": 24,
                                    "cache": {"read": 10},
                                },
                            },
                        }
                    ),
                ]
            )
            return SubprocessExecutionResult(
                returncode=0, stdout=jsonl, stderr="", latency_ms=190.0
            )

        transport = OpenCodeCliTransport(
            model="anthropic/claude-sonnet-4-5",
            subprocess_runner=fake_runner,
        )
        res = asyncio.run(
            transport.complete_json(
                prompt="Diga olá",
                system_prompt="JSON",
                operation="hello",
            )
        )
        self.assertEqual(res.provider, "opencode_cli")
        self.assertEqual(res.cost_usd, 0.0)
        self.assertEqual(res.parsed_json, {"hello": "world"})
        self.assertEqual(res.input_tokens, 180)
        self.assertEqual(res.output_tokens, 24)
        self.assertEqual(res.cached_tokens, 10)
        self.assertEqual(res.generation_id, "oc_sess_1")

    def test_cli_quota_error_and_semaphore_concurrency_cap(self) -> None:
        async def quota_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            return SubprocessExecutionResult(
                returncode=1,
                stdout="",
                stderr="Error: Daily usage limit / quota exceeded on your subscription",
                latency_ms=25.0,
            )

        quota_transport = ClaudeCliTransport(subprocess_runner=quota_runner)
        with self.assertRaises(LLMQuotaExhaustedError):
            asyncio.run(
                quota_transport.complete_text(
                    prompt="oi", system_prompt="sys", operation="quota_test"
                )
            )

        active = 0
        max_active = 0

        async def slow_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.03)
            active -= 1
            return SubprocessExecutionResult(
                returncode=0,
                stdout=json.dumps({"result": "ok"}),
                stderr="",
                latency_ms=30.0,
            )

        limited_transport = AgyCliTransport(
            max_concurrency=2,
            subprocess_runner=slow_runner,
        )

        async def run_burst() -> None:
            await asyncio.gather(
                *[
                    limited_transport.complete_text(
                        prompt=f"p{i}", system_prompt="sys", operation=f"op{i}"
                    )
                    for i in range(5)
                ]
            )

        asyncio.run(run_burst())
        self.assertLessEqual(max_active, 2)


class TestStageRoutingAndIntegration(unittest.TestCase):
    def test_cli_only_mode_works_without_openrouter_key_and_granular_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            agy_bin = _make_dummy_executable(tmp_dir, "agy")
            claude_bin = _make_dummy_executable(tmp_dir, "claude")
            codex_bin = _make_dummy_executable(tmp_dir, "codex")
            opencode_bin = _make_dummy_executable(tmp_dir, "opencode")

            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                TRIAGE_PROVIDER="claude_cli",
                TAILORING_PROVIDER="codex_cli",
                ONBOARDING_PROVIDER="opencode_cli",
                AGY_CLI_BIN=agy_bin,
                CLAUDE_CLI_BIN=claude_bin,
                CODEX_CLI_BIN=codex_bin,
                OPENCODE_CLI_BIN=opencode_bin,
                CLAUDE_CLI_MODEL="haiku",
                CODEX_CLI_MODEL="gpt-5.4-mini",
                OPENCODE_CLI_MODEL="openai/gpt-5",
                CLI_TRIAGE_CONCURRENCY=1,
            )

            self.assertTrue(is_cli_only_mode(settings))
            probe = probe_cli_providers(settings)
            self.assertEqual(probe["mode"], "cli_only")
            self.assertTrue(probe["cli_only_no_openrouter_key"])
            self.assertEqual(probe["stages"]["triage"]["provider"], "claude_cli")
            self.assertEqual(probe["stages"]["build-cv"]["provider"], "codex_cli")
            self.assertEqual(probe["stages"]["master-cv"]["provider"], "agy_cli")
            self.assertEqual(probe["stages"]["onboarding-profile"]["provider"], "opencode_cli")
            self.assertEqual(probe["stages"]["onboarding-questions"]["provider"], "opencode_cli")
            self.assertEqual(probe["stages"]["cover-letter"]["provider"], "agy_cli")
            self.assertEqual(probe["stages"]["interview-prep"]["provider"], "agy_cli")

            triage_cfg = resolve_stage_provider_and_model(settings, "triage")
            self.assertEqual(triage_cfg.provider, "claude_cli")
            # Não vaza TRIAGE_MODEL (slug OpenRouter) para o CLI claude
            self.assertEqual(triage_cfg.model, "haiku")
            self.assertEqual(effective_triage_concurrency(settings, requested_concurrency=8), 1)

            ready_cfg = validate_stage_provider_ready(settings, "triage")
            self.assertTrue(ready_cfg.is_cli)

            # Recomendações de modelo priorizam CLI ativo da etapa
            recs = get_recommended_models(settings, task="profile_extraction")
            self.assertEqual(recs["active_provider"], "opencode_cli")
            self.assertEqual(recs["default_model"], "opencode_cli:openai/gpt-5")

            # Se apontar para binário inexistente, falha com LLMProviderNotConfiguredError
            broken = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="codex_cli",
                CODEX_CLI_BIN=tmp_dir / "missing_codex_bin",
            )
            with self.assertRaises(LLMProviderNotConfiguredError):
                validate_stage_provider_ready(broken, "build-cv")

    def test_triage_and_native_stages_record_cli_provider_with_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="claude_cli",
                CLI_TRIAGE_CONCURRENCY=1,
            )
            settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
            profile = _sample_profile()

            async def triage_runner(
                args: list[str], stdin_text: str, cwd: Path, timeout: float
            ) -> SubprocessExecutionResult:
                triage_json = {
                    "title": "Desenvolvedor Python Pleno",
                    "company": "Acme Tech",
                    "required_seniority": "Pleno",
                    "min_years_required": 3.0,
                    "work_model_stated": "Remoto",
                    "mandatory_requirements_audit": [
                        {
                            "requirement": "Python",
                            "status": "MET",
                            "profile_evidence": "3 anos de Python",
                        }
                    ],
                    "missing_requirements": [],
                    "reasoning": "Boa aderência à stack Python e remoto.",
                    "match_score": 86.0,
                    "decision": "APPROVE",
                }
                return SubprocessExecutionResult(
                    returncode=0,
                    stdout=json.dumps(
                        {
                            "type": "result",
                            "session_id": "cli-triage-1",
                            "structured_output": triage_json,
                            "usage": {"input_tokens": 410, "output_tokens": 95},
                        }
                    ),
                    stderr="",
                    latency_ms=150.0,
                )

            cli_transport = ClaudeCliTransport(
                model="haiku",
                max_concurrency=1,
                subprocess_runner=triage_runner,
            )

            job = JobPosting(
                canonical_url="https://example.com/jobs/python-pleno",
                source_platform="linkedin",
                title="Desenvolvedor Python Pleno",
                company="Acme Tech",
                raw_jd=(
                    "Vaga 100% remota para Desenvolvedor Python Pleno com 3 anos de experiência "
                    "em FastAPI, APIs REST e PostgreSQL. " * 25
                ),
                status=JobStatus.JD_FETCHED,
            )

            with JobRepository(settings.DB_PATH) as repo:
                repo.upsert_job(job)
                classifier = JobTriageClassifier(
                    settings, profile, transport=cli_transport
                )
                self.assertIsNone(classifier._jev_client)
                report = asyncio.run(classifier.run(repo))
                asyncio.run(classifier.aclose())

                self.assertEqual(report.jobs_approved, 1)
                saved_job = repo.get_job(job.id)
                assert saved_job is not None
                self.assertEqual(saved_job.status, JobStatus.TRIAGED_IN)

                # Testa Cover Letter e Interview Prep via CLI gravando em llm_usage_events
                async def cl_runner(
                    args: list[str], stdin_text: str, cwd: Path, timeout: float
                ) -> SubprocessExecutionResult:
                    return SubprocessExecutionResult(
                        returncode=0,
                        stdout=json.dumps(
                            {
                                "conversation_id": "agy-cl-1",
                                "result": (
                                    "Prezados, minha experiência em Python e FastAPI na Acme Tech "
                                    "conecta-se diretamente aos desafios desta vaga."
                                ),
                                "usage": {"input_tokens": 200, "output_tokens": 50},
                            }
                        ),
                        stderr="",
                        latency_ms=110.0,
                    )

                async def ip_runner(
                    args: list[str], stdin_text: str, cwd: Path, timeout: float
                ) -> SubprocessExecutionResult:
                    prep_obj = {
                        "role_fit_analysis": ["Forte alinhamento com Python e FastAPI."],
                        "resume_questions": [
                            {
                                "question": "Como estruturou as APIs REST na Acme Tech?",
                                "focus_area": "Arquitetura",
                                "suggested_answer_points": ["Explicar FastAPI e PostgreSQL"],
                            }
                        ],
                        "project_follow_ups": [],
                        "skill_gaps": [],
                        "talking_points": ["Destacar entregas em Python."],
                    }
                    out_idx = args.index("-o") + 1
                    Path(args[out_idx]).write_text(
                        json.dumps(prep_obj, ensure_ascii=False), encoding="utf-8"
                    )
                    return SubprocessExecutionResult(
                        returncode=0,
                        stdout=json.dumps(
                            {
                                "type": "thread.started",
                                "thread_id": "codex-ip-1",
                            }
                        ),
                        stderr="",
                        latency_ms=130.0,
                    )

                cl_client = NativeResumeLLMClient(
                    settings,
                    transport=AgyCliTransport(subprocess_runner=cl_runner),
                    repository=repo,
                    job_id=job.id,
                    stage="cover-letter",
                )
                cl_res = asyncio.run(
                    generate_cover_letter(
                        resume_data=_sample_resume(),
                        job_description=job.raw_jd or "",
                        llm_client=cl_client,
                        language="pt",
                    )
                )
                self.assertIn("Python", cl_res.cover_letter)

                ip_client = NativeResumeLLMClient(
                    settings,
                    transport=CodexCliTransport(subprocess_runner=ip_runner),
                    repository=repo,
                    job_id=job.id,
                    stage="interview-prep",
                )
                ip_res = asyncio.run(
                    generate_interview_prep(
                        resume_data=_sample_resume(),
                        job_description=job.raw_jd or "",
                        llm_client=ip_client,
                        language="pt",
                    )
                )
                self.assertEqual(len(ip_res.interview_prep.resume_questions), 1)

                # Verifica que os 3 eventos foram gravados com provider=<cli>_cli e cost_usd=0.0
                events_page = repo.list_llm_usage_events(limit=20)
                by_stage = {e["stage"]: e for e in events_page["items"]}
                self.assertEqual(by_stage["triage"]["provider"], "claude_cli")
                self.assertEqual(by_stage["triage"]["cost_usd"], 0.0)
                self.assertEqual(by_stage["cover-letter"]["provider"], "agy_cli")
                self.assertEqual(by_stage["cover-letter"]["cost_usd"], 0.0)
                self.assertEqual(by_stage["interview-prep"]["provider"], "codex_cli")
                self.assertEqual(by_stage["interview-prep"]["cost_usd"], 0.0)

    def test_api_endpoints_cli_providers_settings_and_no_openrouter_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            agy_bin = _make_dummy_executable(tmp_dir, "agy")
            env_path = tmp_dir / ".env"
            env_path.write_text(
                f"CHROMIUM_USER_DATA_DIR={tmp_dir / 'chromium'}\n"
                f"LLM_PROVIDER=agy_cli\n"
                f"AGY_CLI_BIN={agy_bin}\n",
                encoding="utf-8",
            )
            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                AGY_CLI_BIN=agy_bin,
            )
            app = create_app(settings_provider=lambda: settings)
            app.state.env_path = env_path

            with TestClient(app) as client:
                resp = client.get("/api/llm/providers")
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["mode"], "cli_only")
                self.assertTrue(body["cli_only_no_openrouter_key"])
                self.assertTrue(body["providers"]["agy_cli"]["available"])

                acc_resp = client.get("/api/accounts/status")
                self.assertEqual(acc_resp.status_code, 200)
                acc = acc_resp.json()
                self.assertFalse(acc["openrouter"]["configured"])
                self.assertEqual(acc["llm_providers"]["mode"], "cli_only")

                # Patch de configurações CLI no .env
                with patch.dict(os.environ, {}, clear=False):
                    patch_resp = client.patch(
                        "/api/config/settings",
                        json={
                            "LLM_PROVIDER": "agy_cli",
                            "TRIAGE_PROVIDER": "claude_cli",
                            "CLI_TRIAGE_CONCURRENCY": 1,
                            "CLAUDE_CLI_MODEL": "haiku",
                        },
                    )
                self.assertEqual(patch_resp.status_code, 200, patch_resp.text)
                updated = patch_resp.json()
                self.assertEqual(updated["LLM_PROVIDER"], "agy_cli")
                self.assertEqual(updated["TRIAGE_PROVIDER"], "claude_cli")
                self.assertEqual(updated["CLI_TRIAGE_CONCURRENCY"], 1)
                self.assertEqual(updated["CLAUDE_CLI_MODEL"], "haiku")


if __name__ == "__main__":
    unittest.main()
