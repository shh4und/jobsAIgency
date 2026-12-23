import {
  AlertTriangle,
  Building2,
  Check,
  CheckCircle2,
  Copy,
  FileText,
  Globe,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { PlatformBadge, StatusBadge } from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { PdfViewer } from "../components/PdfViewer";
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
  const [pdfRefreshNonce, setPdfRefreshNonce] = useState(0);
  const prevDetailRef = useRef<{ id: string; updatedAt: string } | null>(null);
  const lastRefreshSignalRef = useRef(refreshSignal);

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
    async (
      jobId: string,
      signal?: AbortSignal,
      options?: { forcePdfReload?: boolean },
    ) => {
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const d = await api.getJobDetail(jobId, signal);
        const prev = prevDetailRef.current;
        prevDetailRef.current = { id: d.id, updatedAt: d.updated_at };
        setDetail(d);
        if (
          options?.forcePdfReload &&
          prev &&
          prev.id === d.id &&
          prev.updatedAt === d.updated_at
        ) {
          setPdfRefreshNonce((n) => n + 1);
        }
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
    setPdfRefreshNonce(0);
  }, [selectedJobId]);

  useEffect(() => {
    const isRefreshBump = refreshSignal !== lastRefreshSignalRef.current;
    lastRefreshSignalRef.current = refreshSignal;
    if (!selectedJobId) {
      prevDetailRef.current = null;
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    void fetchDetail(selectedJobId, controller.signal, {
      forcePdfReload: isRefreshBump,
    });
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
        text: "Vaga aberta no Chromium.",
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

  const [reexportingPdf, setReexportingPdf] = useState(false);

  async function handleReexportPdf() {
    if (!detail) return;
    setReexportingPdf(true);
    setFeedback(null);
    try {
      const res = await api.reexportJobPdf(detail.id);
      setPdfRefreshNonce((n) => n + 1);
      await fetchDetail(detail.id, undefined, { forcePdfReload: true });
      const kb = Math.max(1, Math.round(res.bytes / 1024));
      setFeedback({
        kind: "ok",
        text: `PDF re-exportado pelo Resume-Matcher (${kb} KB).`,
      });
      onSummaryChanged();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível re-exportar o PDF pelo Resume-Matcher.",
      });
    } finally {
      setReexportingPdf(false);
    }
  }

  const tailoredResumeId = (() => {
    const raw = detail?.ats_details;
    if (!raw || typeof raw !== "object") return null;
    const id = (raw as Record<string, unknown>).tailored_resume_id;
    return typeof id === "string" && id.trim() ? id.trim() : null;
  })();

  const hitlCount = queue.filter((j) => j.status === "HITL_PENDING").length;
  const pdfCacheKey = detail
    ? pdfRefreshNonce > 0
      ? `${detail.updated_at}-${pdfRefreshNonce}`
      : detail.updated_at
    : undefined;
  const pdfUrl = detail ? getJobPdfUrl(detail.id, { cacheKey: pdfCacheKey }) : "";

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {/* Left narrow queue */}
      <aside className="flex w-[280px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[300px]">
        <div className="space-y-2.5 border-b border-hairline bg-surface-1 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-status-warn" />
              <span className="text-xs font-medium text-ink-primary">
                Fila de Revisão
              </span>
              <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[10px] font-medium text-[#deb16a]">
                {hitlCount}
              </span>
            </div>
            <button
              type="button"
              disabled={loadingQueue}
              onClick={() => {
                void fetchQueue();
                if (selectedJobId) {
                  void fetchDetail(selectedJobId, undefined, {
                    forcePdfReload: true,
                  });
                }
              }}
              title="Atualizar fila"
              className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loadingQueue ? "animate-spin" : ""}`}
              />
            </button>
          </div>

          <label className="flex cursor-pointer select-none items-center justify-between rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-[11px] text-ink-secondary">
            <span>Incluir vagas CV_READY</span>
            <input
              type="checkbox"
              checked={includeCvReady}
              onChange={(e) => setIncludeCvReady(e.target.checked)}
              className="h-3.5 w-3.5"
            />
          </label>
        </div>

        <div className="flex-1 overflow-y-auto">
          {queueError && (
            <div className="m-2.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-2.5 text-xs text-[#e49691]">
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
              <CheckCircle2 className="h-6 w-6 text-status-ok" />
              <p className="mt-2 text-xs font-medium text-ink-primary">
                Fila HITL zerada
              </p>
              <p className="mt-1 text-[11px] text-ink-muted">
                {includeCvReady
                  ? "Nenhuma vaga em HITL_PENDING ou CV_READY."
                  : "Ative 'Incluir vagas CV_READY' acima para revisar currículos prontos."}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-hairline">
              {queue.map((job) => {
                const selected = job.id === selectedJobId;
                return (
                  <button
                    key={job.id}
                    type="button"
                    onClick={() => setSelectedJobId(job.id)}
                    className={`w-full border-l-2 px-3.5 py-3 text-left transition-colors ${
                      selected
                        ? "border-l-accent bg-surface-2"
                        : "border-l-transparent bg-transparent hover:bg-surface-2/50"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-1.5">
                      <span className="line-clamp-2 text-xs font-medium leading-snug text-ink-primary">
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
                      <p className="mt-1.5 line-clamp-2 rounded-[var(--radius-control)] border border-status-warn/25 bg-status-warn/10 px-2 py-1 text-[10.5px] leading-snug text-[#deb16a]">
                        {job.hitl_reason}
                      </p>
                    )}
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <PlatformBadge platform={job.source_platform} />
                      <div className="tabular-nums-mono flex items-center gap-2 text-[10.5px] text-ink-muted">
                        {job.has_pdf && (
                          <FileText className="h-3 w-3 text-accent" />
                        )}
                        {job.match_score !== null && (
                          <span className="text-ink-secondary">
                            M {job.match_score}
                          </span>
                        )}
                        {job.ats_score !== null && (
                          <span className="text-ink-secondary">
                            ATS {job.ats_score}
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
          <div className="m-4 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-4 text-xs text-[#e49691]">
            {detailError}
          </div>
        ) : detail ? (
          <>
            {/* Top action bar */}
            <div className="shrink-0 space-y-3 border-b border-hairline bg-surface-1/70 px-5 py-4">
              <div className="flex flex-col gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={detail.status} size="sm" />
                    <PlatformBadge platform={detail.source_platform} />
                    {detail.match_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-[11px] text-ink-secondary">
                        Match {detail.match_score}
                      </span>
                    )}
                    {detail.ats_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-[11px] text-ink-secondary">
                        · ATS {detail.ats_score}
                      </span>
                    )}
                  </div>
                  <h2 className="font-editorial mt-1.5 text-xl font-medium leading-snug text-ink-primary">
                    {detail.title || "Vaga sem título"}
                    <span className="font-sans text-sm font-normal text-ink-secondary">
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
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-opacity hover:opacity-90 disabled:opacity-50"
                  >
                    {busyAction === "browser" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Globe className="h-3.5 w-3.5" />
                    )}
                    <span>Abrir Chromium</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleMarkStatus("APPLIED", "applied")}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-ok/40 bg-status-ok/14 px-2.5 py-1.5 text-xs font-medium text-[#86bd99] transition-colors hover:bg-status-ok/22 disabled:opacity-50"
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
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {busyAction === "retry" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3.5 w-3.5 text-accent" />
                    )}
                    <span>Reenviar (Apply --retry-hitl)</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void handleMarkStatus("TRIAGED_OUT", "discard")
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-2.5 py-1.5 text-xs font-medium text-[#e49691] transition-colors hover:bg-status-err/22 disabled:opacity-50"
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
                <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 px-3 py-2 text-xs text-[#e5c185]">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
                  <div className="editorial-prose min-w-0 flex-1">
                    <span className="font-medium text-[#deb16a]">
                      Motivo HITL:{" "}
                    </span>
                    <span className="whitespace-pre-wrap">
                      {detail.hitl_reason}
                    </span>
                  </div>
                </div>
              )}

              {detail.last_error && (
                <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-3 py-2 text-xs text-[#e49691]">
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
                  className="min-w-[240px] flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
                {feedback && (
                  <span
                    className={`text-xs font-medium ${
                      feedback.kind === "ok"
                        ? "text-status-ok"
                        : "text-status-err"
                    }`}
                  >
                    {feedback.text}
                  </span>
                )}
              </div>
            </div>

            {/* Side-by-side split: JD + Triage (Left) | PDF Preview (Right) */}
            <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-hairline overflow-hidden xl:grid-cols-2 xl:divide-x xl:divide-y-0">
              {/* Left column: JD + Triage reasoning + Missing requirements */}
              <div className="flex min-h-0 flex-col overflow-hidden bg-canvas">
                <div className="flex shrink-0 items-center justify-between border-b border-hairline bg-surface-1/60 px-4 py-2.5">
                  <span className="text-xs font-medium text-ink-primary">
                    Descrição da Vaga &amp; Triagem
                  </span>
                  <div className="flex items-center gap-1.5">
                    {detail.raw_jd && (
                      <button
                        type="button"
                        onClick={() => void handleCopyJd()}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                      >
                        {copiedJd ? (
                          <>
                            <Check className="h-3 w-3 text-status-ok" />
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
                        void onLaunchBrowser(detail.hitl_url || detail.canonical_url)
                      }
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                    >
                      <Globe className="h-3 w-3" />
                      <span>Chromium</span>
                    </button>
                  </div>
                </div>

                <div className="flex-1 space-y-5 overflow-y-auto p-5">
                  {detail.triage_reasoning && (
                    <div className="border-b border-hairline pb-4">
                      <h3 className="text-[10.5px] font-medium uppercase tracking-wider text-ink-muted">
                        Raciocínio da Triagem
                      </h3>
                      <p className="editorial-prose mt-2 whitespace-pre-wrap text-[13px] text-ink-primary">
                        {detail.triage_reasoning}
                      </p>
                    </div>
                  )}

                  {detail.missing_requirements.length > 0 && (
                    <div className="border-b border-hairline pb-4">
                      <h3 className="text-[10.5px] font-medium uppercase tracking-wider text-ink-muted">
                        Requisitos Ausentes ({detail.missing_requirements.length})
                      </h3>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {detail.missing_requirements.map((req, idx) => (
                          <span
                            key={`${req}-${idx}`}
                            className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/12 px-2 py-0.5 text-[11px] text-[#deb16a]"
                          >
                            {req}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  <div>
                    <h3 className="mb-2 text-[10.5px] font-medium uppercase tracking-wider text-ink-muted">
                      Job Description ({detail.raw_jd_length} chars)
                    </h3>
                    {detail.raw_jd ? (
                      <div className="editorial-prose whitespace-pre-wrap text-[13px] text-ink-primary">
                        {detail.raw_jd}
                      </div>
                    ) : (
                      <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
                        JD indisponível para esta vaga.
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Right column: Embedded PDF preview */}
              <div className="flex min-h-0 flex-col overflow-hidden bg-surface-1/30">
                <div className="flex shrink-0 items-center justify-between border-b border-hairline bg-surface-1/60 px-4 py-2.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                    <span className="truncate text-xs font-medium text-ink-primary">
                      Preview do Currículo (PDF)
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {tailoredResumeId && (
                      <button
                        type="button"
                        disabled={reexportingPdf}
                        onClick={() => void handleReexportPdf()}
                        title="Baixa novamente o PDF oficial do Resume-Matcher sem re-executar o LLM"
                        className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary hover:border-accent/50 hover:text-ink-primary disabled:opacity-50"
                      >
                        <RefreshCw
                          className={`h-3 w-3 text-accent ${reexportingPdf ? "animate-spin" : ""}`}
                        />
                        <span>
                          {reexportingPdf ? "Re-exportando..." : "Re-exportar PDF"}
                        </span>
                      </button>
                    )}
                    {detail.has_pdf && (
                      <button
                        type="button"
                        onClick={() => void onLaunchBrowser(pdfUrl)}
                        className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                      >
                        <Globe className="h-3 w-3" />
                        <span>PDF no Chromium</span>
                      </button>
                    )}
                  </div>
                </div>

                {detail.has_pdf ? (
                  <div className="relative flex min-h-0 flex-1 flex-col bg-canvas">
                    <PdfViewer key={detail.id} url={pdfUrl} className="min-h-0 flex-1" fill />
                    <div className="flex shrink-0 items-center justify-between border-t border-hairline bg-surface-1 px-3.5 py-1.5 text-[10.5px] text-ink-muted">
                      <span className="truncate font-mono">
                        {detail.pdf_path ?? `curriculo_${detail.id}.pdf`}
                      </span>
                      <button
                        type="button"
                        onClick={() => void onLaunchBrowser(pdfUrl)}
                        className="shrink-0 text-accent hover:underline"
                      >
                        Abrir no Navegador
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="flex flex-1 flex-col items-center justify-center p-6 text-center">
                    <FileText className="h-7 w-7 text-ink-muted" />
                    <p className="mt-2 text-xs font-medium text-ink-secondary">
                      Nenhum PDF gerado para esta vaga
                    </p>
                    <p className="mt-1 max-w-xs text-[11px] text-ink-muted">
                      Execute a etapa <code className="text-ink-primary">build-cv</code>{" "}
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
