"""Testes unitários sem rede da Fase 4 — Fase A (OpenRouterModel nativo, use_vision e telemetria)."""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic_ai.messages import (
    BinaryContent,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.usage import RequestUsage

from src.agent.applicator import (
    JobApplicator,
    _build_openrouter_reasoning_config,
    _create_openrouter_llm,
    _extract_final_ats_host,
    _extract_response_cost_and_usage,
    _extract_run_telemetry,
    _serialize_agent_history,
)
from src.config import CandidateProfile, JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.logging_utils import close_session_logging, start_session_logging


def _sample_settings(tmp_path: Path, **overrides: object) -> Settings:
    data_dir = tmp_path / "data"
    resumes_dir = data_dir / "resumes"
    data_dir.mkdir(parents=True, exist_ok=True)
    resumes_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, object] = {
        "_env_file": None,
        "OPENROUTER_API_KEY": "sk-or-test-phase4-123456",
        "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
        "BROWSER_AGENT_MODEL": "google/gemma-4-31b-it",
        "CHROMIUM_USER_DATA_DIR": tmp_path / "chromium-profile",
        "DATA_DIR": data_dir,
        "DB_PATH": data_dir / "jobs.db",
        "PROFILE_PATH": Path("/home/dnxx/projects/job-agent/data/perfil.json"),
        "BASE_CV_PATH": data_dir / "base_cv.md",
        "RESUMES_DIR": resumes_dir,
        "JEV_ENABLED": False,
        "JEV_BROWSER_GUARD_ENABLED": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _sample_profile() -> CandidateProfile:
    raw = json.loads(
        Path("/home/dnxx/projects/job-agent/data/perfil.json").read_text(encoding="utf-8")
    )
    return CandidateProfile.model_validate(raw)


def _make_pdf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n%phase4-unit-test\n")
    return path


class TestPhase4OpenRouterConfigAndModel(unittest.TestCase):
    def test_settings_defaults_remain_backward_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp))
            self.assertIsNone(cfg.BROWSER_AGENT_TEMPERATURE)
            self.assertIsNone(cfg.BROWSER_AGENT_REASONING)
            self.assertEqual(cfg.BROWSER_AGENT_REASONING_MODE, "effort_none")
            self.assertTrue(cfg.BROWSER_AGENT_USE_VISION)

            # Strings vazias de .env são normalizadas para None
            cfg_empty = _sample_settings(
                Path(tmp),
                BROWSER_AGENT_TEMPERATURE="  ",
                BROWSER_AGENT_REASONING="",
            )
            self.assertIsNone(cfg_empty.BROWSER_AGENT_TEMPERATURE)
            self.assertIsNone(cfg_empty.BROWSER_AGENT_REASONING)

            # Com defaults (temperature=None e reasoning=None), preserva ChatOpenAI
            from browser_use import ChatOpenAI

            llm = _create_openrouter_llm(cfg)
            self.assertIsInstance(llm, ChatOpenAI)
            self.assertEqual(llm.model, cfg.BROWSER_AGENT_MODEL)

    def test_reasoning_config_follows_decision_d3_fallback_order(self) -> None:
        self.assertEqual(_build_openrouter_reasoning_config(None, "effort_none"), (None, "default"))
        self.assertEqual(
            _build_openrouter_reasoning_config("none", "effort_none"),
            ({"effort": "none"}, "effort_none"),
        )
        self.assertEqual(
            _build_openrouter_reasoning_config("none", "enabled_false"),
            ({"enabled": False}, "enabled_false"),
        )
        self.assertEqual(
            _build_openrouter_reasoning_config("none", "default"),
            (None, "default"),
        )
        self.assertEqual(
            _build_openrouter_reasoning_config("low", "effort_none"),
            ({"effort": "low", "enabled": True}, "effort_low"),
        )
        self.assertEqual(
            _build_openrouter_reasoning_config("medium", "effort_none"),
            ({"effort": "medium", "enabled": True}, "effort_medium"),
        )

    def test_create_openrouter_llm_builds_native_openrouter_model_with_settings(self) -> None:
        from browser_use.agent.loop import _wants_cache, build_agent
        from browser_use.llm import resolve_model

        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(
                Path(tmp),
                BROWSER_AGENT_MODEL="anthropic/claude-haiku-4.5",
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
                BROWSER_AGENT_REASONING_MODE="effort_none",
            )
            llm = _create_openrouter_llm(cfg)
            self.assertIsInstance(llm, OpenRouterModel)
            self.assertEqual(llm.model_name, "anthropic/claude-haiku-4.5")
            self.assertEqual(
                llm.settings,
                {"temperature": 0.0, "openrouter_reasoning": {"effort": "none"}},
            )

            # browser_use.llm.resolve_model aceita diretamente pydantic_ai.models.Model
            resolved, extra = resolve_model(llm)
            self.assertIs(resolved, llm)
            self.assertEqual(extra, {})

            # Prompt caching do browser-use continua ativo para Claude em OpenRouterModel
            self.assertTrue(_wants_cache(llm, "openrouter", None))
            built = build_agent(llm, mode="ultrafast")
            self.assertEqual(built.model_settings, {"cache": True})
            self.assertEqual(llm.settings["temperature"], 0.0)
            self.assertEqual(llm.settings["openrouter_reasoning"], {"effort": "none"})

            # Fallback D3: enabled_false
            cfg_en_false = _sample_settings(
                Path(tmp),
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
                BROWSER_AGENT_REASONING_MODE="enabled_false",
            )
            llm_ef = _create_openrouter_llm(cfg_en_false)
            self.assertIsInstance(llm_ef, OpenRouterModel)
            self.assertEqual(
                llm_ef.settings,
                {"temperature": 0.0, "openrouter_reasoning": {"enabled": False}},
            )

            # Fallback D3: default (omite openrouter_reasoning, mantém temperature)
            cfg_default = _sample_settings(
                Path(tmp),
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
                BROWSER_AGENT_REASONING_MODE="default",
            )
            llm_def = _create_openrouter_llm(cfg_default)
            self.assertIsInstance(llm_def, OpenRouterModel)
            self.assertEqual(llm_def.settings, {"temperature": 0.0})

    def test_create_openrouter_llm_rejects_local_proxy_when_using_native_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(
                Path(tmp),
                OPENROUTER_BASE_URL="http://127.0.0.1:8787/v1",
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
            )
            with self.assertRaisesRegex(ValueError, "openrouter.ai"):
                _create_openrouter_llm(cfg)

    def test_compatible_profile_signature_and_parity_with_chat_openai_pydantic_model(self) -> None:
        """Teste de regressão: falha se browser-use alterar compatible_profile() ou o profile do OpenRouterModel."""
        from browser_use import ChatOpenAI
        from browser_use.llm import compatible_profile

        sig = inspect.signature(compatible_profile)
        self.assertEqual(
            len(sig.parameters),
            0,
            f"Assinatura de browser_use.llm.compatible_profile mudou: {sig}",
        )
        compat = compatible_profile()
        self.assertFalse(compat.get("openai_chat_supports_allowed_tools"))
        self.assertFalse(compat.get("openai_supports_strict_tool_definition"))

        with tempfile.TemporaryDirectory() as tmp:
            for model_id in ("google/gemma-4-31b-it", "anthropic/claude-haiku-4.5"):
                ref_model = ChatOpenAI(
                    model=model_id,
                    base_url="https://openrouter.ai/api/v1",
                    api_key="sk-or-test-parity",
                ).pydantic_model()
                cfg = _sample_settings(
                    Path(tmp),
                    BROWSER_AGENT_MODEL=model_id,
                    BROWSER_AGENT_TEMPERATURE=0.0,
                    BROWSER_AGENT_REASONING="none",
                )
                direct_model = _create_openrouter_llm(cfg)
                self.assertIsInstance(direct_model, OpenRouterModel)
                self.assertEqual(direct_model.profile, ref_model.profile)


