"""Testes unitários e de integração da Sub-fase 5B — ``CliPydanticAIModel`` na etapa ``apply``."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from pydantic_ai import Agent as PydanticAIAgent
from pydantic_ai.messages import (
    BinaryContent,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.tools import ToolDefinition

from src.agent.applicator import ApplicationReport, JobApplicator, _create_apply_llm
from src.config import CandidateProfile, JobPosting, JobStatus, Settings
from src.db import JobRepository
from src.llm.transports import (
    CLI_AGENT_TURN_JSON_SCHEMA,
    CliPydanticAIModel,
    LLMCompletionResult,
    LLMProviderNotConfiguredError,
    LLMQuotaExhaustedError,
    PersistentCliStreamSession,
    SubprocessExecutionResult,
    create_apply_cli_model,
    is_cli_only_mode,
    probe_cli_providers,
    resolve_stage_provider_and_model,
)
from src.llm.transports.cli_pydantic_model import (
    parse_cli_turn_to_parts,
    serialize_pydantic_messages,
)


def _make_settings(tmp_dir: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "OPENROUTER_API_KEY": "",
        "CHROMIUM_USER_DATA_DIR": tmp_dir / "chromium-profile",
        "DATA_DIR": tmp_dir / "data",
        "DB_PATH": tmp_dir / "data" / "jobs.db",
        "PROFILE_PATH": tmp_dir / "data" / "perfil.json",
        "RESUMES_DIR": tmp_dir / "data" / "resumes",
        "SESSION_LOGS_DIR": tmp_dir / "data" / "logs" / "sessions",
        "SESSION_LOGS_ENABLED": False,
        "JEV_ENABLED": True,
        "JEV_BROWSER_GUARD_ENABLED": True,
        "LLM_PROVIDER": "openrouter",
        "TRIAGE_PROVIDER": None,
        "TAILORING_PROVIDER": None,
        "MASTER_CV_PROVIDER": None,
        "ONBOARDING_PROVIDER": None,
        "CAREER_KIT_PROVIDER": None,
        "APPLY_PROVIDER": None,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _make_dummy_executable(tmp_dir: Path, name: str, body: str = "#!/bin/sh\necho ok\n") -> Path:
    bin_path = tmp_dir / name
    bin_path.write_text(body, encoding="utf-8")
    bin_path.chmod(bin_path.stat().st_mode | stat.S_IEXEC)
    return bin_path


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "schema_version": 2,
            "target_seniority": ["Junior", "Pleno"],
            "personal": {
                "full_name": "Marina Costa",
                "email": "marina@example.com",
                "phone": "+5511999990000",
                "city": "São Paulo",
                "state": "SP",
                "country": "Brasil",
                "zip_code": "01000-000",
            },
            "links": {
                "linkedin": "https://linkedin.com/in/marinacosta",
                "github": "https://github.com/marinacosta",
            },
            "tech_stack": {
                "primary_role": "Backend Engineer",
                "seniority": "mid",
                "total_years_of_experience": 4.0,
                "skills": [
                    {
                        "name": "Python",
                        "years_of_experience": 4.0,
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


def _sample_job(pdf_path: Path, suffix: str = "1") -> JobPosting:
    return JobPosting(
        canonical_url=f"https://boards.greenhouse.io/acme/jobs/12345{suffix}",
        source_platform="greenhouse",
        title=f"Desenvolvedora Python Pleno #{suffix}",
        company="Acme Labs",
        raw_jd="Desenvolvimento backend em Python e FastAPI.",
        status=JobStatus.CV_READY,
        pdf_path=pdf_path,
    )


def _make_fake_pdf(tmp_dir: Path, name: str = "cv.pdf") -> Path:
    pdf_path = tmp_dir / name
    pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n")
    return pdf_path


class TestCliPydanticAIModelUnit(unittest.TestCase):
    def test_browser_use_resolve_model_accepts_cli_model_without_api_key(self) -> None:
        from browser_use.llm import resolve_model

        model = CliPydanticAIModel(provider="agy_cli", model="gemini-4-neon-medium")
        self.assertIsInstance(model, Model)
        self.assertTrue(model.is_cli)
        self.assertEqual(model.cli_provider, "agy_cli")
        self.assertIsNone(model.provider)
        self.assertEqual(model.system, "agy_cli")
        self.assertEqual(model.model_name, "gemini-4-neon-medium")

        resolved, extra_settings = resolve_model(model)
        self.assertIs(resolved, model)
        self.assertEqual(extra_settings, {})

    def test_serialization_tool_calls_repair_and_vision_codex(self) -> None:
        captured_calls: list[tuple[list[str], str]] = []
        png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"

        async def fake_codex_runner(
            args: list[str], stdin_text: str, cwd: Path, timeout: float
        ) -> SubprocessExecutionResult:
            captured_calls.append((list(args), stdin_text))
            out_idx = args.index("-o") + 1
            if len(captured_calls) == 1:
                # 1ª tentativa retorna nome de tool inexistente para exercitar reparo
                Path(args[out_idx]).write_text(
                    json.dumps(
                        {
                            "thought": "tentando tool errada",
                            "tool_calls": [{"name": "bash_shell", "arguments": {"cmd": "ls"}}],
                        }
                    ),
                    encoding="utf-8",
                )
            else:
                Path(args[out_idx]).write_text(
                    json.dumps(
                        {
                            "thought": "inspecionar página",
                            "tool_calls": [{"name": "python", "arguments": {"code": "print(bu.state())"}}],
                        }
                    ),
                    encoding="utf-8",
                )
            jsonl = json.dumps(
                {
                    "type": "turn.completed",
                    "thread_id": "thr_apply_1",
                    "usage": {"input_tokens": 410, "output_tokens": 55, "cached_input_tokens": 80},
                }
            )
            return SubprocessExecutionResult(returncode=0, stdout=jsonl, stderr="", latency_ms=85.0)

        model = CliPydanticAIModel(
            provider="codex_cli",
            model="gpt-5.4-mini",
            use_vision=True,
            subprocess_runner=fake_codex_runner,
        )
        params = ModelRequestParameters(
            function_tools=[
                ToolDefinition(
                    name="python",
                    description="Execute browser-use REPL python code",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"code": {"type": "string"}},
                        "required": ["code"],
                    },
                ),
                ToolDefinition(
                    name="request_human_review",
                    description="Pause for HITL",
                    parameters_json_schema={
                        "type": "object",
                        "properties": {"reason": {"type": "string"}},
                        "required": ["reason"],
                    },
                ),
            ],
            allow_text_output=True,
        )
        messages = [
            ModelRequest(
                parts=[
                    SystemPromptPart(content="Siga o playbook ATS."),
                    UserPromptPart(
                        content=[
                            "Preencha a candidatura da Acme.",
                            BinaryContent(data=png_bytes, media_type="image/png"),
                        ]
                    ),
                ]
            )
        ]

        resp = asyncio.run(model.request(messages, None, params))
        self.assertEqual(len(captured_calls), 2)
        # Codex com use_vision=True anexa screenshot via -i <path>
        self.assertIn("-i", captured_calls[0][0])
        self.assertEqual(resp.finish_reason, "tool_call")
        self.assertEqual(resp.provider_name, "codex_cli")
        self.assertEqual(resp.provider_details["cost"], 0.0)
        self.assertEqual(resp.usage.input_tokens, 410)
        self.assertEqual(resp.usage.output_tokens, 55)
        self.assertEqual(resp.usage.cache_read_tokens, 80)
        self.assertEqual(len(resp.parts), 1)
        tc = resp.parts[0]
        self.assertIsInstance(tc, ToolCallPart)
        assert isinstance(tc, ToolCallPart)
        self.assertEqual(tc.tool_name, "python")
        self.assertEqual(tc.args, {"code": "print(bu.state())"})

        # Verifica DOM-only quando use_vision=False
        serialized_no_vision = serialize_pydantic_messages(messages, params, use_vision=False)
        self.assertEqual(serialized_no_vision.screenshots, [])
        self.assertIn("Screenshot omitted", serialized_no_vision.user_prompt)

    def test_persistent_stream_incremental_turns_with_real_pydantic_ai_agent(self) -> None:
        received_turns: list[tuple[str, str]] = []

        async def fake_stream_sender(
            prompt_text: str,
            system_prompt: str,
            screenshots: Any,
            fallback_model: str,
        ) -> LLMCompletionResult:
            received_turns.append((system_prompt, prompt_text))
            if len(received_turns) == 1:
                return LLMCompletionResult(
                    text="",
                    parsed_json={
                        "thought": "Preciso somar 2 + 3 via tool",
                        "tool_calls": [{"name": "add_numbers", "arguments": {"a": 2, "b": 3}}],
                    },
                    model=fallback_model,
                    provider="agy_cli",
                    input_tokens=150,
                    output_tokens=30,
                    cost_usd=0.0,
                    latency_ms=40.0,
                )
            return LLMCompletionResult(
                text="",
                parsed_json={
                    "thought": "Já recebi o resultado 5",
                    "tool_calls": [],
                    "final_text": "Resultado final: 5",
                },
                model=fallback_model,
                provider="agy_cli",
                input_tokens=60,
                output_tokens=15,
                cost_usd=0.0,
                latency_ms=25.0,
            )

        model = CliPydanticAIModel(
            provider="agy_cli",
            model="gemini-4-neon-medium",
            persistent_session=True,
            persistent_turn_sender=fake_stream_sender,
        )
        agent = PydanticAIAgent(model, instructions="Use a ferramenta add_numbers.")

        @agent.tool_plain
        def add_numbers(a: int, b: int) -> int:
            return a + b

        run_result = asyncio.run(agent.run("Quanto é 2 + 3?"))
        self.assertEqual(run_result.output, "Resultado final: 5")
        self.assertEqual(len(received_turns), 2)
        # Turno 1 envia system_prompt completo e o prompt inicial
        self.assertIn("add_numbers", received_turns[0][0])
        self.assertIn("Quanto é 2 + 3?", received_turns[0][1])
        # Turno 2 envia APENAS o delta incremental (ToolReturnPart com resultado "5"), sem repetir system_prompt
        self.assertEqual(received_turns[1][0], "")
        self.assertIn("TOOL_RESULT name=add_numbers", received_turns[1][1])
        self.assertIn("5", received_turns[1][1])
        self.assertNotIn("Quanto é 2 + 3?", received_turns[1][1])

    def test_real_subprocess_persistent_stream_session_reuses_same_pid_for_agy_and_claude(self) -> None:
        mock_agy_script = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "pid = os.getpid()\n"
            "print(json.dumps({'event': 'init', 'conversation_id': f'agy-{pid}'}), flush=True)\n"
            "turn = 0\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    turn += 1\n"
            "    msg = json.loads(line)\n"
            "    content = msg['message']['content']\n"
            "    out = {\n"
            "        'event': 'result',\n"
            "        'result': {\n"
            "            'conversation_id': f'agy-{pid}',\n"
            "            'status': 'SUCCESS',\n"
            "            'structured_output': {\n"
            "                'tool_calls': [],\n"
            "                'final_text': f'pid={pid}:turn={turn}:len={len(content)}',\n"
            "            },\n"
            "            'usage': {'input_tokens': 100, 'output_tokens': 20, 'thinking_tokens': 5, 'cache_read_tokens': 10},\n"
            "        },\n"
            "    }\n"
            "    print(json.dumps(out), flush=True)\n"
        )
        mock_claude_script = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "pid = os.getpid()\n"
            "turn = 0\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    turn += 1\n"
            "    msg = json.loads(line)\n"
            "    content = msg['message']['content']\n"
            "    has_img = isinstance(content, list) and any(b.get('type') == 'image' for b in content)\n"
            "    out = {\n"
            "        'type': 'result',\n"
            "        'is_error': False,\n"
            "        'session_id': f'claude-{pid}',\n"
            "        'structured_output': {\n"
            "            'tool_calls': [],\n"
            "            'final_text': f'pid={pid}:turn={turn}:img={has_img}',\n"
            "        },\n"
            "        'usage': {'input_tokens': 90, 'output_tokens': 18, 'cache_read_input_tokens': 15},\n"
            "    }\n"
            "    print(json.dumps(out), flush=True)\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            fake_agy = _make_dummy_executable(tmp_dir, "fake_agy", mock_agy_script)
            fake_claude = _make_dummy_executable(tmp_dir, "fake_claude", mock_claude_script)

            async def _exercise() -> None:
                # 1) agy_cli multi-turn no mesmo PID
                agy_model = CliPydanticAIModel(
                    provider="agy_cli",
                    binary_path=fake_agy,
                    persistent_session=True,
                )
                params = ModelRequestParameters(allow_text_output=True)
                try:
                    m1 = [ModelRequest(parts=[UserPromptPart(content="Turno 1")])]
                    r1 = await agy_model.request(m1, None, params)
                    m2 = [
                        *m1,
                        r1,
                        ModelRequest(parts=[UserPromptPart(content="Turno 2")]),
                    ]
                    r2 = await agy_model.request(m2, None, params)
                finally:
                    await agy_model.aclose()

                t1 = r1.parts[0].content  # type: ignore[union-attr]
                t2 = r2.parts[0].content  # type: ignore[union-attr]
                self.assertTrue(t1.startswith("pid="))
                self.assertEqual(t1.split(":")[0], t2.split(":")[0])  # Mesmo PID!
                self.assertIn("turn=1", t1)
                self.assertIn("turn=2", t2)
                self.assertTrue(r1.provider_details["cli_persistent_session"])
                self.assertEqual(r1.usage.details, {"reasoning_tokens": 5})

                # 2) claude_cli multi-turn com screenshot base64 nativo
                claude_model = CliPydanticAIModel(
                    provider="claude_cli",
                    binary_path=fake_claude,
                    use_vision=True,
                    persistent_session=True,
                )
                try:
                    mc1 = [
                        ModelRequest(
                            parts=[
                                UserPromptPart(
                                    content=[
                                        "Inspecione a imagem",
                                        BinaryContent(data=b"PNGDATA", media_type="image/png"),
                                    ]
                                )
                            ]
                        )
                    ]
                    rc1 = await claude_model.request(mc1, None, params)
                finally:
                    await claude_model.aclose()

                tc1 = rc1.parts[0].content  # type: ignore[union-attr]
                self.assertIn("img=True", tc1)
                self.assertEqual(rc1.provider_name, "claude_cli")
                self.assertEqual(rc1.usage.cache_read_tokens, 15)

            asyncio.run(_exercise())


class TestApplySubphase5BIntegration(unittest.TestCase):
    def test_factory_and_probe_include_apply_stage_and_cli_only_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            agy_bin = _make_dummy_executable(tmp_dir, "agy")
            claude_bin = _make_dummy_executable(tmp_dir, "claude")

            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                APPLY_PROVIDER="claude_cli",
                AGY_CLI_BIN=agy_bin,
                CLAUDE_CLI_BIN=claude_bin,
                CLAUDE_CLI_MODEL="sonnet",
            )
            self.assertTrue(is_cli_only_mode(settings))
            probe = probe_cli_providers(settings)
            self.assertEqual(probe["mode"], "cli_only")
            self.assertIn("apply", probe["stages"])
            self.assertEqual(probe["stages"]["apply"]["provider"], "claude_cli")
            self.assertEqual(probe["stages"]["apply"]["model"], "sonnet")
            self.assertTrue(probe["stages"]["apply"]["ready"])

            apply_cfg = resolve_stage_provider_and_model(settings, "apply")
            self.assertEqual(apply_cfg.provider, "claude_cli")
            self.assertEqual(apply_cfg.model, "sonnet")

            llm = _create_apply_llm(settings)
            self.assertIsInstance(llm, CliPydanticAIModel)
            self.assertEqual(llm.cli_provider, "claude_cli")
            self.assertEqual(llm.model_name, "sonnet")

            # Se APPLY_PROVIDER for "openrouter", modo vira "hybrid"
            hybrid_settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                APPLY_PROVIDER="openrouter",
                AGY_CLI_BIN=agy_bin,
            )
            self.assertFalse(is_cli_only_mode(hybrid_settings))
            self.assertEqual(probe_cli_providers(hybrid_settings)["mode"], "hybrid")

            # Se binário CLI configurado não existir, levanta LLMProviderNotConfiguredError
            broken_settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                AGY_CLI_BIN=tmp_dir / "missing_agy",
            )
            with self.assertRaises(LLMProviderNotConfiguredError):
                create_apply_cli_model(broken_settings)

    def test_applicator_cli_quota_exhaustion_pauses_cleanly_and_closes_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                APPLY_PROVIDER="agy_cli",
            )
            settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
            pdf_path = _make_fake_pdf(tmp_dir)
            job1 = _sample_job(pdf_path, suffix="1")
            job2 = _sample_job(pdf_path, suffix="2")

            with JobRepository(settings.DB_PATH) as repo:
                repo.upsert_job(job1)
                repo.upsert_job(job2)

                closed_flag = {"closed": False}

                class _QuotaMockCliModel:
                    provider = "agy_cli"
                    system = "agy_cli"
                    model_name = "agy:default"
                    is_cli = True

                    async def aclose(self) -> None:
                        closed_flag["closed"] = True

                class _QuotaFailingAgent:
                    def __init__(self, **kwargs: Any) -> None:
                        self.kwargs = kwargs

                    async def run(self, max_steps: int = 50) -> Any:
                        raise LLMQuotaExhaustedError("daily limit reached on agy plan")

                class _DummyBrowser:
                    async def stop(self) -> None:
                        return None

                applicator = JobApplicator(
                    settings,
                    _sample_profile(),
                    auto_submit=False,
                    browser_factory=lambda _s: _DummyBrowser(),
                    llm_factory=lambda _s: _QuotaMockCliModel(),
                    agent_factory=lambda **kw: _QuotaFailingAgent(**kw),
                )

                report = asyncio.run(applicator.run(repo))

                self.assertTrue(closed_flag["closed"])
                self.assertTrue(report.quota_exhausted)
                self.assertEqual(report.hitl_pending, 1)
                self.assertEqual(report.skipped_quota_limit, 1)
                self.assertEqual(report.jobs_failed, 0)
                self.assertIn("daily limit reached", report.quota_error or "")

                # Vaga 1 foi pausada em HITL_PENDING; vaga 2 permanece intacta em CV_READY!
                saved1 = repo.get_job(job1.id)
                saved2 = repo.get_job(job2.id)
                assert saved1 is not None and saved2 is not None
                self.assertEqual(saved1.status, JobStatus.HITL_PENDING)
                self.assertIn("quota", (saved1.hitl_reason or "").lower())
                self.assertEqual(saved2.status, JobStatus.CV_READY)

    def test_browser_use_agent_builds_with_cli_model_and_records_zero_cost_usage(self) -> None:
        from browser_use import Agent as BrowserUseAgent, Browser, Tools
        from src.agent.applicator import (
            _ATSPlaybookGuard,
            _attach_agent_capability,
            _install_live_history_tracker,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            settings = _make_settings(
                tmp_dir,
                OPENROUTER_API_KEY="",
                LLM_PROVIDER="agy_cli",
                APPLY_PROVIDER="agy_cli",
            )
            settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
            pdf_path = _make_fake_pdf(tmp_dir)
            job = _sample_job(pdf_path, suffix="bu")

            async def one_turn_sender(
                prompt_text: str,
                system_prompt: str,
                screenshots: Any,
                fallback_model: str,
            ) -> LLMCompletionResult:
                return LLMCompletionResult(
                    text="",
                    parsed_json={
                        "thought": "Concluído sem ações destrutivas",
                        "tool_calls": [],
                        "final_text": "Preenchimento validado.",
                    },
                    model=fallback_model,
                    provider="agy_cli",
                    input_tokens=320,
                    output_tokens=40,
                    cached_tokens=50,
                    cost_usd=0.0,
                    latency_ms=30.0,
                )

            cli_model = CliPydanticAIModel(
                provider="agy_cli",
                model="gemini-4-neon-medium",
                persistent_session=True,
                persistent_turn_sender=one_turn_sender,
            )
            tools = Tools()

            @tools.action("Pausa para revisão humana")
            def request_human_review(reason: str) -> str:
                return reason

            bu_agent = BrowserUseAgent(
                task="Teste de construção browser-use com CliPydanticAIModel",
                llm=cli_model,
                browser=Browser("chromium", headless=True),
                tools=tools,
                mode="ultrafast",
                judge=False,
            )
            with JobRepository(settings.DB_PATH) as repo:
                repo.upsert_job(job)
                _install_live_history_tracker(
                    bu_agent,
                    job_id=job.id,
                    model_name=cli_model.model_name,
                    repository=repo,
                )
                guard = _ATSPlaybookGuard(
                    auto_submit=False,
                    job_url=job.canonical_url,
                    form_state={},
                )
                _attach_agent_capability(bu_agent, guard)
                # _build() valida resolve_model, check_key e acopla capabilities (playbook guard + tracker)
                bu_agent._build()
                self.assertIs(bu_agent._model, cli_model)
                self.assertEqual(bu_agent._provider, "agy_cli")
                self.assertIsNotNone(bu_agent._agent)

                # Executa diretamente o inner pydantic_ai.Agent construído pelo browser-use
                from types import SimpleNamespace
                from browser_use.agent.loop import Session as BrowserUseSession

                fake_deps = BrowserUseSession(
                    repl=SimpleNamespace(workspace=tmp_dir, secrets=None)  # type: ignore[arg-type]
                )
                run_res = asyncio.run(
                    bu_agent._agent.run(
                        "Retorne resumo sem abrir navegador.",
                        deps=fake_deps,
                    )
                )
                self.assertEqual(run_res.output, "Preenchimento validado.")

                events_res = repo.list_llm_usage_events(stage="apply")
                items = events_res["items"]
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["provider"], "agy_cli")
                self.assertEqual(items[0]["model"], "gemini-4-neon-medium")
                self.assertEqual(float(items[0]["cost_usd"]), 0.0)
                self.assertEqual(items[0]["input_tokens"], 320)
                self.assertEqual(items[0]["output_tokens"], 40)
                self.assertEqual(items[0]["cached_tokens"], 50)


if __name__ == "__main__":
    unittest.main()
