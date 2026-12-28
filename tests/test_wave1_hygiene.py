"""Testes de higiene da Onda 1: FIX-1 (telemetria off) e FIX-2 (templates .example)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from src.config import PROJECT_ROOT, CandidateProfile
from src.server.services import _EDITABLE_ENV_KEYS

_ENV_TEMPLATE_KEY_RE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]*)\s*=")


class TelemetryDisableTests(unittest.TestCase):
    def _run_python(self, code: str, *, env_override: dict[str, str] | None = None) -> str:
        env = {k: v for k, v in os.environ.items() if k != "ANONYMIZED_TELEMETRY"}
        if env_override:
            env.update(env_override)
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    def test_importing_src_sets_anonymized_telemetry_false(self) -> None:
        out = self._run_python(
            "import os, src; print(os.environ.get('ANONYMIZED_TELEMETRY', ''))"
        )
        self.assertEqual(out, "false")

    def test_importing_applicator_sets_anonymized_telemetry_false(self) -> None:
        out = self._run_python(
            "import os, src.agent.applicator; print(os.environ.get('ANONYMIZED_TELEMETRY', ''))"
        )
        self.assertEqual(out, "false")

    def test_explicit_env_override_is_preserved(self) -> None:
        out = self._run_python(
            "import os, src, src.agent.applicator; print(os.environ.get('ANONYMIZED_TELEMETRY', ''))",
            env_override={"ANONYMIZED_TELEMETRY": "true"},
        )
        self.assertEqual(out, "true")


class OnboardingTemplatesTests(unittest.TestCase):
    def test_perfil_example_json_is_valid_candidate_profile(self) -> None:
        path = PROJECT_ROOT / "data" / "perfil.example.json"
        self.assertTrue(path.is_file(), "data/perfil.example.json deve existir")
        raw = json.loads(path.read_text(encoding="utf-8"))
        profile = CandidateProfile.model_validate(raw)
        self.assertEqual(profile.schema_version, 2)
        self.assertIsNone(profile.personal.cpf)
        self.assertIn("@example.test", profile.personal.email)

    def test_env_example_documents_all_editable_keys_and_telemetry(self) -> None:
        path = PROJECT_ROOT / ".env.example"
        self.assertTrue(path.is_file(), ".env.example deve existir")
        content = path.read_text(encoding="utf-8")

        documented_keys: set[str] = set()
        active_values: dict[str, str] = {}
        for line in content.splitlines():
            m = _ENV_TEMPLATE_KEY_RE.match(line)
            if m:
                documented_keys.add(m.group(1))
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k, v = stripped.split("=", 1)
                active_values[k.strip()] = v.split("#", 1)[0].strip()

        missing = sorted(set(_EDITABLE_ENV_KEYS) - documented_keys)
        self.assertEqual(
            missing,
            [],
            f"Chaves editáveis ausentes em .env.example: {missing}",
        )
        self.assertEqual(active_values.get("ANONYMIZED_TELEMETRY"), "false")
        # Garante ausência de segredos reais no template
        api_key = active_values.get("OPENROUTER_API_KEY", "")
        self.assertLess(len(api_key), 40)
        self.assertIn("AQUI", api_key.upper())


if __name__ == "__main__":
    unittest.main()
