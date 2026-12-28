import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Columns2,
  Copy,
  FileText,
  Globe,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DuplicateBadge } from "../components/DuplicateBadge";
import { PdfViewer } from "../components/PdfViewer";
import { Select } from "../components/Select";
import { PlatformBadge, StatusBadge } from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { parseHitlReason } from "../lib/hitlParser";
import type {
  HasPdfFilter,
  JobDetail,
  JobRecord,
  JobSortBy,
  JobTagFilter,
  SortDir,
} from "../lib/types";

const SPLIT_STORAGE_KEY = "job-agent:hitl-split-pct";
const MIN_SPLIT_PCT = 30;
const MAX_SPLIT_PCT = 70;
const DEFAULT_SPLIT_PCT = 50;

type WorkspaceMode = "split" | "jd" | "pdf";

function readStoredSplitPct(): number {
  try {
    const raw = window.localStorage.getItem(SPLIT_STORAGE_KEY);
    if (!raw) return DEFAULT_SPLIT_PCT;
    const parsed = Number.parseFloat(raw);
    if (!Number.isFinite(parsed)) return DEFAULT_SPLIT_PCT;
    return Math.max(MIN_SPLIT_PCT, Math.min(MAX_SPLIT_PCT, parsed));
  } catch {
    return DEFAULT_SPLIT_PCT;
  }
}

function getInitialWorkspaceMode(): WorkspaceMode {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "split";
  }
  return window.matchMedia("(min-width: 1280px)").matches ? "split" : "jd";
}

