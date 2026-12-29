import {
  AlertCircle,
  AlertTriangle,
  Braces,
  CheckCircle2,
  ClipboardPaste,
  Eye,
  EyeOff,
  FileText,
  FileUp,
  Languages,
  LayoutPanelLeft,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wand2,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
  FALLBACK_TEMPLATE_PRESETS,
  MasterResumeEditor,
} from "../components/MasterResumeEditor";
import { ApiError, api } from "../lib/api";
import type {
  MasterResumeExtractResponse,
  MasterResumeIngestResponse,
  MasterResumeSlot,
  MasterResumeSlotId,
  MasterResumeTranslateResponse,
  MasterResumesLimits,
  RecommendedModelPreset,
  ResumeTemplateSettings,
  TemplatePreset,
} from "../lib/types";

type SlotInputMode = "upload" | "paste" | "translate";

const CUSTOM_MODEL_OPTION = "__custom__";

interface SlotFeedback {
  kind: "ok" | "error";
  text: string;
  warnings?: string[];
  groundingNote?: string;
}

const DEFAULT_LIMITS: MasterResumesLimits = {
  allowed_extensions: [".docx", ".md", ".pdf", ".txt"],
  max_upload_bytes: 5 * 1024 * 1024,
  max_text_chars: 120_000,
  min_text_chars: 30,
};

