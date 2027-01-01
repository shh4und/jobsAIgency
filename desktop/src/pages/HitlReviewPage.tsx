import { Loader2, PanelLeftOpen, ShieldAlert } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HitlBlockerBanner } from "../components/hitl/HitlBlockerBanner";
import { HitlJdPane } from "../components/hitl/HitlJdPane";
import { HitlPdfPane } from "../components/hitl/HitlPdfPane";
import { HitlQueueSidebar } from "../components/hitl/HitlQueueSidebar";
import {
  type HitlWorkspaceMode,
  HitlWorkspaceHeader,
} from "../components/hitl/HitlWorkspaceHeader";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import type { AgentPromptRequest } from "../lib/agentPrompts";
import { getHitlOrigin, parseHitlReason } from "../lib/hitlParser";
import { pushNotification } from "../lib/notifications";
import type {
  HasPdfFilter,
  JobDetail,
  JobRecord,
  JobSortBy,
  JobTagFilter,
  SortDir,
} from "../lib/types";

const SPLIT_STORAGE_KEY = "job-agent:hitl-split-pct";
const QUEUE_COLLAPSED_STORAGE_KEY = "job-agent:hitl-queue-collapsed";
const MIN_SPLIT_PCT = 30;
const MAX_SPLIT_PCT = 70;
const DEFAULT_SPLIT_PCT = 50;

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

