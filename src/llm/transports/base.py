"""Interface unificada ``LLMTransport`` e base compartilhada para provedores CLI (FUT-5A).

Abstrai chamadas texto -> texto e texto -> JSON sobre:
- ``openrouter`` (:class:`OpenRouterTransport`)
- ``agy_cli`` (:class:`AgyCliTransport`)
- ``claude_cli`` (:class:`ClaudeCliTransport`)
- ``codex_cli`` (:class:`CodexCliTransport`)
- ``opencode_cli`` (:class:`OpenCodeCliTransport`)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from weakref import WeakKeyDictionary

logger = logging.getLogger(__name__)

LLMProvider = Literal[
    "openrouter",
    "agy_cli",
    "claude_cli",
    "codex_cli",
    "opencode_cli",
]

CLI_LLM_PROVIDERS: tuple[LLMProvider, ...] = (
    "agy_cli",
    "claude_cli",
    "codex_cli",
    "opencode_cli",
)

VALID_LLM_PROVIDERS: frozenset[str] = frozenset({"openrouter", *CLI_LLM_PROVIDERS})

CLI_BINARY_NAMES: dict[str, str] = {
    "agy_cli": "agy",
    "claude_cli": "claude",
    "codex_cli": "codex",
    "opencode_cli": "opencode",
}

CLI_DISPLAY_LABELS: dict[str, str] = {
    "agy_cli": "Antigravity CLI (agy)",
    "claude_cli": "Claude Code CLI (claude)",
    "codex_cli": "Codex CLI (codex)",
    "opencode_cli": "OpenCode CLI (opencode)",
}

_PROVIDER_ALIASES: dict[str, LLMProvider] = {
    "openrouter": "openrouter",
    "api": "openrouter",
    "agy": "agy_cli",
    "agy_cli": "agy_cli",
    "agy-cli": "agy_cli",
    "claude": "claude_cli",
    "claude_cli": "claude_cli",
    "claude-cli": "claude_cli",
    "claude_code": "claude_cli",
    "codex": "codex_cli",
    "codex_cli": "codex_cli",
    "codex-cli": "codex_cli",
    "opencode": "opencode_cli",
    "opencode_cli": "opencode_cli",
    "opencode-cli": "opencode_cli",
}

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_QUOTA_ERROR_RE = re.compile(
    r"(?:"
    r"rate[\s_-]*limit|quota(?:\s+exceeded|\s+exhausted|\s+reached)?|"
    r"usage\s+limit|credit\s+balance|insufficient\s+quota|too\s+many\s+requests|"
    r"429\b|over\s+capacity|subscription\s+limit|daily\s+limit\s+reached"
    r")",
    re.IGNORECASE,
)
_AUTH_ERROR_RE = re.compile(
    r"(?:"
    r"not\s+logged\s+in|please\s+login|sign\s+in|authentication\s+(?:failed|required)|"
    r"unauthorized|invalid\s+api\s+key|run\s+`?(?:agy|claude|codex|opencode)\s+login`?"
    r")",
    re.IGNORECASE,
)

_MAX_JSON_REPAIR_ATTEMPTS = 3

# Semáforos conservadores por event-loop + provedor CLI para evitar tempestade de subprocessos.
_LOOP_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, int], asyncio.Semaphore]] = (
    WeakKeyDictionary()
)


class LLMTransportError(RuntimeError):
    """Erro genérico de execução em um transporte LLM."""


class LLMProviderNotConfiguredError(LLMTransportError):
    """Indica ausência de chave de API ou binário CLI necessário para o provedor."""


class LLMQuotaExhaustedError(LLMTransportError):
    """Indica esgotamento de quota/rate-limit no provedor ou assinatura CLI."""


class LLMSubprocessTimeoutError(LLMTransportError):
    """Indica estouro de tempo limite na execução do subprocesso CLI."""


def normalize_provider(
    raw: str | None,
    *,
    default: LLMProvider | None = "openrouter",
) -> LLMProvider | None:
    """Normaliza aliases de provedor para o identificador canônico."""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return default
    resolved = _PROVIDER_ALIASES.get(cleaned)
    if resolved is None:
        valid = ", ".join(sorted(VALID_LLM_PROVIDERS))
        raise ValueError(f"Provedor LLM inválido: {raw!r} (use: {valid}).")
    return resolved


def is_cli_provider(provider: str | None) -> bool:
    """Retorna ``True`` quando ``provider`` corresponde a um adaptador CLI local."""
    if not provider:
        return False
    return provider.strip().lower() in CLI_LLM_PROVIDERS


def parse_provider_model_spec(
    spec: str | None,
    *,
    default_provider: LLMProvider = "openrouter",
) -> tuple[LLMProvider, str | None]:
    """Interpreta especificações opcionais ``"<provider>:<model>"`` ou ``"<cli_provider>"``.

    Exemplos:
    - ``"claude_cli:sonnet"`` -> ``("claude_cli", "sonnet")``
    - ``"agy_cli"`` -> ``("agy_cli", None)``
    - ``"google/gemini-2.5-flash"`` -> ``(default_provider, "google/gemini-2.5-flash")``
    - ``"opencode_cli:anthropic/claude-sonnet-4-5"`` -> ``("opencode_cli", "anthropic/claude-sonnet-4-5")``
    """
    cleaned = (spec or "").strip()
    if not cleaned:
        return default_provider, None

    low = cleaned.lower()
    if low in _PROVIDER_ALIASES and low != "api":
        return _PROVIDER_ALIASES[low], None

    if ":" in cleaned:
        prefix, rest = cleaned.split(":", 1)
        pref_norm = _PROVIDER_ALIASES.get(prefix.strip().lower())
        if pref_norm is not None:
            model_part = rest.strip() or None
            return pref_norm, model_part

    return default_provider, cleaned


def parse_llm_json(raw: str) -> dict[str, Any]:
    """Extrai um objeto JSON de respostas de LLM (incluindo blocos markdown)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("LLM retornou resposta vazia")

    candidates: list[str] = [text]
    for match in _JSON_FENCE_RE.finditer(text):
        inner = match.group(1).strip()
        if inner:
            candidates.append(inner)

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1])

    last_err: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_err = exc
            continue
        if isinstance(parsed, dict):
            return parsed
        last_err = ValueError(f"JSON esperado como objeto, recebido {type(parsed).__name__}")

    raise ValueError(f"Não foi possível decodificar JSON válido da LLM: {last_err}")


