import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ClipboardPaste,
  Download,
  FileText,
  FileUp,
  FolderOpen,
  Languages,
  LayoutPanelLeft,
  Loader2,
  Pencil,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
  FALLBACK_TEMPLATE_PRESETS,
  MasterResumeEditor,
} from "../components/MasterResumeEditor";
import { PdfViewer } from "../components/PdfViewer";
import { Select } from "../components/Select";
import { ApiError, api } from "../lib/api";
import {
  isTauri,
  renderResumePdfTypst,
  revealInFileManager,
  savePdfFile,
} from "../lib/tauri";
import type {
  MasterResumeExtractResponse,
  MasterResumeIngestResponse,
  MasterResumeSlot,
  MasterResumeSlotId,
  MasterResumeTranslateResponse,
  MasterResumesLimits,
  RecommendedModelPreset,
  ResumeDataModel,
  ResumeTemplateSettings,
  TemplatePreset,
} from "../lib/types";

type SlotInputMode = "upload" | "paste" | "translate";

const CUSTOM_MODEL_OPTION = "__custom__";
const DEFAULT_TRANSLATION_OPTION = "__default__";

interface SlotFeedback {
  kind: "ok" | "error";
  text: string;
  warnings?: string[];
  groundingNote?: string;
  savedPath?: string | null;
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
  otherSlotHasData: boolean;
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
  otherSlotHasData,
  limits,
  defaultTranslationModel,
  defaultExtractionModel,
  recommendedExtractionModels,
  openingEditor,
  onOpenEditor,
  onRefreshAll,
}: MasterSlotCardProps) {
  const [mode, setMode] = useState<SlotInputMode>("upload");
  const [pasteText, setPasteText] = useState("");
  const [selectedTranslatePreset, setSelectedTranslatePreset] = useState<string>(
    DEFAULT_TRANSLATION_OPTION,
  );
  const [customTranslateModel, setCustomTranslateModel] = useState("");
  const [selectedExtractionPreset, setSelectedExtractionPreset] = useState<string>(
    defaultExtractionModel,
  );
  const [customExtractionModel, setCustomExtractionModel] = useState("");
  const [showReextractModal, setShowReextractModal] = useState(false);
  const [reextractModalError, setReextractModalError] = useState<string | null>(null);
  const [showInputPanel, setShowInputPanel] = useState(!slot.has_structured_data);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(slot.title ?? slot.label);
  const [savingTitle, setSavingTitle] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [feedback, setFeedback] = useState<SlotFeedback | null>(null);
  const [showClearModal, setShowClearModal] = useState(false);
  const [inlinePdfBytes, setInlinePdfBytes] = useState<Uint8Array | null>(null);
  const [inlinePdfLoading, setInlinePdfLoading] = useState(false);
  const [inlinePdfFallbackUrl, setInlinePdfFallbackUrl] = useState<string | null>(() => {
    if (!slot.has_structured_data || isTauri()) return null;
    if (typeof api?.getMasterResumePdfUrl !== "function") return null;
    return api.getMasterResumePdfUrl(
      slot.slot,
      slot.content_hash || slot.updated_at || undefined,
    );
  });

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const slotNumber = slot.slot === "pt" ? "Slot 1" : "Slot 2";
  const otherLabel = slot.other_slot === "pt" ? "Master PT-BR" : "Master EN";
  const pill = statusPillMeta(slot.status);

  // Quando este slot já está estruturado, traduzir gera a versão no OUTRO idioma (ex.: PT-BR -> EN).
  // Quando este slot está vazio/bruto, traduzir importa a partir do outro slot pronto.
  const isOutgoingTranslate = slot.has_structured_data;
  const translateTargetSlot: MasterResumeSlotId = isOutgoingTranslate
    ? slot.other_slot
    : slot.slot;
  const translateSourceLabel = isOutgoingTranslate ? slot.label : otherLabel;
  const translateTargetLabel = isOutgoingTranslate ? otherLabel : slot.label;
  const translateTargetLangName =
    translateTargetSlot === "en" ? "Inglês (EN)" : "Português (PT-BR)";
  const canTranslate = isOutgoingTranslate || slot.can_translate_from_other;
  const translateWillOverwrite = isOutgoingTranslate
    ? otherSlotHasData
    : slot.status === "ready";

  const activePreset = recommendedExtractionModels.find(
    (item) => item.model === selectedExtractionPreset,
  );
  const effectiveExtractionModel =
    selectedExtractionPreset === CUSTOM_MODEL_OPTION
      ? customExtractionModel.trim()
      : selectedExtractionPreset;

  const effectiveTranslateModel =
    selectedTranslatePreset === DEFAULT_TRANSLATION_OPTION
      ? ""
      : selectedTranslatePreset === CUSTOM_MODEL_OPTION
        ? customTranslateModel.trim()
        : selectedTranslatePreset;

  useEffect(() => {
    setTitleDraft(slot.title ?? slot.label);
    setEditingTitle(false);
  }, [slot.title, slot.label, slot.updated_at, slot.content_hash]);

  useEffect(() => {
    if (!slot.has_structured_data) {
      setShowInputPanel(true);
    }
  }, [slot.has_structured_data]);

  useEffect(() => {
    if (!showReextractModal && !showClearModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        setShowReextractModal(false);
        setShowClearModal(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showReextractModal, showClearModal, busy]);

  // Renderiza o PDF do Master CV diretamente ao abrir a tela (Typst Rust no Tauri ou URL do backend)
  useEffect(() => {
    if (!slot.has_structured_data) {
      setInlinePdfBytes(null);
      setInlinePdfFallbackUrl(null);
      setInlinePdfLoading(false);
      return;
    }

    let cancelled = false;
    const cacheKey = slot.content_hash || slot.updated_at || Date.now();
    const backendUrl =
      typeof api?.getMasterResumePdfUrl === "function"
        ? api.getMasterResumePdfUrl(slot.slot, cacheKey)
        : null;

    if (!isTauri()) {
      setInlinePdfBytes(null);
      setInlinePdfFallbackUrl(backendUrl);
      setInlinePdfLoading(false);
      return;
    }

    setInlinePdfLoading(true);
    setInlinePdfFallbackUrl(null);

    (async () => {
      try {
        const detail = await api.getMasterResume(slot.slot);
        if (cancelled) return;
        const structured = detail.structured_data as unknown as ResumeDataModel | null;
        if (structured && typeof structured === "object") {
          const bytes = await renderResumePdfTypst({
            resumeData: structured,
            templateSettings:
              (detail.template_settings as ResumeTemplateSettings | undefined) ??
              undefined,
            lang: slot.slot,
          });
          if (!cancelled && bytes && bytes.byteLength > 0) {
            setInlinePdfBytes(bytes);
            setInlinePdfLoading(false);
            return;
          }
        }
      } catch {
        // Fallback transparente para a URL de PDF do backend
      }
      if (!cancelled) {
        setInlinePdfBytes(null);
        setInlinePdfFallbackUrl(backendUrl);
        setInlinePdfLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [slot.slot, slot.has_structured_data, slot.updated_at, slot.content_hash]);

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
          { title: slot.title?.trim() || undefined },
        );
        const pagesNote =
          res.ingestion.page_count !== null
            ? ` · ${res.ingestion.page_count} pág.`
            : "";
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
    [limits, onRefreshAll, slot.slot, slot.title],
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
        title: slot.title?.trim() || undefined,
      });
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
  }, [limits.min_text_chars, onRefreshAll, pasteText, slot.label, slot.slot, slot.title]);

  const handleTranslate = useCallback(async () => {
    setFeedback(null);
    if (
      selectedTranslatePreset === CUSTOM_MODEL_OPTION &&
      !customTranslateModel.trim()
    ) {
      setFeedback({
        kind: "error",
        text: "Informe o identificador do modelo OpenRouter personalizado antes de traduzir.",
      });
      return;
    }

    setBusy(true);
    try {
      const res: MasterResumeTranslateResponse =
        await api.translateMasterResume(translateTargetSlot, {
          model: effectiveTranslateModel || undefined,
        });
      setFeedback({
        kind: "ok",
        text: `${translateTargetLabel} gerado a partir de ${translateSourceLabel} com ${res.translation.model}.`,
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
  }, [
    customTranslateModel,
    effectiveTranslateModel,
    onRefreshAll,
    selectedTranslatePreset,
    translateSourceLabel,
    translateTargetLabel,
    translateTargetSlot,
  ]);

  const handleSaveInlineTitle = useCallback(async () => {
    const trimmed = titleDraft.trim();
    if (!trimmed) {
      setTitleDraft(slot.title ?? slot.label);
      setEditingTitle(false);
      return;
    }
    if (trimmed === (slot.title ?? slot.label)) {
      setEditingTitle(false);
      return;
    }
    setSavingTitle(true);
    setFeedback(null);
    try {
      await api.updateMasterResume(slot.slot, { title: trimmed });
      setEditingTitle(false);
      await onRefreshAll();
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Não foi possível atualizar o título do currículo.",
      });
    } finally {
      setSavingTitle(false);
    }
  }, [onRefreshAll, slot.label, slot.slot, slot.title, titleDraft]);

  const handleExtractStructured = useCallback(async () => {
    setFeedback(null);
    setReextractModalError(null);
    if (
      selectedExtractionPreset === CUSTOM_MODEL_OPTION &&
      !customExtractionModel.trim()
    ) {
      const msg =
        "Informe o identificador do modelo OpenRouter personalizado antes de extrair.";
      if (showReextractModal) {
        setReextractModalError(msg);
      } else {
        setFeedback({ kind: "error", text: msg });
      }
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
      setShowReextractModal(false);
      setReextractModalError(null);
      await onRefreshAll();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Falha ao extrair currículo estruturado via LLM.";
      if (showReextractModal) {
        setReextractModalError(msg);
      } else {
        setFeedback({ kind: "error", text: msg });
      }
    } finally {
      setBusy(false);
      setExtracting(false);
    }
  }, [
    customExtractionModel,
    effectiveExtractionModel,
    onRefreshAll,
    selectedExtractionPreset,
    showReextractModal,
    slot.label,
    slot.slot,
  ]);

  const handleClearSlot = useCallback(async () => {
    setFeedback(null);
    setBusy(true);
    try {
      await api.deleteMasterResume(slot.slot);
      setShowClearModal(false);
      setShowReextractModal(false);
      setInlinePdfBytes(null);
      setInlinePdfFallbackUrl(null);
      setFeedback({
        kind: "ok",
        text: `${slot.label} removido.`,
      });
      await onRefreshAll();
    } catch (err) {
      setShowClearModal(false);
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

  const handleDownloadInlinePdf = useCallback(async () => {
    setFeedback(null);
    setDownloadingPdf(true);
    try {
      let bytes = inlinePdfBytes;
      if (!bytes && inlinePdfFallbackUrl) {
        const res = await fetch(inlinePdfFallbackUrl, { cache: "no-store" });
        if (!res.ok) {
          throw new Error(`Falha ao baixar o PDF (HTTP ${res.status}).`);
        }
        bytes = new Uint8Array(await res.arrayBuffer());
      }
      if (!bytes || bytes.byteLength === 0) {
        throw new Error("PDF ainda não disponível para download.");
      }
      const baseName = slot.title?.trim() || `master_${slot.slot}`;
      const result = await savePdfFile(bytes, baseName);
      setFeedback({
        kind: "ok",
        text: result.savedPath
          ? `PDF salvo em ${result.savedPath}`
          : `Download iniciado: ${result.filename}`,
        savedPath: result.savedPath,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof Error
            ? err.message
            : "Não foi possível baixar o arquivo PDF.",
      });
    } finally {
      setDownloadingPdf(false);
    }
  }, [inlinePdfBytes, inlinePdfFallbackUrl, slot.slot, slot.title]);

  return (
    <section
      aria-label={slot.label}
      data-slot={slot.slot}
      className="flex flex-col rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-5"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-4">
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
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {slot.has_structured_data && (
              <button
                type="button"
                disabled={openingEditor}
                onClick={() => void onOpenEditor(slot.slot)}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle/50 px-3 py-1.5 text-xs font-medium text-accent transition-colors hover:bg-accent-subtle disabled:opacity-50"
              >
                {openingEditor ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <LayoutPanelLeft className="h-3.5 w-3.5" />
                )}
                <span>
                  {slot.status === "needs_review" ? "Revisar" : "Editar"}
                </span>
              </button>
            )}

            {(slot.status === "ready" || slot.status === "needs_review") &&
              slot.has_raw_text && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setReextractModalError(null);
                    setShowReextractModal(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary disabled:opacity-50"
                >
                  <Wand2 className="h-3.5 w-3.5" />
                  <span>Re-extrair</span>
                </button>
              )}

            <button
              type="button"
              disabled={busy}
              onClick={() => setShowClearModal(true)}
              title={`Limpar ${slot.label}`}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs text-ink-secondary transition-colors hover:border-status-err/40 hover:text-status-err-fg disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Limpar</span>
            </button>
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
          <div className="space-y-1.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                {editingTitle ? (
                  <div className="flex min-w-0 flex-1 items-center gap-1.5">
                    <input
                      type="text"
                      aria-label={`Editar título de ${slot.label}`}
                      value={titleDraft}
                      disabled={savingTitle}
                      autoFocus
                      onChange={(e) => setTitleDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          void handleSaveInlineTitle();
                        } else if (e.key === "Escape") {
                          setTitleDraft(slot.title ?? slot.label);
                          setEditingTitle(false);
                        }
                      }}
                      className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-accent bg-canvas px-2 py-0.5 text-xs font-medium text-ink-primary focus:outline-none"
                    />
                    <button
                      type="button"
                      aria-label="Salvar título"
                      disabled={savingTitle}
                      onClick={() => void handleSaveInlineTitle()}
                      className="rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle/40 p-1 text-accent hover:bg-accent-subtle disabled:opacity-50"
                    >
                      {savingTitle ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Check className="h-3 w-3" />
                      )}
                    </button>
                    <button
                      type="button"
                      aria-label="Cancelar edição do título"
                      disabled={savingTitle}
                      onClick={() => {
                        setTitleDraft(slot.title ?? slot.label);
                        setEditingTitle(false);
                      }}
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-1 text-ink-muted hover:text-ink-primary"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ) : (
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate font-medium text-ink-primary">
                      {slot.title || slot.label}
                    </span>
                    <button
                      type="button"
                      aria-label={`Renomear ${slot.label}`}
                      title="Renomear currículo"
                      onClick={() => {
                        setTitleDraft(slot.title ?? slot.label);
                        setEditingTitle(true);
                      }}
                      className="shrink-0 rounded p-1 text-ink-muted transition-colors hover:bg-surface-3 hover:text-ink-primary"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                  </div>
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
          </div>
        )}
      </div>

      {/* Feedback & warnings (exibido perto do topo para download/edição imediata) */}
      {feedback && (
        <div
          role={feedback.kind === "error" ? "alert" : "status"}
          className={`mt-3 rounded-[var(--radius-control)] border px-3 py-2 text-xs ${
            feedback.kind === "ok"
              ? "border-status-ok/35 bg-status-ok/10 text-status-ok"
              : "border-status-err/35 bg-status-err/10 text-status-err-fg"
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex min-w-0 items-start gap-2">
              {feedback.kind === "ok" ? (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              ) : (
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              )}
              <div className="min-w-0 space-y-1">
                <p className="break-all font-medium">{feedback.text}</p>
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
            {feedback.savedPath && (
              <button
                type="button"
                onClick={() => void revealInFileManager(feedback.savedPath!)}
                className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-status-ok/35 bg-surface-1 px-2.5 py-1 text-[0.6875rem] font-medium text-ink-primary hover:border-status-ok/60"
              >
                <FolderOpen className="h-3 w-3" />
                <span>Mostrar na pasta</span>
              </button>
            )}
          </div>
        </div>
      )}

      {/* Preview PDF inline direto no card do Master CV */}
      {slot.has_structured_data && (
        <div
          aria-label={`Preview PDF de ${slot.label}`}
          className="mt-4 overflow-hidden rounded-[var(--radius-control)] border border-hairline bg-surface-2/40"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-3 py-2">
            <div className="flex items-center gap-2">
              <FileText className="h-3.5 w-3.5 text-accent" />
              <span className="text-xs font-medium text-ink-primary">
                Preview do Currículo (PDF)
              </span>
            </div>

            <div className="flex items-center gap-1.5">
              {(inlinePdfBytes || inlinePdfFallbackUrl) && (
                <button
                  type="button"
                  disabled={downloadingPdf}
                  onClick={() => void handleDownloadInlinePdf()}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary disabled:opacity-50"
                >
                  {downloadingPdf ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Download className="h-3 w-3" />
                  )}
                  <span>Baixar PDF</span>
                </button>
              )}
            </div>
          </div>

          {inlinePdfLoading && !inlinePdfBytes && !inlinePdfFallbackUrl ? (
            <div className="flex h-[480px] items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              <span>Renderizando PDF...</span>
            </div>
          ) : inlinePdfBytes ? (
            <PdfViewer pdfBytes={inlinePdfBytes} className="h-[480px]" />
          ) : inlinePdfFallbackUrl ? (
            <PdfViewer url={inlinePdfFallbackUrl} className="h-[480px]" />
          ) : null}
        </div>
      )}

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
                Revise o currículo no editor visual, reordene seções/blocos por arraste e
                confira o preview PDF antes de marcar como <strong>Pronto</strong> para o{" "}
                <code className="font-mono">build-cv</code>.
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

      {/* Painel Fluxo 2: Extração Estruturada via LLM (inline apenas quando raw_only) */}
      {slot.has_raw_text && slot.status === "raw_only" && (
        <div
          aria-label={`Extração estruturada para ${slot.label}`}
          className="mt-4 space-y-3 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle/20 p-3.5"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2">
              <Wand2 className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
              <div>
                <p className="text-xs font-semibold text-ink-primary">
                  Passo 2 — Extração Estruturada via LLM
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
            <Select
              id={`extract-model-select-${slot.slot}`}
              aria-label="Modelo OpenRouter para extração"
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
            </Select>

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
                  ? "Extraindo currículo com IA..."
                  : "Extrair currículo estruturado (LLM)"}
              </span>
            </button>
          </div>
        </div>
      )}

      {/* Seletor de modo de entrada (recolhido por padrão quando o slot já possui PDF/dados) */}
      <div className="mt-4">
        {slot.has_structured_data && (
          <button
            type="button"
            aria-expanded={showInputPanel}
            onClick={() => setShowInputPanel((prev) => !prev)}
            className="flex w-full items-center justify-between rounded-[var(--radius-control)] border border-hairline bg-surface-2/60 px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/40 hover:text-ink-primary"
          >
            <span className="inline-flex items-center gap-1.5">
              <FileUp className="h-3.5 w-3.5" />
              <span>Substituir currículo ou traduzir para {translateTargetLangName}</span>
            </span>
            {showInputPanel ? (
              <ChevronUp className="h-3.5 w-3.5" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" />
            )}
          </button>
        )}

        {showInputPanel && (
          <div className={slot.has_structured_data ? "mt-2.5" : ""}>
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
                disabled={!canTranslate}
                title={
                  canTranslate
                    ? `Gerar ${translateTargetLabel} traduzindo ${translateSourceLabel}`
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
                <span>
                  {isOutgoingTranslate
                    ? `Traduzir → ${translateTargetSlot.toUpperCase()}`
                    : "Traduzir"}
                </span>
              </button>
            </div>

            {/* Painel 1: Upload */}
            {mode === "upload" && (
              <div className="mt-3">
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

            {/* Painel 3: Traduzir (PT -> EN dentro do PT; EN -> PT dentro do EN) */}
            {mode === "translate" && (
              <div className="mt-3 space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas/60 p-3.5">
                <div className="flex items-start gap-2.5">
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                  <div className="space-y-1 text-xs">
                    <p className="font-medium text-ink-primary">
                      Gerar {translateTargetLabel} a partir de {translateSourceLabel}
                    </p>
                    <p className="text-ink-secondary">
                      Traduz títulos, resumo e bullets mantendo estrutura, empresas,
                      instituições, contatos, datas numéricas e nomes de tecnologias intactos.
                    </p>
                  </div>
                </div>

                {translateWillOverwrite && (
                  <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-2.5 py-2 text-[0.75rem] text-status-warn">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>
                      {translateTargetLabel} já possui um currículo pronto. Gerar a tradução
                      substituirá o conteúdo atual de {translateTargetLabel}.
                    </span>
                  </div>
                )}

                <div className="space-y-2">
                  <label
                    htmlFor={`translate-model-${slot.slot}`}
                    className="block text-[0.75rem] font-medium text-ink-secondary"
                  >
                    Modelo OpenRouter (opcional)
                  </label>
                  <Select
                    id={`translate-model-${slot.slot}`}
                    aria-label="Modelo OpenRouter (opcional)"
                    value={selectedTranslatePreset}
                    disabled={busy}
                    onChange={(e) => setSelectedTranslatePreset(e.target.value)}
                    className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none disabled:opacity-50"
                  >
                    <option value={DEFAULT_TRANSLATION_OPTION}>
                      Padrão — {defaultTranslationModel}
                    </option>
                    {recommendedExtractionModels.map((preset) => (
                      <option key={preset.id} value={preset.model}>
                        {preset.label} — {preset.model}
                      </option>
                    ))}
                    <option value={CUSTOM_MODEL_OPTION}>
                      Outro modelo OpenRouter (personalizado)...
                    </option>
                  </Select>

                  {selectedTranslatePreset === CUSTOM_MODEL_OPTION && (
                    <input
                      id={`translate-model-custom-${slot.slot}`}
                      type="text"
                      value={customTranslateModel}
                      disabled={busy}
                      onChange={(e) => setCustomTranslateModel(e.target.value)}
                      placeholder={`Ex.: ${defaultTranslationModel}`}
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  )}
                </div>

                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={busy || !canTranslate}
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
                        : `Gerar versão em ${translateTargetLangName}`}
                    </span>
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Popup Modal: Re-extrair currículo via LLM */}
      {showReextractModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-labelledby={`reextract-modal-title-${slot.slot}`}
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) {
              setShowReextractModal(false);
            }
          }}
        >
          <div className="flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
            <div className="flex items-center justify-between border-b border-hairline px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Wand2 className="h-4 w-4 text-accent" />
                <h3
                  id={`reextract-modal-title-${slot.slot}`}
                  className="text-sm font-semibold text-ink-primary"
                >
                  Re-extrair {slot.label}
                </h3>
              </div>
              <button
                type="button"
                disabled={busy}
                aria-label="Fechar popup de re-extração"
                onClick={() => setShowReextractModal(false)}
                className="rounded-[var(--radius-control)] p-1 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3.5 overflow-y-auto px-5 py-4">
              <p className="text-xs leading-relaxed text-ink-secondary">
                Reprocessa o texto fonte salvo em <strong>{slot.label}</strong> usando a
                LLM escolhida para reconstruir contato, headline, resumo, experiências,
                formação, projetos, habilidades, idiomas e certificações.
              </p>

              <div className="space-y-2">
                <label
                  htmlFor={`reextract-modal-select-${slot.slot}`}
                  className="block text-[0.75rem] font-medium text-ink-secondary"
                >
                  Modelo OpenRouter para re-extração
                </label>
                <Select
                  id={`reextract-modal-select-${slot.slot}`}
                  aria-label="Modelo OpenRouter para re-extração"
                  value={selectedExtractionPreset}
                  disabled={busy}
                  onChange={(e) => {
                    setSelectedExtractionPreset(e.target.value);
                    setReextractModalError(null);
                  }}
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
                </Select>

                {activePreset && (
                  <div className="rounded-[var(--radius-control)] border border-hairline bg-surface-2/60 px-3 py-2 text-[0.75rem]">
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
                      htmlFor={`reextract-modal-custom-${slot.slot}`}
                      className="block text-[0.75rem] font-medium text-ink-secondary"
                    >
                      ID do modelo OpenRouter personalizado
                    </label>
                    <input
                      id={`reextract-modal-custom-${slot.slot}`}
                      type="text"
                      value={customExtractionModel}
                      disabled={busy}
                      onChange={(e) => {
                        setCustomExtractionModel(e.target.value);
                        setReextractModalError(null);
                      }}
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

              <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-3 py-2 text-[0.75rem] text-status-warn">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Esta ação substituirá os dados estruturados atuais de{" "}
                  <strong>{slot.label}</strong> usando o texto fonte salvo.
                </span>
              </div>

              {reextractModalError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-xs text-status-err-fg"
                >
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{reextractModalError}</span>
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-hairline bg-surface-2/40 px-5 py-3">
              <button
                type="button"
                disabled={busy}
                onClick={() => setShowReextractModal(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary disabled:opacity-50"
              >
                Cancelar
              </button>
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
                    ? "Extraindo currículo com IA..."
                    : "Re-extrair currículo (LLM)"}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Popup Modal: Confirmar limpeza do slot */}
      {showClearModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          role="dialog"
          aria-modal="true"
          aria-labelledby={`clear-modal-title-${slot.slot}`}
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) {
              setShowClearModal(false);
            }
          }}
        >
          <div className="flex w-full max-w-md flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
            <div className="flex items-center justify-between border-b border-hairline px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Trash2 className="h-4 w-4 text-status-err-fg" />
                <h3
                  id={`clear-modal-title-${slot.slot}`}
                  className="text-sm font-semibold text-ink-primary"
                >
                  Limpar {slot.label}
                </h3>
              </div>
              <button
                type="button"
                disabled={busy}
                aria-label="Fechar popup de limpeza"
                onClick={() => setShowClearModal(false)}
                className="rounded-[var(--radius-control)] p-1 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3 px-5 py-4 text-xs leading-relaxed text-ink-secondary">
              <p>
                Tem certeza que deseja limpar <strong>{slot.label}</strong>
                {slot.title ? ` (“${slot.title}”)` : ""}?
              </p>
              <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-[0.75rem] text-status-err-fg">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Esta ação apaga permanentemente o texto fonte, os dados estruturados e as
                  configurações de template deste slot. PDFs já salvos em Downloads e vagas
                  processadas não serão afetados.
                </span>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-hairline bg-surface-2/40 px-5 py-3">
              <button
                type="button"
                disabled={busy}
                onClick={() => setShowClearModal(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary disabled:opacity-50"
              >
                Cancelar
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleClearSlot()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/20 px-3.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/30 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                <span>{busy ? "Limpando..." : "Confirmar limpeza"}</span>
              </button>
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
            {slots.map((slot) => {
              const otherSlot = slots.find((s) => s.slot === slot.other_slot);
              return (
                <MasterSlotCard
                  key={slot.slot}
                  slot={slot}
                  otherSlotHasData={Boolean(otherSlot?.has_structured_data)}
                  limits={limits}
                  defaultTranslationModel={defaultModel}
                  defaultExtractionModel={defaultExtractionModel}
                  recommendedExtractionModels={recommendedExtractionModels}
                  openingEditor={openingEditorSlotId === slot.slot}
                  onOpenEditor={handleOpenEditor}
                  onRefreshAll={loadSlots}
                />
              );
            })}
          </div>
        )}

        {/* Rodapé discreto de status e roteamento */}
        <footer className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-hairline bg-surface-1/70 px-4 py-3">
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
              Carregue seus currículos base em Português e Inglês, extraia com IA e revise o
              template lado a lado com o preview PDF antes de marcar como Pronto.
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
        </footer>
      </div>
    </div>
  );
}
