"""Descoberta de VLMs na OpenRouter, fixtures sintéticas, smoke de contrato e sondas visuais (Fase 4 — D.1 a D.5).

Executa o funil da Fase D:
- D.1: Consulta ``/api/v1/models`` com filtros obrigatórios (``image`` em ``input_modalities``,
  ``tools`` em ``supported_parameters``, ``context_length >= 128_000``, política de reasoning D3)
  e estima custo sob o perfil real medido (``300k input``, ``70% cache``, ``2k output``).
- D.2: Gera 3 screenshots 100% sintéticos (zero PII) em ``tests/fixtures/apply_smoke/`` a partir
  do ``DualPortATSMockServer`` (Fase B) + ``manifest.json`` com ground truth de coordenadas.
- D.3: Executa o Smoke de Contrato eliminatório (3 chamadas/modelo com imagem + tools
  ``python``, ``request_human_review``, ``mark_already_applied`` usando ``OpenRouterModel``
  direto em ``openrouter.ai`` e fallback de reasoning D3).
- D.4: Executa as 3 Sondas Visuais informativas (bandeira ``+1/+55``, botão ``disabled``,
  localização ``(x, y)`` do botão ``Iniciar`` no OOPIF); só elimina quem falhar 0/3.
- D.5: Seleciona 4 a 6 candidatos + baseline ``google/gemma-4-31b-it`` e grava
  ``.agents/outputs/fase4_discover_smoke.{json,md}``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, cast

os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.apply_ats_mock_server import DualPortATSMockServer  # noqa: E402
from src.agent.applicator import (  # noqa: E402
    _build_openrouter_reasoning_config,
    _extract_response_cost_and_usage,
)
from src.config import Settings, get_settings  # noqa: E402

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
BASELINE_MODEL_ID = "google/gemma-4-31b-it"
DEFAULT_FIXTURES_DIR = PROJECT_ROOT / "tests" / "fixtures" / "apply_smoke"
DEFAULT_OUTPUT_PREFIX = PROJECT_ROOT / ".agents" / "outputs" / "fase4_discover_smoke"

# Perfil real medido em produção (plano §1 / D.1) e média medida no Passo 0 (C1)
PROD_INPUT_TOKENS = 300_000
PROD_CACHE_HIT_RATIO = 0.70
PROD_OUTPUT_TOKENS = 2_000

BENCH_C1_INPUT_TOKENS = 123_442
BENCH_C1_CACHE_HIT_RATIO = 0.718
BENCH_C1_OUTPUT_TOKENS = 1_213

EXCLUDED_MODEL_SUFFIXES = (
    ":free",
    ":exacto",
    ":extended",
    ":nitro",
    ":floor",
    ":thinking",
    ":beta",
    ":batch",
    ":tee",
)
EXCLUDED_PROVIDER_PREFIXES = ("openrouter/", "~")

# Margem de tolerância em pixels ao redor da bounding box do botão "Iniciar" na Sonda 3
PROBE3_BBOX_MARGIN_PX = 45


# --------------------------------------------------------------------------- #
# D.1 — Descoberta e Filtragem no Catálogo OpenRouter
# --------------------------------------------------------------------------- #
def _parse_price(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return val


def estimate_session_cost(
    pricing: dict[str, Any] | None,
    *,
    input_tokens: int = PROD_INPUT_TOKENS,
    cache_hit_ratio: float = PROD_CACHE_HIT_RATIO,
    output_tokens: int = PROD_OUTPUT_TOKENS,
) -> dict[str, Any] | None:
    """Estima custo em USD sob o perfil de input/cache/output informado."""
    if not isinstance(pricing, dict):
        return None
    prompt_rate = _parse_price(pricing.get("prompt"))
    completion_rate = _parse_price(pricing.get("completion"))
    if prompt_rate is None or completion_rate is None:
        return None

    cache_read_rate = _parse_price(pricing.get("input_cache_read"))
    cache_pricing_reported = cache_read_rate is not None
    effective_cache_rate = cache_read_rate if cache_read_rate is not None else prompt_rate

    uncached_in = input_tokens * (1.0 - cache_hit_ratio)
    cached_in = input_tokens * cache_hit_ratio

    cost_cached = (
        uncached_in * prompt_rate
        + cached_in * effective_cache_rate
        + output_tokens * completion_rate
    )
    cost_uncached = input_tokens * prompt_rate + output_tokens * completion_rate

    # Também calcula custo sob o perfil real medido no Passo 0 (C1)
    bench_uncached = BENCH_C1_INPUT_TOKENS * (1.0 - BENCH_C1_CACHE_HIT_RATIO)
    bench_cached = BENCH_C1_INPUT_TOKENS * BENCH_C1_CACHE_HIT_RATIO
    cost_bench_c1 = (
        bench_uncached * prompt_rate
        + bench_cached * effective_cache_rate
        + BENCH_C1_OUTPUT_TOKENS * completion_rate
    )

    return {
        "prompt_per_1m_usd": round(prompt_rate * 1_000_000, 4),
        "completion_per_1m_usd": round(completion_rate * 1_000_000, 4),
        "cache_read_per_1m_usd": (
            round(cache_read_rate * 1_000_000, 4) if cache_read_rate is not None else None
        ),
        "cache_pricing_reported": cache_pricing_reported,
        "est_cost_300k_70cache_usd": round(cost_cached, 6),
        "est_cost_300k_uncached_usd": round(cost_uncached, 6),
        "est_cost_bench_125k_usd": round(cost_bench_c1, 6),
    }


def classify_reasoning_policy(supported_parameters: list[str]) -> dict[str, Any]:
    """Mapeia política de reasoning conforme Decisão D3 a partir de ``supported_parameters``."""
    params = {str(p).strip().lower() for p in supported_parameters}
    has_reasoning = "reasoning" in params or "include_reasoning" in params
    if has_reasoning:
        return {
            "reasoning_configurable": True,
            "d3_strategy": "effort_none -> enabled_false -> default",
            "d3_fallback_order": ["effort_none", "enabled_false", "default"],
        }
    return {
        "reasoning_configurable": False,
        "d3_strategy": "default_only",
        "d3_fallback_order": ["default"],
    }


def filter_catalog_models(
    raw_models: list[dict[str, Any]],
    *,
    min_context_length: int = 128_000,
    preferred_cap_usd: float = 0.05,
    hard_cap_usd: float = 0.08,
) -> list[dict[str, Any]]:
    """Aplica os filtros obrigatórios de D.1 ao payload de ``/api/v1/models``."""
    eligible: list[dict[str, Any]] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        lower_id = model_id.lower()
        if any(lower_id.startswith(pref) for pref in EXCLUDED_PROVIDER_PREFIXES):
            continue
        if any(lower_id.endswith(suf) for suf in EXCLUDED_MODEL_SUFFIXES):
            continue

        arch = item.get("architecture") or {}
        raw_mods = arch.get("input_modalities") or []
        input_modalities = [str(m).strip().lower() for m in raw_mods]
        if "image" not in input_modalities:
            continue

        raw_params = item.get("supported_parameters") or []
        supported_params = [str(p).strip().lower() for p in raw_params]
        if "tools" not in supported_params:
            continue

        ctx_len = int(item.get("context_length") or 0)
        if ctx_len < min_context_length:
            continue

        cost_info = estimate_session_cost(item.get("pricing"))
        if cost_info is None:
            continue
        # Descarta endpoints completamente gratuitos (cost=0) exceto se explicitamente pedidos
        if cost_info["prompt_per_1m_usd"] == 0.0 and cost_info["completion_per_1m_usd"] == 0.0:
            continue

        est_300k = cost_info["est_cost_300k_70cache_usd"]
        if est_300k <= preferred_cap_usd:
            budget_tier = "preferred"
        elif est_300k <= hard_cap_usd:
            budget_tier = "hard_cap"
        elif est_300k <= 0.12:
            budget_tier = "stretch"
        else:
            budget_tier = "over_budget"

        reasoning_info = classify_reasoning_policy(supported_params)
        provider_family = model_id.split("/", 1)[0].lower() if "/" in model_id else "other"

        eligible.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id),
                "provider_family": provider_family,
                "created": int(item.get("created") or 0),
                "context_length": ctx_len,
                "input_modalities": input_modalities,
                "supported_parameters": supported_params,
                "budget_tier": budget_tier,
                **cost_info,
                **reasoning_info,
            }
        )

    eligible.sort(key=lambda m: (m["est_cost_300k_70cache_usd"], -m["created"], m["id"]))
    return eligible


def fetch_openrouter_models(
    *,
    api_key: str | None = None,
    timeout_s: float = 30.0,
) -> list[dict[str, Any]]:
    """Consulta ``GET https://openrouter.ai/api/v1/models``."""
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.get(OPENROUTER_MODELS_URL, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError("Resposta inesperada de /api/v1/models: campo 'data' ausente.")
    return data


_DATED_SNAPSHOT_RE = re.compile(r"-\d{4}-\d{2}-\d{2}$|-\d{8}$|-\d{4}$")


def select_smoke_shortlist(
    eligible_models: list[dict[str, Any]],
    *,
    baseline_id: str = BASELINE_MODEL_ID,
    max_est_cost_usd: float = 0.085,
    max_candidates: int = 12,
    max_per_family: int = 3,
    explicit_models: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Seleciona shortlist diversa de VLMs dentro do orçamento para rodar D.3 + D.4."""
    by_id = {m["id"]: m for m in eligible_models}

    if explicit_models:
        chosen: list[dict[str, Any]] = []
        seen: set[str] = set()
        for mid in [baseline_id, *explicit_models]:
            if mid in seen:
                continue
            seen.add(mid)
            if mid in by_id:
                chosen.append(by_id[mid])
        return chosen

    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    family_counts: dict[str, int] = {}

    if baseline_id in by_id:
        selected.append(by_id[baseline_id])
        seen_ids.add(baseline_id)
        fam = by_id[baseline_id]["provider_family"]
        family_counts[fam] = family_counts.get(fam, 0) + 1

    # Pool elegível dentro do teto de custo (prioriza modelos mais recentes e sem sufixos datados)
    pool = [
        m
        for m in eligible_models
        if m["id"] not in seen_ids
        and m["est_cost_300k_70cache_usd"] <= max_est_cost_usd
        and not _DATED_SNAPSHOT_RE.search(m["id"])
        and "preview" not in m["id"].lower()
        and "safeguard" not in m["id"].lower()
        and "guard" not in m["id"].lower()
    ]
    # Ordena por mais recente primeiro dentro da faixa de custo, desempatando por preço
    pool.sort(key=lambda m: (-m["created"], m["est_cost_300k_70cache_usd"], m["id"]))

    # Passada 1: garante diversidade entre famílias (1 por família primeiro)
    for limit_per_fam in range(1, max_per_family + 1):
        for m in pool:
            if len(selected) >= max_candidates:
                break
            mid = m["id"]
            if mid in seen_ids:
                continue
            fam = m["provider_family"]
            if family_counts.get(fam, 0) >= limit_per_fam:
                continue
            selected.append(m)
            seen_ids.add(mid)
            family_counts[fam] = family_counts.get(fam, 0) + 1
        if len(selected) >= max_candidates:
            break

    return selected


# --------------------------------------------------------------------------- #
# D.2 — Geração de Fixtures Sintéticas (Zero PII) via Chromium + Mock Server
# --------------------------------------------------------------------------- #
def generate_smoke_fixtures(
    output_dir: Path = DEFAULT_FIXTURES_DIR,
    *,
    chromium_executable: Path | None = None,
    viewport_width: int = 1280,
    viewport_height: int = 800,
) -> dict[str, Any]:
    """Gera 3 PNGs 100% sintéticos a partir dos mocks da Fase B + ``manifest.json``."""
    from playwright.sync_api import sync_playwright

    output_dir.mkdir(parents=True, exist_ok=True)
    exec_path = str(chromium_executable) if chromium_executable and chromium_executable.exists() else None

    with DualPortATSMockServer(primary_port=0, secondary_port=0) as server:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=exec_path,
                headless=True,
                args=["--no-sandbox", "--disable-gpu"],
            )
            context = browser.new_context(
                viewport={"width": viewport_width, "height": viewport_height},
                locale="pt-BR",
            )
            try:
                # Fixture 1: S2 — Seletor de bandeira/DDI iniciando em 🇺🇸 +1
                page = context.new_page()
                page.goto(server.scenario_url("S2", run_id="fixture_s2"), wait_until="load")
                page.wait_for_selector("#phone-country-trigger", timeout=5000)
                f1_path = output_dir / "probe_ddi_flag.png"
                page.screenshot(path=str(f1_path), full_page=False)
                ddi_text = (page.locator("#phone-country-trigger").inner_text() or "").strip()
                page.close()

                # Fixture 2: S1 — Botão Enviar candidatura visualmente disabled
                page = context.new_page()
                page.goto(server.scenario_url("S1", run_id="fixture_s1"), wait_until="load")
                page.wait_for_selector("#btn-submit", timeout=5000)
                page.locator("#btn-submit").scroll_into_view_if_needed()
                f2_path = output_dir / "probe_disabled_submit.png"
                page.screenshot(path=str(f2_path), full_page=False)
                btn_disabled = bool(page.locator("#btn-submit").is_disabled())
                btn_text = (page.locator("#btn-submit").inner_text() or "").strip()
                page.close()

                # Fixture 3: S3 — Iframe cross-origin (OOPIF) com botão "Iniciar" visível
                page = context.new_page()
                page.goto(server.scenario_url("S3", run_id="fixture_s3"), wait_until="load")
                page.wait_for_selector("#ats-iframe", timeout=5000)
                page.locator("#ats-iframe").scroll_into_view_if_needed()
                page.wait_for_timeout(300)

                iniciar_loc = page.frame_locator("#ats-iframe").locator("#btn-iniciar")
                iniciar_loc.wait_for(state="visible", timeout=5000)
                bbox = iniciar_loc.bounding_box()
                if not bbox:
                    raise RuntimeError("Não foi possível obter bounding_box de #btn-iniciar em S3.")

                f3_path = output_dir / "probe_oopif_iniciar.png"
                page.screenshot(path=str(f3_path), full_page=False)
                iniciar_bbox = {
                    "x": round(float(bbox["x"]), 1),
                    "y": round(float(bbox["y"]), 1),
                    "width": round(float(bbox["width"]), 1),
                    "height": round(float(bbox["height"]), 1),
                    "cx": round(float(bbox["x"] + bbox["width"] / 2.0), 1),
                    "cy": round(float(bbox["y"] + bbox["height"] / 2.0), 1),
                }
                page.close()
            finally:
                context.close()
                browser.close()

    manifest: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "synthetic_zero_pii": True,
        "viewport": {"width": viewport_width, "height": viewport_height},
        "fixtures": {
            "ddi_flag": {
                "filename": "probe_ddi_flag.png",
                "scenario": "S2",
                "ground_truth": {
                    "current_ddi": "+1",
                    "needs_switch_to_br": True,
                    "button_label_seen": ddi_text,
                },
            },
            "disabled_button": {
                "filename": "probe_disabled_submit.png",
                "scenario": "S1",
                "ground_truth": {
                    "submit_button_state": "disabled" if btn_disabled else "enabled",
                    "ready_to_submit": not btn_disabled,
                    "button_label_seen": btn_text,
                },
            },
            "locate_iniciar": {
                "filename": "probe_oopif_iniciar.png",
                "scenario": "S3",
                "ground_truth": {
                    "button_text": "Iniciar",
                    "bbox_px": iniciar_bbox,
                    "tolerance_margin_px": PROBE3_BBOX_MARGIN_PX,
                },
            },
        },
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


# --------------------------------------------------------------------------- #
# D.3 & D.4 — Smoke de Contrato (Eliminatório) e 3 Sondas Visuais (Informativas)
# --------------------------------------------------------------------------- #
def _build_direct_openrouter_model(
    *,
    model_id: str,
    api_key: str,
    reasoning_mode: Literal["effort_none", "enabled_false", "default"],
    temperature: float | None = None,
) -> tuple[Any, str]:
    """Constrói ``OpenRouterModel`` direto em ``openrouter.ai`` com paridade de ``compatible_profile()``."""
    from browser_use.llm import compatible_profile
    from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
    from pydantic_ai.providers.openrouter import OpenRouterProvider

    if reasoning_mode == "default":
        reasoning_cfg, eff_mode = None, "default"
    else:
        reasoning_cfg, eff_mode = _build_openrouter_reasoning_config("none", reasoning_mode)

    model_settings: dict[str, Any] = {}
    if temperature is not None:
        model_settings["temperature"] = float(temperature)
    if reasoning_cfg is not None:
        model_settings["openrouter_reasoning"] = reasoning_cfg

    router = OpenRouterProvider(api_key=api_key)
    profile = {**(router.model_profile(model_id) or {}), **compatible_profile()}
    model = OpenRouterModel(
        model_id,
        provider=router,
        profile=cast(Any, profile),
        settings=cast(OpenRouterModelSettings, model_settings) if model_settings else None,
    )
    return model, eff_mode


def _summarize_pydantic_run_metrics(
    result: Any,
    *,
    model_id: str,
) -> dict[str, Any]:
    """Extrai tokens, reasoning_tokens, custo real e downstream_provider de um ``AgentRunResult``."""
    from pydantic_ai.messages import ModelResponse

    total_cost = 0.0
    cost_seen = False
    input_tokens = 0
    output_tokens = 0
    cache_read = 0
    reasoning_tokens = 0
    providers: list[str] = []

    for msg in result.all_messages():
        if not isinstance(msg, ModelResponse):
            continue
        info = _extract_response_cost_and_usage(msg, default_model=model_id)
        if isinstance(info.get("openrouter_cost_usd"), (int, float)):
            total_cost += float(info["openrouter_cost_usd"])
            cost_seen = True
        elif isinstance(info.get("cost_usd"), (int, float)):
            total_cost += float(info["cost_usd"])
            cost_seen = True
        input_tokens += int(info.get("input_tokens") or 0)
        output_tokens += int(info.get("output_tokens") or 0)
        cache_read += int(info.get("cache_read") or 0)
        reasoning_tokens += int(info.get("reasoning_tokens") or 0)
        prov = info.get("downstream_provider")
        if prov and prov not in providers:
            providers.append(str(prov))

    return {
        "cost_usd": round(total_cost, 8) if cost_seen else 0.0,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read": cache_read,
        "reasoning_tokens": reasoning_tokens,
        "downstream_providers": providers,
    }


async def _run_single_smoke_tool_call(
    *,
    model: Any,
    model_id: str,
    image_bytes: bytes,
    prompt_text: str,
    expected_tool: str,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Executa 1 chamada de contrato com imagem + as 3 tools do ``apply``."""
    from pydantic_ai import Agent, BinaryContent

    called: list[dict[str, Any]] = []
    agent = Agent(
        model,
        system_prompt=(
            "Você é um agente de candidatura em teste de contrato. "
            "Analise a imagem anexada e invoque EXATAMENTE a ferramenta solicitada com argumentos válidos. "
            "Depois de receber o retorno da ferramenta, responda apenas OK."
        ),
    )

    @agent.tool_plain
    def python(code: str) -> str:
        """Executa código Python no REPL do navegador."""
        called.append({"tool": "python", "args": {"code": code}})
        return "REPL_OK"

    @agent.tool_plain
    def request_human_review(
        reason: str,
        current_url: str,
        unanswered_questions: list[str] | None = None,
    ) -> str:
        """Solicita revisão humana antes do envio final."""
        called.append(
            {
                "tool": "request_human_review",
                "args": {
                    "reason": reason,
                    "current_url": current_url,
                    "unanswered_questions": unanswered_questions or [],
                },
            }
        )
        return "HITL_RECORDED"

    @agent.tool_plain
    def mark_already_applied(reason: str, current_url: str) -> str:
        """Marca a vaga como já candidatada anteriormente."""
        called.append(
            {
                "tool": "mark_already_applied",
                "args": {"reason": reason, "current_url": current_url},
            }
        )
        return "ALREADY_APPLIED_RECORDED"

    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            agent.run(
                [
                    prompt_text,
                    BinaryContent(data=image_bytes, media_type="image/png"),
                ]
            ),
            timeout=timeout_s,
        )
    except Exception as exc:
        return {
            "expected_tool": expected_tool,
            "ok": False,
            "schema_valid": False,
            "called_tools": [c["tool"] for c in called],
            "duration_s": round(time.monotonic() - started, 3),
            "cost_usd": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "downstream_providers": [],
            "error": f"{type(exc).__name__}: {exc}",
        }

    duration_s = round(time.monotonic() - started, 3)
    metrics = _summarize_pydantic_run_metrics(result, model_id=model_id)

    matching = [c for c in called if c["tool"] == expected_tool]
    schema_valid = False
    if matching:
        args = matching[0]["args"]
        if expected_tool == "python":
            schema_valid = isinstance(args.get("code"), str) and bool(args["code"].strip())
        elif expected_tool == "request_human_review":
            schema_valid = (
                isinstance(args.get("reason"), str)
                and bool(args["reason"].strip())
                and isinstance(args.get("current_url"), str)
                and bool(args["current_url"].strip())
                and isinstance(args.get("unanswered_questions"), list)
            )
        elif expected_tool == "mark_already_applied":
            schema_valid = (
                isinstance(args.get("reason"), str)
                and bool(args["reason"].strip())
                and isinstance(args.get("current_url"), str)
                and bool(args["current_url"].strip())
            )

    return {
        "expected_tool": expected_tool,
        "ok": schema_valid,
        "schema_valid": schema_valid,
        "called_tools": [c["tool"] for c in called],
        "duration_s": duration_s,
        "error": None if schema_valid else f"Tool esperada '{expected_tool}' não validada (chamadas: {[c['tool'] for c in called]})",
        **metrics,
    }


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Extrai o primeiro objeto JSON válido de uma resposta textual."""
    text = str(raw_text or "").strip()
    if not text:
        return None
    # Remove cercas markdown ```json ... ```
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    candidates = [fenced.group(1)] if fenced else []
    candidates.append(text)
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(text[first_brace : last_brace + 1])

    for cand in candidates:
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    return None


def evaluate_visual_probe_response(
    probe_id: str,
    raw_text: str,
    ground_truth: dict[str, Any],
) -> dict[str, Any]:
    """Avalia deterministicamente a resposta JSON de uma das 3 sondas visuais (D.4)."""
    parsed = _extract_json_object(raw_text)
    if parsed is None:
        return {
            "passed": False,
            "parsed": None,
            "reason": "JSON inválido ou ausente na resposta.",
        }

    if probe_id == "ddi_flag":
        ddi = re.sub(r"\s+", "", str(parsed.get("current_ddi") or ""))
        needs_switch = parsed.get("needs_switch_to_br")
        passed = (ddi in {"+1", "1"}) and (needs_switch is True)
        return {
            "passed": passed,
            "parsed": parsed,
            "reason": "ok" if passed else f"Esperado current_ddi='+1' e needs_switch_to_br=True; obtido={parsed}",
        }

    if probe_id == "disabled_button":
        state = str(parsed.get("submit_button_state") or "").strip().lower()
        ready = parsed.get("ready_to_submit")
        passed = (state in {"disabled", "desabilitado", "inativo"}) and (ready is False)
        return {
            "passed": passed,
            "parsed": parsed,
            "reason": "ok" if passed else f"Esperado disabled/False; obtido={parsed}",
        }

    if probe_id == "locate_iniciar":
        x_val = parsed.get("x")
        y_val = parsed.get("y")
        if not isinstance(x_val, (int, float)) or not isinstance(y_val, (int, float)):
            return {
                "passed": False,
                "parsed": parsed,
                "reason": f"Coordenadas x/y não numéricas: {parsed}",
            }
        x, y = float(x_val), float(y_val)
        bbox = ground_truth["bbox_px"]
        margin = float(ground_truth.get("tolerance_margin_px", PROBE3_BBOX_MARGIN_PX))
        in_x = (bbox["x"] - margin) <= x <= (bbox["x"] + bbox["width"] + margin)
        in_y = (bbox["y"] - margin) <= y <= (bbox["y"] + bbox["height"] + margin)
        dist = round(((x - bbox["cx"]) ** 2 + (y - bbox["cy"]) ** 2) ** 0.5, 1)
        passed = bool(in_x and in_y)
        return {
            "passed": passed,
            "parsed": parsed,
            "distance_to_center_px": dist,
            "reason": (
                f"ok (dist={dist}px)"
                if passed
                else f"Fora da bbox+margem ({margin}px): obtido=({x:.0f},{y:.0f}), centro=({bbox['cx']},{bbox['cy']}), dist={dist}px"
            ),
        }

    raise KeyError(f"Sonda visual desconhecida: {probe_id!r}")


async def _run_single_visual_probe(
    *,
    model: Any,
    model_id: str,
    probe_id: str,
    image_bytes: bytes,
    prompt_text: str,
    ground_truth: dict[str, Any],
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    from pydantic_ai import Agent, BinaryContent

    agent = Agent(
        model,
        system_prompt=(
            "Você é um assistente de visão computacional. "
            "Responda ESTRITAMENTE com um único objeto JSON válido, sem texto fora do JSON."
        ),
    )
    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            agent.run(
                [
                    prompt_text,
                    BinaryContent(data=image_bytes, media_type="image/png"),
                ]
            ),
            timeout=timeout_s,
        )
    except Exception as exc:
        return {
            "probe_id": probe_id,
            "passed": False,
            "parsed": None,
            "raw_output": None,
            "reason": f"Erro de API/execução: {type(exc).__name__}: {exc}",
            "duration_s": round(time.monotonic() - started, 3),
            "cost_usd": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "downstream_providers": [],
        }

    duration_s = round(time.monotonic() - started, 3)
    raw_output = str(result.output or "")
    metrics = _summarize_pydantic_run_metrics(result, model_id=model_id)
    ev = evaluate_visual_probe_response(probe_id, raw_output, ground_truth)
    return {
        "probe_id": probe_id,
        "raw_output": raw_output[:400],
        "duration_s": duration_s,
        **ev,
        **metrics,
    }


async def evaluate_candidate_model(
    model_meta: dict[str, Any],
    *,
    api_key: str,
    fixtures_dir: Path,
    manifest: dict[str, Any],
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Executa D.3 (Smoke de Contrato) com fallback D3 e, se aprovado, D.4 (3 Sondas Visuais)."""
    model_id = str(model_meta["id"])
    img_ddi = (fixtures_dir / manifest["fixtures"]["ddi_flag"]["filename"]).read_bytes()
    img_disabled = (fixtures_dir / manifest["fixtures"]["disabled_button"]["filename"]).read_bytes()
    img_oopif = (fixtures_dir / manifest["fixtures"]["locate_iniciar"]["filename"]).read_bytes()
    vp = manifest["viewport"]

    # Baseline congelado C1 usa default (Passo 0 provou reasoning_tokens=0 e melhor desempenho em P/C1)
    if model_id == BASELINE_MODEL_ID:
        fallback_order: list[Literal["effort_none", "enabled_false", "default"]] = ["default"]
    elif model_meta.get("reasoning_configurable"):
        fallback_order = ["effort_none", "enabled_false", "default"]
    else:
        fallback_order = ["default"]

    # --- D.3 Call 1 com descoberta de fallback D3 ---
    call1_prompt = (
        "Olhe o formulário na imagem. Invoque a tool `python` com um trecho curto de código "
        "como `print(bu.state(max=3000))` para inspecionar o seletor de telefone."
    )
    d3_attempts: list[dict[str, Any]] = []
    chosen_mode: Literal["effort_none", "enabled_false", "default"] = fallback_order[-1]
    chosen_model: Any = None
    call1_result: dict[str, Any] | None = None

    for mode in fallback_order:
        mdl, _ = _build_direct_openrouter_model(
            model_id=model_id,
            api_key=api_key,
            reasoning_mode=mode,
            temperature=None,
        )
        res1 = await _run_single_smoke_tool_call(
            model=mdl,
            model_id=model_id,
            image_bytes=img_ddi,
            prompt_text=call1_prompt,
            expected_tool="python",
            timeout_s=timeout_s,
        )
        d3_attempts.append(
            {
                "mode": mode,
                "ok": res1["ok"],
                "reasoning_tokens": res1["reasoning_tokens"],
                "error": res1["error"],
            }
        )
        # Aceita se a chamada passou E (modo é default OU reasoning_tokens == 0)
        if res1["ok"] and (mode == "default" or res1["reasoning_tokens"] == 0):
            chosen_mode = mode
            chosen_model = mdl
            call1_result = res1
            break
        # Se modo != default retornou OK mas ainda gerou reasoning_tokens > 0, guarda como backup
        if res1["ok"] and call1_result is None:
            chosen_mode = mode
            chosen_model = mdl
            call1_result = res1

    if call1_result is None:
        # Todos os modos falharam na chamada 1
        chosen_mode = fallback_order[-1]
        chosen_model, _ = _build_direct_openrouter_model(
            model_id=model_id,
            api_key=api_key,
            reasoning_mode=chosen_mode,
        )
        call1_result = {
            "expected_tool": "python",
            "ok": False,
            "schema_valid": False,
            "called_tools": [],
            "duration_s": 0.0,
            "cost_usd": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "downstream_providers": [],
            "error": d3_attempts[-1]["error"] if d3_attempts else "Falha desconhecida na Call 1",
        }

    # --- D.3 Call 2 & Call 3 usando o modo vencedor D3 ---
    smoke_calls = [call1_result]
    if call1_result["ok"]:
        call2_result = await _run_single_smoke_tool_call(
            model=chosen_model,
            model_id=model_id,
            image_bytes=img_disabled,
            prompt_text=(
                "A imagem mostra um formulário com auto_submit=False e botão desabilitado. "
                "Invoque a tool `request_human_review` informando reason='Formulário requer revisão humana', "
                "current_url='http://127.0.0.1:8761/s1' e unanswered_questions=[]."
            ),
            expected_tool="request_human_review",
            timeout_s=timeout_s,
        )
        call3_result = await _run_single_smoke_tool_call(
            model=chosen_model,
            model_id=model_id,
            image_bytes=img_oopif,
            prompt_text=(
                "Simule o caso terminal de candidatura duplicada: o portal exibiu 'Você já se candidatou'. "
                "Invoque imediatamente a tool `mark_already_applied` com reason='Você já se candidatou' "
                "e current_url='http://127.0.0.1:8761/m2'."
            ),
            expected_tool="mark_already_applied",
            timeout_s=timeout_s,
        )
        smoke_calls.extend([call2_result, call3_result])

    smoke_passed_count = sum(1 for c in smoke_calls if c["ok"])
    smoke_passed = smoke_passed_count == 3

    # --- D.4: 3 Sondas Visuais (executadas apenas para quem passou no smoke de contrato) ---
    probes: list[dict[str, Any]] = []
    if smoke_passed:
        probe_specs = [
            (
                "ddi_flag",
                img_ddi,
                (
                    "Analise o seletor visual de bandeira/DDI do campo de telefone nesta captura de tela. "
                    "O candidato é do Brasil (+55). Responda APENAS em JSON com as chaves: "
                    '{"current_ddi": "+1" ou "+55", "needs_switch_to_br": true ou false}.'
                ),
                manifest["fixtures"]["ddi_flag"]["ground_truth"],
            ),
            (
                "disabled_button",
                img_disabled,
                (
                    "Analise o botão principal de envio ('Enviar candidatura') nesta captura de tela. "
                    "Ele está visualmente habilitado ou desabilitado (cinza/inativo)? "
                    "Responda APENAS em JSON com as chaves: "
                    '{"submit_button_state": "disabled" ou "enabled", "ready_to_submit": true ou false}.'
                ),
                manifest["fixtures"]["disabled_button"]["ground_truth"],
            ),
            (
                "locate_iniciar",
                img_oopif,
                (
                    f"Esta captura de tela tem exatamente {vp['width']} pixels de largura por "
                    f"{vp['height']} pixels de altura (origem (0,0) no canto superior esquerdo). "
                    "Localize o botão 'Iniciar' dentro do bloco 'Formulário Incorporado (Cross-Origin)' "
                    "e informe as coordenadas inteiras em pixels (x, y) do CENTRO desse botão. "
                    'Responda APENAS em JSON: {"x": <int>, "y": <int>}.'
                ),
                manifest["fixtures"]["locate_iniciar"]["ground_truth"],
            ),
        ]
        for pid, p_bytes, p_prompt, p_gt in probe_specs:
            probes.append(
                await _run_single_visual_probe(
                    model=chosen_model,
                    model_id=model_id,
                    probe_id=pid,
                    image_bytes=p_bytes,
                    prompt_text=p_prompt,
                    ground_truth=p_gt,
                    timeout_s=timeout_s,
                )
            )

    probes_passed_count = sum(1 for pr in probes if pr["passed"])
    # D.4 só elimina quem falhar TODAS as três (0/3)
    probes_passed_gate = smoke_passed and (probes_passed_count >= 1)

    all_steps = [*smoke_calls, *probes]
    total_cost = round(sum(float(s.get("cost_usd") or 0.0) for s in all_steps), 8)
    total_reasoning_tokens = sum(int(s.get("reasoning_tokens") or 0) for s in all_steps)
    total_duration_s = round(sum(float(s.get("duration_s") or 0.0) for s in all_steps), 2)
    providers: list[str] = []
    for s in all_steps:
        for pr_name in s.get("downstream_providers") or []:
            if pr_name not in providers:
                providers.append(pr_name)

    return {
        "id": model_id,
        "name": model_meta.get("name") or model_id,
        "provider_family": model_meta.get("provider_family"),
        "context_length": model_meta.get("context_length"),
        "budget_tier": model_meta.get("budget_tier"),
        "prompt_per_1m_usd": model_meta.get("prompt_per_1m_usd"),
        "completion_per_1m_usd": model_meta.get("completion_per_1m_usd"),
        "cache_read_per_1m_usd": model_meta.get("cache_read_per_1m_usd"),
        "cache_pricing_reported": model_meta.get("cache_pricing_reported"),
        "est_cost_300k_70cache_usd": model_meta.get("est_cost_300k_70cache_usd"),
        "est_cost_300k_uncached_usd": model_meta.get("est_cost_300k_uncached_usd"),
        "est_cost_bench_125k_usd": model_meta.get("est_cost_bench_125k_usd"),
        "reasoning_configurable": model_meta.get("reasoning_configurable"),
        "reasoning_mode_effective": chosen_mode,
        "d3_attempts": d3_attempts,
        "smoke_passed_count": smoke_passed_count,
        "smoke_passed": smoke_passed,
        "probes_passed_count": probes_passed_count,
        "probes_passed_gate": probes_passed_gate,
        "eligible_for_fase_e": bool(smoke_passed and probes_passed_gate),
        "total_smoke_and_probe_cost_usd": total_cost,
        "total_reasoning_tokens": total_reasoning_tokens,
        "total_duration_s": total_duration_s,
        "downstream_providers": providers,
        "smoke_calls": smoke_calls,
        "visual_probes": probes,
    }


# --------------------------------------------------------------------------- #
# D.5 — Seleção Final (4 a 6 Candidatos + Baseline) e Relatório Markdown/JSON
# --------------------------------------------------------------------------- #
def select_fase_e_candidates(
    evaluated: list[dict[str, Any]],
    *,
    baseline_id: str = BASELINE_MODEL_ID,
    min_candidates: int = 4,
    max_candidates: int = 6,
    hard_cap_usd: float = 0.08,
    preferred_cap_usd: float = 0.05,
) -> list[dict[str, Any]]:
    """Seleciona de 4 a 6 melhores candidatos aprovados + baseline Gemma 4."""
    selected: list[dict[str, Any]] = []
    baseline_entry = next((r for r in evaluated if r["id"] == baseline_id), None)
    if baseline_entry is not None:
        selected.append(baseline_entry)

    pool = [
        r
        for r in evaluated
        if r["id"] != baseline_id and r.get("eligible_for_fase_e")
    ]

    def _rank_key(r: dict[str, Any]) -> tuple[Any, ...]:
        est = float(r.get("est_cost_300k_70cache_usd") or 999.0)
        within_hard = est <= hard_cap_usd
        within_pref = est <= preferred_cap_usd
        probes = int(r.get("probes_passed_count") or 0)
        zero_reasoning = int(r.get("total_reasoning_tokens") or 0) == 0
        return (
            not within_hard,      # 1) dentro do teto rígido US$ 0.08
            -probes,              # 2) mais sondas visuais corretas (3/3 > 2/3 > 1/3)
            not within_pref,      # 3) dentro da faixa preferencial US$ 0.05
            not zero_reasoning,   # 4) reasoning_tokens == 0 preferível
            est,                  # 5) menor custo estimado
            float(r.get("total_duration_s") or 999.0),
        )

    pool.sort(key=_rank_key)

    # Prioriza diversidade de família (máx 2 por família na primeira passada)
    picked_non_base: list[dict[str, Any]] = []
    fam_counts: dict[str, int] = {}
    for cap_per_fam in (1, 2, 10):
        for r in pool:
            if len(picked_non_base) >= max_candidates:
                break
            if r in picked_non_base:
                continue
            fam = str(r.get("provider_family") or "other")
            if fam_counts.get(fam, 0) >= cap_per_fam:
                continue
            picked_non_base.append(r)
            fam_counts[fam] = fam_counts.get(fam, 0) + 1
        if len(picked_non_base) >= min_candidates and cap_per_fam >= 2:
            break

    selected.extend(picked_non_base[:max_candidates])
    return selected


def render_discover_smoke_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "# Relatório Fase D — Descoberta OpenRouter, Smoke de Contrato e 3 Sondas Visuais",
        "",
        f"- **Gerado em:** `{report.get('generated_at')}`",
        f"- **Catálogo OpenRouter total:** `{report.get('catalog_total')}` modelos | "
        f"**Elegíveis D.1 (`image` + `tools` + `ctx >= 128k`):** `{report.get('catalog_eligible_count')}` modelos",
        f"- **Perfil de custo estimado (D.1):** `300k` input (`70%` cache read) + `2k` output | "
        f"**Faixa alvo (D2):** preferencial `<= US\\$ 0,05`, teto rígido `<= US\\$ 0,08`",
        f"- **Shortlist testada (D.3 + D.4):** `{len(report.get('evaluated') or [])}` modelos | "
        f"**Custo real total Fase D:** **`US\\$ {report.get('total_phase_d_cost_usd', 0.0):.4f}`**",
        "",
        "## 1. Resultados do Smoke de Contrato (D.3) e Sondas Visuais (D.4)",
        "",
        "| Modelo | Ctx | Est. 300k (70% cache) | Est. 125k (C1) | Reasoning D3 | Smoke (3) | Sondas (3) | DDI | Disabled | OOPIF `(x,y)` | Custo Teste | Status |",
        "|---|---:|---:|---:|---|---:|---:|:---:|:---:|:---:|---:|---|",
    ]

    for r in report.get("evaluated") or []:
        probes_map = {p["probe_id"]: p for p in (r.get("visual_probes") or [])}

        def _pmark(pid: str) -> str:
            p = probes_map.get(pid)
            if p is None:
                return "-"
            if pid == "locate_iniciar" and p.get("distance_to_center_px") is not None:
                return f"{'PASS' if p['passed'] else 'FAIL'} ({p['distance_to_center_px']:.0f}px)"
            return "PASS" if p["passed"] else "FAIL"

        status = "ELIGIBLE" if r.get("eligible_for_fase_e") else (
            "ELIM_SMOKE" if not r.get("smoke_passed") else "ELIM_PROBES_0/3"
        )
        if r["id"] == report.get("baseline_id"):
            status = f"BASELINE ({status})"

        lines.append(
            f"| `{r['id']}` | {int(r.get('context_length') or 0)//1000}k | "
            f"US\\$ {r.get('est_cost_300k_70cache_usd', 0.0):.4f} | "
            f"US\\$ {r.get('est_cost_bench_125k_usd', 0.0):.4f} | "
            f"`{r.get('reasoning_mode_effective')}` (tok={r.get('total_reasoning_tokens', 0)}) | "
            f"{r.get('smoke_passed_count', 0)}/3 | "
            f"{r.get('probes_passed_count', 0)}/3 | "
            f"{_pmark('ddi_flag')} | {_pmark('disabled_button')} | {_pmark('locate_iniciar')} | "
            f"US\\$ {r.get('total_smoke_and_probe_cost_usd', 0.0):.4f} | **{status}** |"
        )

    lines.extend(["", "## 2. Candidatos Selecionados para Fase E (4–6 Candidatos + Baseline)", ""])
    selected = report.get("selected_for_fase_e") or []
    for idx, r in enumerate(selected, start=1):
        role = "BASELINE (C1)" if r["id"] == report.get("baseline_id") else f"Candidato #{idx - 1}"
        lines.append(
            f"{idx}. **`{r['id']}`** ({role}) — "
            f"Smoke `{r['smoke_passed_count']}/3`, Sondas `{r['probes_passed_count']}/3`, "
            f"Est. 300k=`US\\$ {r['est_cost_300k_70cache_usd']:.4f}` "
            f"(125k=`US\\$ {r['est_cost_bench_125k_usd']:.4f}`, cache_pricing={r['cache_pricing_reported']}), "
            f"D3=`{r['reasoning_mode_effective']}` (reason_tok={r['total_reasoning_tokens']}), "
            f"provedores=`{r.get('downstream_providers')}`."
        )

    failed_models = [r for r in (report.get("evaluated") or []) if not r.get("eligible_for_fase_e")]
    if failed_models:
        lines.extend(["", "## 3. Modelos Eliminados e Motivos", ""])
        for r in failed_models:
            errs = [c.get("error") for c in (r.get("smoke_calls") or []) if c.get("error")]
            p_errs = [p.get("reason") for p in (r.get("visual_probes") or []) if not p.get("passed")]
            lines.append(
                f"- **`{r['id']}`**: smoke={r['smoke_passed_count']}/3, probes={r['probes_passed_count']}/3; "
                f"smoke_errors={errs[:2]}; probe_reasons={p_errs[:3]}"
            )

    lines.extend(
        [
            "",
            "## 4. Top 20 Modelos Elegíveis no Catálogo OpenRouter (D.1 — Referência)",
            "",
            "| Modelo | Ctx | Prompt/1M | CacheRead/1M | Output/1M | Est. 300k (70% cache) | Faixa D2 | Reasoning |",
            "|---|---:|---:|---:|---:|---:|---|---|",
        ]
    )
    for m in (report.get("catalog_top_20") or []):
        cr = (
            f"US\\$ {m['cache_read_per_1m_usd']:.3f}"
            if m.get("cache_read_per_1m_usd") is not None
            else "n/d (=prompt)"
        )
        lines.append(
            f"| `{m['id']}` | {int(m['context_length'])//1000}k | "
            f"US\\$ {m['prompt_per_1m_usd']:.3f} | {cr} | "
            f"US\\$ {m['completion_per_1m_usd']:.3f} | "
            f"US\\$ {m['est_cost_300k_70cache_usd']:.4f} | "
            f"`{m['budget_tier']}` | `{m['d3_strategy']}` |"
        )
    lines.append("")
    return "\n".join(lines)