const DEFAULT_EXTRACTION_MODELS: RecommendedModelPreset[] = [
  {
    id: "recommended",
    model: "google/gemini-2.5-flash",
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
  {
    id: "high_precision",
    model: "anthropic/claude-sonnet-4.5",
    label: "Alta Precisão (CVs complexos / tabelas)",
    tier: "high_precision",
    description:
      "Indicado para PDFs longos, layouts de duas colunas ou históricos com muitos projetos e seções customizadas.",
    estimated_cost_usd: 0.018,
    is_default: false,
    supports_json_mode: true,
  },
];

function formatEstimatedCost(usd: number | null): string {
  if (usd === null || !Number.isFinite(usd)) return "";
  if (usd < 0.001) return `~$${usd.toFixed(4)}/CV`;
  return `~$${usd.toFixed(3)}/CV`;
}

function tierBadgeMeta(tier: RecommendedModelPreset["tier"]): {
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

function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(2)} MB`;
}

function getFileExtension(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}

function statusPillMeta(status: MasterResumeSlot["status"]): {
  label: string;
  cls: string;
} {
  switch (status) {
    case "ready":
      return {
        label: "Pronto",
        cls: "border-status-ok/35 bg-status-ok/12 text-status-ok",
      };
    case "needs_review":
      return {
        label: "Aguardando revisão",
        cls: "border-status-warn/40 bg-status-warn/15 text-status-warn",
      };
    case "raw_only":
      return {
        label: "Entrada carregada",
        cls: "border-status-warn/35 bg-status-warn/12 text-status-warn",
      };
    default:
      return {
        label: "Vazio",
        cls: "border-hairline-strong bg-surface-2 text-ink-muted",
      };
  }
}

interface MasterSlotCardProps {
  slot: MasterResumeSlot;
  limits: MasterResumesLimits;
  defaultTranslationModel: string;
  defaultExtractionModel: string;
  recommendedExtractionModels: RecommendedModelPreset[];
  openingEditor: boolean;
  onOpenEditor: (slotId: MasterResumeSlotId) => Promise<void>;
  onRefreshAll: () => Promise<void>;
}

function MasterSlotCard({
  slot,
  limits,
  defaultTranslationModel,
  defaultExtractionModel,
  recommendedExtractionModels,
  openingEditor,
  onOpenEditor,
  onRefreshAll,
}: MasterSlotCardProps) {
  const [mode, setMode] = useState<SlotInputMode>("upload");
  const [titleInput, setTitleInput] = useState(slot.title ?? "");
  const [pasteText, setPasteText] = useState("");
  const [translateModel, setTranslateModel] = useState("");
  const [selectedExtractionPreset, setSelectedExtractionPreset] = useState<string>(
    defaultExtractionModel,
  );
  const [customExtractionModel, setCustomExtractionModel] = useState("");
  const [showReextractPanel, setShowReextractPanel] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [feedback, setFeedback] = useState<SlotFeedback | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [showRawPreview, setShowRawPreview] = useState(false);
  const [fullRawText, setFullRawText] = useState<string | null>(null);
  const [loadingRaw, setLoadingRaw] = useState(false);
  const [showStructuredPreview, setShowStructuredPreview] = useState(false);
  const [fullStructuredData, setFullStructuredData] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [loadingStructured, setLoadingStructured] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const slotNumber = slot.slot === "pt" ? "Slot 1" : "Slot 2";
  const otherLabel = slot.other_slot === "pt" ? "Master PT-BR" : "Master EN";
  const pill = statusPillMeta(slot.status);

  const activePreset = recommendedExtractionModels.find(
    (item) => item.model === selectedExtractionPreset,
  );
  const effectiveExtractionModel =
    selectedExtractionPreset === CUSTOM_MODEL_OPTION
      ? customExtractionModel.trim()
      : selectedExtractionPreset;

  useEffect(() => {
    setTitleInput(slot.title ?? "");
    setFullRawText(null);
    setFullStructuredData(null);
  }, [slot.title, slot.updated_at, slot.content_hash]);

  useEffect(() => {
    if (
      selectedExtractionPreset !== CUSTOM_MODEL_OPTION &&
      recommendedExtractionModels.length > 0 &&
      !recommendedExtractionModels.some(
        (item) => item.model === selectedExtractionPreset,
      )
    ) {
      setSelectedExtractionPreset(
        defaultExtractionModel || recommendedExtractionModels[0].model,
      );
    }
  }, [
    defaultExtractionModel,
    recommendedExtractionModels,
    selectedExtractionPreset,
  ]);

  const handleFileUpload = useCallback(
    async (file: File) => {
      setFeedback(null);
      const ext = getFileExtension(file.name);
      if (!limits.allowed_extensions.includes(ext)) {
        setFeedback({
          kind: "error",
          text: `Formato não suportado (${ext || "sem extensão"}). Use ${limits.allowed_extensions.join(", ")}.`,
        });
        return;
      }
      if (file.size === 0) {
        setFeedback({
          kind: "error",
          text: "O arquivo selecionado está vazio (0 bytes).",
        });
        return;
      }
      if (file.size > limits.max_upload_bytes) {
        setFeedback({
          kind: "error",
          text: `Arquivo acima do limite máximo de ${formatBytes(limits.max_upload_bytes)}.`,
        });
        return;
      }

      setBusy(true);
      try {
        const res: MasterResumeIngestResponse = await api.uploadMasterResume(
          slot.slot,
          file,
          { title: titleInput.trim() || undefined },
        );
        const pagesNote =
          res.ingestion.page_count !== null
            ? ` · ${res.ingestion.page_count} pág.`
            : "";
        setFullRawText(res.slot.raw_text ?? res.ingestion.raw_text);
        setFeedback({
          kind: "ok",
          text: `Arquivo "${res.ingestion.source_filename ?? file.name}" carregado (${res.ingestion.word_count} palavras${pagesNote}).`,
          warnings: res.ingestion.warnings,
        });
        await onRefreshAll();
      } catch (err) {
        setFeedback({
          kind: "error",
          text:
            err instanceof ApiError
              ? err.message
              : err instanceof Error
                ? err.message
                : "Falha ao enviar o arquivo do currículo.",
        });
      } finally {
        setBusy(false);
        if (fileInputRef.current) {
          fileInputRef.current.value = "";
        }
      }
    },
    [limits, onRefreshAll, slot.slot, titleInput],
  );

  const handlePasteSubmit = useCallback(async () => {
    setFeedback(null);
    const trimmed = pasteText.trim();
    if (trimmed.length < limits.min_text_chars) {
      setFeedback({
        kind: "error",
        text: `Cole pelo menos ${limits.min_text_chars} caracteres do currículo (atual: ${trimmed.length}).`,
      });
      return;
    }

    setBusy(true);
    try {
      const res = await api.pasteMasterResume(slot.slot, {
        text: trimmed,
        title: titleInput.trim() || undefined,
      });
      setFullRawText(res.slot.raw_text ?? res.ingestion.raw_text);
      setPasteText("");
      setFeedback({
        kind: "ok",
        text: `Conteúdo colado salvo no ${slot.label} (${res.ingestion.word_count} palavras).`,
        warnings: res.ingestion.warnings,
      });
      await onRefreshAll();
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Falha ao salvar o conteúdo colado.",
      });
    } finally {
      setBusy(false);
    }
  }, [limits.min_text_chars, onRefreshAll, pasteText, slot.label, slot.slot, titleInput]);

  const handleTranslate = useCallback(async () => {
    setFeedback(null);
    setBusy(true);
    try {
      const res: MasterResumeTranslateResponse =
        await api.translateMasterResume(slot.slot, {
          model: translateModel.trim() || undefined,
        });
      setFullRawText(res.slot.raw_text ?? null);
      setFeedback({
        kind: "ok",
        text: `${slot.label} gerado a partir de ${otherLabel} com ${res.translation.model}.`,
        warnings: res.translation.warnings,
      });
      await onRefreshAll();
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Falha ao gerar versão traduzida.",
      });
    } finally {
      setBusy(false);
    }
  }, [onRefreshAll, otherLabel, slot.label, slot.slot, translateModel]);

  const handleExtractStructured = useCallback(async () => {
    setFeedback(null);
    if (
      selectedExtractionPreset === CUSTOM_MODEL_OPTION &&
      !customExtractionModel.trim()
    ) {
      setFeedback({
        kind: "error",
        text: "Informe o identificador do modelo OpenRouter personalizado antes de extrair.",
      });
      return;
    }

    setBusy(true);
    setExtracting(true);
    try {
      const res: MasterResumeExtractResponse = await api.extractMasterResume(
        slot.slot,
        {
          model: effectiveExtractionModel || undefined,
        },
      );
      if (res.slot.structured_data) {
        setFullStructuredData(res.slot.structured_data);
      }
      const summary = res.extraction.summary;
      const statsNote = summary
        ? ` (${summary.experience_count} exp · ${summary.education_count} form · ${summary.projects_count} proj · ${summary.skills_count} skills)`
        : "";
      const groundingNote = res.extraction.grounding.strict_checks_passed
        ? "Verificação factual anti-alucinação: OK (contatos, datas, empresas e skills validados contra o texto fonte)."
        : "Política anti-alucinação aplicou ajustes/avisos — revise os pontos abaixo.";
      setFeedback({
        kind: "ok",
        text: `${slot.label} estruturado em ResumeData com ${res.extraction.model}${statsNote}.`,
        warnings: res.extraction.warnings,
        groundingNote,
      });
      setShowReextractPanel(false);
      await onRefreshAll();
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Falha ao extrair currículo estruturado via LLM.",
      });
    } finally {
      setBusy(false);
      setExtracting(false);
    }
  }, [
    customExtractionModel,
    effectiveExtractionModel,
    onRefreshAll,
    selectedExtractionPreset,
    slot.label,
    slot.slot,
  ]);

  const handleClearSlot = useCallback(async () => {
    setFeedback(null);
    setBusy(true);
    try {
      await api.deleteMasterResume(slot.slot);
      setConfirmClear(false);
      setShowRawPreview(false);
      setShowStructuredPreview(false);
      setShowReextractPanel(false);
      setFullRawText(null);
      setFullStructuredData(null);
      setFeedback({
        kind: "ok",
        text: `${slot.label} removido.`,
      });
      await onRefreshAll();
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível limpar este slot.",
      });
    } finally {
      setBusy(false);
    }
  }, [onRefreshAll, slot.label, slot.slot]);

  const handleToggleRawPreview = useCallback(async () => {
    if (showRawPreview) {
      setShowRawPreview(false);
      return;
    }
    setShowRawPreview(true);
    if (fullRawText === null && slot.has_raw_text) {
      setLoadingRaw(true);
      try {
        const detail = await api.getMasterResume(slot.slot);
        setFullRawText(detail.raw_text ?? slot.raw_text_preview);
        if (detail.structured_data) {
          setFullStructuredData(detail.structured_data);
        }
      } catch {
        setFullRawText(slot.raw_text_preview);
      } finally {
        setLoadingRaw(false);
      }
    }
  }, [fullRawText, showRawPreview, slot.has_raw_text, slot.raw_text_preview, slot.slot]);

  const handleToggleStructuredPreview = useCallback(async () => {
    if (showStructuredPreview) {
      setShowStructuredPreview(false);
      return;
    }
    setShowStructuredPreview(true);
    if (fullStructuredData === null && slot.has_structured_data) {
      setLoadingStructured(true);
      try {
        const detail = await api.getMasterResume(slot.slot);
        setFullStructuredData(detail.structured_data ?? null);
        if (detail.raw_text) {
          setFullRawText(detail.raw_text);
        }
      } catch {
        setFullStructuredData(null);
      } finally {
        setLoadingStructured(false);
      }
    }
  }, [
    fullStructuredData,
    showStructuredPreview,
    slot.has_structured_data,
    slot.slot,
  ]);

  return (
    <section
      aria-label={slot.label}
      data-slot={slot.slot}
      className="flex flex-col rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-5"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-hairline pb-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[0.6875rem] uppercase tracking-[0.12em] text-ink-muted">
              {slotNumber} · {slot.language}
            </span>
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[0.6875rem] font-medium ${pill.cls}`}
            >
              {pill.label}
            </span>
          </div>
          <h2 className="mt-1 text-base font-semibold text-ink-primary">
            {slot.label}
          </h2>
          <p className="mt-0.5 text-xs text-ink-secondary">{slot.description}</p>
        </div>

        {slot.status !== "empty" && (
          <div className="shrink-0">
            {confirmClear ? (
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleClearSlot()}
                  className="rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-2.5 py-1 text-xs font-medium text-status-err-fg hover:bg-status-err/25 disabled:opacity-50"
                >
                  Confirmar
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setConfirmClear(false)}
                  className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs text-ink-secondary hover:text-ink-primary"
                >
                  Cancelar
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirmClear(true)}
                title={`Limpar ${slot.label}`}
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-status-err/40 hover:text-status-err-fg disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Limpar</span>
              </button>
            )}
          </div>
        )}
      </div>

      {/* Estado atual do slot */}
      <div className="mt-4 rounded-[var(--radius-control)] border border-hairline bg-surface-2/60 p-3.5">
        {slot.status === "empty" ? (
          <p className="text-xs text-ink-muted">
            Nenhum currículo carregado neste slot. Envie um arquivo, cole o texto ou{" "}
            {slot.can_translate_from_other
              ? `gere uma tradução automática a partir de ${otherLabel}.`
              : `preencha primeiro ${otherLabel} para habilitar tradução direta.`}
          </p>
        ) : (
          <div className="space-y-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                <span className="truncate font-medium text-ink-primary">
                  {slot.title || slot.label}
                </span>
                {slot.source_filename && (
                  <span className="truncate font-mono text-[0.6875rem] text-ink-muted">
                    ({slot.source_filename})
                  </span>
                )}
              </div>
              <span className="font-mono text-[0.6875rem] text-ink-muted">
                Atualizado: {formatDateTime(slot.updated_at)}
              </span>
            </div>

            {slot.structured_summary && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.75rem] text-ink-secondary">
                {slot.structured_summary.name && (
                  <span className="font-medium text-ink-primary">
                    {slot.structured_summary.name}
                  </span>
                )}
                {slot.structured_summary.headline && (
                  <span className="truncate">{slot.structured_summary.headline}</span>
                )}
                <span className="font-mono text-[0.6875rem] text-ink-muted">
                  {slot.structured_summary.experience_count} exp ·{" "}
                  {slot.structured_summary.education_count} form ·{" "}
                  {slot.structured_summary.projects_count} proj ·{" "}
                  {slot.structured_summary.skills_count} skills
                  {typeof slot.structured_summary.languages_count === "number" &&
                  slot.structured_summary.languages_count > 0
                    ? ` · ${slot.structured_summary.languages_count} idiom`
                    : ""}
                  {typeof slot.structured_summary.certifications_count === "number" &&
                  slot.structured_summary.certifications_count > 0
                    ? ` · ${slot.structured_summary.certifications_count} cert`
                    : ""}
                </span>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <span className="font-mono text-[0.6875rem] text-ink-muted">
                Texto fonte:{" "}
                {slot.has_raw_text
                  ? `${slot.raw_text_length.toLocaleString("pt-BR")} caracteres`
                  : "somente dados estruturados"}
              </span>

              <div className="flex flex-wrap items-center gap-1.5">
                {slot.has_raw_text && (
                  <button
                    type="button"
                    onClick={() => void handleToggleRawPreview()}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
                  >
                    {showRawPreview ? (
                      <>
                        <EyeOff className="h-3 w-3" />
                        <span>Ocultar texto bruto</span>
                      </>
                    ) : (
                      <>
                        <Eye className="h-3 w-3" />
                        <span>Ver texto bruto</span>
                      </>
                    )}
                  </button>
                )}

                {slot.has_structured_data && (
                  <button
                    type="button"
                    disabled={openingEditor}
                    onClick={() => void onOpenEditor(slot.slot)}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle/40 px-2.5 py-0.5 text-[0.6875rem] font-medium text-accent transition-colors hover:bg-accent-subtle disabled:opacity-50"
                  >
                    {openingEditor ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <LayoutPanelLeft className="h-3 w-3" />
                    )}
                    <span>
                      {slot.status === "needs_review"
                        ? "Revisar Template"
                        : "Editar Template & PDF"}
                    </span>
                  </button>
                )}

                {slot.has_structured_data && (
                  <button
                    type="button"
                    onClick={() => void handleToggleStructuredPreview()}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
                  >
                    <Braces className="h-3 w-3" />
                    <span>
                      {showStructuredPreview
                        ? "Ocultar ResumeData"
                        : "Ver ResumeData"}
                    </span>
                  </button>
                )}

                {(slot.status === "ready" || slot.status === "needs_review") &&
                  slot.has_raw_text && (
                    <button
                      type="button"
                      onClick={() => setShowReextractPanel((prev) => !prev)}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
                    >
                      <Wand2 className="h-3 w-3" />
                      <span>
                        {showReextractPanel
                          ? "Fechar re-extração"
                          : "Re-extrair via LLM"}
                      </span>
                    </button>
                  )}
              </div>
            </div>

            {showRawPreview && (
              <div className="mt-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5">
                {loadingRaw ? (
                  <div className="flex items-center gap-2 text-xs text-ink-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Carregando texto extraído...</span>
                  </div>
                ) : (
                  <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words font-mono text-[0.6875rem] leading-relaxed text-ink-secondary">
                    {fullRawText ?? slot.raw_text_preview}
                  </pre>
                )}
              </div>
            )}

            {showStructuredPreview && (
              <div className="mt-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5">
                {loadingStructured ? (
                  <div className="flex items-center gap-2 text-xs text-ink-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Carregando ResumeData estruturado...</span>
                  </div>
                ) : fullStructuredData ? (
                  <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words font-mono text-[0.6875rem] leading-relaxed text-ink-secondary">
                    {JSON.stringify(fullStructuredData, null, 2)}
                  </pre>
                ) : (
                  <p className="text-xs text-ink-muted">
                    Nenhum dado estruturado disponível para este slot.
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Painel Fluxo 3: Aguardando revisão do template antes de liberar para build-cv */}
      {slot.status === "needs_review" && (
        <div
          aria-label={`Revisão pendente para ${slot.label}`}
          className="mt-4 space-y-2.5 rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/10 p-3.5"
        >
          <div className="flex items-start gap-2">
            <LayoutPanelLeft className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
            <div className="space-y-0.5">
              <p className="text-xs font-semibold text-ink-primary">
                Passo 3 — Adaptação ao Template & Revisão Pendente
              </p>
              <p className="text-[0.75rem] text-ink-secondary">
                Revise o currículo no template <code className="font-mono">swiss-single</code>,
                reordene seções/blocos por arraste e confira o preview PDF antes de marcar
                como <strong>Pronto</strong> para o <code className="font-mono">build-cv</code>.
              </p>
            </div>
          </div>
          <div className="flex justify-end">
            <button
              type="button"
              disabled={openingEditor}
              onClick={() => void onOpenEditor(slot.slot)}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {openingEditor ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <LayoutPanelLeft className="h-3.5 w-3.5" />
              )}
              <span>Revisar Template & Marcar como Pronto</span>
            </button>
          </div>
        </div>
      )}

      {/* Painel Fluxo 2: Extração Estruturada via LLM (com escolha/sugestão de modelo) */}
      {slot.has_raw_text && (slot.status === "raw_only" || showReextractPanel) && (
        <div
          aria-label={`Extração estruturada para ${slot.label}`}
          className="mt-4 space-y-3 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle/20 p-3.5"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2">
              <Wand2 className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
              <div>
                <p className="text-xs font-semibold text-ink-primary">
                  {slot.status === "raw_only"
                    ? "Passo 2 — Extração Estruturada via LLM (ResumeData)"
                    : `Re-extrair ${slot.label} a partir do texto fonte`}
                </p>
                <p className="mt-0.5 text-[0.75rem] text-ink-secondary">
                  Converte o texto carregado em contato, headline, resumo, experiências,
                  formação, projetos, skills, idiomas e certificações.
                </p>
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <label
              htmlFor={`extract-model-select-${slot.slot}`}
              className="block text-[0.75rem] font-medium text-ink-secondary"
            >
              Modelo OpenRouter para extração
            </label>
            <select
              id={`extract-model-select-${slot.slot}`}
              value={selectedExtractionPreset}
              disabled={busy}
              onChange={(e) => setSelectedExtractionPreset(e.target.value)}
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none disabled:opacity-50"
            >
              {recommendedExtractionModels.map((preset) => {
                const costLabel = formatEstimatedCost(preset.estimated_cost_usd);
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
            </select>

            {activePreset && (
              <div className="rounded-[var(--radius-control)] border border-hairline bg-surface-1/80 px-3 py-2 text-[0.75rem]">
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

            {selectedExtractionPreset === CUSTOM_MODEL_OPTION && (
              <div>
                <label
                  htmlFor={`extract-model-custom-${slot.slot}`}
                  className="block text-[0.75rem] font-medium text-ink-secondary"
                >
                  ID do modelo OpenRouter personalizado
                </label>
                <input
                  id={`extract-model-custom-${slot.slot}`}
                  type="text"
                  value={customExtractionModel}
                  disabled={busy}
                  onChange={(e) => setCustomExtractionModel(e.target.value)}
                  placeholder="Ex.: google/gemini-2.5-pro ou anthropic/claude-sonnet-4.5"
                  className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            )}
          </div>

          <div className="flex items-start gap-2 text-[0.75rem] text-ink-muted">
            <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok" />
            <span>
              Política estrita anti-alucinação ativa: preserva datas literais, empresas,
              instituições, contatos e tecnologias exatamente como no documento fonte.
            </span>
          </div>

          {slot.status === "ready" && (
            <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-2.5 py-2 text-[0.75rem] text-status-warn">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>
                Re-extrair substituirá os dados estruturados atuais de {slot.label} usando o
                texto fonte salvo.
              </span>
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleExtractStructured()}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {extracting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Wand2 className="h-3.5 w-3.5" />
              )}
              <span>
                {extracting
                  ? "Extraindo ResumeData com IA..."
                  : slot.status === "ready"
                    ? "Re-extrair currículo (LLM)"
                    : "Extrair currículo estruturado (LLM)"}
              </span>
            </button>
          </div>
        </div>
      )}

      {/* Seletor de modo de entrada (Fluxo 1) */}
      <div className="mt-4">
        <div
          role="tablist"
          aria-label={`Modo de entrada para ${slot.label}`}
          className="grid grid-cols-3 gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "upload"}
            onClick={() => {
              setMode("upload");
              setFeedback(null);
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-xs font-medium transition-colors ${
              mode === "upload"
                ? "bg-surface-1 text-ink-primary shadow-xs"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <FileUp className="h-3.5 w-3.5" />
            <span>Upload</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={mode === "paste"}
            onClick={() => {
              setMode("paste");
              setFeedback(null);
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-xs font-medium transition-colors ${
              mode === "paste"
                ? "bg-surface-1 text-ink-primary shadow-xs"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <ClipboardPaste className="h-3.5 w-3.5" />
            <span>Colar texto</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={mode === "translate"}
            disabled={!slot.can_translate_from_other}
            title={
              slot.can_translate_from_other
                ? `Gerar ${slot.label} traduzindo ${otherLabel}`
                : `Disponível quando ${otherLabel} estiver estruturado e pronto`
            }
            onClick={() => {
              setMode("translate");
              setFeedback(null);
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
              mode === "translate"
                ? "bg-surface-1 text-ink-primary shadow-xs"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Languages className="h-3.5 w-3.5" />
            <span>Traduzir</span>
          </button>
        </div>

        {/* Painel 1: Upload */}
        {mode === "upload" && (
          <div className="mt-3 space-y-3">
            <div>
              <label
                htmlFor={`title-upload-${slot.slot}`}
                className="block text-[0.75rem] font-medium text-ink-secondary"
              >
                Título do slot (opcional)
              </label>
              <input
                id={`title-upload-${slot.slot}`}
                type="text"
                value={titleInput}
                onChange={(e) => setTitleInput(e.target.value)}
                placeholder={`Ex.: ${slot.label} — Backend`}
                className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                const dropped = e.dataTransfer.files?.[0];
                if (dropped) {
                  void handleFileUpload(dropped);
                }
              }}
              className={`flex flex-col items-center justify-center rounded-[var(--radius-control)] border border-dashed px-4 py-6 text-center transition-colors ${
                dragging
                  ? "border-accent bg-accent-subtle/40"
                  : "border-hairline-strong bg-canvas/60 hover:border-accent/50"
              }`}
            >
              <input
                ref={fileInputRef}
                id={`file-input-${slot.slot}`}
                type="file"
                accept={limits.allowed_extensions.join(",")}
                disabled={busy}
                onChange={(e) => {
                  const chosen = e.target.files?.[0];
                  if (chosen) {
                    void handleFileUpload(chosen);
                  }
                }}
                className="sr-only"
              />
              {busy ? (
                <Loader2 className="h-6 w-6 animate-spin text-accent" />
              ) : (
                <FileUp className="h-6 w-6 text-ink-muted" />
              )}
              <p className="mt-2 text-xs font-medium text-ink-primary">
                Arraste um arquivo ou selecione do computador
              </p>
              <p className="mt-0.5 text-[0.6875rem] text-ink-muted">
                Aceitos: {limits.allowed_extensions.join(", ")} · máx.{" "}
                {formatBytes(limits.max_upload_bytes)}
              </p>
              <label
                htmlFor={`file-input-${slot.slot}`}
                className="mt-3 inline-flex cursor-pointer items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3"
              >
                <span>Selecionar arquivo</span>
              </label>
            </div>
          </div>
        )}

        {/* Painel 2: Colar texto */}
        {mode === "paste" && (
          <div className="mt-3 space-y-3">
            <div>
              <label
                htmlFor={`title-paste-${slot.slot}`}
                className="block text-[0.75rem] font-medium text-ink-secondary"
              >
                Título do slot (opcional)
              </label>
              <input
                id={`title-paste-${slot.slot}`}
                type="text"
                value={titleInput}
                onChange={(e) => setTitleInput(e.target.value)}
                placeholder={`Ex.: ${slot.label}`}
                className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div>
              <div className="flex items-center justify-between">
                <label
                  htmlFor={`paste-text-${slot.slot}`}
                  className="text-[0.75rem] font-medium text-ink-secondary"
                >
                  Conteúdo em Markdown ou texto livre
                </label>
                <span className="font-mono text-[0.6875rem] text-ink-muted">
                  {pasteText.trim().length.toLocaleString("pt-BR")} /{" "}
                  {limits.max_text_chars.toLocaleString("pt-BR")} chars
                </span>
              </div>
              <textarea
                id={`paste-text-${slot.slot}`}
                rows={7}
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                placeholder={
                  slot.slot === "pt"
                    ? "Cole aqui seu currículo completo em Português (experiências, datas, formação, projetos e habilidades)..."
                    : "Paste your full English resume here (experience, dates, education, projects, and skills)..."
                }
                className="mt-1 w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2 font-mono text-xs leading-relaxed text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div className="flex justify-end">
              <button
                type="button"
                disabled={busy || pasteText.trim().length === 0}
                onClick={() => void handlePasteSubmit()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <ClipboardPaste className="h-3.5 w-3.5" />
                )}
                <span>Salvar texto no slot</span>
              </button>
            </div>
          </div>
        )}

        {/* Painel 3: Traduzir do outro slot */}
        {mode === "translate" && (
          <div className="mt-3 space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas/60 p-3.5">
            <div className="flex items-start gap-2.5">
              <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
              <div className="space-y-1 text-xs">
                <p className="font-medium text-ink-primary">
                  Gerar {slot.label} a partir de {otherLabel}
                </p>
                <p className="text-ink-secondary">
                  Traduz títulos, resumo e bullets mantendo estrutura, empresas,
                  instituições, contatos, datas numéricas e nomes de tecnologias intactos.
                </p>
              </div>
            </div>

            {slot.status === "ready" && (
              <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-2.5 py-2 text-[0.75rem] text-status-warn">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Este slot já possui um currículo pronto. Gerar a tradução substituirá o
                  conteúdo atual de {slot.label}.
                </span>
              </div>
            )}

            <div>
              <label
                htmlFor={`translate-model-${slot.slot}`}
                className="block text-[0.75rem] font-medium text-ink-secondary"
              >
                Modelo OpenRouter (opcional)
              </label>
              <input
                id={`translate-model-${slot.slot}`}
                type="text"
                list={`recommended-models-list-${slot.slot}`}
                value={translateModel}
                onChange={(e) => setTranslateModel(e.target.value)}
                placeholder={`Padrão: ${defaultTranslationModel}`}
                className="mt-1 w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
              <datalist id={`recommended-models-list-${slot.slot}`}>
                {recommendedExtractionModels.map((preset) => (
                  <option key={preset.id} value={preset.model}>
                    {preset.label}
                  </option>
                ))}
              </datalist>
            </div>

            <div className="flex justify-end">
              <button
                type="button"
                disabled={busy || !slot.can_translate_from_other}
                onClick={() => void handleTranslate()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Languages className="h-3.5 w-3.5" />
                )}
                <span>
                  {busy
                    ? "Traduzindo com IA..."
                    : `Gerar versão traduzida (${slot.slot.toUpperCase()})`}
                </span>
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Feedback & warnings */}
      {feedback && (
        <div
          role={feedback.kind === "error" ? "alert" : "status"}
          className={`mt-3 rounded-[var(--radius-control)] border px-3 py-2 text-xs ${
            feedback.kind === "ok"
              ? "border-status-ok/35 bg-status-ok/10 text-status-ok"
              : "border-status-err/35 bg-status-err/10 text-status-err-fg"
          }`}
        >
          <div className="flex items-start gap-2">
            {feedback.kind === "ok" ? (
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            ) : (
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            )}
            <div className="min-w-0 space-y-1">
              <p className="font-medium">{feedback.text}</p>
              {feedback.groundingNote && (
                <p className="text-[0.75rem] text-ink-secondary">
                  {feedback.groundingNote}
                </p>
              )}
              {feedback.warnings && feedback.warnings.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-[0.75rem] text-status-warn">
                  {feedback.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

export function MasterResumesPage() {
  const [slots, setSlots] = useState<MasterResumeSlot[]>([]);
  const [readyCount, setReadyCount] = useState(0);
  const [needsReviewCount, setNeedsReviewCount] = useState(0);
  const [limits, setLimits] = useState<MasterResumesLimits>(DEFAULT_LIMITS);
  const [defaultModel, setDefaultModel] = useState("google/gemini-2.5-flash");
  const [defaultExtractionModel, setDefaultExtractionModel] = useState(
    "google/gemini-2.5-flash",
  );
  const [recommendedExtractionModels, setRecommendedExtractionModels] =
    useState<RecommendedModelPreset[]>(DEFAULT_EXTRACTION_MODELS);
  const [templatePresets, setTemplatePresets] = useState<TemplatePreset[]>(
    FALLBACK_TEMPLATE_PRESETS,
  );
  const [defaultTemplateSettings, setDefaultTemplateSettings] =
    useState<ResumeTemplateSettings>(FALLBACK_DEFAULT_TEMPLATE_SETTINGS);
  const [activeEditorSlot, setActiveEditorSlot] =
    useState<MasterResumeSlot | null>(null);
  const [openingEditorSlotId, setOpeningEditorSlotId] =
    useState<MasterResumeSlotId | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadSlots = useCallback(async () => {
    setError(null);
    try {
      const data = await api.listMasterResumes();
      setSlots(data.slots);
      setReadyCount(data.ready_count);
      setNeedsReviewCount(data.needs_review_count ?? 0);
      setLimits(data.limits);
      setDefaultModel(data.default_translation_model);
      if (data.default_extraction_model) {
        setDefaultExtractionModel(data.default_extraction_model);
      }
      if (
        Array.isArray(data.recommended_extraction_models) &&
        data.recommended_extraction_models.length > 0
      ) {
        setRecommendedExtractionModels(data.recommended_extraction_models);
      }
      if (Array.isArray(data.template_presets) && data.template_presets.length > 0) {
        setTemplatePresets(data.template_presets);
      }
      if (data.default_template_settings) {
        setDefaultTemplateSettings(data.default_template_settings);
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível carregar os slots de Currículos Master.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSlots();
  }, [loadSlots]);

  const handleOpenEditor = useCallback(async (slotId: MasterResumeSlotId) => {
    setOpeningEditorSlotId(slotId);
    setError(null);
    try {
      const detail = await api.getMasterResume(slotId);
      setActiveEditorSlot(detail);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível abrir o editor do currículo Master.",
      );
    } finally {
      setOpeningEditorSlotId(null);
    }
  }, []);

  if (activeEditorSlot) {
    return (
      <MasterResumeEditor
        key={`${activeEditorSlot.slot}-${activeEditorSlot.updated_at ?? "draft"}`}
        slot={activeEditorSlot}
        templatePresets={templatePresets}
        defaultTemplateSettings={defaultTemplateSettings}
        onClose={() => {
          setActiveEditorSlot(null);
          void loadSlots();
        }}
        onSaved={async (updated) => {
          setActiveEditorSlot(updated);
          await loadSlots();
        }}
      />
    );
  }

  return (
    <div className="h-full overflow-y-auto px-6 py-5">
      <div className="mx-auto max-w-6xl space-y-5">
        {/* Resumo superior */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-hairline bg-surface-1 px-5 py-3.5">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs font-semibold text-ink-primary">
                {readyCount}/2 slots prontos
              </span>
              {needsReviewCount > 0 && (
                <>
                  <span className="text-ink-muted">·</span>
                  <span className="font-mono text-xs font-medium text-status-warn">
                    {needsReviewCount} aguardando revisão
                  </span>
                </>
              )}
              <span className="text-ink-muted">·</span>
              <span className="text-xs text-ink-secondary">
                Roteamento automático por idioma da vaga (<code className="font-mono">build-cv</code>)
              </span>
            </div>
            <p className="mt-0.5 text-xs text-ink-muted">
              Carregue seus currículos base em Português e Inglês, extraia com IA e revise
              o template <code className="font-mono">swiss-single</code> lado a lado com
              o preview PDF antes de marcar como Pronto.
            </p>
          </div>

          <button
            type="button"
            disabled={loading}
            onClick={() => void loadSlots()}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/50 hover:text-ink-primary disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>Atualizar</span>
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 px-4 py-3 text-xs text-status-err-fg"
          >
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading && slots.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-16 text-xs text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            <span>Carregando slots de Master CVs...</span>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
            {slots.map((slot) => (
              <MasterSlotCard
                key={slot.slot}
                slot={slot}
                limits={limits}
                defaultTranslationModel={defaultModel}
                defaultExtractionModel={defaultExtractionModel}
                recommendedExtractionModels={recommendedExtractionModels}
                openingEditor={openingEditorSlotId === slot.slot}
                onOpenEditor={handleOpenEditor}
                onRefreshAll={loadSlots}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
