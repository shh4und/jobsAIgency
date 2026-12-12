import {
  AlertTriangle,
  Building2,
  Check,
  CheckCircle2,
  Columns2,
  Copy,
  ExternalLink,
  FileText,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { PlatformBadge, StatusBadge } from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { openExternalUrl } from "../lib/tauri";
import type { JobDetail, JobRecord } from "../lib/types";

export interface HitlReviewPageProps {
  refreshSignal: number;
  pipelineRunning: boolean;
  onLaunchBrowser: (url: string) => Promise<void>;
  onRunApplyRetryHitl: (jobId: string) => Promise<void>;
  onSummaryChanged: () => void;
}

export function HitlReviewPage({
  refreshSignal,
  pipelineRunning,
  onLaunchBrowser,
  onRunApplyRetryHitl,
  onSummaryChanged,
}: HitlReviewPageProps) {
  const [includeCvReady, setIncludeCvReady] = useState(false);
  const [queue, setQueue] = useState<JobRecord[]>([]);
  const [loadingQueue, setLoadingQueue] = useState(false);
  const [queueError, setQueueError] = useState<string | null>(null);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [notes, setNotes] = useState("");
  const [busyAction, setBusyAction] = useState<
    "applied" | "discard" | "retry" | "browser" | null
  >(null);
  const [feedback, setFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);
  const [copiedJd, setCopiedJd] = useState(false);

  const fetchQueue = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingQueue(true);
      setQueueError(null);
      try {
        const hitlRes = await api.listJobs(
          { status: "HITL_PENDING", limit: 100 },
          signal,
        );
        let merged = hitlRes.items;
        if (includeCvReady) {
          const cvRes = await api.listJobs(
            { status: "CV_READY", limit: 100 },
            signal,
          );
          const seen = new Set(merged.map((j) => j.id));
          merged = [...merged, ...cvRes.items.filter((j) => !seen.has(j.id))];
        }
        setQueue(merged);
        setSelectedJobId((prev) => {
          if (prev && merged.some((j) => j.id === prev)) return prev;
          return merged.length > 0 ? merged[0].id : null;
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setQueueError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar fila de revisão.",
        );
      } finally {
        setLoadingQueue(false);
      }
    },
    [includeCvReady],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchQueue(controller.signal);
    return () => controller.abort();
  }, [fetchQueue, refreshSignal]);

  const fetchDetail = useCallback(
    async (jobId: string, signal?: AbortSignal) => {
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const d = await api.getJobDetail(jobId, signal);
        setDetail(d);
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setDetailError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar detalhes da vaga.",
        );
      } finally {
        setLoadingDetail(false);
      }
    },
    [],
  );

  useEffect(() => {
    setNotes("");
    setFeedback(null);
  }, [selectedJobId]);

  useEffect(() => {
    if (!selectedJobId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    void fetchDetail(selectedJobId, controller.signal);
    return () => controller.abort();
  }, [selectedJobId, fetchDetail, refreshSignal]);

  async function handleOpenChromium() {
    if (!detail) return;
    setBusyAction("browser");
    setFeedback(null);
    try {
      await onLaunchBrowser(detail.hitl_url || detail.canonical_url);
      setFeedback({
        kind: "ok",
        text: "Vaga aberta no Chromium lado a lado.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof Error
            ? err.message
            : "Não foi possível abrir o Chromium.",
      });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleMarkStatus(
    nextStatus: "APPLIED" | "TRIAGED_OUT",
    actionKey: "applied" | "discard",
  ) {
    if (!detail) return;
    setBusyAction(actionKey);
    setFeedback(null);
    try {
      await api.updateJobStatus(detail.id, {
        status: nextStatus,
        notes: notes.trim() || undefined,
      });
      setNotes("");
      setFeedback({
        kind: "ok",
        text:
          nextStatus === "APPLIED"
            ? "Vaga marcada como APPLIED."
            : "Vaga descartada (TRIAGED_OUT).",
      });
      onSummaryChanged();
      void fetchQueue();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Erro ao atualizar status da vaga.",
      });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleRetryHitl() {
    if (!detail) return;
    setBusyAction("retry");
    setFeedback(null);
    try {
      await onRunApplyRetryHitl(detail.id);
      setFeedback({
        kind: "ok",
        text: "Reenvio (apply --retry-hitl) iniciado para esta vaga.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Falha ao disparar apply --retry-hitl.",
      });
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCopyJd() {
    if (!detail?.raw_jd) return;
    try {
      await navigator.clipboard.writeText(detail.raw_jd);
      setCopiedJd(true);
      setTimeout(() => setCopiedJd(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  }

  const hitlCount = queue.filter((j) => j.status === "HITL_PENDING").length;

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {/* Left narrow queue */}
      <aside className="flex w-[280px] shrink-0 flex-col border-r border-border bg-base/50 xl:w-[300px]">
        <div className="space-y-2 border-b border-border bg-surface/70 p-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <ShieldAlert className="h-4 w-4 text-accent-amber" />
              <span className="text-xs font-semibold text-ink">
                Fila de Revisão
              </span>
              <span className="tabular-nums-mono rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                {hitlCount}
              </span>
            </div>
            <button
              type="button"
              disabled={loadingQueue}
              onClick={() => void fetchQueue()}
              title="Atualizar fila"
              className="rounded-md border border-border bg-elevated p-1 text-ink-secondary transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loadingQueue ? "animate-spin" : ""}`}
              />
            </button>
          </div>

          <label className="flex cursor-pointer select-none items-center justify-between rounded-lg border border-border bg-base px-2.5 py-1.5 text-[11px] text-ink-secondary">
            <span>Incluir vagas CV_READY</span>
            <input
              type="checkbox"
              checked={includeCvReady}
              onChange={(e) => setIncludeCvReady(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-border accent-blue-500"
            />
          </label>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          {queueError && (
            <div className="m-1 rounded-lg border border-rose-500/35 bg-rose-500/10 p-2.5 text-xs text-rose-300">
              {queueError}
            </div>
          )}

          {loadingQueue && queue.length === 0 ? (
            <div className="flex h-36 items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Carregando fila...</span>
            </div>
          ) : queue.length === 0 ? (
            <div className="flex h-48 flex-col items-center justify-center px-4 text-center">
              <CheckCircle2 className="h-7 w-7 text-accent-emerald/80" />
              <p className="mt-2 text-xs font-medium text-ink">
                Fila HITL zerada
              </p>
              <p className="mt-1 text-[11px] text-ink-muted">
                {includeCvReady
                  ? "Nenhuma vaga em HITL_PENDING ou CV_READY."
                  : "Ative 'Incluir vagas CV_READY' acima para revisar currículos prontos."}
              </p>
            </div>
          ) : (
            <div className="space-y-1.5">
              {queue.map((job) => {
                const selected = job.id === selectedJobId;
                return (
                  <button
                    key={job.id}
                    type="button"
                    onClick={() => setSelectedJobId(job.id)}
                    className={`w-full rounded-lg border p-2.5 text-left transition-colors ${
                      selected
                        ? "border-amber-500/50 bg-elevated shadow-xs"
                        : "border-border/80 bg-surface/80 hover:border-border-strong hover:bg-elevated/60"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-1.5">
                      <span className="line-clamp-2 text-xs font-medium leading-snug text-ink">
                        {job.title || "Vaga sem título"}
                      </span>
                      <StatusBadge status={job.status} size="xs" showDot={false} />
                    </div>
                    <div className="mt-1 flex items-center gap-1 text-[11px] text-ink-secondary">
                      <Building2 className="h-3 w-3 shrink-0 text-ink-muted" />
                      <span className="truncate">
                        {job.company || "Empresa não informada"}
                      </span>
                    </div>
                    {job.hitl_reason && (
                      <p className="mt-1.5 line-clamp-2 rounded border border-amber-500/20 bg-amber-500/8 px-1.5 py-1 text-[10.5px] leading-snug text-amber-200/90">
                        {job.hitl_reason}
                      </p>
                    )}
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <PlatformBadge platform={job.source_platform} />
                      <div className="tabular-nums-mono flex items-center gap-1.5 text-[10px] text-ink-muted">
                        {job.has_pdf && (
                          <FileText className="h-3 w-3 text-violet-300" />
                        )}
                        {job.match_score !== null && (
                          <span className="text-cyan-300">
                            M:{job.match_score}
                          </span>
                        )}
                        {job.ats_score !== null && (
                          <span className="text-violet-300">
                            ATS:{job.ats_score}
                          </span>
                        )}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </aside>

      {/* Right workspace: Action bar + side-by-side JD & PDF */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {!selectedJobId ? (
          <div className="flex h-full flex-col items-center justify-center p-6 text-center">
            <ShieldAlert className="h-8 w-8 text-ink-muted" />
            <p className="mt-2 text-sm font-medium text-ink-secondary">
              Nenhuma vaga selecionada para revisão
            </p>
            <p className="mt-1 max-w-sm text-xs text-ink-muted">
              Quando o agente encontrar uma pergunta sensível, CAPTCHA ou etapa que exija confirmação humana, a vaga aparecerá automaticamente aqui.
            </p>
          </div>
        ) : loadingDetail && !detail ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>Carregando vaga...</span>
          </div>
        ) : detailError ? (
          <div className="m-4 rounded-lg border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-300">
            {detailError}
          </div>
        ) : detail ? (
          <>
            {/* Top action bar */}
            <div className="shrink-0 space-y-2.5 border-b border-border bg-surface/80 p-3.5">
              <div className="flex flex-col gap-2.5">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={detail.status} size="sm" />
                    <PlatformBadge platform={detail.source_platform} />
                    {detail.match_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-[11px] text-cyan-300">
                        Match {detail.match_score}
                      </span>
                    )}
                    {detail.ats_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-[11px] text-violet-300">
                        ATS {detail.ats_score}
                      </span>
                    )}
                  </div>
                  <h2 className="mt-1.5 text-sm font-semibold leading-snug text-ink">
                    {detail.title || "Vaga sem título"}
                    <span className="font-normal text-ink-secondary">
                      {" "}
                      · {detail.company || "Empresa não informada"}
                    </span>
                  </h2>
                </div>

                {/* Primary HITL actions */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleOpenChromium()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1.5 text-xs font-medium text-cyan-200 transition-colors hover:bg-cyan-500/25 disabled:opacity-50"
                  >
                    {busyAction === "browser" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Columns2 className="h-3.5 w-3.5" />
                    )}
                    <span>Abrir no Chromium</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleMarkStatus("APPLIED", "applied")}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1.5 text-xs font-medium text-emerald-200 transition-colors hover:bg-emerald-500/25 disabled:opacity-50"
                  >
                    {busyAction === "applied" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    )}
                    <span>Marcar APPLIED</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null || pipelineRunning}
                    onClick={() => void handleRetryHitl()}
                    title={
                      pipelineRunning
                        ? "Aguarde a execução atual do pipeline terminar"
                        : "Dispara apply --retry-hitl para esta vaga"
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-blue-500/15 px-2.5 py-1.5 text-xs font-medium text-blue-200 transition-colors hover:bg-blue-500/25 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {busyAction === "retry" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3.5 w-3.5" />
                    )}
                    <span>Reenviar (Apply --retry-hitl)</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void handleMarkStatus("TRIAGED_OUT", "discard")
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/12 px-2.5 py-1.5 text-xs font-medium text-rose-300 transition-colors hover:bg-rose-500/22 disabled:opacity-50"
                  >
                    {busyAction === "discard" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5" />
                    )}
                    <span>Descartar (TRIAGED_OUT)</span>
                  </button>
                </div>
              </div>

              {/* HITL reason alert banner */}
              {detail.hitl_reason && (
                <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/12 px-3 py-2 text-xs text-amber-200">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <div className="min-w-0 flex-1">
                    <span className="font-semibold text-amber-300">
                      Motivo HITL:{" "}
                    </span>
                    <span className="whitespace-pre-wrap">
                      {detail.hitl_reason}
                    </span>
                  </div>
                </div>
              )}

              {detail.last_error && (
                <div className="flex items-start gap-2 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="truncate font-mono text-[11px]">
                    {detail.last_error}
                  </span>
                </div>
              )}

              {/* Optional notes input + feedback */}
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Notas opcionais ao marcar APPLIED ou descartar..."
                  className="min-w-[240px] flex-1 rounded-lg border border-border bg-base px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-muted focus:border-accent-blue focus:outline-none"
                />
                {feedback && (
                  <span
                    className={`text-xs font-medium ${
                      feedback.kind === "ok"
                        ? "text-emerald-300"
                        : "text-rose-300"
                    }`}
                  >
                    {feedback.text}
                  </span>
                )}
              </div>
            </div>

            {/* Side-by-side split: JD + Triage (Left) | PDF Preview (Right) */}
            <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-hidden p-3 xl:grid-cols-2">
              {/* Left column: JD + Triage reasoning + Missing requirements */}
              <div className="panel-surface flex min-h-0 flex-col overflow-hidden rounded-xl">
                <div className="flex shrink-0 items-center justify-between border-b border-border px-3.5 py-2">
                  <span className="text-xs font-semibold text-ink">
                    Descrição da Vaga &amp; Triagem
                  </span>
                  <div className="flex items-center gap-1.5">
                    {detail.raw_jd && (
                      <button
                        type="button"
                        onClick={() => void handleCopyJd()}
                        className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[10.5px] text-ink-secondary hover:bg-hover hover:text-ink"
                      >
                        {copiedJd ? (
                          <>
                            <Check className="h-3 w-3 text-accent-emerald" />
                            <span>Copiado</span>
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            <span>Copiar JD</span>
                          </>
                        )}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() =>
                        void openExternalUrl(
                          detail.hitl_url || detail.canonical_url,
                        )
                      }
                      className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[10.5px] text-ink-secondary hover:bg-hover hover:text-ink"
                    >
                      <ExternalLink className="h-3 w-3" />
                      <span>URL</span>
                    </button>
                  </div>
                </div>

                <div className="flex-1 space-y-3 overflow-y-auto p-3.5">
                  {detail.triage_reasoning && (
                    <div className="rounded-lg border border-border bg-base/80 p-3">
                      <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-ink-muted">
                        Raciocínio da Triagem
                      </h3>
                      <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-ink">
                        {detail.triage_reasoning}
                      </p>
                    </div>
                  )}

                  {detail.missing_requirements.length > 0 && (
                    <div className="rounded-lg border border-border bg-base/80 p-3">
                      <h3 className="text-[10.5px] font-semibold uppercase tracking-wider text-ink-muted">
                        Requisitos Ausentes ({detail.missing_requirements.length})
                      </h3>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {detail.missing_requirements.map((req, idx) => (
                          <span
                            key={`${req}-${idx}`}
                            className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-200"
                          >
                            {req}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  <div>
                    <h3 className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-ink-muted">
                      Job Description ({detail.raw_jd_length} chars)
                    </h3>
                    {detail.raw_jd ? (
                      <div className="rounded-lg border border-border bg-base p-3 text-xs leading-relaxed whitespace-pre-wrap text-ink">
                        {detail.raw_jd}
                      </div>
                    ) : (
                      <div className="rounded-lg border border-dashed border-border bg-base/40 p-4 text-center text-xs text-ink-muted">
                        JD indisponível para esta vaga.
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Right column: Embedded PDF preview */}
              <div className="panel-surface flex min-h-0 flex-col overflow-hidden rounded-xl">
                <div className="flex shrink-0 items-center justify-between border-b border-border px-3.5 py-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-violet-400" />
                    <span className="truncate text-xs font-semibold text-ink">
                      Preview do Currículo (PDF)
                    </span>
                  </div>
                  {detail.has_pdf && (
                    <button
                      type="button"
                      onClick={() =>
                        void openExternalUrl(getJobPdfUrl(detail.id))
                      }
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-border bg-elevated px-2 py-0.5 text-[10.5px] text-ink-secondary hover:bg-hover hover:text-ink"
                    >
                      <ExternalLink className="h-3 w-3" />
                      <span>Abrir PDF</span>
                    </button>
                  )}
                </div>

                {detail.has_pdf ? (
                  <div className="relative flex min-h-0 flex-1 flex-col bg-base">
                    <iframe
                      key={detail.id}
                      src={getJobPdfUrl(detail.id)}
                      title={`Currículo PDF - ${detail.title ?? detail.id}`}
                      className="h-full w-full flex-1 bg-white"
                    />
                    <div className="flex shrink-0 items-center justify-between border-t border-border bg-surface px-3 py-1.5 text-[10.5px] text-ink-muted">
                      <span className="truncate font-mono">
                        {detail.pdf_path ?? `curriculo_${detail.id}.pdf`}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          void openExternalUrl(getJobPdfUrl(detail.id))
                        }
                        className="shrink-0 text-accent-blue hover:underline"
                      >
                        Fallback externo
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="flex flex-1 flex-col items-center justify-center p-6 text-center">
                    <FileText className="h-8 w-8 text-ink-muted" />
                    <p className="mt-2 text-xs font-medium text-ink-secondary">
                      Nenhum PDF gerado para esta vaga
                    </p>
                    <p className="mt-1 max-w-xs text-[11px] text-ink-muted">
                      Execute a etapa <code className="text-ink">build-cv</code>{" "}
                      para gerar o currículo adaptado antes de aplicar.
                    </p>
                  </div>
                )}
              </div>
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