function compareJobs(
  a: JobRecord,
  b: JobRecord,
  sortBy: JobSortBy,
  sortDir: SortDir,
): number {
  const factor = sortDir === "asc" ? 1 : -1;
  const val = (job: JobRecord): string | number | null => {
    switch (sortBy) {
      case "updated_at":
        return job.updated_at || null;
      case "created_at":
        return job.created_at || null;
      case "title":
        return job.title?.trim().toLowerCase() || null;
      case "source_platform":
        return job.source_platform?.trim().toLowerCase() || null;
      case "match_score":
        return job.match_score;
      case "ats_score":
        return job.ats_score;
    }
  };
  const va = val(a);
  const vb = val(b);
  if (va === null && vb === null) return 0;
  if (va === null) return 1; // NULLS LAST
  if (vb === null) return -1;
  if (typeof va === "number" && typeof vb === "number") {
    return (va - vb) * factor;
  }
  return String(va).localeCompare(String(vb)) * factor;
}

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
  const [sortBy, setSortBy] = useState<JobSortBy>("updated_at");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [hasPdfFilter, setHasPdfFilter] = useState<HasPdfFilter>("all");
  const [tagFilter, setTagFilter] = useState<JobTagFilter>("all");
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
  const [reexportingPdf, setReexportingPdf] = useState(false);
  const [reasonExpanded, setReasonExpanded] = useState(false);
  const [dismissingDuplicateIds, setDismissingDuplicateIds] = useState<
    Record<string, boolean>
  >({});

  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>(
    getInitialWorkspaceMode,
  );
  const [splitPct, setSplitPct] = useState<number>(readStoredSplitPct);
  const [isDraggingSplit, setIsDraggingSplit] = useState(false);

  const splitContainerRef = useRef<HTMLDivElement | null>(null);
  const prevDetailRef = useRef<{ id: string; updatedAt: string } | null>(null);
  const lastRefreshSignalRef = useRef(refreshSignal);

  const fetchQueue = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingQueue(true);
      setQueueError(null);
      try {
        const sharedQuery = {
          limit: 100,
          sort_by: sortBy,
          sort_dir: sortDir,
          has_pdf: hasPdfFilter,
          tag: tagFilter,
        };
        const hitlRes = await api.listJobs(
          { status: "HITL_PENDING", ...sharedQuery },
          signal,
        );
        let merged = hitlRes.items;
        if (includeCvReady) {
          const cvRes = await api.listJobs(
            { status: "CV_READY", ...sharedQuery },
            signal,
          );
          const seen = new Set(merged.map((j) => j.id));
          merged = [...merged, ...cvRes.items.filter((j) => !seen.has(j.id))];
          merged.sort((a, b) => compareJobs(a, b, sortBy, sortDir));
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
    [includeCvReady, sortBy, sortDir, hasPdfFilter, tagFilter],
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
    setReasonExpanded(false);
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

  // Persist split percentage
  useEffect(() => {
    try {
      window.localStorage.setItem(SPLIT_STORAGE_KEY, String(Math.round(splitPct)));
    } catch {
      // ignore storage errors
    }
  }, [splitPct]);

  // Drag handler for horizontal split divider
  useEffect(() => {
    if (!isDraggingSplit) return;

    function handleMouseMove(e: MouseEvent) {
      const container = splitContainerRef.current;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0) return;
      const nextPct = ((e.clientX - rect.left) / rect.width) * 100;
      setSplitPct(Math.max(MIN_SPLIT_PCT, Math.min(MAX_SPLIT_PCT, nextPct)));
    }

    function handleMouseUp() {
      setIsDraggingSplit(false);
    }

    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", handleMouseUp);
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", handleMouseUp);
    };
  }, [isDraggingSplit]);

  async function handleOpenChromium(urlOverride?: string) {
    if (!detail) return;
    const targetUrl = urlOverride || detail.hitl_url || detail.canonical_url;
    setBusyAction("browser");
    setFeedback(null);
    try {
      await onLaunchBrowser(targetUrl);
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
            ? "Candidatura confirmada como enviada."
            : "Vaga descartada da fila.",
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
        text: "Nova tentativa do agente iniciada para esta vaga.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Falha ao retentar o agente para esta vaga.",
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

  async function handleDismissDuplicate(jobId: string) {
    if (dismissingDuplicateIds[jobId]) return;
    setDismissingDuplicateIds((prev) => ({ ...prev, [jobId]: true }));
    const previousQueue = queue;
    const previousDetail = detail;

    setQueue((prev) =>
      prev.map((j) =>
        j.id === jobId
          ? { ...j, duplicate_dismissed: true, possible_duplicate_of: null }
          : j,
      ),
    );
    setDetail((prev) =>
      prev && prev.id === jobId
        ? { ...prev, duplicate_dismissed: true, possible_duplicate_of: null }
        : prev,
    );

    try {
      const res = await api.dismissJobDuplicate(jobId, true);
      const clearedSet = new Set(res.cleared_job_ids);
      setQueue((prev) =>
        prev.map((j) =>
          clearedSet.has(j.id)
            ? {
                ...j,
                duplicate_dismissed:
                  j.id === jobId ? true : j.duplicate_dismissed,
                possible_duplicate_of: null,
              }
            : j,
        ),
      );
      setDetail((prev) => {
        if (!prev) return prev;
        if (prev.id === jobId) return res.job;
        if (clearedSet.has(prev.id)) {
          return { ...prev, possible_duplicate_of: null };
        }
        return prev;
      });
      const needsResync = previousQueue.some(
        (j) =>
          !clearedSet.has(j.id) && j.possible_duplicate_of?.id === jobId,
      );
      if (needsResync) {
        void fetchQueue();
        if (selectedJobId && !clearedSet.has(selectedJobId)) {
          void fetchDetail(selectedJobId);
        }
      }
    } catch (err) {
      setQueue(previousQueue);
      setDetail(previousDetail);
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível dispensar o alerta de duplicata.",
      });
    } finally {
      setDismissingDuplicateIds((prev) => {
        const next = { ...prev };
        delete next[jobId];
        return next;
      });
    }
  }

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
        text: `PDF re-exportado pelo motor nativo (${kb} KB).`,
      });
      onSummaryChanged();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível re-exportar o PDF pelo motor nativo.",
      });
    } finally {
      setReexportingPdf(false);
    }
  }

  const parsedHitl = useMemo(
    () => parseHitlReason(detail?.hitl_reason ?? ""),
    [detail?.hitl_reason],
  );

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

  const showJdPane = workspaceMode === "split" || workspaceMode === "jd";
  const showPdfPane = workspaceMode === "split" || workspaceMode === "pdf";

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {/* Left narrow queue */}
      <aside className="flex w-[272px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[292px]">
        <div className="space-y-2.5 border-b border-hairline bg-surface-1 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-status-warn" />
              <span className="text-xs font-medium text-ink-primary">
                Fila de Revisão
              </span>
              <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg">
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

          <label
            title="Incluir vagas com status CV_READY na fila"
            className="flex cursor-pointer select-none items-center justify-between rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-secondary"
          >
            <span>Incluir prontos para envio</span>
            <input
              type="checkbox"
              checked={includeCvReady}
              onChange={(e) => setIncludeCvReady(e.target.checked)}
              className="h-3.5 w-3.5"
            />
          </label>

          {/* Sort controls */}
          <div className="flex items-center gap-1">
            <Select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as JobSortBy)}
              aria-label="Ordenar fila HITL"
              className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              <option value="updated_at">Atualização</option>
              <option value="ats_score">ATS Score</option>
              <option value="match_score">Match Score</option>
              <option value="title">Título (A–Z)</option>
              <option value="source_platform">Plataforma</option>
              <option value="created_at">Criação</option>
            </Select>
            <button
              type="button"
              onClick={() =>
                setSortDir((prev) => (prev === "desc" ? "asc" : "desc"))
              }
              aria-label="Alternar direção da ordenação HITL"
              title={sortDir === "desc" ? "Decrescente" : "Crescente"}
              className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-1.5 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
            >
              {sortDir === "desc" ? (
                <ArrowDown className="h-3.5 w-3.5" />
              ) : (
                <ArrowUp className="h-3.5 w-3.5" />
              )}
            </button>
          </div>

          {/* PDF + Tag quick filters */}
          <div className="flex items-center gap-1.5">
            <Select
              value={hasPdfFilter}
              onChange={(e) => setHasPdfFilter(e.target.value as HasPdfFilter)}
              aria-label="Filtrar fila HITL por PDF"
              className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              <option value="all">PDF: Todos</option>
              <option value="true">Com PDF</option>
              <option value="false">Sem PDF</option>
            </Select>
            <button
              type="button"
              aria-pressed={tagFilter === "possible_duplicate"}
              onClick={() =>
                setTagFilter((prev) =>
                  prev === "possible_duplicate" ? "all" : "possible_duplicate",
                )
              }
              title="Filtrar apenas possíveis duplicatas"
              className={`inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border px-2 py-1 text-xs font-medium transition-colors ${
                tagFilter === "possible_duplicate"
                  ? "border-status-warn/60 bg-status-warn/18 text-status-warn-fg"
                  : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
              }`}
            >
              <AlertTriangle className="h-3 w-3" />
              <span>Duplicatas</span>
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto">
          {queueError && (
            <div className="m-2.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-2.5 text-xs text-status-err-fg">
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
              <p className="mt-1 text-xs text-ink-muted">
                {includeCvReady
                  ? "Nenhuma vaga aguardando revisão ou pronta para envio."
                  : "Ative 'Incluir prontos para envio' acima para revisar currículos prontos."}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-hairline">
              {queue.map((job) => {
                const selected = job.id === selectedJobId;
                return (
                  <div
                    key={job.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => setSelectedJobId(job.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setSelectedJobId(job.id);
                      }
                    }}
                    className={`w-full cursor-pointer border-l-2 px-3.5 py-3 text-left transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent ${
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
                    <div className="mt-1 flex items-center gap-1 text-xs text-ink-secondary">
                      <Building2 className="h-3 w-3 shrink-0 text-ink-muted" />
                      <span className="editorial-byline truncate text-xs">
                        {job.company || "Empresa não informada"}
                      </span>
                    </div>
                    {job.hitl_reason && (
                      <p className="mt-1.5 line-clamp-2 rounded-[var(--radius-control)] border border-status-warn/25 bg-status-warn/10 px-2 py-1 text-[0.6875rem] leading-snug text-status-warn-fg">
                        {job.hitl_reason}
                      </p>
                    )}
                    {job.possible_duplicate_of && (
                      <div className="mt-1.5">
                        <DuplicateBadge
                          duplicate={job.possible_duplicate_of}
                          size="xs"
                          dismissing={Boolean(dismissingDuplicateIds[job.id])}
                          onDismiss={() => void handleDismissDuplicate(job.id)}
                        />
                      </div>
                    )}
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <PlatformBadge platform={job.source_platform} />
                      <div className="tabular-nums-mono flex items-center gap-2 text-[0.6875rem] text-ink-muted">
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
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </aside>

      {/* Right workspace: Compact editorial action bar + resizable JD & PDF */}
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
          <div className="m-4 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-4 text-xs text-status-err-fg">
            {detailError}
          </div>
        ) : detail ? (
          <>
            {/* Top action bar (compact to maximize vertical JD/PDF space) */}
            <div className="shrink-0 space-y-2.5 border-b border-hairline bg-surface-1/75 px-5 py-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={detail.status} size="xs" />
                    <PlatformBadge platform={detail.source_platform} />
                    {detail.possible_duplicate_of && (
                      <DuplicateBadge
                        duplicate={detail.possible_duplicate_of}
                        size="xs"
                        dismissing={Boolean(dismissingDuplicateIds[detail.id])}
                        onDismiss={() => void handleDismissDuplicate(detail.id)}
                      />
                    )}
                    {detail.match_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-xs text-ink-secondary">
                        Match {detail.match_score}
                      </span>
                    )}
                    {detail.ats_score !== null && (
                      <span className="tabular-nums-mono whitespace-nowrap text-xs text-ink-secondary">
                        · ATS {detail.ats_score}
                      </span>
                    )}
                  </div>
                  <h2 className="editorial-headline editorial-title-long mt-1 text-2xl text-ink-primary lg:text-[1.75rem]">
                    {detail.title || "Vaga sem título"}{" "}
                    <span className="editorial-byline text-[1.0625rem] lg:text-xl">
                      — {detail.company || "Empresa não informada"}
                    </span>
                  </h2>
                </div>

                {/* Primary HITL actions — clean domain verbs, enums/flags in title tooltips */}
                <div className="flex flex-wrap items-center gap-1.5 pt-1">
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleOpenChromium()}
                    title={
                      detail.hitl_url && detail.hitl_url !== detail.canonical_url
                        ? `Abre URL HITL: ${detail.hitl_url}`
                        : `Abre vaga: ${detail.canonical_url}`
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-opacity hover:opacity-90 disabled:opacity-50"
                  >
                    {busyAction === "browser" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Globe className="h-3.5 w-3.5" />
                    )}
                    <span>Abrir Chromium</span>
                  </button>

                  {detail.hitl_url &&
                    detail.hitl_url !== detail.canonical_url && (
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() =>
                          void handleOpenChromium(detail.canonical_url)
                        }
                        title={`Abre link original da vaga: ${detail.canonical_url}`}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:opacity-50"
                      >
                        <Globe className="h-3.5 w-3.5 text-ink-secondary" />
                        <span>Link da vaga</span>
                      </button>
                    )}

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleMarkStatus("APPLIED", "applied")}
                    title="Marcar vaga como APPLIED"
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-ok/40 bg-status-ok/14 px-2.5 py-1.5 text-xs font-medium text-status-ok-fg transition-colors hover:bg-status-ok/22 disabled:opacity-50"
                  >
                    {busyAction === "applied" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    )}
                    <span>Confirmar envio</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null || pipelineRunning}
                    onClick={() => void handleRetryHitl()}
                    title={
                      pipelineRunning
                        ? "Aguarde a execução atual do pipeline terminar"
                        : "Executar apply --retry-hitl para esta vaga"
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {busyAction === "retry" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3.5 w-3.5 text-accent" />
                    )}
                    <span>Retentar agente</span>
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void handleMarkStatus("TRIAGED_OUT", "discard")
                    }
                    title="Mover vaga para TRIAGED_OUT"
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-2.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/22 disabled:opacity-50"
                  >
                    {busyAction === "discard" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5" />
                    )}
                    <span>Descartar</span>
                  </button>
                </div>
              </div>

              {/* Compact HITL reason banner with line-clamp-2 + blocker chips */}
              {parsedHitl.summary && (
                <div className="rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/10 px-3 py-2 text-xs text-status-warn-fg">
                  <div className="flex items-start gap-2">
                    <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <p
                          className={`min-w-0 flex-1 whitespace-pre-wrap leading-relaxed ${
                            !reasonExpanded && parsedHitl.isTruncatable
                              ? "line-clamp-2"
                              : ""
                          }`}
                        >
                          <span className="font-medium text-status-warn-fg">
                            Motivo HITL:{" "}
                          </span>
                          <span>{parsedHitl.summary}</span>
                        </p>
                        {parsedHitl.isTruncatable && (
                          <button
                            type="button"
                            onClick={() => setReasonExpanded((v) => !v)}
                            className="inline-flex shrink-0 items-center gap-0.5 rounded-[var(--radius-control)] border border-status-warn/35 bg-canvas/50 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg transition-colors hover:bg-canvas"
                          >
                            {reasonExpanded ? (
                              <>
                                <span>Recolher</span>
                                <ChevronUp className="h-3 w-3" />
                              </>
                            ) : (
                              <>
                                <span>Expandir</span>
                                <ChevronDown className="h-3 w-3" />
                              </>
                            )}
                          </button>
                        )}
                      </div>

                      {parsedHitl.chips.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          {parsedHitl.chips.map((chip) => (
                            <span
                              key={chip}
                              className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-canvas/70 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg"
                            >
                              {chip}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )}

              {detail.last_error && (
                <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-3 py-1.5 text-xs text-status-err-fg">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="truncate font-mono text-xs">
                    {detail.last_error}
                  </span>
                </div>
              )}

              {/* Notes input + workspace layout mode switcher */}
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Notas opcionais ao confirmar envio ou descartar..."
                  className="min-w-[200px] flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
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

                <div
                  role="group"
                  aria-label="Modo de visualização do workspace"
                  className="ml-auto inline-flex shrink-0 items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5 text-xs"
                >
                  {(
                    [
                      { id: "split", label: "Lado a lado", icon: Columns2 },
                      { id: "jd", label: "JD / Triagem", icon: null },
                      { id: "pdf", label: "Currículo PDF", icon: null },
                    ] as const
                  ).map((mode) => {
                    const active = workspaceMode === mode.id;
                    const Icon = mode.icon;
                    return (
                      <button
                        key={mode.id}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setWorkspaceMode(mode.id)}
                        className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2 py-0.5 font-medium transition-colors ${
                          active
                            ? "bg-surface-2 text-ink-primary"
                            : "text-ink-muted hover:text-ink-primary"
                        }`}
                      >
                        {Icon && <Icon className="h-3 w-3" />}
                        <span>{mode.label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            {/* Resizable split or single-pane workspace: JD + Triage | PDF Preview */}
            <div
              ref={splitContainerRef}
              className="flex min-h-0 flex-1 overflow-hidden"
            >
              {/* Left pane: JD + Triage reasoning + Missing requirements */}
              {showJdPane && (
                <div
                  style={
                    workspaceMode === "split"
                      ? { width: `${splitPct}%` }
                      : undefined
                  }
                  className={`flex min-h-0 min-w-0 flex-col overflow-hidden bg-canvas ${
                    workspaceMode === "split" ? "shrink-0" : "flex-1"
                  }`}
                >
                  <div className="flex shrink-0 items-center justify-between border-b border-hairline bg-surface-1/60 px-4 py-2">
                    <span className="text-xs font-medium text-ink-primary">
                      Descrição da Vaga &amp; Triagem
                    </span>
                    <div className="flex items-center gap-1.5">
                      {detail.raw_jd && (
                        <button
                          type="button"
                          onClick={() => void handleCopyJd()}
                          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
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
                          void onLaunchBrowser(
                            detail.hitl_url || detail.canonical_url,
                          )
                        }
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                      >
                        <Globe className="h-3 w-3" />
                        <span>Chromium</span>
                      </button>
                    </div>
                  </div>

                  <div className="flex-1 space-y-5 overflow-y-auto p-5">
                    {detail.triage_reasoning && (
                      <div className="border-b border-hairline pb-4">
                        <h3 className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Raciocínio da Triagem
                        </h3>
                        <p className="editorial-prose mt-2 whitespace-pre-wrap text-sm text-ink-primary">
                          {detail.triage_reasoning}
                        </p>
                      </div>
                    )}

                    {detail.missing_requirements.length > 0 && (
                      <div className="border-b border-hairline pb-4">
                        <h3 className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Requisitos Ausentes ({detail.missing_requirements.length})
                        </h3>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {detail.missing_requirements.map((req, idx) => (
                            <span
                              key={`${req}-${idx}`}
                              className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/12 px-2 py-0.5 text-xs text-status-warn-fg"
                            >
                              {req}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    <div>
                      <h3 className="mb-2 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                        Job Description ({detail.raw_jd_length} chars)
                      </h3>
                      {detail.raw_jd ? (
                        <div className="editorial-prose whitespace-pre-wrap text-sm text-ink-primary">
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
              )}

              {/* Resizable divider handle (split mode only) */}
              {workspaceMode === "split" && (
                <div
                  role="separator"
                  aria-orientation="vertical"
                  aria-label="Redimensionar painéis JD e PDF"
                  aria-valuemin={MIN_SPLIT_PCT}
                  aria-valuemax={MAX_SPLIT_PCT}
                  aria-valuenow={Math.round(splitPct)}
                  tabIndex={0}
                  title="Arraste para redimensionar (duplo clique para 50/50)"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setIsDraggingSplit(true);
                  }}
                  onDoubleClick={() => setSplitPct(DEFAULT_SPLIT_PCT)}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowLeft") {
                      e.preventDefault();
                      setSplitPct((p) => Math.max(MIN_SPLIT_PCT, p - 2));
                    } else if (e.key === "ArrowRight") {
                      e.preventDefault();
                      setSplitPct((p) => Math.min(MAX_SPLIT_PCT, p + 2));
                    } else if (e.key === "Home") {
                      e.preventDefault();
                      setSplitPct(MIN_SPLIT_PCT);
                    } else if (e.key === "End") {
                      e.preventDefault();
                      setSplitPct(MAX_SPLIT_PCT);
                    }
                  }}
                  className={`group relative flex w-1.5 shrink-0 cursor-col-resize items-center justify-center border-x border-hairline transition-colors ${
                    isDraggingSplit
                      ? "bg-accent/40"
                      : "bg-surface-1 hover:bg-accent/25"
                  }`}
                >
                  <span className="h-8 w-[2px] bg-hairline-strong transition-colors group-hover:bg-accent" />
                </div>
              )}

              {/* Right pane: Embedded PDF preview */}
              {showPdfPane && (
                <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-surface-1/30">
                  <div className="flex shrink-0 items-center justify-between border-b border-hairline bg-surface-1/60 px-4 py-2">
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
                          title="Re-renderiza o PDF a partir do currículo adaptado salvo, sem re-executar o LLM"
                          className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:border-accent/50 hover:text-ink-primary disabled:opacity-50"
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
                          className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                        >
                          <Globe className="h-3 w-3" />
                          <span>PDF no Chromium</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {detail.has_pdf ? (
                    <div className="relative flex min-h-0 flex-1 flex-col bg-canvas">
                      <PdfViewer
                        key={detail.id}
                        url={pdfUrl}
                        className="min-h-0 flex-1"
                        fill
                      />
                      <div className="flex shrink-0 items-center justify-between border-t border-hairline bg-surface-1 px-3.5 py-1.5 text-[0.6875rem] text-ink-muted">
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
                      <p className="mt-1 max-w-xs text-xs text-ink-muted">
                        Execute a etapa <code className="text-ink-primary">build-cv</code>{" "}
                        para gerar o currículo adaptado antes de aplicar.
                      </p>
                    </div>
                  )}
                </div>
              )}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
