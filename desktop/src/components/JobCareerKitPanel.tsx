import {
  AlertTriangle,
  BookOpenCheck,
  Check,
  Copy,
  Download,
  FileText,
  Loader2,
  MessageSquareText,
  RefreshCw,
  Save,
  Sparkles,
  Target,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../lib/api";
import type {
  InterviewPrepData,
  JobCareerKitResponse,
  MasterResumeSlotId,
  RecommendedModelPreset,
} from "../lib/types";
import { Select } from "./Select";

export interface JobCareerKitPanelProps {
  jobId: string;
  jobTitle?: string | null;
  company?: string | null;
  onRenderCoverLetterPdfLocal?: (params: {
    coverLetter: string;
    kit: JobCareerKitResponse;
  }) => Promise<Uint8Array | null>;
}

type CareerKitTab = "cover_letter" | "interview_prep";

const CUSTOM_MODEL_VALUE = "__custom__";

function countWords(text: string): number {
  const trimmed = text.trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

function formatDateShort(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatInterviewPrepMarkdown(
  prep: InterviewPrepData,
  jobTitle?: string | null,
  company?: string | null,
): string {
  const header = [jobTitle, company].filter(Boolean).join(" — ");
  const lines: string[] = [
    header ? `# Preparação para Entrevista: ${header}` : "# Preparação para Entrevista",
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

export function JobCareerKitPanel({
  jobId,
  jobTitle,
  company,
  onRenderCoverLetterPdfLocal,
}: JobCareerKitPanelProps) {
  const [activeTab, setActiveTab] = useState<CareerKitTab>("cover_letter");
  const [kit, setKit] = useState<JobCareerKitResponse | null>(null);
  const [loading, setLoading] = useState(true);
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
  const [clFeedback, setClFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);

  // Interview prep state
  const [ipModel, setIpModel] = useState("");
  const [ipCustomModel, setIpCustomModel] = useState("");
  const [ipLang, setIpLang] = useState<MasterResumeSlotId>("pt");
  const [generatingIp, setGeneratingIp] = useState(false);
  const [copiedIp, setCopiedIp] = useState(false);
  const [ipFeedback, setIpFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);

  const hydrateFromKit = useCallback((data: JobCareerKitResponse) => {
    setKit(data);
    setClDraft(data.cover_letter ?? "");
    setClLang(data.language);
    setIpLang(data.language);
    setClModel((prev) => prev || data.default_cover_letter_model);
    setIpModel((prev) => prev || data.default_interview_prep_model);
  }, []);

  useEffect(() => {
    let active = true;
    const ctrl = new AbortController();
    setLoading(true);
    setLoadError(null);
    setClFeedback(null);
    setIpFeedback(null);
    setClModel("");
    setIpModel("");
    setClCustomModel("");
    setIpCustomModel("");
    setClInstructions("");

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
  }, [jobId, hydrateFromKit]);

  const effectiveClModel =
    clModel === CUSTOM_MODEL_VALUE ? clCustomModel.trim() : clModel;
  const effectiveIpModel =
    ipModel === CUSTOM_MODEL_VALUE ? ipCustomModel.trim() : ipModel;

  const isClDirty = useMemo(() => {
    return (clDraft ?? "").trim() !== (kit?.cover_letter ?? "").trim();
  }, [clDraft, kit?.cover_letter]);

  const clWordCount = useMemo(() => countWords(clDraft), [clDraft]);

  const handleGenerateCoverLetter = useCallback(async () => {
    setGeneratingCl(true);
    setClFeedback(null);
    try {
      const updated = await api.generateJobCoverLetter(jobId, {
        model: effectiveClModel || undefined,
        language: clLang,
        custom_instructions: clInstructions.trim() || undefined,
      });
      hydrateFromKit(updated);
      setClFeedback({
        kind: "ok",
        text: `Carta gerada com ${updated.cover_letter_model ?? effectiveClModel} (${updated.cover_letter_word_count} palavras).`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao gerar carta de apresentação.";
      setClFeedback({ kind: "err", text: msg });
    } finally {
      setGeneratingCl(false);
    }
  }, [jobId, effectiveClModel, clLang, clInstructions, hydrateFromKit]);

  const handleSaveCoverLetter = useCallback(async () => {
    setSavingCl(true);
    setClFeedback(null);
    try {
      const updated = await api.saveJobCoverLetter(jobId, clDraft);
      hydrateFromKit(updated);
      setClFeedback({
        kind: "ok",
        text: "Alterações da carta salvas no jobs.db.",
      });
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao salvar carta.";
      setClFeedback({ kind: "err", text: msg });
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
      setClFeedback({ kind: "err", text: "Não foi possível copiar para a área de transferência." });
    }
  }, [clDraft]);

  const handleExportCoverLetterPdf = useCallback(async () => {
    if (!clDraft.trim() || !kit) return;
    setExportingClPdf(true);
    setClFeedback(null);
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
      setClFeedback({
        kind: "ok",
        text: `PDF da carta exportado via ${engineLabel}.`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao exportar PDF da carta.";
      setClFeedback({ kind: "err", text: msg });
    } finally {
      setExportingClPdf(false);
    }
  }, [clDraft, kit, onRenderCoverLetterPdfLocal, jobId, company]);

  const handleGenerateInterviewPrep = useCallback(async () => {
    setGeneratingIp(true);
    setIpFeedback(null);
    try {
      const updated = await api.generateJobInterviewPrep(jobId, {
        model: effectiveIpModel || undefined,
        language: ipLang,
      });
      hydrateFromKit(updated);
      const qCount =
        (updated.interview_prep?.resume_questions.length ?? 0) +
        (updated.interview_prep?.project_follow_ups.length ?? 0);
      setIpFeedback({
        kind: "ok",
        text: `Preparação gerada com ${updated.interview_prep_model ?? effectiveIpModel} (${qCount} perguntas).`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Falha ao gerar preparação para entrevista.";
      setIpFeedback({ kind: "err", text: msg });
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
      setIpFeedback({ kind: "err", text: "Não foi possível copiar o roteiro de entrevista." });
    }
  }, [kit, jobTitle, company]);

  const renderModelOptions = (presets: RecommendedModelPreset[]) => (
    <>
      {presets.map((preset) => (
        <option key={preset.id} value={preset.model}>
          {preset.label} — {preset.model}
          {preset.estimated_cost_usd !== null
            ? ` (~$${preset.estimated_cost_usd.toFixed(3)})`
            : ""}
        </option>
      ))}
      <option value={CUSTOM_MODEL_VALUE}>Modelo OpenRouter personalizado…</option>
    </>
  );

  return (
    <section
      className="border-t border-hairline pt-5"
      aria-label="Cover Letter e Preparação para Entrevista"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-3.5 w-3.5 text-accent" />
          <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
            Kit Pós-CV · Cover Letter & Entrevista
          </h3>
        </div>

        {/* Sub-tabs */}
        <div
          role="tablist"
          aria-label="Ferramentas pós-currículo"
          className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-0.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "cover_letter"}
            onClick={() => setActiveTab("cover_letter")}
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
            onClick={() => setActiveTab("interview_prep")}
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
        <div className="mt-3 rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/50 px-3.5 py-3 text-xs text-ink-secondary">
          Gere o currículo adaptado desta vaga (etapa <span className="font-mono text-ink-primary">build-cv</span>) para habilitar a geração de{" "}
          <strong>Cover Letter</strong> e <strong>Interview Prep</strong> ancorados nas evidências reais do CV.
        </div>
      ) : kit ? (
        <div className="mt-3.5 space-y-3">
          {activeTab === "cover_letter" ? (
            <div className="space-y-3">
              {/* Controls bar */}
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_auto_auto]">
                <Select
                  value={clModel}
                  onChange={(e) => setClModel(e.target.value)}
                  disabled={generatingCl}
                  aria-label="Modelo LLM para Cover Letter"
                  className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  {renderModelOptions(kit.recommended_cover_letter_models)}
                </Select>

                <Select
                  value={clLang}
                  onChange={(e) => setClLang(e.target.value as MasterResumeSlotId)}
                  disabled={generatingCl}
                  aria-label="Idioma da Cover Letter"
                  className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  <option value="pt">PT-BR</option>
                  <option value="en">EN</option>
                </Select>

                <button
                  type="button"
                  disabled={
                    generatingCl ||
                    !kit.has_raw_jd ||
                    (clModel === CUSTOM_MODEL_VALUE && !clCustomModel.trim())
                  }
                  onClick={() => void handleGenerateCoverLetter()}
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
              </div>

              {clModel === CUSTOM_MODEL_VALUE && (
                <input
                  type="text"
                  value={clCustomModel}
                  onChange={(e) => setClCustomModel(e.target.value)}
                  placeholder="Ex.: anthropic/claude-haiku-5.5 ou deepseek/deepseek-v4.1-flash-1214"
                  className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              )}

              <input
                type="text"
                value={clInstructions}
                onChange={(e) => setClInstructions(e.target.value)}
                disabled={generatingCl}
                placeholder="Instrução opcional para a geração (ex.: enfatizar experiência com pagamentos ou tom mais direto)…"
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />

              {clFeedback && (
                <p
                  className={`text-xs ${
                    clFeedback.kind === "ok" ? "text-status-ok" : "text-status-err"
                  }`}
                >
                  {clFeedback.text}
                </p>
              )}

              {clDraft || kit.cover_letter ? (
                <div className="space-y-2">
                  <textarea
                    value={clDraft}
                    onChange={(e) => setClDraft(e.target.value)}
                    rows={10}
                    aria-label="Texto da Carta de Apresentação"
                    className="w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-3 text-sm leading-relaxed text-ink-primary focus:border-accent focus:outline-none"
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
                <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
                  Nenhuma Carta de Apresentação gerada para esta vaga ainda. Clique em{" "}
                  <strong>Gerar Carta</strong> para criar uma versão concisa e ancorada no seu currículo adaptado.
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {/* Interview prep controls */}
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_auto_auto]">
                <Select
                  value={ipModel}
                  onChange={(e) => setIpModel(e.target.value)}
                  disabled={generatingIp}
                  aria-label="Modelo LLM para Interview Prep"
                  className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  {renderModelOptions(kit.recommended_interview_prep_models)}
                </Select>

                <Select
                  value={ipLang}
                  onChange={(e) => setIpLang(e.target.value as MasterResumeSlotId)}
                  disabled={generatingIp}
                  aria-label="Idioma do Interview Prep"
                  className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  <option value="pt">PT-BR</option>
                  <option value="en">EN</option>
                </Select>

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
              </div>

              {ipModel === CUSTOM_MODEL_VALUE && (
                <input
                  type="text"
                  value={ipCustomModel}
                  onChange={(e) => setIpCustomModel(e.target.value)}
                  placeholder="Ex.: anthropic/claude-haiku-5.5 ou deepseek/deepseek-v4.1-flash-1214"
                  className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              )}

              {ipFeedback && (
                <p
                  className={`text-xs ${
                    ipFeedback.kind === "ok" ? "text-status-ok" : "text-status-err"
                  }`}
                >
                  {ipFeedback.text}
                </p>
              )}

              {kit.interview_prep ? (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline pb-2 text-xs">
                    <div className="tabular-nums-mono text-ink-meta">
                      {kit.interview_prep_model && <span>{kit.interview_prep_model}</span>}
                      {kit.interview_prep_updated_at && (
                        <span> · {formatDateShort(kit.interview_prep_updated_at)}</span>
                      )}
                    </div>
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

                  {/* Role Fit Analysis */}
                  {kit.interview_prep.role_fit_analysis.length > 0 && (
                    <div className="space-y-1.5">
                      <h4 className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.06em] text-ink-secondary">
                        <Target className="h-3.5 w-3.5 text-accent" />
                        <span>Análise de Fit com a Vaga</span>
                      </h4>
                      <ul className="space-y-1.5 pl-4 text-xs leading-relaxed text-ink-primary list-disc">
                        {kit.interview_prep.role_fit_analysis.map((item, idx) => (
                          <li key={`fit-${idx}`}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Resume Questions */}
                  {kit.interview_prep.resume_questions.length > 0 && (
                    <div className="space-y-2">
                      <h4 className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.06em] text-ink-secondary">
                        <MessageSquareText className="h-3.5 w-3.5 text-accent" />
                        <span>
                          Perguntas sobre o Currículo (
                          {kit.interview_prep.resume_questions.length})
                        </span>
                      </h4>
                      <div className="space-y-2">
                        {kit.interview_prep.resume_questions.map((q, idx) => (
                          <div
                            key={`rq-${idx}`}
                            className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-3"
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
                    </div>
                  )}

                  {/* Project Follow-ups */}
                  {kit.interview_prep.project_follow_ups.length > 0 && (
                    <div className="space-y-2">
                      <h4 className="text-xs font-medium uppercase tracking-[0.06em] text-ink-secondary">
                        Follow-ups de Projetos & Experiências (
                        {kit.interview_prep.project_follow_ups.length})
                      </h4>
                      <div className="space-y-2">
                        {kit.interview_prep.project_follow_ups.map((q, idx) => (
                          <div
                            key={`pf-${idx}`}
                            className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-3"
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
                    </div>
                  )}

                  {/* Skill Gaps */}
                  {kit.interview_prep.skill_gaps.length > 0 && (
                    <div className="space-y-2">
                      <h4 className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.06em] text-status-warn">
                        <AlertTriangle className="h-3.5 w-3.5" />
                        <span>
                          Gaps para Preparação ({kit.interview_prep.skill_gaps.length})
                        </span>
                      </h4>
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
                    </div>
                  )}

                  {/* Talking Points */}
                  {kit.interview_prep.talking_points.length > 0 && (
                    <div className="space-y-1.5">
                      <h4 className="text-xs font-medium uppercase tracking-[0.06em] text-ink-secondary">
                        Talking Points
                      </h4>
                      <ul className="list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-ink-primary">
                        {kit.interview_prep.talking_points.map((tp, idx) => (
                          <li key={`tp-${idx}`}>{tp}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ) : (
                <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
                  Nenhum roteiro de entrevista gerado ainda. Clique em{" "}
                  <strong>Gerar Preparação</strong> para receber perguntas ancoradas no seu CV, follow-ups de projetos, gaps e talking points.
                </div>
              )}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