class TestPhase4UseVisionAndAgentBuild(unittest.TestCase):
    def test_build_agent_forwards_use_vision_false_and_omits_when_true(self) -> None:
        from browser_use import Agent, Browser

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            profile = _sample_profile()

            # Caso 1: BROWSER_AGENT_USE_VISION=False -> passa use_vision=False ao Agent
            cfg_no_vision = _sample_settings(tmp_path, BROWSER_AGENT_USE_VISION=False)
            captured_kwargs: dict[str, object] = {}

            def fake_factory(**kwargs: object) -> object:
                captured_kwargs.update(kwargs)
                return SimpleNamespace(**kwargs)

            app_fake = JobApplicator(cfg_no_vision, profile, agent_factory=fake_factory)
            app_fake._build_agent(task="teste", llm=object(), browser=object(), tools=None)
            self.assertIn("use_vision", captured_kwargs)
            self.assertIs(captured_kwargs["use_vision"], False)

            # Também valida com browser_use.Agent real sem warning de argumento ignorado
            app_real = JobApplicator(cfg_no_vision, profile, agent_factory=Agent)
            real_llm = _create_openrouter_llm(cfg_no_vision)
            with self.assertNoLogs("browser_use.agent.service", level="WARNING"):
                real_agent = app_real._build_agent(
                    task="teste sem visao",
                    llm=real_llm,
                    browser=Browser("chromium"),
                    tools=None,
                )
            self.assertFalse(real_agent.use_vision)

            # Caso 2: BROWSER_AGENT_USE_VISION=True (default) -> omite use_vision (sem warning 1.0)
            cfg_default = _sample_settings(tmp_path, BROWSER_AGENT_USE_VISION=True)
            captured_default: dict[str, object] = {}

            def fake_factory_default(**kwargs: object) -> object:
                captured_default.update(kwargs)
                return SimpleNamespace(**kwargs)

            app_default = JobApplicator(cfg_default, profile, agent_factory=fake_factory_default)
            app_default._build_agent(task="teste", llm=object(), browser=object(), tools=None)
            self.assertNotIn("use_vision", captured_default)

            app_real_default = JobApplicator(cfg_default, profile, agent_factory=Agent)
            with self.assertNoLogs("browser_use.agent.service", level="WARNING"):
                real_agent_default = app_real_default._build_agent(
                    task="teste com visao padrao",
                    llm=real_llm,
                    browser=Browser("chromium"),
                    tools=None,
                )
            self.assertTrue(real_agent_default.use_vision)


