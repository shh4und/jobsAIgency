"""Testes do transporte LLM unificado (OpenRouterTransport, factory e validação)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.config import Settings
from src.llm.transports import (
    ALL_LLM_STAGES,
    TEXT_LLM_STAGES,
    VALID_LLM_PROVIDERS,
    LLMProviderNotConfiguredError,
    OpenRouterTransport,
    create_llm_transport,
    effective_triage_concurrency,
    normalize_llm_stage,
    normalize_provider,
    parse_llm_json,
    resolve_stage_provider_and_model,
    validate_stage_provider_ready,
)
from src.resume.engine.model_recommendations import get_recommended_models


def _make_settings(tmp_dir: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "OPENROUTER_API_KEY": "sk-or-test-key",
        "CHROMIUM_USER_DATA_DIR": tmp_dir / "chromium",
        "DATA_DIR": tmp_dir / "data",
        "DB_PATH": tmp_dir / "data" / "jobs.db",
        "PROFILE_PATH": tmp_dir / "data" / "perfil.json",
        "RESUMES_DIR": tmp_dir / "data" / "resumes",
        "SESSION_LOGS_DIR": tmp_dir / "data" / "logs" / "sessions",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


class _FakeCompletionsAPI:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        content = self._responses.pop(0)
        usage = SimpleNamespace(
            prompt_tokens=120,
            completion_tokens=45,
            cost=0.0012,
            model_dump=lambda: {
                "prompt_tokens": 120,
                "completion_tokens": 45,
                "cost": 0.0012,
            },
        )
        return SimpleNamespace(
            id="gen-test-123",
            model=kwargs.get("model", "openai/gpt-4.1-mini"),
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=usage,
        )


class _FakeAsyncOpenAI:
    def __init__(self, responses: list[str]) -> None:
        self.completions = _FakeCompletionsAPI(responses)
        self.chat = SimpleNamespace(completions=self.completions)

    async def close(self) -> None:
        return None


class TestLLMTransports(unittest.TestCase):
    def test_normalize_provider_and_valid_providers(self) -> None:
        self.assertEqual(VALID_LLM_PROVIDERS, frozenset({"openrouter", "agent"}))
        self.assertEqual(normalize_provider(None), "openrouter")
        self.assertEqual(normalize_provider(""), "openrouter")
        self.assertEqual(normalize_provider("api"), "openrouter")
        self.assertEqual(normalize_provider("OpenRouter"), "openrouter")
        self.assertEqual(normalize_provider("agent"), "agent")
        self.assertEqual(normalize_provider("coding-agent"), "agent")
        with self.assertRaises(ValueError):
            normalize_provider("agy_cli")

    def test_settings_gracefully_falls_back_legacy_cli_provider_to_openrouter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for legacy in ("agy_cli", "claude_cli", "codex_cli", "opencode_cli", "agy", "claude"):
                settings = _make_settings(Path(td), LLM_PROVIDER=legacy)
                self.assertEqual(settings.LLM_PROVIDER, "openrouter")

    def test_parse_llm_json_extracts_plain_fenced_and_wrapped_json(self) -> None:
        self.assertEqual(parse_llm_json('{"ok": true}'), {"ok": True})
        self.assertEqual(
            parse_llm_json('Aqui está:\n```json\n{"score": 88}\n```\nFim.'),
            {"score": 88},
        )
        self.assertEqual(
            parse_llm_json('prefixo {"a": 1, "b": "x"} sufixo'),
            {"a": 1, "b": "x"},
        )
        with self.assertRaises(ValueError):
            parse_llm_json("sem json aqui")

    def test_resolve_stage_provider_and_model_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = _make_settings(
                Path(td),
                TRIAGE_MODEL="deepseek/deepseek-v4.1-flash-1214",
                TAILORING_MODEL="anthropic/claude-haiku-5.5",
                BROWSER_AGENT_MODEL="mistralai/mistral-5-flash",
            )
            self.assertEqual(normalize_llm_stage("triagem"), "triage")
            self.assertEqual(normalize_llm_stage("tailoring"), "build-cv")
            self.assertIn("apply", ALL_LLM_STAGES)
            self.assertNotIn("apply", TEXT_LLM_STAGES)

            triage_cfg = resolve_stage_provider_and_model(settings, "triage")
            self.assertEqual(triage_cfg.provider, "openrouter")
            self.assertEqual(triage_cfg.model, "deepseek/deepseek-v4.1-flash-1214")

            cv_cfg = resolve_stage_provider_and_model(settings, "build-cv")
            self.assertEqual(cv_cfg.model, "anthropic/claude-haiku-5.5")

            apply_cfg = resolve_stage_provider_and_model(settings, "apply")
            self.assertEqual(apply_cfg.model, "mistralai/mistral-5-flash")

            custom_cfg = resolve_stage_provider_and_model(
                settings,
                "cover-letter",
                explicit_model="openai/gpt-4.1-mini",
            )
            self.assertEqual(custom_cfg.model, "openai/gpt-4.1-mini")

            ready_cfg = validate_stage_provider_ready(settings, "triage")
            self.assertEqual(ready_cfg.provider, "openrouter")

            no_key_settings = _make_settings(Path(td), OPENROUTER_API_KEY="")
            with self.assertRaises(LLMProviderNotConfiguredError):
                validate_stage_provider_ready(no_key_settings, "triage")

    def test_effective_triage_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = _make_settings(Path(td), TRIAGE_CONCURRENCY=6)
            self.assertEqual(effective_triage_concurrency(settings), 6)
            self.assertEqual(effective_triage_concurrency(settings, requested_concurrency=3), 3)
            with self.assertRaises(ValueError):
                effective_triage_concurrency(settings, requested_concurrency=0)

    def test_openrouter_transport_complete_json_and_text(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as td:
                settings = _make_settings(Path(td))
                fake_client = _FakeAsyncOpenAI(
                    [
                        json.dumps({"decision": "APPROVE", "score": 91}),
                        "Prezado recrutador, segue minha carta.",
                    ]
                )
                transport = create_llm_transport(
                    settings,
                    stage="triage",
                    openai_client=fake_client,  # type: ignore[arg-type]
                )
                self.assertIsInstance(transport, OpenRouterTransport)
                self.assertEqual(transport.provider, "openrouter")

                json_res = await transport.complete_json(
                    prompt="Avalie a vaga",
                    system_prompt="Responda JSON",
                    operation="triage_eval",
                )
                self.assertEqual(json_res.parsed_json, {"decision": "APPROVE", "score": 91})
                self.assertEqual(json_res.provider, "openrouter")
                self.assertAlmostEqual(json_res.cost_usd or 0.0, 0.0012)

                text_res = await transport.complete_text(
                    prompt="Escreva a carta",
                    system_prompt="Você é redator",
                    operation="cover_letter",
                )
                self.assertIn("Prezado recrutador", text_res.text)
                await transport.aclose()

        asyncio.run(_run())

    def test_recommended_models_contain_only_openrouter_presets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            settings = _make_settings(Path(td))
            recs = get_recommended_models(settings, task="cover_letter")
            self.assertEqual(recs["active_provider"], "openrouter")
            self.assertTrue(all(m["provider"] == "openrouter" for m in recs["models"]))
            self.assertTrue(all(m["tier"] != "cli_subscription" for m in recs["models"]))


if __name__ == "__main__":
    unittest.main()