def resolve_cli_binary(
    cli_name: str,
    configured_path: str | Path | None = None,
) -> Path | None:
    """Localiza o binário executável de um CLI (``agy``, ``claude``, ``codex``, ``opencode``)."""
    if configured_path is not None:
        raw_cfg = str(configured_path).strip()
        if raw_cfg:
            candidate = Path(raw_cfg).expanduser()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
            found_cfg = shutil.which(raw_cfg)
            if found_cfg:
                return Path(found_cfg)
            return None

    found = shutil.which(cli_name)
    if found:
        return Path(found)

    home = Path.home()
    common_dirs: list[Path] = [
        home / ".local" / "bin",
        home / ".npm-global" / "bin",
        home / ".bun" / "bin",
        home / ".opencode" / "bin",
        home / ".cargo" / "bin",
        home / ".volta" / "bin",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ]
    nvm_dir = home / ".nvm" / "versions" / "node"
    if nvm_dir.is_dir():
        for version_dir in sorted(nvm_dir.iterdir(), reverse=True):
            common_dirs.append(version_dir / "bin")
    fnm_dir = home / ".local" / "share" / "fnm" / "node-versions"
    if fnm_dir.is_dir():
        for version_dir in sorted(fnm_dir.iterdir(), reverse=True):
            common_dirs.append(version_dir / "installation" / "bin")

    for directory in common_dirs:
        candidate = directory / cli_name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _get_cli_semaphore(provider: str, limit: int) -> asyncio.Semaphore:
    safe_limit = max(1, min(int(limit), 8))
    loop = asyncio.get_running_loop()
    per_loop = _LOOP_SEMAPHORES.setdefault(loop, {})
    key = (provider, safe_limit)
    sem = per_loop.get(key)
    if sem is None:
        sem = asyncio.Semaphore(safe_limit)
        per_loop[key] = sem
    return sem


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


@dataclass(slots=True)
class SubprocessExecutionResult:
    """Resultado bruto de uma execução de subprocesso CLI."""

    returncode: int
    stdout: str
    stderr: str
    latency_ms: float


SubprocessRunner = Callable[
    [list[str], str, Path, float],
    Awaitable[SubprocessExecutionResult],
]


async def default_subprocess_runner(
    args: list[str],
    stdin_text: str,
    cwd: Path,
    timeout_seconds: float,
) -> SubprocessExecutionResult:
    """Executa um binário CLI de forma assíncrona sem shell e com encerramento seguro."""
    started = time.perf_counter()
    env = os.environ.copy()
    env.setdefault("NO_COLOR", "1")
    env.setdefault("TERM", "dumb")
    # Remove eventuais tokens não-relacionados de telemetria
    env.setdefault("CI", "1")

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd),
        env=env,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(stdin_text.encode("utf-8")),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        raise LLMSubprocessTimeoutError(
            f"CLI {args[0]!r} excedeu timeout de {timeout_seconds:.0f}s."
        ) from exc
    except asyncio.CancelledError:
        try:
            proc.terminate()
        except Exception:
            pass
        raise

    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    return SubprocessExecutionResult(
        returncode=int(proc.returncode if proc.returncode is not None else -1),
        stdout=stdout_bytes.decode("utf-8", errors="replace"),
        stderr=stderr_bytes.decode("utf-8", errors="replace"),
        latency_ms=latency_ms,
    )


