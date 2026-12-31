import type { RecommendedModelPreset } from "../lib/types";
import { Select } from "./Select";

export const CUSTOM_MODEL_OPTION = "__custom__";
export const DEFAULT_MODEL_OPTION = "__default__";

export const DEFAULT_EXTRACTION_MODELS: RecommendedModelPreset[] = [
  {
    id: "recommended",
    model: "anthropic/claude-haiku-5.5",
    label: "Recomendado (Equilíbrio JSON × Custo)",
    tier: "recommended",
    description:
      "Excelente aderência ao schema ResumeData, alta fidelidade factual e custo muito baixo (~$0,002 por CV).",
    estimated_cost_usd: 0.002,
    is_default: true,
    supports_json_mode: true,
  },
  {
    id: "balanced_openai",
    model: "openai/gpt-4.1-mini",
    label: "Rápido & Estruturado (GPT-4.1 mini)",
    tier: "balanced",
    description:
      "Alternativa estável para extração estrita de JSON e preservação literal de datas, contatos e bullets.",
    estimated_cost_usd: 0.003,
    is_default: false,
    supports_json_mode: true,
  },
];

export function formatEstimatedCost(usd: number | null): string {
  if (usd === null || !Number.isFinite(usd)) return "";
  if (usd < 0.001) return `~$${usd.toFixed(4)}/CV`;
  return `~$${usd.toFixed(3)}/CV`;
}

export function tierBadgeMeta(tier: RecommendedModelPreset["tier"]): {
  label: string;
  cls: string;
} {
  switch (tier) {
    case "recommended":
      return {
        label: "Recomendado",
        cls: "border-accent/40 bg-accent-subtle text-accent",
      };
    case "high_precision":
      return {
        label: "Alta Precisão",
        cls: "border-status-warn/35 bg-status-warn/12 text-status-warn",
      };
    case "economic":
      return {
        label: "Econômico",
        cls: "border-status-ok/35 bg-status-ok/12 text-status-ok",
      };
    case "configured":
      return {
        label: "Configurado",
        cls: "border-hairline-strong bg-surface-2 text-ink-secondary",
      };
    default:
      return {
        label: "Equilibrado",
        cls: "border-hairline-strong bg-surface-2 text-ink-secondary",
      };
  }
}

export function resolveSelectedModel(
  selectedPreset: string,
  customModel: string,
): string {
  if (selectedPreset === DEFAULT_MODEL_OPTION) return "";
  if (selectedPreset === CUSTOM_MODEL_OPTION) return customModel.trim();
  return selectedPreset;
}

export interface ExtractionModelPickerProps {
  idPrefix: string;
  label: string;
  ariaLabel?: string;
  models: RecommendedModelPreset[];
  selectedPreset: string;
  customModel: string;
  onSelectedPresetChange: (value: string) => void;
  onCustomModelChange: (value: string) => void;
  disabled?: boolean;
  defaultOptionLabel?: string;
  showPresetCard?: boolean;
  presetCardClassName?: string;
  showCostInOptions?: boolean;
  showCustomLabel?: boolean;
  customPlaceholder?: string;
}

export function ExtractionModelPicker({
  idPrefix,
  label,
  ariaLabel,
  models,
  selectedPreset,
  customModel,
  onSelectedPresetChange,
  onCustomModelChange,
  disabled = false,
  defaultOptionLabel,
  showPresetCard = true,
  presetCardClassName = "bg-surface-1/80",
  showCostInOptions = true,
  showCustomLabel = true,
  customPlaceholder = "Ex.: anthropic/claude-haiku-5.5 ou deepseek/deepseek-v4.1-flash-1214",
}: ExtractionModelPickerProps) {
  const selectId = `${idPrefix}-select`;
  const customInputId = `${idPrefix}-custom`;
  const activePreset = models.find((item) => item.model === selectedPreset);

  return (
    <div className="space-y-2">
      <label
        htmlFor={selectId}
        className="block text-[0.75rem] font-medium text-ink-secondary"
      >
        {label}
      </label>
      <Select
        id={selectId}
        aria-label={ariaLabel ?? label}
        value={selectedPreset}
        disabled={disabled}
        onChange={(e) => onSelectedPresetChange(e.target.value)}
        className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none disabled:opacity-50"
      >
        {defaultOptionLabel && (
          <option value={DEFAULT_MODEL_OPTION}>{defaultOptionLabel}</option>
        )}
        {models.map((preset) => {
          const costLabel = showCostInOptions
            ? formatEstimatedCost(preset.estimated_cost_usd)
            : "";
          return (
            <option key={preset.id} value={preset.model}>
              {preset.label} — {preset.model}
              {costLabel ? ` (${costLabel})` : ""}
            </option>
          );
        })}
        <option value={CUSTOM_MODEL_OPTION}>
          Outro modelo OpenRouter (personalizado)...
        </option>
      </Select>

      {showPresetCard && activePreset && (
        <div
          className={`rounded-[var(--radius-control)] border border-hairline px-3 py-2 text-[0.75rem] ${presetCardClassName}`}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[0.6875rem] font-medium ${tierBadgeMeta(activePreset.tier).cls}`}
            >
              {tierBadgeMeta(activePreset.tier).label}
            </span>
            <code className="font-mono text-[0.6875rem] text-ink-primary">
              {activePreset.model}
            </code>
            {activePreset.estimated_cost_usd !== null && (
              <span className="font-mono text-[0.6875rem] text-ink-muted">
                {formatEstimatedCost(activePreset.estimated_cost_usd)}
              </span>
            )}
          </div>
          <p className="mt-1 text-ink-secondary">{activePreset.description}</p>
        </div>
      )}

      {selectedPreset === CUSTOM_MODEL_OPTION && (
        <div>
          {showCustomLabel && (
            <label
              htmlFor={customInputId}
              className="block text-[0.75rem] font-medium text-ink-secondary"
            >
              ID do modelo OpenRouter personalizado
            </label>
          )}
          <input
            id={customInputId}
            type="text"
            value={customModel}
            disabled={disabled}
            onChange={(e) => onCustomModelChange(e.target.value)}
            placeholder={customPlaceholder}
            className={`${showCustomLabel ? "mt-1 " : ""}w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none`}
          />
        </div>
      )}
    </div>
  );
}
