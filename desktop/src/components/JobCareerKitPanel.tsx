import {
  AlertTriangle,
  BookOpenCheck,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Copy,
  Download,
  FileText,
  Loader2,
  MessageSquareText,
  RefreshCw,
  Save,
  SlidersHorizontal,
  Sparkles,
  Target,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { ApiError, api } from "../lib/api";
import type { AgentPromptRequest } from "../lib/agentPrompts";
import { formatDateTime } from "../lib/dateFormat";
import { pushNotification } from "../lib/notifications";
import type {
  InterviewPrepData,
  JobCareerKitResponse,
  MasterResumeSlotId,
  RecommendedModelPreset,
} from "../lib/types";
import { Select } from "./Select";

export type CareerKitMode = "combined" | "cover_letter" | "interview_prep";

export interface JobCareerKitPanelProps {
  jobId: string;
  jobTitle?: string | null;
  company?: string | null;
  mode?: CareerKitMode;
  enabled?: boolean;
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  onDirtyChange?: (isDirty: boolean) => void;
  onPopoverOpenChange?: (open: boolean) => void;
  onRenderCoverLetterPdfLocal?: (params: {
    coverLetter: string;
    kit: JobCareerKitResponse;
  }) => Promise<Uint8Array | null>;
}

type CareerKitTab = "cover_letter" | "interview_prep";
type PrepSectionKey =
  | "role_fit_analysis"
  | "resume_questions"
  | "project_follow_ups"
  | "skill_gaps"
  | "talking_points";

const ALL_PREP_SECTIONS: readonly PrepSectionKey[] = [
  "role_fit_analysis",
  "resume_questions",
  "project_follow_ups",
  "skill_gaps",
  "talking_points",
];

const CUSTOM_MODEL_VALUE = "__custom__";

function countWords(text: string): number {
  const trimmed = text.trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

function formatDateShort(iso: string | null | undefined): string | null {
  if (!iso) return null;
  return formatDateTime(iso, { fallback: iso });
}

function formatInterviewPrepMarkdown(
  prep: InterviewPrepData,
  jobTitle?: string | null,
  company?: string | null,
): string {
  const header = [jobTitle, company].filter(Boolean).join(" — ");
  const lines: string[] = [
    `# Preparação para Entrevista${header ? ` · ${header}` : ""}`,
    "",
  ];
  if (prep.role_fit_analysis.length > 0) {
    lines.push("## Análise de Fit com a Vaga");
    for (const item of prep.role_fit_analysis) {
      lines.push(`- ${item}`);
    }
    lines.push("");
  }
  if (prep.resume_questions.length > 0) {
    lines.push("## Perguntas sobre o Currículo");
    prep.resume_questions.forEach((q, idx) => {
      lines.push(`### ${idx + 1}. ${q.question}`);
      if (q.focus_area) lines.push(`*Foco:* ${q.focus_area}`);
      for (const pt of q.suggested_answer_points) {
        lines.push(`- ${pt}`);
      }
      lines.push("");
    });
  }
  if (prep.project_follow_ups.length > 0) {
    lines.push("## Follow-ups de Projetos & Experiências");
    prep.project_follow_ups.forEach((q, idx) => {
      lines.push(`### ${idx + 1}. ${q.question}`);
      if (q.focus_area) lines.push(`*Foco:* ${q.focus_area}`);
      for (const pt of q.suggested_answer_points) {
        lines.push(`- ${pt}`);
      }
      lines.push("");
    });
  }
  if (prep.skill_gaps.length > 0) {
    lines.push("## Gaps para Preparação (alvos de estudo)");
    for (const gap of prep.skill_gaps) {
      lines.push(`- **${gap.skill}**: ${gap.why_it_matters}`);
      lines.push(`  - *Como preparar:* ${gap.preparation_suggestion}`);
    }
    lines.push("");
  }
  if (prep.talking_points.length > 0) {
    lines.push("## Talking Points");
    for (const tp of prep.talking_points) {
      lines.push(`- ${tp}`);
    }
    lines.push("");
  }
  return lines.join("\n").trim();
}

function triggerPdfDownload(bytes: Uint8Array, filename: string): void {
  const blob = new Blob([bytes.slice()], { type: "application/pdf" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

interface GenerationOptionsPopoverProps {
  title: string;
  modelValue: string;
  customModelValue: string;
  langValue: MasterResumeSlotId;
  presets: RecommendedModelPreset[];
  disabled: boolean;
  modelAriaLabel: string;
  langAriaLabel: string;
  instructionsValue?: string;
  onModelChange: (value: string) => void;
  onCustomModelChange: (value: string) => void;
  onLangChange: (value: MasterResumeSlotId) => void;
  onInstructionsChange?: (value: string) => void;
  onOpenChange?: (open: boolean) => void;
}

function GenerationOptionsPopover({
  title,
  modelValue,
  customModelValue,
  langValue,
  presets,
  disabled,
  modelAriaLabel,
  langAriaLabel,
  instructionsValue,
  onModelChange,
  onCustomModelChange,
  onLangChange,
  onInstructionsChange,
  onOpenChange,
}: GenerationOptionsPopoverProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const hasCustomOverrides =
    modelValue === CUSTOM_MODEL_VALUE ||
    Boolean(instructionsValue && instructionsValue.trim().length > 0);

  useEffect(() => {
    onOpenChange?.(open);
  }, [open, onOpenChange]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const width = 340;
    const left = Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 300);
    setPos({ left, top: Math.max(8, top) });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onDocPointer(e: MouseEvent) {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (
        triggerRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      if (target.closest('[role="listbox"]')) return;
      setOpen(false);
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (document.querySelector('[role="listbox"]')) return;
        e.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("mousedown", onDocPointer);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocPointer);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-50 ${
          open || hasCustomOverrides
            ? "border-accent/55 bg-accent-subtle text-accent"
            : "border-hairline-strong bg-surface-2 text-ink-secondary hover:bg-surface-3 hover:text-ink-primary"
        }`}
      >
        <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" />
        <span>Opções de geração</span>
        <span className="tabular-nums-mono rounded bg-canvas/70 px-1 py-0.5 text-[0.625rem] uppercase text-ink-secondary">
          {langValue === "pt" ? "PT" : "EN"}
        </span>
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label={title}
            style={{
              position: "fixed",
              left: pos.left,
              top: pos.top,
              width: 340,
            }}
            className="z-[900] space-y-3 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-3 shadow-xl shadow-black/30"
          >
            <div className="border-b border-hairline pb-2 text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-muted">
              {title}
            </div>

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Modelo LLM
              </label>
              <Select
                value={modelValue}
                onChange={(e) => onModelChange(e.target.value)}
                disabled={disabled}
                aria-label={modelAriaLabel}
                className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.model}>
                    {preset.label} — {preset.model}
                    {preset.estimated_cost_usd !== null
                      ? ` (~$${preset.estimated_cost_usd.toFixed(3)})`
                      : ""}
                  </option>
                ))}
                <option value={CUSTOM_MODEL_VALUE}>
                  Modelo OpenRouter personalizado…
                </option>
              </Select>
            </div>

            {modelValue === CUSTOM_MODEL_VALUE && (
              <div className="space-y-1">
                <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                  Slug do modelo personalizado
                </label>
                <input
                  type="text"
                  value={customModelValue}
                  onChange={(e) => onCustomModelChange(e.target.value)}
                  placeholder="Ex.: anthropic/claude-haiku-5.5"
                  className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            )}

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Idioma
              </label>
              <Select
                value={langValue}
                onChange={(e) => onLangChange(e.target.value as MasterResumeSlotId)}
                disabled={disabled}
                aria-label={langAriaLabel}
                className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                <option value="pt">PT-BR</option>
                <option value="en">EN</option>
              </Select>
            </div>

            {onInstructionsChange && (
              <div className="space-y-1">
                <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                  Instruções personalizadas (opcional)
                </label>
                <textarea
                  value={instructionsValue ?? ""}
                  onChange={(e) => onInstructionsChange(e.target.value)}
                  disabled={disabled}
                  rows={3}
                  placeholder="Ex.: enfatizar experiência com pagamentos ou tom mais direto…"
                  className="w-full resize-none rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}

interface PrepAccordionSectionProps {
  title: string;
  count: number;
  icon?: ReactNode;
  accentClass?: string;
  isOpen: boolean;
  onToggle: () => void;
  children: ReactNode;
}

function PrepAccordionSection({
  title,
  count,
  icon,
  accentClass = "text-ink-secondary",
  isOpen,
  onToggle,
  children,
}: PrepAccordionSectionProps) {
  return (
    <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1/60">
      <button
        type="button"
        aria-expanded={isOpen}
        onClick={onToggle}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-surface-2/60"
      >
        <span
          className={`flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.06em] ${accentClass}`}
        >
          {isOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          {icon}
          <span>{title}</span>
          <span className="tabular-nums-mono rounded bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] font-normal text-ink-muted">
            {count}
          </span>
        </span>
      </button>
      {isOpen && (
        <div className="border-t border-hairline/70 px-3 py-3">{children}</div>
      )}
    </div>
  );
}

export function JobCareerKitPanel({
  jobId,
  jobTitle,
  company,
  mode = "combined",
  enabled = true,
  agentMode = false,
  onOpenAgentPrompt,
  onDirtyChange,
  onPopoverOpenChange,
  onRenderCoverLetterPdfLocal,
}: JobCareerKitPanelProps) {
  const [internalTab, setInternalTab] = useState<CareerKitTab>("cover_letter");
  const activeTab: CareerKitTab =
    mode === "combined" ? internalTab : mode;

  const [kit, setKit] = useState<JobCareerKitResponse | null>(null);
  const [loadedJobId, setLoadedJobId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Cover letter state
  const [clDraft, setClDraft] = useState("");
  const [clModel, setClModel] = useState("");
  const [clCustomModel, setClCustomModel] = useState("");
  const [clLang, setClLang] = useState<MasterResumeSlotId>("pt");
  const [clInstructions, setClInstructions] = useState("");
  const [generatingCl, setGeneratingCl] = useState(false);
  const [savingCl, setSavingCl] = useState(false);
  const [exportingClPdf, setExportingClPdf] = useState(false);
  const [copiedCl, setCopiedCl] = useState(false);
  const [confirmRegenCl, setConfirmRegenCl] = useState(false);

  // Interview prep state
  const [ipModel, setIpModel] = useState("");
  const [ipCustomModel, setIpCustomModel] = useState("");
  const [ipLang, setIpLang] = useState<MasterResumeSlotId>("pt");
  const [generatingIp, setGeneratingIp] = useState(false);
  const [copiedIp, setCopiedIp] = useState(false);
  const [openPrepSections, setOpenPrepSections] = useState<
    Record<PrepSectionKey, boolean>
  >({
    role_fit_analysis: true,
    resume_questions: true,
    project_follow_ups: true,
    skill_gaps: true,
    talking_points: true,
  });

  const hydrateFromKit = useCallback((data: JobCareerKitResponse) => {
    setKit(data);
    setLoadedJobId(data.job_id);
    setClDraft(data.cover_letter ?? "");
    setClLang(data.language);
    setIpLang(data.language);
    setClModel((prev) => prev || data.default_cover_letter_model);
    setIpModel((prev) => prev || data.default_interview_prep_model);
    setConfirmRegenCl(false);
  }, []);

  // Reset state whenever jobId changes
  useEffect(() => {
    setKit(null);
    setLoadedJobId(null);
    setLoadError(null);
    setClDraft("");
    setClModel("");
    setIpModel("");
    setClCustomModel("");
    setIpCustomModel("");
    setClInstructions("");
    setConfirmRegenCl(false);
  }, [jobId]);

  // Lazy-load kit only when enabled === true and not yet loaded for this jobId
  useEffect(() => {
    if (!enabled) return;
    if (loadedJobId === jobId && kit !== null) return;

    let active = true;
    const ctrl = new AbortController();
    setLoading(true);
    setLoadError(null);

    if (typeof api?.getJobCareerKit !== "function") {
      setLoading(false);
      return;
    }

    api
      .getJobCareerKit(jobId, ctrl.signal)
      .then((data) => {
        if (!active) return;
        hydrateFromKit(data);
      })
      .catch((err: unknown) => {
        if (!active) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        setLoadError(
          err instanceof Error
            ? err.message
            : "Erro ao carregar Cover Letter e Interview Prep.",
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      ctrl.abort();
    };
  }, [enabled, jobId, loadedJobId, kit, hydrateFromKit]);

  const effectiveClModel =
    clModel === CUSTOM_MODEL_VALUE ? clCustomModel.trim() : clModel;
  const effectiveIpModel =
    ipModel === CUSTOM_MODEL_VALUE ? ipCustomModel.trim() : ipModel;

  const isClDirty = useMemo(() => {
    if (!kit) return false;
    return (clDraft ?? "").trim() !== (kit.cover_letter ?? "").trim();
  }, [clDraft, kit]);

  useEffect(() => {
    onDirtyChange?.(isClDirty);
  }, [isClDirty, onDirtyChange]);

  const clWordCount = useMemo(() => countWords(clDraft), [clDraft]);

  const runGenerateCoverLetter = useCallback(async () => {
    setConfirmRegenCl(false);
    setGeneratingCl(true);
    try {
      const updated = await api.generateJobCoverLetter(jobId, {
        model: effectiveClModel || undefined,
        language: clLang,
        custom_instructions: clInstructions.trim() || undefined,
      });
      hydrateFromKit(updated);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Carta de apresentação gerada",
          body: `${updated.cover_letter_model ?? effectiveClModel} (${updated.cover_letter_word_count} palavras).`,
        },
        { durationMs: 4000, recordInHistory: false },
      );
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao gerar carta de apresentação.";
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao gerar carta",
          body: msg,
        },
        { durationMs: 5500, recordInHistory: false },
      );
    } finally {
      setGeneratingCl(false);
    }
  }, [jobId, effectiveClModel, clLang, clInstructions, hydrateFromKit]);

  const handleGenerateCoverLetterClick = useCallback(() => {
    if (agentMode && onOpenAgentPrompt) {
      onOpenAgentPrompt({
        task: "cover_letter",
        jobId,
        jobTitle: jobTitle ?? kit?.job_title ?? null,
        company: company ?? kit?.company ?? null,
        language: clLang,
        customInstructions: clInstructions.trim() || null,
      });
      return;
    }
    if (isClDirty) {
      setConfirmRegenCl(true);
      return;
    }
    void runGenerateCoverLetter();
  }, [
    agentMode,
    onOpenAgentPrompt,
    jobId,
    jobTitle,
    company,
    kit?.job_title,
    kit?.company,
    clLang,
    clInstructions,
    isClDirty,
    runGenerateCoverLetter,
  ]);

  const handleSaveCoverLetter = useCallback(async () => {
    setSavingCl(true);
    try {
      const updated = await api.saveJobCoverLetter(jobId, clDraft);
      hydrateFromKit(updated);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Carta de apresentação salva",
          body: "Alterações persistidas no banco local.",
        },
        { durationMs: 3200, recordInHistory: false },
      );
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao salvar carta.";
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao salvar carta",
          body: msg,
        },
        { durationMs: 5000, recordInHistory: false },
      );
    } finally {
      setSavingCl(false);
    }
  }, [jobId, clDraft, hydrateFromKit]);

  const handleCopyCoverLetter = useCallback(async () => {
    if (!clDraft.trim()) return;
    try {
      await navigator.clipboard.writeText(clDraft);
      setCopiedCl(true);
      window.setTimeout(() => setCopiedCl(false), 1800);
    } catch {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao copiar carta",
          body: "Não foi possível copiar para a área de transferência.",
        },
        { durationMs: 4000, recordInHistory: false },
      );
    }
  }, [clDraft]);

  const handleExportCoverLetterPdf = useCallback(async () => {
    if (!clDraft.trim() || !kit) return;
    setExportingClPdf(true);
    try {
      let bytes: Uint8Array | null = null;
      let engineLabel = "Playwright";
      if (onRenderCoverLetterPdfLocal) {
        const started = performance.now();
        bytes = await onRenderCoverLetterPdfLocal({ coverLetter: clDraft, kit });
        if (bytes) {
          const ms = Math.max(1, Math.round(performance.now() - started));
          engineLabel = `Typst Rust (${ms} ms)`;
        }
      }
      if (!bytes) {
        bytes = await api.exportJobCoverLetterPdf(jobId, clDraft);
      }
      const slug = (company || kit.company || "vaga")
        .replace(/[^a-zA-Z0-9_-]+/g, "_")
        .replace(/^_+|_+$/g, "")
        .slice(0, 32);
      triggerPdfDownload(bytes, `cover_letter_${slug || "vaga"}.pdf`);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: `PDF da carta exportado via ${engineLabel}`,
        },
        { durationMs: 4000, recordInHistory: false },
      );
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao exportar PDF da carta.";
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao exportar PDF",
          body: msg,
        },
        { durationMs: 5000, recordInHistory: false },
      );
    } finally {
      setExportingClPdf(false);
    }
  }, [clDraft, kit, onRenderCoverLetterPdfLocal, jobId, company]);

  const handleGenerateInterviewPrep = useCallback(async () => {
    if (agentMode && onOpenAgentPrompt) {
      onOpenAgentPrompt({
        task: "interview_prep",
        jobId,
        jobTitle: jobTitle ?? kit?.job_title ?? null,
        company: company ?? kit?.company ?? null,
        language: ipLang,
      });
      return;
    }
    setGeneratingIp(true);
    try {
      const updated = await api.generateJobInterviewPrep(jobId, {
        model: effectiveIpModel || undefined,
        language: ipLang,
      });
      hydrateFromKit(updated);
      setOpenPrepSections({
        role_fit_analysis: true,
        resume_questions: true,
        project_follow_ups: true,
        skill_gaps: true,
        talking_points: true,
      });
      const qCount =
        (updated.interview_prep?.resume_questions.length ?? 0) +
        (updated.interview_prep?.project_follow_ups.length ?? 0);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Preparação para entrevista gerada",
          body: `${updated.interview_prep_model ?? effectiveIpModel} (${qCount} perguntas).`,
        },
        { durationMs: 4000, recordInHistory: false },
      );
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao gerar preparação para entrevista.";
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao gerar preparação",
          body: msg,
        },
        { durationMs: 5500, recordInHistory: false },
      );
    } finally {
      setGeneratingIp(false);
    }
  }, [jobId, effectiveIpModel, ipLang, hydrateFromKit]);

  const handleCopyInterviewPrep = useCallback(async () => {
    if (!kit?.interview_prep) return;
    try {
      const md = formatInterviewPrepMarkdown(
        kit.interview_prep,
        jobTitle ?? kit.job_title,
        company ?? kit.company,
      );
      await navigator.clipboard.writeText(md);
      setCopiedIp(true);
      window.setTimeout(() => setCopiedIp(false), 1800);
    } catch {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao copiar roteiro",
          body: "Não foi possível copiar o roteiro de entrevista.",
        },
        { durationMs: 4000, recordInHistory: false },
      );
    }
  }, [kit, jobTitle, company]);

  const availablePrepSections = useMemo<PrepSectionKey[]>(() => {
    const prep = kit?.interview_prep;
    if (!prep) return [];
    return ALL_PREP_SECTIONS.filter((key) => prep[key].length > 0);
  }, [kit?.interview_prep]);

  const anyPrepSectionOpen = availablePrepSections.some(
    (key) => openPrepSections[key],
  );

  const togglePrepSection = useCallback((key: PrepSectionKey) => {
    setOpenPrepSections((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const toggleAllPrepSections = useCallback(() => {
    const nextOpen = !anyPrepSectionOpen;
    setOpenPrepSections({
      role_fit_analysis: nextOpen,
      resume_questions: nextOpen,
      project_follow_ups: nextOpen,
      skill_gaps: nextOpen,
      talking_points: nextOpen,
    });
  }, [anyPrepSectionOpen]);

  const isCombined = mode === "combined";

  return (
    <section
      className={isCombined ? "border-t border-hairline pt-5" : "space-y-4"}
      aria-label="Cover Letter e Preparação para Entrevista"
    >
      {isCombined && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="h-3.5 w-3.5 text-accent" />
            <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Kit Pós-CV · Cover Letter & Entrevista
            </h3>
          </div>

          <div
            role="tablist"
            aria-label="Ferramentas pós-currículo"
            className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-0.5"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "cover_letter"}
              onClick={() => setInternalTab("cover_letter")}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                activeTab === "cover_letter"
                  ? "bg-surface-2 text-ink-primary shadow-sm"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              <FileText className="h-3 w-3" />
              <span>Cover Letter</span>
              {kit?.cover_letter && (
                <span className="h-1.5 w-1.5 rounded-full bg-status-ok" />
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "interview_prep"}
              onClick={() => setInternalTab("interview_prep")}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                activeTab === "interview_prep"
                  ? "bg-surface-2 text-ink-primary shadow-sm"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              <BookOpenCheck className="h-3 w-3" />
              <span>Interview Prep</span>
              {kit?.interview_prep && (
                <span className="h-1.5 w-1.5 rounded-full bg-status-ok" />
              )}
            </button>
          </div>
        </div>
      )}

      {loading ? (
        <div className="mt-3 flex items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-1/60 px-3 py-4 text-xs text-ink-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
          <span>Carregando dados de Cover Letter e Interview Prep…</span>
        </div>
      ) : loadError ? (
        <div className="mt-3 rounded-[var(--radius-control)] border border-status-err/30 bg-status-err/10 px-3 py-2.5 text-xs text-status-err">
          {loadError}
        </div>
      ) : kit && !kit.has_tailored_resume ? (
        <div className="mt-3 rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/50 px-3.5 py-4 text-xs text-ink-secondary">
          Gere o currículo adaptado desta vaga (etapa{" "}
          <span className="font-mono text-ink-primary">build-cv</span>) para
          habilitar a geração de <strong>Cover Letter</strong> e{" "}
          <strong>Interview Prep</strong> ancorados nas evidências reais do CV.
        </div>
      ) : kit ? (
        <div className={isCombined ? "mt-3.5 space-y-3" : "space-y-3.5"}>
          {activeTab === "cover_letter" ? (
            <div className="space-y-3">
              {/* Compact toolbar: primary generate action + Generation Options popover */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={
                      generatingCl ||
                      !kit.has_raw_jd ||
                      (clModel === CUSTOM_MODEL_VALUE && !clCustomModel.trim())
                    }
                    onClick={handleGenerateCoverLetterClick}
                    className="inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-colors hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {generatingCl ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : kit.cover_letter ? (
                      <RefreshCw className="h-3.5 w-3.5" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {generatingCl
                        ? "Gerando…"
                        : kit.cover_letter
                          ? "Regenerar Carta"
                          : "Gerar Carta"}
                    </span>
                  </button>

                  <GenerationOptionsPopover
                    title="Opções de geração · Cover Letter"
                    modelValue={clModel}
                    customModelValue={clCustomModel}
                    langValue={clLang}
                    presets={kit.recommended_cover_letter_models}
                    disabled={generatingCl}
                    modelAriaLabel="Modelo LLM para Cover Letter"
                    langAriaLabel="Idioma da Cover Letter"
                    instructionsValue={clInstructions}
                    onModelChange={setClModel}
                    onCustomModelChange={setClCustomModel}
                    onLangChange={setClLang}
                    onInstructionsChange={setClInstructions}
                    onOpenChange={onPopoverOpenChange}
                  />
                </div>

                {isClDirty && (
                  <span className="rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/10 px-2 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg">
                    Alterações não salvas
                  </span>
                )}
              </div>

              {confirmRegenCl && (
                <div
                  role="alertdialog"
                  aria-label="Confirmar descarte da carta"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/10 px-3 py-2 text-xs text-status-warn-fg"
                >
                  <span>
                    Você tem edições não salvas na carta. Descartar e regenerar?
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setConfirmRegenCl(false)}
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs font-medium text-ink-secondary hover:text-ink-primary"
                    >
                      Cancelar
                    </button>
                    <button
                      type="button"
                      onClick={() => void runGenerateCoverLetter()}
                      className="rounded-[var(--radius-control)] bg-status-warn px-2.5 py-1 text-xs font-medium text-canvas hover:opacity-90"
                    >
                      Descartar e regenerar
                    </button>
                  </div>
                </div>
              )}

              {clDraft || kit.cover_letter ? (
                <div className="space-y-2.5">
                  <textarea
                    value={clDraft}
                    onChange={(e) => setClDraft(e.target.value)}
                    rows={14}
                    aria-label="Texto da Carta de Apresentação"
                    className="w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-3.5 text-sm leading-relaxed text-ink-primary focus:border-accent focus:outline-none"
                  />

                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="tabular-nums-mono flex flex-wrap items-center gap-2 text-ink-meta">
                      <span>{clWordCount} palavras</span>
                      {kit.cover_letter_model && (
                        <span>· {kit.cover_letter_model}</span>
                      )}
                      {kit.cover_letter_updated_at && (
                        <span>· {formatDateShort(kit.cover_letter_updated_at)}</span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        disabled={!isClDirty || savingCl}
                        onClick={() => void handleSaveCoverLetter()}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        {savingCl ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Save className="h-3 w-3" />
                        )}
                        <span>Salvar edição</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => void handleCopyCoverLetter()}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                      >
                        {copiedCl ? (
                          <>
                            <Check className="h-3 w-3 text-status-ok" />
                            <span className="text-status-ok">Copiado</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            <span>Copiar</span>
                          </>
                        )}
                      </button>

                      <button
                        type="button"
                        disabled={exportingClPdf || !clDraft.trim()}
                        onClick={() => void handleExportCoverLetterPdf()}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/15 disabled:opacity-45"
                      >
                        {exportingClPdf ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Download className="h-3 w-3" />
                        )}
                        <span>PDF</span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-6 text-center text-xs text-ink-muted">
                  Nenhuma Carta de Apresentação gerada para esta vaga ainda. Clique
                  em <strong>Gerar Carta</strong> para criar uma versão concisa e
                  ancorada no seu currículo adaptado.
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {/* Compact Interview Prep toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={
                      generatingIp ||
                      !kit.has_raw_jd ||
                      (ipModel === CUSTOM_MODEL_VALUE && !ipCustomModel.trim())
                    }
                    onClick={() => void handleGenerateInterviewPrep()}
                    className="inline-flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-colors hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {generatingIp ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : kit.interview_prep ? (
                      <RefreshCw className="h-3.5 w-3.5" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {generatingIp
                        ? "Gerando…"
                        : kit.interview_prep
                          ? "Regenerar Roteiro"
                          : "Gerar Preparação"}
                    </span>
                  </button>

                  <GenerationOptionsPopover
                    title="Opções de geração · Interview Prep"
                    modelValue={ipModel}
                    customModelValue={ipCustomModel}
                    langValue={ipLang}
                    presets={kit.recommended_interview_prep_models}
                    disabled={generatingIp}
                    modelAriaLabel="Modelo LLM para Interview Prep"
                    langAriaLabel="Idioma do Interview Prep"
                    onModelChange={setIpModel}
                    onCustomModelChange={setIpCustomModel}
                    onLangChange={setIpLang}
                    onOpenChange={onPopoverOpenChange}
                  />
                </div>

                {kit.interview_prep && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {availablePrepSections.length > 0 && (
                      <button
                        type="button"
                        onClick={toggleAllPrepSections}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                      >
                        {anyPrepSectionOpen ? (
                          <>
                            <ChevronsDownUp className="h-3 w-3" />
                            <span>Recolher tudo</span>
                          </>
                        ) : (
                          <>
                            <ChevronsUpDown className="h-3 w-3" />
                            <span>Expandir tudo</span>
                          </>
                        )}
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => void handleCopyInterviewPrep()}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                    >
                      {copiedIp ? (
                        <>
                          <Check className="h-3 w-3 text-status-ok" />
                          <span className="text-status-ok">Copiado</span>
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          <span>Copiar Markdown</span>
                        </>
                      )}
                    </button>
                  </div>
                )}
              </div>

              {kit.interview_prep ? (
                <div className="space-y-3">
                  {(kit.interview_prep_model || kit.interview_prep_updated_at) && (
                    <div className="tabular-nums-mono text-xs text-ink-meta">
                      {kit.interview_prep_model && (
                        <span>{kit.interview_prep_model}</span>
                      )}
                      {kit.interview_prep_updated_at && (
                        <span>
                          {" "}
                          · {formatDateShort(kit.interview_prep_updated_at)}
                        </span>
                      )}
                    </div>
                  )}

                  {/* 1. Role Fit Analysis */}
                  {kit.interview_prep.role_fit_analysis.length > 0 && (
                    <PrepAccordionSection
                      title="Análise de Fit com a Vaga"
                      count={kit.interview_prep.role_fit_analysis.length}
                      icon={<Target className="h-3.5 w-3.5 text-accent" />}
                      isOpen={openPrepSections.role_fit_analysis}
                      onToggle={() => togglePrepSection("role_fit_analysis")}
                    >
                      <ul className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-ink-primary">
                        {kit.interview_prep.role_fit_analysis.map((item, idx) => (
                          <li key={`fit-${idx}`}>{item}</li>
                        ))}
                      </ul>
                    </PrepAccordionSection>
                  )}

                  {/* 2. Resume Questions */}
                  {kit.interview_prep.resume_questions.length > 0 && (
                    <PrepAccordionSection
                      title="Perguntas sobre o Currículo"
                      count={kit.interview_prep.resume_questions.length}
                      icon={
                        <MessageSquareText className="h-3.5 w-3.5 text-accent" />
                      }
                      isOpen={openPrepSections.resume_questions}
                      onToggle={() => togglePrepSection("resume_questions")}
                    >
                      <div className="space-y-2">
                        {kit.interview_prep.resume_questions.map((q, idx) => (
                          <div
                            key={`rq-${idx}`}
                            className="rounded-[var(--radius-control)] border border-hairline bg-canvas/70 p-3"
                          >
                            <div className="text-xs font-medium text-ink-primary">
                              {idx + 1}. {q.question}
                            </div>
                            {q.focus_area && (
                              <div className="mt-1 text-[0.7rem] text-ink-muted">
                                Foco: {q.focus_area}
                              </div>
                            )}
                            {q.suggested_answer_points.length > 0 && (
                              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-ink-secondary">
                                {q.suggested_answer_points.map((pt, pIdx) => (
                                  <li key={`rq-${idx}-pt-${pIdx}`}>{pt}</li>
                                ))}
                              </ul>
                            )}
                          </div>
                        ))}
                      </div>
                    </PrepAccordionSection>
                  )}

                  {/* 3. Project Follow-ups */}
                  {kit.interview_prep.project_follow_ups.length > 0 && (
                    <PrepAccordionSection
                      title="Follow-ups de Projetos & Experiências"
                      count={kit.interview_prep.project_follow_ups.length}
                      isOpen={openPrepSections.project_follow_ups}
                      onToggle={() => togglePrepSection("project_follow_ups")}
                    >
                      <div className="space-y-2">
                        {kit.interview_prep.project_follow_ups.map((q, idx) => (
                          <div
                            key={`pf-${idx}`}
                            className="rounded-[var(--radius-control)] border border-hairline bg-canvas/70 p-3"
                          >
                            <div className="text-xs font-medium text-ink-primary">
                              {idx + 1}. {q.question}
                            </div>
                            {q.focus_area && (
                              <div className="mt-1 text-[0.7rem] text-ink-muted">
                                Foco: {q.focus_area}
                              </div>
                            )}
                            {q.suggested_answer_points.length > 0 && (
                              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-ink-secondary">
                                {q.suggested_answer_points.map((pt, pIdx) => (
                                  <li key={`pf-${idx}-pt-${pIdx}`}>{pt}</li>
                                ))}
                              </ul>
                            )}
                          </div>
                        ))}
                      </div>
                    </PrepAccordionSection>
                  )}

                  {/* 4. Skill Gaps */}
                  {kit.interview_prep.skill_gaps.length > 0 && (
                    <PrepAccordionSection
                      title="Gaps para Preparação"
                      count={kit.interview_prep.skill_gaps.length}
                      icon={<AlertTriangle className="h-3.5 w-3.5" />}
                      accentClass="text-status-warn"
                      isOpen={openPrepSections.skill_gaps}
                      onToggle={() => togglePrepSection("skill_gaps")}
                    >
                      <div className="space-y-2">
                        {kit.interview_prep.skill_gaps.map((gap, idx) => (
                          <div
                            key={`gap-${idx}`}
                            className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/5 p-3 text-xs"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-semibold text-ink-primary">
                                {gap.skill}
                              </span>
                              <span className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/10 px-1.5 py-0.5 text-[0.65rem] font-medium text-status-warn">
                                Alvo de estudo
                              </span>
                            </div>
                            <p className="mt-1 text-ink-secondary">
                              {gap.why_it_matters}
                            </p>
                            <p className="mt-1.5 text-ink-primary">
                              <span className="font-medium text-ink-secondary">
                                Como preparar:{" "}
                              </span>
                              {gap.preparation_suggestion}
                            </p>
                          </div>
                        ))}
                      </div>
                    </PrepAccordionSection>
                  )}

                  {/* 5. Talking Points */}
                  {kit.interview_prep.talking_points.length > 0 && (
                    <PrepAccordionSection
                      title="Talking Points"
                      count={kit.interview_prep.talking_points.length}
                      isOpen={openPrepSections.talking_points}
                      onToggle={() => togglePrepSection("talking_points")}
                    >
                      <ul className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-ink-primary">
                        {kit.interview_prep.talking_points.map((tp, idx) => (
                          <li key={`tp-${idx}`}>{tp}</li>
                        ))}
                      </ul>
                    </PrepAccordionSection>
                  )}
                </div>
              ) : (
                <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-6 text-center text-xs text-ink-muted">
                  Nenhum roteiro de entrevista gerado ainda. Clique em{" "}
                  <strong>Gerar Preparação</strong> para receber perguntas
                  ancoradas no seu CV, follow-ups de projetos, gaps e talking
                  points.
                </div>
              )}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