@dataclass(slots=True)
class LLMCompletionResult:
    """Resultado normalizado de uma chamada de transporte LLM (API ou CLI)."""

    text: str
    model: str
    provider: str
    parsed_json: dict[str, Any] | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    latency_ms: float = 0.0
    generation_id: str | None = None
    raw_metadata: dict[str, Any] | None = None
    attempt_metrics: list[dict[str, Any]] | None = None


class LLMTransport(ABC):
    """Interface comum para execução de etapas texto -> texto e texto -> JSON."""

    @property
    @abstractmethod
    def provider(self) -> str: ...

    @property
    @abstractmethod
    def model(self) -> str: ...

    @property
    def is_cli(self) -> bool:
        return is_cli_provider(self.provider)

    @abstractmethod
    async def complete_json(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        response_validator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> LLMCompletionResult: ...

    @abstractmethod
    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> LLMCompletionResult: ...

    async def aclose(self) -> None:
        return None


class BaseCliTransport(LLMTransport):
    """Base comum para adaptadores de CLIs locais com semáforo, isolamento e ``cost_usd=0.0``."""

    cli_name: str = ""
    provider_id: LLMProvider = "agy_cli"

    def __init__(
        self,
        *,
        model: str | None = None,
        binary_path: str | Path | None = None,
        timeout_seconds: float = 180.0,
        max_concurrency: int = 2,
        subprocess_runner: SubprocessRunner | None = None,
    ) -> None:
        self._model = (model or "").strip() or None
        self._configured_binary = binary_path
        self._timeout_seconds = max(5.0, float(timeout_seconds))
        self._max_concurrency = max(1, min(int(max_concurrency), 8))
        self._runner: SubprocessRunner = subprocess_runner or default_subprocess_runner

    @property
    def provider(self) -> str:
        return self.provider_id

    @property
    def model(self) -> str:
        if self._model:
            return self._model
        return f"{self.cli_name}:default"

    @property
    def is_cli(self) -> bool:
        return True

    def resolve_binary(self) -> str:
        if self._runner is not default_subprocess_runner:
            if self._configured_binary:
                return str(self._configured_binary)
            return self.cli_name
        resolved = resolve_cli_binary(self.cli_name, self._configured_binary)
        if resolved is None:
            raise LLMProviderNotConfiguredError(
                f"Binário CLI '{self.cli_name}' não encontrado no PATH"
                + (f" nem em {self._configured_binary!s}" if self._configured_binary else "")
                + f". Instale '{self.cli_name}' ou configure {self.cli_name.upper()}_CLI_BIN."
            )
        return str(resolved)

    @staticmethod
    def _compose_combined_prompt(
        *,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        parts: list[str] = []
        if system_prompt.strip():
            parts.append(f"### SYSTEM INSTRUCTIONS\n{system_prompt.strip()}")
        if expect_json:
            parts.append(
                "### OUTPUT CONTRACT\n"
                "Do NOT invoke tools, browse files, or run commands. "
                "Respond ONLY with a single valid JSON object matching the instructions "
                "(no markdown commentary before or after the JSON)."
            )
            if json_schema:
                compact_schema = json.dumps(json_schema, ensure_ascii=False)
                if len(compact_schema) <= 12_000:
                    parts.append(f"### REQUIRED JSON SCHEMA\n{compact_schema}")
        else:
            parts.append(
                "### OUTPUT CONTRACT\n"
                "Do NOT invoke tools, browse files, or run commands. "
                "Return ONLY the final text response requested below."
            )
        parts.append(f"### USER REQUEST\n{user_prompt.strip()}")
        return "\n\n".join(parts)

    def _raise_for_nonzero_exit(self, res: SubprocessExecutionResult, operation: str) -> None:
        combined = f"{res.stderr}\n{res.stdout}".strip()
        snippet = combined[:600] if combined else f"exit code {res.returncode}"
        if _QUOTA_ERROR_RE.search(combined):
            raise LLMQuotaExhaustedError(
                f"Limite de quota/uso atingido no CLI {self.cli_name} ({operation}): {snippet}"
            )
        if _AUTH_ERROR_RE.search(combined):
            raise LLMProviderNotConfiguredError(
                f"CLI {self.cli_name} não autenticado ({operation}). "
                f"Execute `{self.cli_name} login` no terminal. Detalhe: {snippet}"
            )
        raise LLMTransportError(
            f"CLI {self.cli_name} falhou em {operation} (exit={res.returncode}): {snippet}"
        )

    @abstractmethod
    async def _invoke_once(
        self,
        *,
        binary: str,
        prompt: str,
        system_prompt: str,
        operation: str,
        expect_json: bool,
        json_schema: dict[str, Any] | None,
        workdir: Path,
    ) -> LLMCompletionResult: ...

    async def _execute_isolated(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        expect_json: bool,
        json_schema: dict[str, Any] | None,
    ) -> LLMCompletionResult:
        binary = self.resolve_binary()
        sem = _get_cli_semaphore(self.provider_id, self._max_concurrency)
        async with sem:
            with tempfile.TemporaryDirectory(prefix=f"job_agent_{self.cli_name}_") as tmp_dir:
                result = await self._invoke_once(
                    binary=binary,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    operation=operation,
                    expect_json=expect_json,
                    json_schema=json_schema,
                    workdir=Path(tmp_dir),
                )
        # Assinatura/plano CLI: sempre registra provider=<cli>_cli e custo API = $0.0
        result.provider = self.provider_id
        result.cost_usd = 0.0
        if not result.model:
            result.model = self.model
        return result

    async def complete_json(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        response_validator: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> LLMCompletionResult:
        _ = (max_tokens, temperature)
        retry_hint = ""
        last_exc: Exception | None = None

        for attempt in range(1, _MAX_JSON_REPAIR_ATTEMPTS + 1):
            effective_prompt = prompt if not retry_hint else f"{prompt}\n\n{retry_hint}"
            result = await self._execute_isolated(
                prompt=effective_prompt,
                system_prompt=system_prompt,
                operation=operation,
                expect_json=True,
                json_schema=json_schema,
            )
            try:
                parsed = (
                    result.parsed_json
                    if isinstance(result.parsed_json, dict)
                    else parse_llm_json(result.text)
                )
                if response_validator is not None:
                    parsed = response_validator(parsed)
                result.parsed_json = parsed
                if not result.text.strip():
                    result.text = json.dumps(parsed, ensure_ascii=False)
                return result
            except (ValueError, KeyError, TypeError) as exc:
                last_exc = exc
                retry_hint = (
                    "IMPORTANT: Your previous response failed JSON validation "
                    f"({exc}). Return ONLY a valid JSON object matching the requested schema."
                )
                logger.warning(
                    "CLI %s retornou JSON inválido em %s (tentativa %d/%d): %s",
                    self.cli_name,
                    operation,
                    attempt,
                    _MAX_JSON_REPAIR_ATTEMPTS,
                    str(exc)[:220],
                )
                if attempt >= _MAX_JSON_REPAIR_ATTEMPTS:
                    raise

        raise LLMTransportError(f"Falha JSON via CLI {self.cli_name} ({operation}): {last_exc}")

    async def complete_text(
        self,
        *,
        prompt: str,
        system_prompt: str,
        operation: str,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> LLMCompletionResult:
        _ = (max_tokens, temperature)
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_JSON_REPAIR_ATTEMPTS + 1):
            result = await self._execute_isolated(
                prompt=prompt,
                system_prompt=system_prompt,
                operation=operation,
                expect_json=False,
                json_schema=None,
            )
            cleaned = (result.text or "").strip()
            if cleaned:
                result.text = cleaned
                return result
            last_exc = ValueError(f"CLI {self.cli_name} retornou resposta de texto vazia")
            if attempt >= _MAX_JSON_REPAIR_ATTEMPTS:
                raise last_exc
        raise LLMTransportError(f"Falha texto via CLI {self.cli_name} ({operation}): {last_exc}")


__all__ = [
    "BaseCliTransport",
    "CLI_BINARY_NAMES",
    "CLI_DISPLAY_LABELS",
    "CLI_LLM_PROVIDERS",
    "LLMCompletionResult",
    "LLMProvider",
    "LLMProviderNotConfiguredError",
    "LLMQuotaExhaustedError",
    "LLMSubprocessTimeoutError",
    "LLMTransport",
    "LLMTransportError",
    "SubprocessExecutionResult",
    "SubprocessRunner",
    "VALID_LLM_PROVIDERS",
    "_QUOTA_ERROR_RE",
    "_safe_int",
    "default_subprocess_runner",
    "is_cli_provider",
    "normalize_provider",
    "parse_llm_json",
    "parse_provider_model_spec",
    "resolve_cli_binary",
]