function readStoredQueueCollapsed(): boolean {
  try {
    return window.localStorage.getItem(QUEUE_COLLAPSED_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function getInitialWorkspaceMode(): HitlWorkspaceMode {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "split";
  }
  return window.matchMedia("(min-width: 1280px)").matches ? "split" : "jd";
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("[contenteditable='true']"));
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
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  onLaunchBrowser: (url: string) => Promise<void>;
  onRunApplyRetryHitl: (jobId: string) => Promise<void>;
  onSummaryChanged: () => void;
}

export function HitlReviewPage({
  refreshSignal,
  pipelineRunning,
  agentMode = false,
  onOpenAgentPrompt,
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

  const [busyAction, setBusyAction] = useState<
    "applied" | "approve" | "discard" | "retry" | "browser" | null
  >(null);
  const [copiedJd, setCopiedJd] = useState(false);
  const [pdfRefreshNonce, setPdfRefreshNonce] = useState(0);
  const [reexportingPdf, setReexportingPdf] = useState(false);
  const [reasonExpanded, setReasonExpanded] = useState(false);
  const [dismissingDuplicateIds, setDismissingDuplicateIds] = useState<
    Record<string, boolean>
  >({});

  const [queueCollapsed, setQueueCollapsed] = useState<boolean>(
    readStoredQueueCollapsed,
  );
  const [workspaceMode, setWorkspaceMode] = useState<HitlWorkspaceMode>(
    getInitialWorkspaceMode,
  );
  const [splitPct, setSplitPct] = useState<number>(readStoredSplitPct);
  const [isDraggingSplit, setIsDraggingSplit] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [headerOverlayOpen, setHeaderOverlayOpen] = useState(false);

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
      window.localStorage.setItem(
        SPLIT_STORAGE_KEY,
        String(Math.round(splitPct)),
      );
    } catch {
      // ignore storage errors
    }
  }, [splitPct]);

  // Persist queue collapse preference
  useEffect(() => {
    try {
      window.localStorage.setItem(
        QUEUE_COLLAPSED_STORAGE_KEY,
        queueCollapsed ? "1" : "0",
      );
    } catch {
      // ignore storage errors
    }
  }, [queueCollapsed]);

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

  const currentIndex = useMemo(
    () => (selectedJobId ? queue.findIndex((j) => j.id === selectedJobId) : -1),
    [queue, selectedJobId],
  );

  const handleSelectPrev = useCallback(() => {
    if (currentIndex > 0) {
      setSelectedJobId(queue[currentIndex - 1].id);
    }
  }, [currentIndex, queue]);

  const handleSelectNext = useCallback(() => {
    if (currentIndex >= 0 && currentIndex < queue.length - 1) {
      setSelectedJobId(queue[currentIndex + 1].id);
    }
  }, [currentIndex, queue]);

  const handleOpenChromium = useCallback(
    async (urlOverride?: string) => {
      if (!detail) return;
      const targetUrl = urlOverride || detail.hitl_url || detail.canonical_url;
      setBusyAction("browser");
      try {
        await onLaunchBrowser(targetUrl);
        pushNotification(
          {
            category: "system",
            kind: "success",
            title: "Vaga aberta no Chromium.",
          },
          { durationMs: 3200, recordInHistory: false },
        );
      } catch (err) {
        pushNotification(
          {
            category: "system",
            kind: "error",
            title: "Erro ao abrir Chromium",
            body:
              err instanceof Error
                ? err.message
                : "Não foi possível abrir o Chromium.",
          },
          { recordInHistory: false },
        );
      } finally {
        setBusyAction(null);
      }
    },
    [detail, onLaunchBrowser],
  );

  async function handleMarkStatus(
    nextStatus: "APPLIED" | "TRIAGED_IN" | "TRIAGED_OUT",
    actionKey: "applied" | "approve" | "discard",
    notes?: string,
  ) {
    if (!detail) return;
    setBusyAction(actionKey);
    try {
      await api.updateJobStatus(detail.id, {
        status: nextStatus,
        notes: notes?.trim() || undefined,
      });
      const successTitle =
        nextStatus === "APPLIED"
          ? "Candidatura confirmada como enviada."
          : nextStatus === "TRIAGED_IN"
            ? "Vaga aprovada na triagem (TRIAGED_IN)."
            : "Vaga descartada da fila.";
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: successTitle,
        },
        { durationMs: 3500, recordInHistory: false },
      );
      onSummaryChanged();
      void fetchQueue();
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao atualizar status da vaga",
          body: err instanceof ApiError ? err.message : undefined,
        },
        { recordInHistory: false },
      );
    } finally {
      setBusyAction(null);
    }
  }

  async function handleRetryHitl() {
    if (!detail) return;
    if (agentMode && onOpenAgentPrompt) {
      onOpenAgentPrompt({
        task: "apply_assist",
        jobId: detail.id,
        jobTitle: detail.title,
        company: detail.company,
        hitlReason: detail.hitl_reason,
        hitlUrl: detail.hitl_url ?? detail.canonical_url,
      });
      return;
    }
    setBusyAction("retry");
    try {
      await onRunApplyRetryHitl(detail.id);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Nova tentativa do agente iniciada para esta vaga.",
        },
        { durationMs: 3500, recordInHistory: false },
      );
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Falha ao retentar o agente",
          body: err instanceof ApiError ? err.message : undefined,
        },
        { recordInHistory: false },
      );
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

  async function handleCopyPdfPath() {
    if (!detail) return;
    const path = detail.pdf_path ?? `curriculo_${detail.id}.pdf`;
    try {
      await navigator.clipboard.writeText(path);
      pushNotification(
        {
          category: "system",
          kind: "info",
          title: "Caminho do PDF copiado.",
          body: path,
        },
        { durationMs: 2800, recordInHistory: false },
      );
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
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Não foi possível dispensar o alerta de duplicata",
          body: err instanceof ApiError ? err.message : undefined,
        },
        { recordInHistory: false },
      );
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
    try {
      const res = await api.reexportJobPdf(detail.id);
      setPdfRefreshNonce((n) => n + 1);
      await fetchDetail(detail.id, undefined, { forcePdfReload: true });
      const kb = Math.max(1, Math.round(res.bytes / 1024));
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: `PDF re-exportado pelo motor nativo (${kb} KB).`,
        },
        { durationMs: 3500, recordInHistory: false },
      );
      onSummaryChanged();
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao re-exportar PDF",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível re-exportar o PDF pelo motor nativo.",
        },
        { recordInHistory: false },
      );
    } finally {
      setReexportingPdf(false);
    }
  }

  // Keyboard shortcuts for rapid HITL triage
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (filtersOpen || headerOverlayOpen) return;
      if (isEditableTarget(e.target)) return;

      const key = e.key.toLowerCase();
      if (e.key === "[") {
        e.preventDefault();
        setQueueCollapsed((prev) => !prev);
      } else if (key === "j") {
        e.preventDefault();
        handleSelectNext();
      } else if (key === "k") {
        e.preventDefault();
        handleSelectPrev();
      } else if (key === "1" && detail?.has_pdf) {
        e.preventDefault();
        setWorkspaceMode("split");
      } else if (key === "2" && detail?.has_pdf) {
        e.preventDefault();
        setWorkspaceMode("jd");
      } else if (key === "3" && detail?.has_pdf) {
        e.preventDefault();
        setWorkspaceMode("pdf");
      } else if (key === "o" && detail && busyAction === null) {
        e.preventDefault();
        void handleOpenChromium();
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    filtersOpen,
    headerOverlayOpen,
    handleSelectNext,
    handleSelectPrev,
    detail,
    busyAction,
    handleOpenChromium,
  ]);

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

  const activeFilterCount =
    (includeCvReady ? 1 : 0) +
    (sortBy !== "updated_at" || sortDir !== "desc" ? 1 : 0) +
    (hasPdfFilter !== "all" ? 1 : 0) +
    (tagFilter !== "all" ? 1 : 0);

  const handleResetFilters = () => {
    setIncludeCvReady(false);
    setSortBy("updated_at");
    setSortDir("desc");
    setHasPdfFilter("all");
    setTagFilter("all");
  };

  const hitlCount = queue.filter((j) => j.status === "HITL_PENDING").length;
  const pdfCacheKey = detail
    ? pdfRefreshNonce > 0
      ? `${detail.updated_at}-${pdfRefreshNonce}`
      : detail.updated_at
    : undefined;
  const pdfUrl = detail ? getJobPdfUrl(detail.id, { cacheKey: pdfCacheKey }) : "";

  const hitlOrigin = useMemo(
    () => (detail ? getHitlOrigin(detail) : "apply"),
    [detail],
  );

  const hasPdf = Boolean(detail?.has_pdf);
  const effectiveWorkspaceMode: HitlWorkspaceMode = hasPdf
    ? workspaceMode
    : "jd";
  const showJdPane =
    effectiveWorkspaceMode === "split" || effectiveWorkspaceMode === "jd";
  const showPdfPane =
    hasPdf &&
    (effectiveWorkspaceMode === "split" || effectiveWorkspaceMode === "pdf");

  return (
    <div className="flex h-full min-h-0 overflow-hidden">
      {/* Collapsible left queue */}
      {!queueCollapsed && (
        <HitlQueueSidebar
          queue={queue}
          hitlCount={hitlCount}
          selectedJobId={selectedJobId}
          onSelectJob={setSelectedJobId}
          loading={loadingQueue}
          error={queueError}
          onRefresh={() => {
            void fetchQueue();
            if (selectedJobId) {
              void fetchDetail(selectedJobId, undefined, {
                forcePdfReload: true,
              });
            }
          }}
          onCollapse={() => setQueueCollapsed(true)}
          includeCvReady={includeCvReady}
          onIncludeCvReadyChange={setIncludeCvReady}
          sortBy={sortBy}
          onSortByChange={setSortBy}
          sortDir={sortDir}
          onToggleSortDir={() =>
            setSortDir((prev) => (prev === "desc" ? "asc" : "desc"))
          }
          hasPdfFilter={hasPdfFilter}
          onHasPdfFilterChange={setHasPdfFilter}
          tagFilter={tagFilter}
          onToggleDuplicateTag={() =>
            setTagFilter((prev) =>
              prev === "possible_duplicate" ? "all" : "possible_duplicate",
            )
          }
          activeFilterCount={activeFilterCount}
          onResetFilters={handleResetFilters}
          onFiltersOpenChange={setFiltersOpen}
        />
      )}

      {/* Right workspace: Compact header + unified blocker banner + JD/PDF split */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {!selectedJobId ? (
          <div className="flex h-full flex-col items-center justify-center p-6 text-center">
            <ShieldAlert className="h-8 w-8 text-ink-muted" />
            <p className="mt-2 text-sm font-medium text-ink-secondary">
              Nenhuma vaga selecionada para revisão
            </p>
            <p className="mt-1 max-w-sm text-xs text-ink-muted">
              Quando o agente encontrar uma pergunta sensível, CAPTCHA ou etapa
              que exija confirmação humana, a vaga aparecerá automaticamente
              aqui.
            </p>
            {queueCollapsed && (
              <button
                type="button"
                onClick={() => setQueueCollapsed(false)}
                className="mt-3 inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50"
              >
                <PanelLeftOpen className="h-3.5 w-3.5" />
                <span>Expandir fila</span>
              </button>
            )}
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
            <HitlWorkspaceHeader
              detail={detail}
              hitlOrigin={hitlOrigin}
              queueCollapsed={queueCollapsed}
              onExpandQueue={() => setQueueCollapsed(false)}
              currentIndex={currentIndex}
              queueLength={queue.length}
              onSelectPrev={handleSelectPrev}
              onSelectNext={handleSelectNext}
              workspaceMode={effectiveWorkspaceMode}
              onWorkspaceModeChange={setWorkspaceMode}
              busyAction={busyAction}
              pipelineRunning={pipelineRunning}
              reexportingPdf={reexportingPdf}
              canReexportPdf={Boolean(tailoredResumeId)}
              dismissingDuplicate={Boolean(dismissingDuplicateIds[detail.id])}
              onDismissDuplicate={() => void handleDismissDuplicate(detail.id)}
              onOpenChromium={(urlOverride) =>
                void handleOpenChromium(urlOverride)
              }
              onConfirmApplied={(notes) =>
                handleMarkStatus("APPLIED", "applied", notes)
              }
              onConfirmApprove={(notes) =>
                handleMarkStatus("TRIAGED_IN", "approve", notes)
              }
              onConfirmDiscard={(notes) =>
                handleMarkStatus("TRIAGED_OUT", "discard", notes)
              }
              onRetryHitl={() => void handleRetryHitl()}
              onReexportPdf={() => void handleReexportPdf()}
              onOpenPdfInChromium={() => void onLaunchBrowser(pdfUrl)}
              onCopyJd={() => void handleCopyJd()}
              onCopyPdfPath={() => void handleCopyPdfPath()}
              copiedJd={copiedJd}
              onOverlayOpenChange={setHeaderOverlayOpen}
            />

            <HitlBlockerBanner
              parsedHitl={parsedHitl}
              lastError={detail.last_error}
              expanded={reasonExpanded}
              onToggleExpanded={() => setReasonExpanded((v) => !v)}
            />

            {/* Resizable split or single-pane workspace: JD + Triage | PDF Preview */}
            <div
              ref={splitContainerRef}
              className="flex min-h-0 flex-1 overflow-hidden"
            >
              {showJdPane && (
                <HitlJdPane
                  detail={detail}
                  copiedJd={copiedJd}
                  onCopyJd={() => void handleCopyJd()}
                  style={
                    effectiveWorkspaceMode === "split"
                      ? { width: `${splitPct}%` }
                      : undefined
                  }
                  className={
                    effectiveWorkspaceMode === "split" ? "shrink-0" : "flex-1"
                  }
                />
              )}

              {hasPdf && effectiveWorkspaceMode === "split" && (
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

              {showPdfPane && (
                <HitlPdfPane
                  detail={detail}
                  pdfUrl={pdfUrl}
                  canReexportPdf={Boolean(tailoredResumeId)}
                  reexportingPdf={reexportingPdf}
                  onReexportPdf={() => void handleReexportPdf()}
                />
              )}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