class TestPhase4TelemetryExtraction(unittest.IsolatedAsyncioTestCase):
    def test_extract_response_cost_and_usage_captures_openrouter_fields(self) -> None:
        resp = ModelResponse(
            parts=[TextPart(content="ok")],
            model_name="google/gemma-4-31b-it",
            provider_name="openrouter",
            provider_details={
                "downstream_provider": "Inferact vLLM",
                "cost": 0.001234,
            },
            usage=RequestUsage(
                input_tokens=1500,
                output_tokens=80,
                cache_read_tokens=900,
                cache_write_tokens=120,
                details={"reasoning_tokens": 42},
            ),
        )
        info = _extract_response_cost_and_usage(resp)
        self.assertEqual(info["downstream_provider"], "Inferact vLLM")
        self.assertAlmostEqual(info["openrouter_cost_usd"], 0.001234)
        self.assertAlmostEqual(info["cost_usd"], 0.001234)
        self.assertEqual(info["input_tokens"], 1500)
        self.assertEqual(info["output_tokens"], 80)
        self.assertEqual(info["cached_tokens"], 900)
        self.assertEqual(info["cache_write_tokens"], 120)
        self.assertEqual(info["reasoning_tokens"], 42)

    def test_extract_final_ats_host_priority_and_normalization(self) -> None:
        fake_rec = SimpleNamespace(
            steps=[
                SimpleNamespace(host="www.linkedin.com"),
                SimpleNamespace(host="boards.greenhouse.io"),
            ]
        )
        self.assertEqual(
            _extract_final_ats_host(
                "https://form-app.inhire.app/apply/123?utm=1",
                "https://www.linkedin.com/jobs/view/1",
                recorder=fake_rec,
            ),
            "form-app.inhire.app",
        )
        self.assertEqual(
            _extract_final_ats_host("about:blank", "", None, recorder=fake_rec),
            "boards.greenhouse.io",
        )
        self.assertEqual(
            _extract_final_ats_host("http://127.0.0.1:41234/s3/form"),
            "127.0.0.1",
        )

    def test_serialize_agent_history_includes_telemetry_from_messages_and_recorder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(
                Path(tmp),
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
                BROWSER_AGENT_REASONING_MODE="enabled_false",
            )
            messages = [
                ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name="python",
                            args={"code": "screenshot()\nbu.click(1)"},
                            tool_call_id="call-1",
                        )
                    ],
                    model_name="google/gemma-4-31b-it",
                    provider_name="openrouter",
                    provider_details={"downstream_provider": "Modal", "cost": 0.0015},
                    usage=RequestUsage(
                        input_tokens=1000,
                        output_tokens=40,
                        cache_read_tokens=600,
                        cache_write_tokens=50,
                        details={"reasoning_tokens": 0},
                    ),
                ),
                ModelRequest(
                    parts=[
                        ToolReturnPart(
                            tool_name="python",
                            content=[
                                "ok",
                                BinaryContent(data=b"\x89PNG\r\n\x1a\n", media_type="image/png"),
                            ],
                            tool_call_id="call-1",
                        )
                    ]
                ),
                ModelResponse(
                    parts=[TextPart(content="done")],
                    model_name="google/gemma-4-31b-it",
                    provider_name="openrouter",
                    provider_details={"downstream_provider": "Modal", "cost": 0.0005},
                    usage=RequestUsage(
                        input_tokens=1200,
                        output_tokens=20,
                        cache_read_tokens=1000,
                        cache_write_tokens=0,
                        details={"reasoning_tokens": 12},
                    ),
                ),
            ]
            fake_rec = SimpleNamespace(
                steps=[
                    SimpleNamespace(
                        inp=1000,
                        out=40,
                        cached=600,
                        reason=0,
                        imgs=1,
                        helpers=["screenshot", "bu.click"],
                        err="ElementNotFound",
                        host="form-app.inhire.app",
                    ),
                    SimpleNamespace(
                        inp=1200,
                        out=20,
                        cached=1000,
                        reason=12,
                        imgs=0,
                        helpers=[],
                        err="",
                        host="form-app.inhire.app",
                    ),
                ],
                attempts=2,
                t0=0,
            )
            fake_agent = SimpleNamespace(_reports=SimpleNamespace(rec=fake_rec))
            fake_result = SimpleNamespace(
                status="completed",
                success=True,
                steps=2,
                duration_s=3.2,
                cost_usd=0.002,
                usage={"input": 2200, "output": 60, "cache_read": 1600, "cache_write": 50},
                text="done",
                partial=False,
                error=None,
                messages=messages,
            )

            serialized = _serialize_agent_history(
                fake_result,
                fake_agent,
                final_ats_host="https://form-app.inhire.app/apply/xyz",
                settings=cfg,
            )
            tel = serialized["telemetry"]
            self.assertEqual(tel["screenshot_calls"], 1)
            self.assertEqual(tel["repl_errors"], 1)
            self.assertEqual(tel["cache_read"], 1600)
            self.assertEqual(tel["cache_write"], 50)
            self.assertEqual(tel["reasoning_tokens"], 12)
            self.assertEqual(tel["downstream_provider"], "Modal")
            self.assertEqual(tel["downstream_providers"], ["Modal"])
            self.assertAlmostEqual(tel["openrouter_cost_usd"], 0.002)
            self.assertEqual(tel["final_ats_host"], "form-app.inhire.app")
            self.assertEqual(tel["reasoning_mode_effective"], "enabled_false")
            self.assertEqual(serialized["final_ats_host"], "form-app.inhire.app")
            self.assertEqual(serialized["downstream_provider"], "Modal")
            self.assertAlmostEqual(serialized["openrouter_cost_usd"], 0.002)

    async def test_apply_job_records_downstream_provider_and_final_ats_host_in_transcript_and_logs(
        self,
    ) -> None:
        from browser_use import Agent, Browser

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
                self.calls = 0

            async def close(self) -> None:
                return None

            async def call(
                self, op: str, expr: str, timeout: float = 30.0
            ) -> dict[str, object]:
                self.calls += 1
                if "screenshot(" in expr:
                    return {
                        "output": "URL: https://boards.greenhouse.io/acme/jobs/42\nscreenshot captured",
                        "images": [
                            {
                                "data": "iVBORw0KGgo=",
                                "media_type": "image/png",
                            }
                        ],
                        "error": None,
                        "stats": {
                            "host": "boards.greenhouse.io",
                            "helper_t": {"screenshot": [1, 1, 1000, 1000]},
                        },
                    }
                return {
                    "output": "Traceback (most recent call last):\nValueError: simulated repl error",
                    "images": [],
                    "error": "ValueError: simulated repl error",
                    "error_type": "ValueError",
                    "stats": {"host": "boards.greenhouse.io"},
                }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(
                tmp_path,
                SESSION_LOGS_DIR=tmp_path / "sessions",
                BROWSER_AGENT_TEMPERATURE=0.0,
                BROWSER_AGENT_REASONING="none",
            )
            profile = _sample_profile()
            pdf = _make_pdf(cfg.RESUMES_DIR / "phase4_tel.pdf")
            ctx = start_session_logging("apply", cfg.SESSION_LOGS_DIR)
            self.addCleanup(close_session_logging)

            step_idx = 0

            def fake_model(messages, info):
                nonlocal step_idx
                step_idx += 1
                if step_idx == 1:
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name="python",
                                args={"code": "screenshot()"},
                                tool_call_id="c1",
                            )
                        ],
                        model_name="google/gemma-4-31b-it",
                        provider_name="openrouter",
                        provider_details={
                            "downstream_provider": "Inferact vLLM",
                            "cost": 0.0011,
                        },
                        usage=RequestUsage(
                            input_tokens=400,
                            output_tokens=20,
                            cache_read_tokens=250,
                            cache_write_tokens=30,
                            details={"reasoning_tokens": 0},
                        ),
                    )
                if step_idx == 2:
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name="python",
                                args={"code": "raise ValueError('boom')"},
                                tool_call_id="c2",
                            )
                        ],
                        model_name="google/gemma-4-31b-it",
                        provider_name="openrouter",
                        provider_details={
                            "downstream_provider": "Inferact vLLM",
                            "cost": 0.0009,
                        },
                        usage=RequestUsage(
                            input_tokens=600,
                            output_tokens=25,
                            cache_read_tokens=400,
                            cache_write_tokens=0,
                            details={"reasoning_tokens": 0},
                        ),
                    )
                return ModelResponse(
                    parts=[TextPart(content="Formulário pronto para revisão.")],
                    model_name="google/gemma-4-31b-it",
                    provider_name="openrouter",
                    provider_details={
                        "downstream_provider": "Modal",
                        "cost": 0.0004,
                    },
                    usage=RequestUsage(
                        input_tokens=700,
                        output_tokens=15,
                        cache_read_tokens=500,
                        cache_write_tokens=0,
                        details={"reasoning_tokens": 0},
                    ),
                )

            browser = Browser("chromium")
            with JobRepository(cfg.DB_PATH) as repo:
                job = JobPosting(
                    canonical_url="https://www.linkedin.com/jobs/view/999001",
                    title="Engenheiro de Dados",
                    company="Acme",
                    status=JobStatus.CV_READY,
                    pdf_path=pdf,
                )
                repo.insert_job(job)

                applicator = JobApplicator(
                    cfg,
                    profile,
                    auto_submit=False,
                    browser_factory=lambda _: browser,
                    llm_factory=lambda _: FunctionModel(fake_model),
                    agent_factory=Agent,
                )

                fake_post_catalog = {
                    "url": "https://boards.greenhouse.io/acme/jobs/42/application",
                    "title": "Acme - Application",
                    "visible_text": "Revisar candidatura",
                }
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
                        new=AsyncMock(return_value=fake_post_catalog),
                    ),
                ):
                    status = await applicator.apply_job(job, repo)

            self.assertEqual(status, JobStatus.HITL_PENDING)
            assert applicator.last_run_telemetry is not None
            self.assertEqual(applicator.last_run_telemetry["final_ats_host"], "boards.greenhouse.io")
            self.assertEqual(applicator.last_run_telemetry["downstream_provider"], "Inferact vLLM")
            self.assertEqual(
                applicator.last_run_telemetry["downstream_providers"],
                ["Inferact vLLM", "Modal"],
            )
            self.assertAlmostEqual(applicator.last_run_telemetry["openrouter_cost_usd"], 0.0024)
            self.assertEqual(applicator.last_run_telemetry["screenshot_calls"], 1)
            self.assertEqual(applicator.last_run_telemetry["repl_errors"], 1)
            self.assertEqual(applicator.last_run_telemetry["cache_read"], 1150)
            self.assertEqual(applicator.last_run_telemetry["cache_write"], 30)
            self.assertEqual(applicator.last_run_telemetry["reasoning_tokens"], 0)
            self.assertEqual(
                applicator.last_run_telemetry["reasoning_mode_effective"], "effort_none"
            )

            close_session_logging()

            transcript = json.loads(
                (ctx.pages_dir / f"{job.id[:12]}_transcript.json").read_text(encoding="utf-8")
            )
            self.assertEqual(transcript["final_ats_host"], "boards.greenhouse.io")
            self.assertEqual(transcript["downstream_provider"], "Inferact vLLM")
            self.assertAlmostEqual(transcript["openrouter_cost_usd"], 0.0024)
            self.assertEqual(transcript["telemetry"]["screenshot_calls"], 1)
            self.assertEqual(transcript["telemetry"]["repl_errors"], 1)

            records = [
                json.loads(line)
                for line in ctx.jsonl_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            summary_events = [
                r for r in records if r.get("event") == "apply: resumo da execução do agente"
            ]
            self.assertEqual(len(summary_events), 1)
            self.assertEqual(summary_events[0]["final_ats_host"], "boards.greenhouse.io")
            self.assertEqual(summary_events[0]["downstream_provider"], "Inferact vLLM")
            self.assertAlmostEqual(summary_events[0]["openrouter_cost_usd"], 0.0024)
            self.assertEqual(summary_events[0]["screenshot_calls"], 1)
            self.assertEqual(summary_events[0]["repl_errors"], 1)
            self.assertEqual(summary_events[0]["cache_read"], 1150)
            self.assertEqual(summary_events[0]["cache_write"], 30)
            self.assertEqual(summary_events[0]["reasoning_tokens"], 0)

    def test_c1_surgical_vision_prompt_promoted_to_production(self) -> None:
        from src.agent.applicator import _ULTRAFAST_SYSTEM_EXTENSION, build_application_prompt
        from src.config import SourcePlatform

        self.assertIn("**Uso cirúrgico de visão (`screenshot()`):**", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("request_human_review", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("loops de `screenshot()` continuem proibidos", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("1x antes de `request_human_review`", _ULTRAFAST_SYSTEM_EXTENSION)

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            job = JobPosting(
                canonical_url="https://boards.greenhouse.io/acme/jobs/123",
                source_platform=SourcePlatform.LINKEDIN,
                title="Backend Engineer",
                company="Acme",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt = build_application_prompt(job, _sample_profile(), auto_submit=False)
            self.assertIn("[PLAYBOOK ATS: Greenhouse (greenhouse)]", prompt)
            self.assertIn("request_human_review", prompt)

    def test_default_browser_agent_model_is_mistral_5_flash(self) -> None:
        import os

        env = {
            "OPENROUTER_API_KEY": "sk-or-test-key",
            "CHROMIUM_USER_DATA_DIR": "/tmp/chromium-test-default-model",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Settings(_env_file=None)  # type: ignore[call-arg]
            self.assertEqual(cfg.BROWSER_AGENT_MODEL, "mistralai/mistral-5-flash")
            self.assertIsNone(cfg.BROWSER_AGENT_TEMPERATURE)
            self.assertIsNone(cfg.BROWSER_AGENT_REASONING)
            self.assertTrue(cfg.BROWSER_AGENT_USE_VISION)

    def test_cdp_discovery_reads_devtools_active_port_and_handles_singleton_lock(self) -> None:
        from src.browser_cdp import (
            ensure_cdp_browser_running,
            probe_devtools_active_port,
            resolve_active_cdp_url,
        )

        with tempfile.TemporaryDirectory() as tmp:
            profile_dir = Path(tmp) / "chromium-profile"
            profile_dir.mkdir(parents=True)
            (profile_dir / "DevToolsActivePort").write_text("43210\n/devtools/browser/abc\n", encoding="utf-8")

            cfg = _sample_settings(Path(tmp), CHROMIUM_USER_DATA_DIR=profile_dir)

            def fake_probe(port: int, *, timeout: float = 0.35) -> str | None:
                return f"http://127.0.0.1:{port}" if port == 43210 else None

            with patch("src.browser_cdp.probe_cdp_url", side_effect=fake_probe):
                self.assertEqual(probe_devtools_active_port(profile_dir), "http://127.0.0.1:43210")
                self.assertEqual(resolve_active_cdp_url(cfg), "http://127.0.0.1:43210")
                self.assertEqual(ensure_cdp_browser_running(cfg), "http://127.0.0.1:43210")

            # SingletonLock sem CDP ativo deve levantar erro acionável em português
            (profile_dir / "DevToolsActivePort").unlink()
            (profile_dir / "SingletonLock").write_text("lock", encoding="utf-8")
            with patch("src.browser_cdp.probe_cdp_url", return_value=None):
                with self.assertRaises(RuntimeError) as ctx:
                    ensure_cdp_browser_running(cfg, poll_interval=0.01)
                self.assertIn("sem porta CDP ativa", str(ctx.exception))

            # Sem SingletonLock e com executável presente -> lança na porta fixa BROWSER_CDP_PORT
            (profile_dir / "SingletonLock").unlink()
            fake_chrome = Path(tmp) / "chromium"
            fake_chrome.write_text("#!/bin/sh\n", encoding="utf-8")
            cfg_exec = _sample_settings(
                Path(tmp),
                CHROMIUM_USER_DATA_DIR=profile_dir,
                CHROMIUM_EXECUTABLE_PATH=fake_chrome,
            )
            calls = {"n": 0}

            def probe_becomes_ready(port: int, *, timeout: float = 0.35) -> str | None:
                calls["n"] += 1
                return f"http://127.0.0.1:{port}" if calls["n"] >= 2 else None

            with (
                patch("src.browser_cdp.probe_cdp_url", side_effect=probe_becomes_ready),
                patch("src.server.services.launch_browser_session") as mock_launch,
            ):
                cdp = ensure_cdp_browser_running(cfg_exec, wait_timeout=1.0, poll_interval=0.01)
                self.assertEqual(cdp, "http://127.0.0.1:9222")
                mock_launch.assert_called_once()

    def test_auto_submit_blocks_false_applied_when_unsubmitted_text_or_unconfirmed_dom(self) -> None:
        import asyncio
        from src.agent.applicator import _looks_like_unsubmitted_or_hitl_text
        from src.config import SourcePlatform

        self.assertTrue(
            _looks_like_unsubmitted_or_hitl_text(
                "Encontrei uma pergunta sem resposta direta; encaminharei para revisão humana."
            )
        )
        self.assertFalse(_looks_like_unsubmitted_or_hitl_text("Candidatura enviada com sucesso."))

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                cfg = _sample_settings(tmp_path)
                pdf = tmp_path / "cv.pdf"
                pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
                db = tmp_path / "jobs.db"

                class FakeSoftExpertAgent:
                    def __init__(self, **_kwargs: Any) -> None:
                        self.history = None

                    async def run(self, max_steps: int = 35) -> Any:
                        return SimpleNamespace(
                            status="completed",
                            text=(
                                "Encontrei uma pergunta de sim/não sem resposta direta no perfil; "
                                "não vou validar nem alterar essa resposta e encaminharei para revisão humana."
                            ),
                        )

                with JobRepository(db) as repo:
                    job = JobPosting(
                        canonical_url="https://softexpert.gupy.io/job/123",
                        source_platform=SourcePlatform.GLASSDOOR,
                        title="Engenheiro Jr",
                        company="SoftExpert",
                        status=JobStatus.CV_READY,
                        pdf_path=pdf,
                    )
                    repo.insert_job(job)

                    applicator = JobApplicator(
                        cfg,
                        _sample_profile(),
                        auto_submit=True,
                        interactive=False,
                        browser_factory=lambda _: SimpleNamespace(keep_alive=True, stop=AsyncMock()),  # type: ignore[arg-type,return-value]
                        llm_factory=lambda _: SimpleNamespace(model="mistralai/mistral-5-flash"),
                        agent_factory=FakeSoftExpertAgent,
                    )
                    outcome = await applicator.apply_job(job, repo)
                    self.assertEqual(outcome, JobStatus.HITL_PENDING)
                    stored = repo.get_job(job.id)
                    assert stored is not None
                    self.assertEqual(stored.status, JobStatus.HITL_PENDING)
                    self.assertIsNone(stored.applied_at)
                    self.assertIn("revisão humana", stored.hitl_reason or "")

                # Caso 2: texto neutro mas DOM real ainda em tela de formulário (sem confirmação) -> HITL_PENDING
                class FakeNeutralAgent:
                    def __init__(self, **_kwargs: Any) -> None:
                        self.history = None

                    async def run(self, max_steps: int = 35) -> Any:
                        return SimpleNamespace(status="completed", text="Etapa concluída.")

                with JobRepository(tmp_path / "jobs2.db") as repo2:
                    job2 = JobPosting(
                        canonical_url="https://empresa.gupy.io/job/456",
                        source_platform=SourcePlatform.GLASSDOOR,
                        title="Dev Python",
                        company="Empresa",
                        status=JobStatus.CV_READY,
                        pdf_path=pdf,
                    )
                    repo2.insert_job(job2)
                    applicator2 = JobApplicator(
                        cfg,
                        _sample_profile(),
                        auto_submit=True,
                        interactive=False,
                        browser_factory=lambda _: SimpleNamespace(keep_alive=True, stop=AsyncMock()),  # type: ignore[arg-type,return-value]
                        llm_factory=lambda _: SimpleNamespace(model="mistralai/mistral-5-flash"),
                        agent_factory=FakeNeutralAgent,
                    )
                    with patch.object(
                        JobApplicator,
                        "_capture_page_catalog",
                        new=AsyncMock(
                            return_value={
                                "url": "https://empresa.gupy.io/candidates/applications/1/steps/2/curriculum",
                                "title": "Gupy",
                                "visible_text": "Dados adicionais: Alguém indicou você? Continuar",
                                "controls": [],
                            }
                        ),
                    ):
                        outcome2 = await applicator2.apply_job(job2, repo2)
                    self.assertEqual(outcome2, JobStatus.HITL_PENDING)

        asyncio.run(_run())

    def test_prompt_forbids_retriage_and_maps_404_to_expired_and_requires_hitl_tool(self) -> None:
        from src.agent.applicator import _ULTRAFAST_SYSTEM_EXTENSION, build_application_prompt
        from src.config import SourcePlatform

        self.assertIn("**Sem re-triagem, 404 = EXPIRED e HITL sempre via tool:**", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("mark_job_expired", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("NUNCA encerre apenas escrevendo texto", _ULTRAFAST_SYSTEM_EXTENSION)

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            job = JobPosting(
                canonical_url="https://empresa.gupy.io/job/999",
                source_platform=SourcePlatform.GLASSDOOR,
                title="Dev Python",
                company="Empresa",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt = build_application_prompt(job, _sample_profile(), auto_submit=True)
            self.assertIn("NÃO faça re-triagem da vaga", prompt)
            self.assertIn("página 404", prompt)
            self.assertIn("invoque OBRIGATORIAMENTE a tool `request_human_review`", prompt)

    def test_inhire_fresh_submission_and_confirmation_markers(self) -> None:
        from src.agent.applicator import (
            detect_submission_confirmation,
            is_fresh_submission_signal,
        )

        inhire_msg = (
            "O InHire exibiu confirmação explícita: “Inscrição feita com sucesso! "
            "Você se inscreveu na vaga Pessoa Desenvolvedora FullStack Pleno.”"
        )
        self.assertTrue(is_fresh_submission_signal(inhire_msg))
        self.assertIsNotNone(
            detect_submission_confirmation({"visible_text": inhire_msg})
        )

    def test_passive_recaptcha_badge_distinguished_from_active_challenge(self) -> None:
        from src.agent.applicator import _ULTRAFAST_SYSTEM_EXTENSION, build_application_prompt
        from src.config import SourcePlatform

        self.assertIn("protected by reCAPTCHA", _ULTRAFAST_SYSTEM_EXTENSION)
        self.assertIn("g-recaptcha-response", _ULTRAFAST_SYSTEM_EXTENSION)

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            job = JobPosting(
                canonical_url="https://job-boards.greenhouse.io/canonical/jobs/4394058",
                source_platform=SourcePlatform.LINKEDIN,
                title="Linux Engineer",
                company="Canonical",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt = build_application_prompt(job, _sample_profile(), auto_submit=True)
            self.assertIn("badge/selo passivo", prompt)
            self.assertIn("g-recaptcha-response", prompt)

    def test_auto_submit_precedence_filters_hitl_submit_forbidden_action(self) -> None:
        from src.agent.applicator import build_application_prompt
        from src.config import SourcePlatform, StrictConstraints

        profile = _sample_profile().model_copy(
            update={
                "strict_constraints": StrictConstraints(
                    forbidden_actions=[
                        "criar contas novas em plataformas sem aprovação humana",
                        "aceitar termos que impliquem custo ou exclusividade",
                        "enviar a candidatura final sem status HITL aprovado",
                        "resolver CAPTCHA por terceiros",
                    ],
                    require_human_review_for=[
                        "pretensão salarial fora do intervalo minimum/target",
                        "perguntas sobre diversidade, deficiência, raça, gênero ou orientação",
                        "declarações legais, termos de consentimento e antecedentes",
                        "testes técnicos (live coding / desafios de código)",
                        "upload de documentos além do CV gerado",
                    ],
                    rules=[
                        "Use EXCLUSIVAMENTE os dados deste arquivo; nunca invente.",
                        "Em perguntas sim/não sem correspondência em fixed_answers ou no perfil, não responda: sinalize HITL.",
                        "Se a vaga exigir requisito eliminatório ausente no perfil, interrompa e marque a vaga para revisão.",
                    ],
                )
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "cv.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/4496337650",
                source_platform=SourcePlatform.LINKEDIN,
                title="Fullstack Engineer",
                company="Huzzle",
                status=JobStatus.CV_READY,
                pdf_path=pdf,
            )
            prompt_auto = build_application_prompt(job, profile, auto_submit=True)
            # Trava genérica de envio e itens permissivos removidos do JSON em auto_submit=True
            self.assertNotIn("enviar a candidatura final sem status HITL aprovado", prompt_auto)
            self.assertNotIn("declarações legais, termos de consentimento e antecedentes", prompt_auto)
            self.assertNotIn("perguntas sobre diversidade, deficiência, raça, gênero ou orientação", prompt_auto)
            self.assertNotIn("pretensão salarial fora do intervalo minimum/target", prompt_auto)
            self.assertNotIn("Se a vaga exigir requisito eliminatório ausente no perfil", prompt_auto)
            self.assertNotIn("Em perguntas sim/não sem correspondência em fixed_answers", prompt_auto)
            self.assertNotIn("mantendo `auto_submit=False`", prompt_auto)
            # Travas rígidas permanecem intactas
            self.assertIn("criar contas novas em plataformas sem aprovação humana", prompt_auto)
            self.assertIn("aceitar termos que impliquem custo ou exclusividade", prompt_auto)
            self.assertIn("testes técnicos (live coding / desafios de código)", prompt_auto)
            self.assertIn("upload de documentos além do CV gerado", prompt_auto)
            self.assertIn("modo permissivo com precedência", prompt_auto)

            # auto_submit=False preserva 100% do modo seguro restritivo
            prompt_safe = build_application_prompt(job, profile, auto_submit=False)
            self.assertIn("enviar a candidatura final sem status HITL aprovado", prompt_safe)
            self.assertIn("declarações legais, termos de consentimento e antecedentes", prompt_safe)
            self.assertIn("perguntas sobre diversidade, deficiência, raça, gênero ou orientação", prompt_safe)
            self.assertIn("Se a vaga exigir requisito eliminatório ausente no perfil", prompt_safe)
            self.assertIn("NÃO envie", prompt_safe)

    def test_jobbol_confirmation_markers_and_gupy_disabled_playbook(self) -> None:
        from src.agent.applicator import detect_submission_confirmation
        from src.agent.ats_playbooks import get_ats_playbook

        # Confirmação real do Jobbol (FLAR Consulting / Protocolo 2735325)
        self.assertIsNotNone(
            detect_submission_confirmation(
                {
                    "url": "https://www.jobbol.com.br/candidatura-confirmada/230618/3243",
                    "title": "Candidatura enviada · Desenvolvedor AWS e Python | Jobbol",
                    "visible_text": "CANDIDATURA ENVIADA PROTOCOLO 2735325 Sua candidatura está registrada.",
                }
            )
        )
        # Detecção mesmo quando apenas a URL de confirmação está disponível
        self.assertEqual(
            detect_submission_confirmation(
                {
                    "url": "https://www.jobbol.com.br/candidatura-confirmada/230618/3243",
                    "title": "",
                    "visible_text": "",
                }
            ),
            "/candidatura-confirmada/",
        )
        gupy_pb = get_ats_playbook("https://vemprabip.gupy.io/candidates/applications/1/steps/2/curriculum")
        assert gupy_pb is not None
        self.assertIn("disabled", gupy_pb.playbook_text)
        self.assertIn("Salvar e continuar", gupy_pb.playbook_text)

        smart_pb = get_ats_playbook("https://smartapply.indeed.com/beta/indeedapply/form/review-module")
        assert smart_pb is not None
        self.assertIn("Termos/Privacidade", smart_pb.playbook_text)

    async def test_guard_snapshot_cdp_screenshot_fallback_when_hidden_tab(self) -> None:
        import base64
        from src.config import SourcePlatform

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = _sample_settings(tmp_path)
            job = JobPosting(
                canonical_url="https://www.linkedin.com/jobs/view/123456",
                source_platform=SourcePlatform.LINKEDIN,
                title="Dev",
                company="Acme",
                status=JobStatus.CV_READY,
            )
            fake_jpeg = b"\xff\xd8\xff\xe0FAKEJPEG"
            b64_jpeg = base64.b64encode(fake_jpeg).decode("ascii")

            fake_browser = SimpleNamespace(
                name="bu-test",
                _env={"BROWSER_USE_DAEMON": "bu-test"},
                start=AsyncMock(return_value={}),
                _screenshot=lambda _timeout: None,  # simula visibilityState == 'hidden'
            )

            def fake_daemon_request(name: str, req: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
                if req.get("meta") == "current_tab":
                    return {"url": "about:blank", "title": "Acme"}
                if req.get("meta") == "pending_dialog":
                    return {"dialog": None}
                if req.get("method") == "Runtime.evaluate":
                    return {"result": {"result": {"value": "hidden"}}}
                if req.get("method") == "Page.captureScreenshot":
                    return {"result": {"data": b64_jpeg}}
                return {}

            def fake_daemon_cdp(name: str, method: str, **_params: Any) -> dict[str, Any]:
                if method == "Runtime.evaluate":
                    return {
                        "result": {
                            "value": json.dumps(
                                {
                                    "url": job.canonical_url,
                                    "title": "Dev | Acme",
                                    "ready": "complete",
                                    "text": "Apply now for Dev at Acme with plenty of visible text here",
                                }
                            )
                        }
                    }
                return {}

            applicator = JobApplicator(cfg, _sample_profile())
            with (
                patch("browser_use.browser.browser._daemon_request", side_effect=fake_daemon_request),
                patch("browser_use.browser.browser._daemon_cdp", side_effect=fake_daemon_cdp),
            ):
                snap = await applicator._capture_guard_snapshot(fake_browser, job, navigate=False)

            assert snap is not None
            self.assertEqual(snap["screenshot"], fake_jpeg)

    def test_submission_confirmation_dialog_workatastartup_and_intermediate_post_apply(self) -> None:
        from src.agent.applicator import (
            _DEFAULT_MAX_STEPS,
            _update_form_state_from_output,
            detect_submission_confirmation,
        )
        from src.agent.ats_playbooks import get_ats_playbook

        # 1) Glassdoor pós-SmartApply: modal de confirmação capturado via dialog_text (fora dos 4000 chars iniciais)
        self.assertEqual(
            detect_submission_confirmation(
                {
                    "url": "https://www.glassdoor.com.br/job-listing/python-developer-alphacrest.htm",
                    "title": "AlphaCrest Technologies Inc. | Glassdoor",
                    "visible_text": "Candidatura rápida " + ("x" * 3900),
                    "dialog_text": "Application submission confirmation popup | Sua candidatura foi enviada.",
                }
            ),
            "sua candidatura foi enviada",
        )

        # 2) Glassdoor com query param smart-apply-action=POST_APPLY
        self.assertEqual(
            detect_submission_confirmation(
                {
                    "url": "https://www.glassdoor.com.br/job-listing/job.htm?smart-apply-action=POST_APPLY",
                    "title": "Glassdoor",
                    "visible_text": "Detalhes da vaga",
                }
            ),
            "smart-apply-action=post_apply",
        )

        # 3) Estado intermediário observado no SmartApply (/post-apply) preservado em form_state após redirect
        form_state: dict[str, Any] = {"form_interacted": True, "current_url": ""}
        _update_form_state_from_output(
            form_state,
            "[state] Sua candidatura foi enviada | Indeed | "
            "https://smartapply.indeed.com/beta/indeedapply/form/post-apply\n## Enviando sua candidatura",
        )
        self.assertEqual(
            detect_submission_confirmation(
                {
                    "url": "https://www.glassdoor.com.br/job-listing/python-developer-alphacrest.htm",
                    "title": "AlphaCrest | Glassdoor",
                    "visible_text": "AlphaCrest Technologies Inc. Descrição longa...",
                },
                form_state=form_state,
            ),
            "sua candidatura foi enviada",
        )

        # Sem form_interacted=True, saída intermediária NÃO gera confirmação automática
        untouched_state: dict[str, Any] = {"form_interacted": False, "current_url": ""}
        _update_form_state_from_output(
            untouched_state,
            "[state] Sua candidatura foi enviada | Indeed | https://smartapply.indeed.com/beta/indeedapply/form/post-apply",
        )
        self.assertIsNone(
            detect_submission_confirmation(
                {"url": "https://www.glassdoor.com.br/job-listing/x.htm", "visible_text": "Descrição"},
                form_state=untouched_state,
            )
        )

        # 4) Work at a Startup (YC): CTA muda de "Apply" para "Applied"
        self.assertEqual(
            detect_submission_confirmation(
                {
                    "url": "https://www.workatastartup.com/jobs/123045",
                    "title": "Full-Stack Engineer (Remote) at Maintouch | Y Combinator's Work at a Startup",
                    "visible_text": "Full-Stack Engineer (Remote) Applied Save Location Remote",
                    "controls": [
                        {"tag": "a", "text": "Applied"},
                        {"tag": "a", "text": "Save"},
                    ],
                }
            ),
            "workatastartup:applied",
        )
        # Work at a Startup ANTES de aplicar (botão ainda "Apply") NÃO confirma
        self.assertIsNone(
            detect_submission_confirmation(
                {
                    "url": "https://www.workatastartup.com/jobs/123045",
                    "title": "Full-Stack Engineer | Work at a Startup",
                    "visible_text": "Full-Stack Engineer Apply Save Location Remote",
                    "controls": [
                        {"tag": "a", "text": "Apply"},
                        {"tag": "a", "text": "Save"},
                    ],
                }
            )
        )
        # Palavra "applied" na JD de outro site NÃO gera falso positivo
        self.assertIsNone(
            detect_submission_confirmation(
                {
                    "url": "https://example.com/jobs/1",
                    "title": "Applied ML Engineer",
                    "visible_text": "Applied ML Engineer role",
                    "controls": [{"tag": "a", "text": "Applied"}],
                }
            )
        )

        # 5) Playbook Greenhouse otimizado e teto default de max_steps elevado para 50
        gh_pb = get_ats_playbook("https://job-boards.greenhouse.io/canonical/jobs/3257589")
        assert gh_pb is not None
        self.assertIn("stale", gh_pb.playbook_text)
        self.assertIn("[id*='-option-']", gh_pb.playbook_text)
        self.assertIn("lotes", gh_pb.playbook_text)

        self.assertEqual(_DEFAULT_MAX_STEPS, 50)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _sample_settings(Path(tmp), BROWSER_AGENT_MAX_STEPS=60)
            applicator = JobApplicator(cfg, _sample_profile())
            self.assertEqual(applicator._max_steps, 60)


if __name__ == "__main__":
    unittest.main()
