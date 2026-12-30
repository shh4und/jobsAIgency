"""Catálogo de modelos OpenRouter recomendados por tarefa (FUT-2, FUT-3, FUT-4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from src.config import Settings
from src.llm.transports import (
    CLI_BINARY_NAMES,
    CLI_DISPLAY_LABELS,
    CLI_LLM_PROVIDERS,
    LLMProvider,
    probe_cli_providers,
    resolve_stage_provider_and_model,
)

OnboardingModelTask = Literal[
    "resume_extraction",
    "resume_translation",
    "profile_extraction",
    "question_drafting",
    "cover_letter",
    "interview_prep",
]

VALID_ONBOARDING_MODEL_TASKS: frozenset[str] = frozenset(
    {
        "resume_extraction",
        "resume_translation",
        "profile_extraction",
        "question_drafting",
        "cover_letter",
        "interview_prep",
    }
)

ModelTier = Literal[
    "recommended",
    "balanced",
    "high_precision",
    "configured",
    "economic",
    "cli_subscription",
]

_TASK_TO_STAGE: dict[str, str] = {
    "resume_extraction": "master-cv",
    "resume_translation": "master-cv",
    "profile_extraction": "onboarding-profile",
    "question_drafting": "onboarding-questions",
    "cover_letter": "cover-letter",
    "interview_prep": "interview-prep",
}


@dataclass(frozen=True, slots=True)
class RecommendedModelPreset:
    """Preset de modelo (OpenRouter ou CLI local) sugerido para uma tarefa específica."""

    id: str
    model: str
    label: str
    tier: ModelTier
    description: str
    estimated_cost_usd: float | None
    is_default: bool = False
    supports_json_mode: bool = True
    provider: LLMProvider = "openrouter"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "model": self.model,
            "label": self.label,
            "tier": self.tier,
            "description": self.description,
            "estimated_cost_usd": self.estimated_cost_usd,
            "is_default": self.is_default,
            "supports_json_mode": self.supports_json_mode,
            "provider": self.provider,
        }


def normalize_model_task(task: str | None) -> OnboardingModelTask:
    normalized = (task or "resume_extraction").strip().lower()
    if normalized not in VALID_ONBOARDING_MODEL_TASKS:
        valid = ", ".join(sorted(VALID_ONBOARDING_MODEL_TASKS))
        raise ValueError(f"Tarefa inválida para recomendação de modelos: {task!r} (use: {valid}).")
    return normalized  # type: ignore[return-value]


def _configured_tailoring_model(settings: Settings) -> str:
    return (
        (getattr(settings, "TAILORING_MODEL", None) or "").strip()
        or (getattr(settings, "RESUMEMATCHER_MODEL", None) or "").strip()
    )


def _configured_triage_model(settings: Settings) -> str:
    return (getattr(settings, "TRIAGE_MODEL", None) or "").strip()


def _dedupe_presets(presets: list[RecommendedModelPreset]) -> list[RecommendedModelPreset]:
    seen: set[str] = set()
    unique: list[RecommendedModelPreset] = []
    for preset in presets:
        key = preset.model.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(preset)
    if unique and not any(p.is_default for p in unique):
        first = unique[0]
        unique[0] = RecommendedModelPreset(
            id=first.id,
            model=first.model,
            label=first.label,
            tier=first.tier,
            description=first.description,
            estimated_cost_usd=first.estimated_cost_usd,
            is_default=True,
            supports_json_mode=first.supports_json_mode,
            provider=first.provider,
        )
    return unique


def get_recommended_models(
    settings: Settings,
    *,
    task: str = "resume_extraction",
) -> dict[str, Any]:
    """Retorna presets recomendados de modelos OpenRouter e CLIs locais para ``task``."""
    normalized_task = normalize_model_task(task)
    stage_name = _TASK_TO_STAGE.get(normalized_task, "master-cv")
    stage_cfg = resolve_stage_provider_and_model(settings, stage_name)
    cli_probe = probe_cli_providers(settings)
    tailoring_model = _configured_tailoring_model(settings)
    triage_model = _configured_triage_model(settings)

    presets: list[RecommendedModelPreset] = []

    if normalized_task in ("resume_extraction", "resume_translation"):
        is_extract = normalized_task == "resume_extraction"
        presets.extend(
            [
                RecommendedModelPreset(
                    id="recommended",
                    model="google/gemini-2.5-flash",
                    label="Recomendado (Equilíbrio JSON × Custo)",
                    tier="recommended",
                    description=(
                        "Excelente aderência ao schema ResumeData, alta fidelidade factual "
                        "e custo muito baixo (~$0,002 por CV)."
                        if is_extract
                        else "Tradução natural PT-BR ↔ EN mantendo estrutura JSON e fatos intactos."
                    ),
                    estimated_cost_usd=0.002,
                    is_default=True,
                ),
                RecommendedModelPreset(
                    id="balanced_openai",
                    model="openai/gpt-4.1-mini",
                    label="Rápido & Estruturado (GPT-4.1 mini)",
                    tier="balanced",
                    description=(
                        "Alternativa estável para extração estrita de JSON e preservação literal "
                        "de datas, contatos e bullets."
                        if is_extract
                        else "Alternativa consistente para tradução técnica de currículos."
                    ),
                    estimated_cost_usd=0.003,
                ),
                RecommendedModelPreset(
                    id="high_precision",
                    model="anthropic/claude-sonnet-4.5",
                    label="Alta Precisão (CVs complexos / tabelas)",
                    tier="high_precision",
                    description=(
                        "Indicado para PDFs longos, layouts de duas colunas ou históricos com "
                        "muitos projetos e seções customizadas."
                        if is_extract
                        else "Maior nuance estilística em bullets técnicos e cargos sênior."
                    ),
                    estimated_cost_usd=0.018,
                ),
            ]
        )
    elif normalized_task == "profile_extraction":
        presets.extend(
            [
                RecommendedModelPreset(
                    id="recommended",
                    model="google/gemini-2.5-flash",
                    label="Recomendado (Equilíbrio JSON × Custo)",
                    tier="recommended",
                    description=(
                        "Consolida seu Currículo Master + documentos/texto de contexto no "
                        "schema de perfil com alta aderência a JSON estruturado e baixo custo."
                    ),
                    estimated_cost_usd=0.004,
                    is_default=True,
                ),
                RecommendedModelPreset(
                    id="balanced_openai",
                    model="openai/gpt-4.1-mini",
                    label="Rápido & Estruturado (GPT-4.1 mini)",
                    tier="balanced",
                    description=(
                        "Boa consistência de schema para estruturar experiências, skills "
                        "e preferências operacionais."
                    ),
                    estimated_cost_usd=0.005,
                ),
                RecommendedModelPreset(
                    id="high_precision",
                    model="anthropic/claude-sonnet-4.5",
                    label="Alta Precisão (CV extenso + contexto detalhado)",
                    tier="high_precision",
                    description=(
                        "Melhor síntese quando há currículo longo combinado com documentos "
                        "complementares e notas detalhadas de contexto."
                    ),
                    estimated_cost_usd=0.025,
                ),
            ]
        )
    elif normalized_task == "cover_letter":
        presets.extend(
            [
                RecommendedModelPreset(
                    id="recommended",
                    model="google/gemini-2.5-flash",
                    label="Recomendado (Redação Natural × Custo)",
                    tier="recommended",
                    description=(
                        "Carta concisa, natural e ancorada nos fatos do currículo adaptado "
                        "em PT-BR ou EN (~$0,002 por carta)."
                    ),
                    estimated_cost_usd=0.002,
                    is_default=True,
                    supports_json_mode=False,
                ),
                RecommendedModelPreset(
                    id="high_precision",
                    model="anthropic/claude-sonnet-4.5",
                    label="Alta Qualidade Editorial (Claude Sonnet 4.5)",
                    tier="high_precision",
                    description=(
                        "Excelente tom executivo e narrativa fluida sem clichês de IA "
                        "para vagas prioritárias."
                    ),
                    estimated_cost_usd=0.015,
                    supports_json_mode=False,
                ),
                RecommendedModelPreset(
                    id="balanced_openai",
                    model="openai/gpt-4.1-mini",
                    label="Equilibrado (GPT-4.1 mini)",
                    tier="balanced",
                    description="Carta direta e objetiva com boa fidelidade às evidências do CV.",
                    estimated_cost_usd=0.003,
                    supports_json_mode=False,
                ),
            ]
        )
    elif normalized_task == "interview_prep":
        presets.extend(
            [
                RecommendedModelPreset(
                    id="recommended",
                    model="google/gemini-2.5-flash",
                    label="Recomendado (Preparação Estruturada × Custo)",
                    tier="recommended",
                    description=(
                        "Gera perguntas técnicas, follow-ups de projetos, gaps e talking points "
                        "em JSON confiável com baixo custo (~$0,004)."
                    ),
                    estimated_cost_usd=0.004,
                    is_default=True,
                ),
                RecommendedModelPreset(
                    id="high_precision",
                    model="anthropic/claude-sonnet-4.5",
                    label="Alta Profundidade Técnica (Claude Sonnet 4.5)",
                    tier="high_precision",
                    description=(
                        "Ideal para entrevistas sênior/staff com tradeoffs arquiteturais "
                        "e perguntas comportamentais aprofundadas."
                    ),
                    estimated_cost_usd=0.022,
                ),
                RecommendedModelPreset(
                    id="balanced_openai",
                    model="openai/gpt-4.1-mini",
                    label="Equilibrado (GPT-4.1 mini)",
                    tier="balanced",
                    description="Boa cobertura de perguntas e aderência estrita ao schema JSON.",
                    estimated_cost_usd=0.005,
                ),
            ]
        )
    else:  # question_drafting
        presets.extend(
            [
                RecommendedModelPreset(
                    id="recommended",
                    model="google/gemini-2.5-flash",
                    label="Recomendado (Redação Ágil PT-BR/EN)",
                    tier="recommended",
                    description="Bom equilíbrio entre naturalidade em 1ª pessoa e custo em lote.",
                    estimated_cost_usd=0.003,
                    is_default=True,
                ),
                RecommendedModelPreset(
                    id="high_precision",
                    model="anthropic/claude-sonnet-4.5",
                    label="Alta Naturalidade (Claude Sonnet 4.5)",
                    tier="high_precision",
                    description="Excelente escrita natural em PT-BR e EN respeitando restrições factuais.",
                    estimated_cost_usd=0.02,
                ),
                RecommendedModelPreset(
                    id="balanced_openai",
                    model="openai/gpt-4.1-mini",
                    label="Equilibrado (GPT-4.1 mini)",
                    tier="balanced",
                    description="Respostas objetivas e concisas para formulários de candidatura.",
                    estimated_cost_usd=0.004,
                ),
            ]
        )

    if tailoring_model:
        presets.append(
            RecommendedModelPreset(
                id="configured_tailoring",
                model=tailoring_model,
                label="Configurado no Motor de CV",
                tier="configured",
                description="Reutiliza o modelo atualmente configurado em TAILORING_MODEL.",
                estimated_cost_usd=None,
            )
        )

    if triage_model:
        presets.append(
            RecommendedModelPreset(
                id="economic_triage",
                model=triage_model,
                label="Econômico (Modelo de Triagem)",
                tier="economic",
                description="Reutiliza o TRIAGE_MODEL configurado no .env para menor custo.",
                estimated_cost_usd=0.0008,
            )
        )

    # Presets de CLIs locais instalados ou ativos na etapa (custo API = $0.0)
    cli_presets: list[RecommendedModelPreset] = []
    cli_providers_map = cli_probe.get("providers") or {}
    for cli_prov in CLI_LLM_PROVIDERS:
        info = cli_providers_map.get(cli_prov) or {}
        is_active_stage_cli = stage_cfg.is_cli and stage_cfg.provider == cli_prov
        if not info.get("available") and not is_active_stage_cli:
            continue
        cfg_model = info.get("configured_model")
        spec = f"{cli_prov}:{cfg_model}" if cfg_model else cli_prov
        cli_label = CLI_DISPLAY_LABELS.get(cli_prov, cli_prov)
        cli_bin = CLI_BINARY_NAMES.get(cli_prov, cli_prov)
        cli_presets.append(
            RecommendedModelPreset(
                id=f"cli_{cli_bin}",
                model=spec,
                label=(
                    f"{cli_label} — Ativo (assinatura, $0 API)"
                    if is_active_stage_cli
                    else f"{cli_label} (assinatura, $0 API)"
                ),
                tier="cli_subscription",
                description=(
                    f"Executa localmente via `{cli_bin}` sem consumir créditos OpenRouter"
                    + (f" (modelo: {cfg_model})." if cfg_model else " (modelo padrão do CLI).")
                ),
                estimated_cost_usd=0.0,
                is_default=is_active_stage_cli,
                supports_json_mode=normalized_task != "cover_letter",
                provider=cli_prov,
            )
        )

    if stage_cfg.is_cli:
        # Quando a etapa está configurada para CLI, desmarca defaults OpenRouter e prioriza o CLI ativo
        non_default_or = [
            RecommendedModelPreset(
                id=p.id,
                model=p.model,
                label=p.label,
                tier=p.tier,
                description=p.description,
                estimated_cost_usd=p.estimated_cost_usd,
                is_default=False,
                supports_json_mode=p.supports_json_mode,
                provider=p.provider,
            )
            for p in presets
        ]
        cli_presets.sort(key=lambda item: (0 if item.is_default else 1, item.id))
        presets = cli_presets + non_default_or
    else:
        presets.extend(cli_presets)

    deduped = _dedupe_presets(presets)
    default_model = next((p.model for p in deduped if p.is_default), deduped[0].model)

    return {
        "task": normalized_task,
        "active_provider": stage_cfg.provider,
        "default_model": default_model,
        "models": [p.as_dict() for p in deduped],
    }


__all__ = [
    "ModelTier",
    "OnboardingModelTask",
    "RecommendedModelPreset",
    "VALID_ONBOARDING_MODEL_TASKS",
    "get_recommended_models",
    "normalize_model_task",
]