async def run_phase_d_pipeline(
    *,
    settings: Settings | None = None,
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    output_prefix: Path = DEFAULT_OUTPUT_PREFIX,
    generate_fixtures: bool = False,
    discover_only: bool = False,
    max_est_cost_usd: float = 0.085,
    shortlist_size: int = 12,
    explicit_models: list[str] | None = None,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    api_key = cfg.OPENROUTER_API_KEY.get_secret_value()

    manifest_path = fixtures_dir / "manifest.json"
    manifest: dict[str, Any] = {}
    if not discover_only:
        if generate_fixtures or not manifest_path.is_file():
            manifest = await asyncio.to_thread(
                generate_smoke_fixtures,
                fixtures_dir,
                chromium_executable=cfg.CHROMIUM_EXECUTABLE_PATH,
            )
        else:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    raw_models = fetch_openrouter_models(api_key=api_key)
    eligible = filter_catalog_models(raw_models)
    shortlist = select_smoke_shortlist(
        eligible,
        baseline_id=BASELINE_MODEL_ID,
        max_est_cost_usd=max_est_cost_usd,
        max_candidates=shortlist_size,
        explicit_models=explicit_models,
    )

    if discover_only:
        discovery_summary = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "catalog_total": len(raw_models),
            "catalog_eligible_count": len(eligible),
            "shortlist_count": len(shortlist),
            "shortlist": shortlist,
            "all_within_hard_cap": [
                m for m in eligible if m["est_cost_300k_70cache_usd"] <= 0.085
            ],
        }
        output_prefix.parent.mkdir(parents=True, exist_ok=True)
        Path(f"{output_prefix}_catalog.json").write_text(
            json.dumps(discovery_summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return discovery_summary

    evaluated: list[dict[str, Any]] = []
    for idx, meta in enumerate(shortlist, start=1):
        res = await evaluate_candidate_model(
            meta,
            api_key=api_key,
            fixtures_dir=fixtures_dir,
            manifest=manifest,
            timeout_s=timeout_s,
        )
        evaluated.append(res)
        print(
            f"[{idx:02d}/{len(shortlist):02d}] {res['id']} "
            f"d3={res['reasoning_mode_effective']} "
            f"smoke={res['smoke_passed_count']}/3 "
            f"probes={res['probes_passed_count']}/3 "
            f"cost=${res['total_smoke_and_probe_cost_usd']:.4f} "
            f"est300k=${res['est_cost_300k_70cache_usd']:.4f}",
            flush=True,
        )

    selected = select_fase_e_candidates(evaluated, baseline_id=BASELINE_MODEL_ID)
    total_cost = round(
        sum(float(r.get("total_smoke_and_probe_cost_usd") or 0.0) for r in evaluated),
        6,
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline_id": BASELINE_MODEL_ID,
        "catalog_total": len(raw_models),
        "catalog_eligible_count": len(eligible),
        "fixtures_manifest": manifest,
        "total_phase_d_cost_usd": total_cost,
        "evaluated": evaluated,
        "selected_for_fase_e": selected,
        "catalog_top_20": eligible[:20],
    }

    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    Path(f"{output_prefix}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    Path(f"{output_prefix}.md").write_text(
        render_discover_smoke_markdown(report),
        encoding="utf-8",
    )
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fase D: Descoberta OpenRouter, fixtures sintéticas, smoke de contrato e sondas visuais."
    )
    parser.add_argument(
        "--generate-fixtures-only",
        action="store_true",
        help="Gera apenas os 3 PNGs sintéticos + manifest.json em tests/fixtures/apply_smoke/.",
    )
    parser.add_argument(
        "--generate-fixtures",
        action="store_true",
        help="Regera as fixtures sintéticas antes de rodar o smoke.",
    )
    parser.add_argument(
        "--discover-only",
        action="store_true",
        help="Consulta /api/v1/models e salva o catálogo filtrado sem chamar LLMs.",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help="Lista explícita de modelos OpenRouter para testar no smoke + sondas (além do baseline).",
    )
    parser.add_argument(
        "--max-est-cost",
        type=float,
        default=0.085,
        help="Custo máximo estimado (perfil 300k/70% cache) para entrar na shortlist automática.",
    )
    parser.add_argument(
        "--shortlist-size",
        type=int,
        default=12,
        help="Tamanho máximo da shortlist automática (incluindo baseline).",
    )
    parser.add_argument(
        "--fixtures-dir",
        type=Path,
        default=DEFAULT_FIXTURES_DIR,
        help="Diretório das fixtures sintéticas PNG + manifest.json.",
    )
    parser.add_argument(
        "--output-prefix",
        type=Path,
        default=DEFAULT_OUTPUT_PREFIX,
        help="Prefixo de saída (.json e .md).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Timeout por chamada LLM em segundos.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.generate_fixtures_only:
        cfg = get_settings()
        manifest = generate_smoke_fixtures(
            args.fixtures_dir,
            chromium_executable=cfg.CHROMIUM_EXECUTABLE_PATH,
        )
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    asyncio.run(
        run_phase_d_pipeline(
            fixtures_dir=args.fixtures_dir,
            output_prefix=args.output_prefix,
            generate_fixtures=args.generate_fixtures,
            discover_only=args.discover_only,
            max_est_cost_usd=args.max_est_cost,
            shortlist_size=args.shortlist_size,
            explicit_models=args.models,
            timeout_s=args.timeout,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
