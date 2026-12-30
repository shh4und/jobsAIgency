import { useVirtualizer } from "@tanstack/react-virtual";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Calendar,
  Check,
  Clock,
  Code2,
  Copy,
  FileText,
  Filter,
  Globe,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AddJobModal } from "../components/AddJobModal";
import { CopyableText } from "../components/CopyableText";
import { DuplicateBadge } from "../components/DuplicateBadge";
import { EditorialJsonView } from "../components/EditorialJsonView";
import { JobCareerKitPanel } from "../components/JobCareerKitPanel";
import { PdfSplitButton } from "../components/PdfSplitButton";
import { PdfViewer } from "../components/PdfViewer";
import { Select } from "../components/Select";
import {
  JOB_STATUS_META,
  PlatformBadge,
  StatusBadge,
  getPlatformLabel,
} from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { parseJobError } from "../lib/errorParser";
import { isTauri, renderCoverLetterPdfTypst, revealInFileManager } from "../lib/tauri";
import {
  JOB_STATUSES,
  SOURCE_PLATFORMS,
  type BulkUpdateJobStatusResponse,
  type HasPdfFilter,
  type JobDetail,
  type JobRecord,
  type JobSortBy,
  type JobStatus,
  type JobTagFilter,
  type PipelineRunRequest,
  type PipelineStep,
  type SortDir,
  type SourcePlatform,
  type SummaryResponse,
} from "../lib/types";
import type { SettingsTab } from "./SettingsPage";

const BATCH_SIZE = 200;
const LOAD_MORE_THRESHOLD = 30;

const ATS_SUBSCORE_LABELS: Record<string, string> = {
  keyword_match: "Correspondência de Keywords",
  skills_coverage: "Cobertura de Skills",
  section_completeness: "Completude de Seções",
  date_consistency: "Consistência de Datas",
};

const ATS_OVERALL_KEYS = new Set(["overall_score", "score", "total_score"]);

interface ParsedAtsDetails {
  overallScore: number | null;
  subScores: Array<{ key: string; label: string; value: number; pct: number }>;
  missingKeywords: string[];
}

function humanizeKey(key: string): string {
  return key
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function parseAtsDetails(
  raw: Record<string, unknown> | null | undefined,
  fallbackScore: number | null,
): ParsedAtsDetails {
  if (!raw || typeof raw !== "object") {
    return { overallScore: fallbackScore, subScores: [], missingKeywords: [] };
  }

  let overallScore: number | null = fallbackScore;
  if (typeof raw.overall_score === "number" && Number.isFinite(raw.overall_score)) {
    overallScore = raw.overall_score;
  } else if (typeof raw.score === "number" && Number.isFinite(raw.score)) {
    overallScore = raw.score;
  }

  const rawEntries: Array<[string, number]> = [];
  if (
    raw.sub_scores &&
    typeof raw.sub_scores === "object" &&
    !Array.isArray(raw.sub_scores)
  ) {
    for (const [k, v] of Object.entries(raw.sub_scores as Record<string, unknown>)) {
      if (typeof v === "number" && Number.isFinite(v)) {
        rawEntries.push([k, v]);
      }
    }
  } else {
    for (const [k, v] of Object.entries(raw)) {
      if (ATS_OVERALL_KEYS.has(k)) continue;
      if (typeof v === "number" && Number.isFinite(v)) {
        rawEntries.push([k, v]);
      }
    }
  }

  const isUnitScale =
    rawEntries.length > 0 &&
    rawEntries.every(([, v]) => v >= 0 && v <= 1) &&
    rawEntries.some(([, v]) => v > 0 && v < 1);

  const subScores = rawEntries.map(([key, value]) => {
    const normalized = isUnitScale ? value * 100 : value;
    const pct = Math.max(0, Math.min(100, normalized));
    return {
      key,
      label: ATS_SUBSCORE_LABELS[key] ?? humanizeKey(key),
      value: normalized,
      pct,
    };
  });

  const missingKeywords: string[] = [];
  if (Array.isArray(raw.missing_keywords)) {
    for (const item of raw.missing_keywords) {
      if (typeof item === "string" && item.trim().length > 0) {
        missingKeywords.push(item.trim());
      }
    }
  }

  return { overallScore, subScores, missingKeywords };
}

function formatScore(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const EXPIRING_SOON_MS = 3 * 24 * 60 * 60 * 1000;

function formatShortDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  const match = DATE_ONLY_RE.exec(trimmed);
  if (match) {
    return `${match[3]}/${match[2]}/${match[1]}`;
  }
  const d = new Date(trimmed);
  if (Number.isNaN(d.getTime())) return trimmed;
  return d.toLocaleDateString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

function getPostedDateInfo(
  postedAt: string | null | undefined,
  source: string | null | undefined,
): { label: string; tooltip: string; approximate: boolean } | null {
  const formatted = formatShortDate(postedAt);
  if (!formatted) return null;
  const normalizedSource = (source ?? "").trim().toLowerCase();
  const approximate =
    normalizedSource === "dom_relative" || normalizedSource === "email_date";
  const label = approximate
    ? `Publicada ~${formatted}`
    : `Publicada em ${formatted}`;

  let tooltip: string;
  switch (normalizedSource) {
    case "json_ld":
      tooltip = "Data de publicação extraída via JSON-LD da vaga (exata).";
      break;
    case "dom_exact":
      tooltip = "Data de publicação extraída diretamente da página da vaga (exata).";
      break;
    case "dom_relative":
      tooltip =
        "Data de publicação estimada a partir de texto relativo na página (aproximada).";
      break;
    case "email_date":
      tooltip =
        "Data de publicação estimada pela data do alerta por e-mail (aproximada).";
      break;
    case "manual":
      tooltip = "Data de publicação informada manualmente.";
      break;
    default:
      tooltip = normalizedSource
        ? `Fonte da data de publicação: ${source}`
        : "Data de publicação da vaga.";
      break;
  }

  return { label, tooltip, approximate };
}

function getExpiresDateInfo(
  expiresAt: string | null | undefined,
): {
  label: string;
  tooltip: string;
  urgency: "normal" | "soon" | "expired";
} | null {
  const formatted = formatShortDate(expiresAt);
  if (!formatted || !expiresAt) return null;
  const trimmed = expiresAt.trim();
  const match = DATE_ONLY_RE.exec(trimmed);
  const targetMs = match
    ? new Date(
        Number(match[1]),
        Number(match[2]) - 1,
        Number(match[3]),
        23,
        59,
        59,
        999,
      ).getTime()
    : new Date(trimmed).getTime();

  let urgency: "normal" | "soon" | "expired" = "normal";
  let tooltip = `Prazo de candidatura até ${formatted}.`;

  if (Number.isFinite(targetMs)) {
    const diffMs = targetMs - Date.now();
    if (diffMs < 0) {
      urgency = "expired";
      tooltip = `Prazo de candidatura expirado em ${formatted}.`;
    } else if (diffMs <= EXPIRING_SOON_MS) {
      urgency = "soon";
      tooltip = `Prazo de candidatura próximo — encerra em ${formatted}.`;
    }
  }

  return {
    label: `Encerra em ${formatted}`,
    tooltip,
    urgency,
  };
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("[contenteditable='true']"));
}

function inferRetryRequest(
  detail: JobDetail,
  parsedStage: PipelineStep | null,
): PipelineRunRequest {
  const step: PipelineStep =
    parsedStage ??
    (detail.status === "CV_READY" ||
    detail.status === "HITL_PENDING" ||
    detail.status === "ERROR"
      ? "apply"
      : detail.status === "TRIAGED_IN"
        ? "build-cv"
        : detail.status === "JD_FETCHED"
          ? "triage"
          : "fetch-jd");

  if (step === "apply") {
    return {
      step: "apply",
      job_id: detail.id,
      retry_errors: true,
      retry_hitl: detail.status === "HITL_PENDING",
    };
  }
  return {
    step,
    job_id: detail.id,
  };
}

export interface JobsPageProps {
  initialStatus?: JobStatus | "ALL";
  summary?: SummaryResponse | null;
  refreshSignal: number;
  onLaunchBrowser: (url: string) => Promise<void>;
  onSummaryChanged: () => void;
  onRunStep?: (request: PipelineRunRequest) => Promise<void>;
  onNavigateToSettings?: (tab?: SettingsTab) => void;
}

export function JobsPage({
  initialStatus = "ALL",
  summary,
  refreshSignal,
  onLaunchBrowser,
  onSummaryChanged,
  onRunStep,
  onNavigateToSettings,
}: JobsPageProps) {
  const [statusFilter, setStatusFilter] = useState<JobStatus | "ALL">(
    initialStatus,
  );
  const [platformFilter, setPlatformFilter] = useState<SourcePlatform | "all">(
    "all",
  );
  const [sortBy, setSortBy] = useState<JobSortBy>("updated_at");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [hasPdfFilter, setHasPdfFilter] = useState<HasPdfFilter>("all");
  const [tagFilter, setTagFilter] = useState<JobTagFilter>("all");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingList, setLoadingList] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [statusDraft, setStatusDraft] = useState<JobStatus>("NEW");
  const [statusNotes, setStatusNotes] = useState("");
  const [updatingStatus, setUpdatingStatus] = useState(false);
  const [reexportingPdf, setReexportingPdf] = useState(false);
  const [retryingError, setRetryingError] = useState(false);
  const [copiedError, setCopiedError] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);

  const [showInlinePdf, setShowInlinePdf] = useState(false);
  const [pdfRefreshNonce, setPdfRefreshNonce] = useState(0);
  const [showAtsJson, setShowAtsJson] = useState(false);
  const [copiedJd, setCopiedJd] = useState(false);

  const [editingMeta, setEditingMeta] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [companyDraft, setCompanyDraft] = useState("");
  const [savingMeta, setSavingMeta] = useState(false);
  const [dismissingDuplicateIds, setDismissingDuplicateIds] = useState<
    Record<string, boolean>
  >({});
  const [addModalOpen, setAddModalOpen] = useState(false);

  // Bulk selection state (F4)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [excludedIds, setExcludedIds] = useState<Set<string>>(() => new Set());
  const [bulkStatusTarget, setBulkStatusTarget] =
    useState<JobStatus>("TRIAGED_OUT");
  const [bulkNotes, setBulkNotes] = useState("");
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const [bulkConfirmOpen, setBulkConfirmOpen] = useState(false);
  const [bulkSummary, setBulkSummary] =
    useState<BulkUpdateJobStatusResponse | null>(null);
  const [bulkError, setBulkError] = useState<string | null>(null);

  const listScrollRef = useRef<HTMLDivElement | null>(null);
  const selectAllCheckboxRef = useRef<HTMLInputElement | null>(null);
  const lastClickedIndexRef = useRef<number | null>(null);
  const loadingMoreRef = useRef(false);
  const prevDetailRef = useRef<{ id: string; updatedAt: string } | null>(null);
  const lastRefreshSignalRef = useRef(refreshSignal);

  // Sync external initialStatus navigation (e.g., from Dashboard funnel click)
  useEffect(() => {
    setStatusFilter(initialStatus);
  }, [initialStatus]);

  // Debounce search query
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
    }, 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  // Reset bulk selection when active filters change
  useEffect(() => {
    setSelectedIds(new Set());
    setSelectAllMatching(false);
    setExcludedIds(new Set());
    setBulkConfirmOpen(false);
    lastClickedIndexRef.current = null;
  }, [statusFilter, platformFilter, debouncedQuery, hasPdfFilter, tagFilter]);

  const fetchBatch = useCallback(
    async (
      nextOffset: number,
      mode: "replace" | "append",
      signal?: AbortSignal,
    ) => {
      if (mode === "append") {
        if (loadingMoreRef.current) return;
        loadingMoreRef.current = true;
        setLoadingMore(true);
      } else {
        setLoadingList(true);
        setListError(null);
      }

      try {
        const res = await api.listJobs(
          {
            status: statusFilter,
            platform: platformFilter,
            q: debouncedQuery || undefined,
            has_pdf: hasPdfFilter,
            tag: tagFilter,
            sort_by: sortBy,
            sort_dir: sortDir,
            limit: BATCH_SIZE,
            offset: nextOffset,
          },
          signal,
        );
        setTotal(res.total);
        if (mode === "append") {
          setJobs((prev) => {
            const seen = new Set(prev.map((j) => j.id));
            const uniqueNew = res.items.filter((j) => !seen.has(j.id));
            return [...prev, ...uniqueNew];
          });
        } else {
          setJobs(res.items);
          setSelectedJobId((prev) => {
            if (prev && res.items.some((j) => j.id === prev)) {
              return prev;
            }
            return res.items.length > 0 ? res.items[0].id : null;
          });
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setListError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar lista de vagas.",
        );
      } finally {
        if (mode === "append") {
          loadingMoreRef.current = false;
          setLoadingMore(false);
        } else {
          setLoadingList(false);
        }
      }
    },
    [
      statusFilter,
      platformFilter,
      debouncedQuery,
      hasPdfFilter,
      tagFilter,
      sortBy,
      sortDir,
    ],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchBatch(0, "replace", controller.signal);
    if (listScrollRef.current) {
      listScrollRef.current.scrollTop = 0;
    }
    return () => controller.abort();
  }, [fetchBatch, refreshSignal]);

  const hasMore = jobs.length < total;

  const rowVirtualizer = useVirtualizer({
    count: jobs.length,
    getScrollElement: () => listScrollRef.current,
    getItemKey: (index) => jobs[index]?.id ?? index,
    estimateSize: (index) => {
      const job = jobs[index];
      if (!job) return 112;
      const hasMetaLine = Boolean(
        job.posted_at || job.expires_at || job.possible_duplicate_of,
      );
      if (!hasMetaLine) return 96;
      return job.possible_duplicate_of && (job.posted_at || job.expires_at)
        ? 160
        : 128;
    },
    measureElement: (element, entry, instance) => {
      const boxHeight = entry?.borderBoxSize?.[0]?.blockSize;
      if (boxHeight && boxHeight > 0) {
        return Math.ceil(boxHeight);
      }
      const rectHeight = element.getBoundingClientRect().height;
      if (rectHeight > 0) {
        return Math.ceil(rectHeight);
      }
      if (element instanceof HTMLElement && element.offsetHeight > 0) {
        return element.offsetHeight;
      }
      const idx = instance.indexFromElement(element);
      return instance.options.estimateSize(idx);
    },
    overscan: 8,
    initialRect: { width: 380, height: 640 },
    observeElementRect: (instance, cb) => {
      const el = instance.scrollElement;
      if (!el) return;
      const emit = () => {
        const rect = el.getBoundingClientRect();
        cb({
          width: rect.width > 0 ? rect.width : 380,
          height: rect.height > 0 ? rect.height : 640,
        });
      };
      emit();
      if (typeof ResizeObserver === "undefined") return;
      const ro = new ResizeObserver(emit);
      ro.observe(el);
      return () => ro.disconnect();
    },
  });

  const virtualItems = rowVirtualizer.getVirtualItems();

  // Trigger incremental batch load when scrolled within LOAD_MORE_THRESHOLD of end
  useEffect(() => {
    if (!hasMore || loadingList || loadingMore) return;
    const lastItem = virtualItems[virtualItems.length - 1];
    if (!lastItem) return;
    if (lastItem.index >= jobs.length - LOAD_MORE_THRESHOLD) {
      void fetchBatch(jobs.length, "append");
    }
  }, [virtualItems, jobs.length, hasMore, loadingList, loadingMore, fetchBatch]);

  const fetchDetail = useCallback(
    async (
      jobId: string,
      signal?: AbortSignal,
      options?: { forcePdfReload?: boolean },
    ) => {
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const jobDetail = await api.getJobDetail(jobId, signal);
        const prev = prevDetailRef.current;
        prevDetailRef.current = {
          id: jobDetail.id,
          updatedAt: jobDetail.updated_at,
        };
        setDetail(jobDetail);
        setStatusDraft(jobDetail.status);
        if (
          options?.forcePdfReload &&
          prev &&
          prev.id === jobDetail.id &&
          prev.updatedAt === jobDetail.updated_at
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
    setShowInlinePdf(false);
    setPdfRefreshNonce(0);
    setShowAtsJson(false);
    setActionFeedback(null);
    setStatusNotes("");
    setEditingMeta(false);
    setCopiedError(false);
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

  // Keyboard navigation: j/ArrowDown, k/ArrowUp (virtualized scrollToIndex), o (open browser), p (toggle PDF)
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isEditableTarget(e.target)) return;

      if (e.key === "j" || e.key === "ArrowDown") {
        if (jobs.length === 0) return;
        e.preventDefault();
        setSelectedJobId((prev) => {
          const idx = jobs.findIndex((j) => j.id === prev);
          const nextIdx = idx < 0 ? 0 : Math.min(jobs.length - 1, idx + 1);
          rowVirtualizer.scrollToIndex(nextIdx, { align: "auto" });
          if (
            hasMore &&
            !loadingMoreRef.current &&
            nextIdx >= jobs.length - LOAD_MORE_THRESHOLD
          ) {
            void fetchBatch(jobs.length, "append");
          }
          return jobs[nextIdx]?.id ?? null;
        });
        return;
      }

      if (e.key === "k" || e.key === "ArrowUp") {
        if (jobs.length === 0) return;
        e.preventDefault();
        setSelectedJobId((prev) => {
          const idx = jobs.findIndex((j) => j.id === prev);
          const nextIdx = idx <= 0 ? 0 : idx - 1;
          rowVirtualizer.scrollToIndex(nextIdx, { align: "auto" });
          return jobs[nextIdx]?.id ?? null;
        });
        return;
      }

      if (e.key === "o") {
        if (!detail) return;
        const targetUrl = detail.canonical_url || detail.hitl_url;
        if (!targetUrl) return;
        e.preventDefault();
        void onLaunchBrowser(targetUrl);
        return;
      }

      if (e.key === "p") {
        if (!detail?.has_pdf) return;
        e.preventDefault();
        setShowInlinePdf((v) => !v);
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [jobs, detail, onLaunchBrowser, rowVirtualizer, hasMore, fetchBatch]);

  function startEditingMeta() {
    if (!detail) return;
    setTitleDraft(detail.title ?? "");
    setCompanyDraft(detail.company ?? "");
    setEditingMeta(true);
    setActionFeedback(null);
  }

  async function handleSaveMeta() {
    if (!detail) return;
    const cleanedTitle = titleDraft.trim();
    if (!cleanedTitle) {
      setActionFeedback({
        kind: "err",
        text: "O título/cargo não pode ficar vazio.",
      });
      return;
    }
    setSavingMeta(true);
    setActionFeedback(null);
    try {
      const res = await api.updateJobDetails(detail.id, {
        title: cleanedTitle,
        company: companyDraft.trim() || null,
      });
      if (res.job) {
        setDetail(res.job);
      }
      setEditingMeta(false);
      setActionFeedback({
        kind: "ok",
        text: "Título e empresa atualizados com sucesso.",
      });
      void fetchBatch(0, "replace");
    } catch (err) {
      setActionFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível atualizar os dados da vaga.",
      });
    } finally {
      setSavingMeta(false);
    }
  }

  async function handleStatusUpdate(nextStatus: JobStatus) {
    if (!detail) return;
    setUpdatingStatus(true);
    setActionFeedback(null);
    try {
      const res = await api.updateJobStatus(detail.id, {
        status: nextStatus,
        notes: statusNotes.trim() || undefined,
      });
      if (res.job) {
        setDetail(res.job);
        setStatusDraft(res.job.status);
      }
      setStatusNotes("");
      setActionFeedback({
        kind: "ok",
        text: `Status atualizado para ${JOB_STATUS_META[nextStatus].label}.`,
      });
      onSummaryChanged();
      void fetchBatch(0, "replace");
    } catch (err) {
      setActionFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível atualizar o status.",
      });
    } finally {
      setUpdatingStatus(false);
    }
  }

  async function handleReexportPdf() {
    if (!detail) return;
    setReexportingPdf(true);
    setActionFeedback(null);
    try {
      const res = await api.reexportJobPdf(detail.id);
      setPdfRefreshNonce((n) => n + 1);
      await fetchDetail(detail.id, undefined, { forcePdfReload: true });
      const kb = Math.max(1, Math.round(res.bytes / 1024));
      setActionFeedback({
        kind: "ok",
        text: `PDF re-exportado pelo motor nativo (${kb} KB).`,
      });
      onSummaryChanged();
      void fetchBatch(0, "replace");
    } catch (err) {
      setActionFeedback({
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

  async function handleCopyJd() {
    if (!detail?.raw_jd) return;
    try {
      await navigator.clipboard.writeText(detail.raw_jd);
      setCopiedJd(true);
      setTimeout(() => setCopiedJd(false), 1800);
    } catch {
      // Clipboard may be unavailable
    }
  }

  async function handleCopyError() {
    if (!detail?.last_error) return;
    try {
      await navigator.clipboard.writeText(detail.last_error);
      setCopiedError(true);
      setTimeout(() => setCopiedError(false), 1800);
    } catch {
      // ignore
    }
  }

  async function handleDismissDuplicate(jobId: string) {
    if (dismissingDuplicateIds[jobId]) return;
    setDismissingDuplicateIds((prev) => ({ ...prev, [jobId]: true }));
    const previousJobs = jobs;
    const previousDetail = detail;

    // Atualização otimista imediata na vaga clicada
    setJobs((prev) =>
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
      setJobs((prev) =>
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
      // Se outra vaga ainda aponta para a vaga dispensada (ex.: grupo de 3+ vagas), sincroniza
      const needsResync = previousJobs.some(
        (j) =>
          !clearedSet.has(j.id) && j.possible_duplicate_of?.id === jobId,
      );
      if (needsResync) {
        void fetchBatch(0, "replace");
        if (selectedJobId && !clearedSet.has(selectedJobId)) {
          void fetchDetail(selectedJobId);
        }
      }
    } catch (err) {
      setJobs(previousJobs);
      setDetail(previousDetail);
      setActionFeedback({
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

  const parsedError = useMemo(
    () => (detail?.last_error ? parseJobError(detail.last_error) : null),
    [detail?.last_error],
  );

  // Bulk selection helpers (F4)
  const isJobChecked = useCallback(
    (jobId: string) =>
      selectAllMatching ? !excludedIds.has(jobId) : selectedIds.has(jobId),
    [selectAllMatching, excludedIds, selectedIds],
  );

  const loadedCheckedCount = useMemo(
    () => jobs.reduce((acc, j) => acc + (isJobChecked(j.id) ? 1 : 0), 0),
    [jobs, isJobChecked],
  );

  const effectiveSelectedCount = selectAllMatching
    ? Math.max(0, total - excludedIds.size)
    : selectedIds.size;

  const allLoadedChecked =
    jobs.length > 0 && loadedCheckedCount === jobs.length;
  const someLoadedChecked =
    loadedCheckedCount > 0 && loadedCheckedCount < jobs.length;

  useEffect(() => {
    if (selectAllCheckboxRef.current) {
      selectAllCheckboxRef.current.indeterminate = someLoadedChecked;
    }
  }, [someLoadedChecked]);

  function clearBulkSelection() {
    setSelectedIds(new Set());
    setSelectAllMatching(false);
    setExcludedIds(new Set());
    setBulkConfirmOpen(false);
    lastClickedIndexRef.current = null;
  }

  function handleToggleSelectLoaded() {
    setBulkConfirmOpen(false);
    setBulkSummary(null);
    setBulkError(null);
    if (allLoadedChecked || selectAllMatching) {
      clearBulkSelection();
      return;
    }
    setSelectAllMatching(false);
    setExcludedIds(new Set());
    setSelectedIds(new Set(jobs.map((j) => j.id)));
  }

  function handleToggleJobSelection(
    jobId: string,
    index: number,
    shiftKey: boolean,
  ) {
    setBulkConfirmOpen(false);
    setBulkSummary(null);
    setBulkError(null);
    const currentlyChecked = isJobChecked(jobId);
    const nextChecked = !currentlyChecked;

    const targetIds: string[] = [];
    if (
      shiftKey &&
      lastClickedIndexRef.current !== null &&
      lastClickedIndexRef.current >= 0 &&
      lastClickedIndexRef.current < jobs.length
    ) {
      const start = Math.min(lastClickedIndexRef.current, index);
      const end = Math.max(lastClickedIndexRef.current, index);
      for (let i = start; i <= end; i += 1) {
        const item = jobs[i];
        if (item) targetIds.push(item.id);
      }
    } else {
      targetIds.push(jobId);
    }
    lastClickedIndexRef.current = index;

    if (selectAllMatching) {
      setExcludedIds((prev) => {
        const next = new Set(prev);
        for (const id of targetIds) {
          if (nextChecked) next.delete(id);
          else next.add(id);
        }
        return next;
      });
    } else {
      setSelectedIds((prev) => {
        const next = new Set(prev);
        for (const id of targetIds) {
          if (nextChecked) next.add(id);
          else next.delete(id);
        }
        return next;
      });
    }
  }

  const bulkNeedsConfirmation =
    selectAllMatching ||
    effectiveSelectedCount >= 10 ||
    bulkStatusTarget === "APPLIED" ||
    bulkStatusTarget === "EXPIRED" ||
    bulkStatusTarget === "TRIAGED_OUT";

  async function executeBulkStatusUpdate() {
    if (effectiveSelectedCount === 0 || bulkSubmitting) return;
    setBulkSubmitting(true);
    setBulkError(null);
    setBulkSummary(null);
    try {
      const payload = selectAllMatching
        ? {
            status: bulkStatusTarget,
            notes: bulkNotes.trim() || undefined,
            select_all_matching: true,
            filters: {
              status: statusFilter,
              platform: platformFilter,
              q: debouncedQuery || undefined,
              has_pdf: hasPdfFilter,
              tag: tagFilter,
            },
            exclude_ids: Array.from(excludedIds),
          }
        : {
            status: bulkStatusTarget,
            notes: bulkNotes.trim() || undefined,
            job_ids: Array.from(selectedIds),
          };
      const res = await api.bulkUpdateJobStatus(payload);
      setBulkSummary(res);
      setBulkNotes("");
      clearBulkSelection();
      onSummaryChanged();
      void fetchBatch(0, "replace");
      if (selectedJobId && res.updated_ids.includes(selectedJobId)) {
        void fetchDetail(selectedJobId);
      }
    } catch (err) {
      setBulkError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível atualizar o status em massa.",
      );
    } finally {
      setBulkSubmitting(false);
    }
  }

  async function handleRetryFailedJob() {
    if (!detail || !onRunStep) return;
    setRetryingError(true);
    setActionFeedback(null);
    try {
      const req = inferRetryRequest(detail, parsedError?.stage ?? null);
      await onRunStep(req);
      setActionFeedback({
        kind: "ok",
        text: `Nova tentativa iniciada na etapa "${req.step}".`,
      });
    } catch (err) {
      setActionFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível retentar esta vaga.",
      });
    } finally {
      setRetryingError(false);
    }
  }

  const tailoredResumeId = useMemo(() => {
    const raw = detail?.ats_details;
    if (!raw || typeof raw !== "object") return null;
    const id = (raw as Record<string, unknown>).tailored_resume_id;
    return typeof id === "string" && id.trim() ? id.trim() : null;
  }, [detail?.ats_details]);

  const parsedAts = useMemo(
    () => parseAtsDetails(detail?.ats_details, detail?.ats_score ?? null),
    [detail?.ats_details, detail?.ats_score],
  );

  const hasVisualAts =
    parsedAts.subScores.length > 0 || parsedAts.missingKeywords.length > 0;

  const canSaveStatus = Boolean(
    detail &&
      !updatingStatus &&
      (statusDraft !== detail.status || statusNotes.trim().length > 0),
  );

  const detailPostedInfo = useMemo(
    () => getPostedDateInfo(detail?.posted_at, detail?.posted_at_source),
    [detail?.posted_at, detail?.posted_at_source],
  );
  const detailExpiresInfo = useMemo(
    () => getExpiresDateInfo(detail?.expires_at),
    [detail?.expires_at],
  );

  const platformOptions = useMemo(() => {
    const dynamic = summary?.platforms;
    const base =
      dynamic && dynamic.length > 0
        ? dynamic
        : SOURCE_PLATFORMS.map((id) => ({
            id,
            label: getPlatformLabel(id),
            count: null as number | null,
          }));
    if (
      platformFilter !== "all" &&
      !base.some((item) => item.id === platformFilter)
    ) {
      return [
        ...base,
        {
          id: platformFilter,
          label: getPlatformLabel(platformFilter),
          count: null as number | null,
        },
      ];
    }
    return base;
  }, [summary?.platforms, platformFilter]);

  const pdfCacheKey = detail
    ? pdfRefreshNonce > 0
      ? `${detail.updated_at}-${pdfRefreshNonce}`
      : detail.updated_at
    : undefined;
  const pdfUrl = detail ? getJobPdfUrl(detail.id, { cacheKey: pdfCacheKey }) : "";

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      {/* Filter bar + typographic status tabs */}
      <div className="shrink-0 border-b border-hairline bg-surface-1 px-4 pt-3">
        <div className="flex flex-wrap items-center gap-2 pb-2.5">
          {/* Search input */}
          <div className="relative min-w-[220px] max-w-md flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Buscar por título, empresa ou URL..."
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput("")}
                aria-label="Limpar busca"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Platform select */}
          <div className="flex items-center gap-1.5">
            <Filter className="h-3.5 w-3.5 text-ink-muted" />
            <Select
              value={platformFilter}
              onChange={(e) => {
                setPlatformFilter(e.target.value as SourcePlatform | "all");
              }}
              aria-label="Filtrar por plataforma"
              className="min-w-[155px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              <option value="all">Todas plataformas</option>
              {platformOptions.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.count !== null ? `${p.label} (${p.count})` : p.label}
                </option>
              ))}
            </Select>
          </div>

          {/* Sort controls */}
          <div className="flex items-center gap-1">
            <Select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as JobSortBy)}
              aria-label="Ordenar por"
              className="min-w-[138px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              <option value="updated_at">Atualização</option>
              <option value="created_at">Criação</option>
              <option value="title">Título (A–Z)</option>
              <option value="source_platform">Plataforma</option>
              <option value="match_score">Match Score</option>
              <option value="ats_score">ATS Score</option>
            </Select>
            <button
              type="button"
              onClick={() =>
                setSortDir((prev) => (prev === "desc" ? "asc" : "desc"))
              }
              aria-label="Alternar direção da ordenação"
              title={
                sortDir === "desc"
                  ? "Ordem decrescente (clique para crescente)"
                  : "Ordem crescente (clique para decrescente)"
              }
              className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-1.5 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
            >
              {sortDir === "desc" ? (
                <ArrowDown className="h-3.5 w-3.5" />
              ) : (
                <ArrowUp className="h-3.5 w-3.5" />
              )}
            </button>
          </div>

          {/* PDF presence filter */}
          <Select
            value={hasPdfFilter}
            onChange={(e) => setHasPdfFilter(e.target.value as HasPdfFilter)}
            aria-label="Filtrar por PDF"
            className="min-w-[110px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
          >
            <option value="all">PDF: Todos</option>
            <option value="true">Com PDF</option>
            <option value="false">Sem PDF</option>
          </Select>

          {/* Possible duplicate tag chip */}
          <button
            type="button"
            aria-pressed={tagFilter === "possible_duplicate"}
            onClick={() =>
              setTagFilter((prev) =>
                prev === "possible_duplicate" ? "all" : "possible_duplicate",
              )
            }
            className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs font-medium transition-colors ${
              tagFilter === "possible_duplicate"
                ? "border-status-warn/60 bg-status-warn/18 text-status-warn-fg"
                : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
            }`}
          >
            <AlertTriangle className="h-3 w-3" />
            <span>Possível duplicata</span>
          </button>

          <button
            type="button"
            onClick={() => setAddModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-2.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Adicionar vaga</span>
          </button>

          <button
            type="button"
            onClick={() => {
              void fetchBatch(0, "replace");
              if (selectedJobId) {
                void fetchDetail(selectedJobId, undefined, {
                  forcePdfReload: true,
                });
              }
            }}
            disabled={loadingList}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loadingList ? "animate-spin" : ""}`}
            />
            <span>Atualizar</span>
          </button>

          <div className="tabular-nums-mono ml-auto text-xs text-ink-meta">
            {total} {total === 1 ? "vaga" : "vagas"}
          </div>
        </div>

        {/* Horizontal typographic status tab bar */}
        <div
          role="tablist"
          aria-label="Filtrar por status"
          className="-mb-px flex items-center gap-4 overflow-x-auto"
        >
          <button
            type="button"
            role="tab"
            aria-selected={statusFilter === "ALL"}
            onClick={() => setStatusFilter("ALL")}
            className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
              statusFilter === "ALL"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <span>Todas</span>
            {summary && (
              <span
                className={`tabular-data text-xs ${
                  statusFilter === "ALL" ? "text-ink-secondary" : "text-ink-muted"
                }`}
              >
                {summary.total_jobs}
              </span>
            )}
          </button>

          {JOB_STATUSES.map((st) => {
            const meta = JOB_STATUS_META[st];
            const active = statusFilter === st;
            const count = summary?.counts?.[st];
            return (
              <button
                key={st}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setStatusFilter(st)}
                className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
                  active
                    ? "border-accent text-ink-primary"
                    : "border-transparent text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <span>{meta.shortLabel}</span>
                {count !== undefined && (
                  <span
                    className={`tabular-data text-xs ${
                      active ? "text-ink-secondary" : "text-ink-muted"
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Master-detail split */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left master virtualized list */}
        <div className="flex w-[360px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[400px]">
          {jobs.length > 0 && (
            <div className="shrink-0 border-b border-hairline bg-surface-1 px-3 py-2">
              <div className="flex items-center justify-between gap-2 text-xs">
                <label className="flex cursor-pointer select-none items-center gap-2 text-ink-secondary hover:text-ink-primary">
                  <input
                    ref={selectAllCheckboxRef}
                    type="checkbox"
                    checked={allLoadedChecked}
                    onChange={handleToggleSelectLoaded}
                    aria-label="Selecionar carregadas"
                    className="h-3.5 w-3.5 accent-accent"
                  />
                  <span>Selecionar carregadas ({jobs.length})</span>
                </label>

                {effectiveSelectedCount > 0 && (
                  <div className="flex items-center gap-2">
                    <span className="tabular-nums-mono font-medium text-accent">
                      {effectiveSelectedCount}{" "}
                      {effectiveSelectedCount === 1
                        ? "selecionada"
                        : "selecionadas"}
                    </span>
                    <button
                      type="button"
                      onClick={clearBulkSelection}
                      className="text-[0.6875rem] text-ink-muted underline-offset-2 hover:text-ink-primary hover:underline"
                    >
                      Limpar
                    </button>
                  </div>
                )}
              </div>

              {allLoadedChecked && total > jobs.length && !selectAllMatching && (
                <div className="mt-1.5 flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2.5 py-1.5 text-[0.6875rem] text-ink-primary">
                  <span>Todas as {jobs.length} carregadas selecionadas.</span>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectAllMatching(true);
                      setExcludedIds(new Set());
                    }}
                    className="shrink-0 font-semibold text-accent hover:underline"
                  >
                    Selecionar todas as {total} vagas deste filtro
                  </button>
                </div>
              )}

              {selectAllMatching && (
                <div className="mt-1.5 flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2.5 py-1.5 text-[0.6875rem] text-ink-primary">
                  <span>
                    Todas as {effectiveSelectedCount} vagas deste filtro
                    selecionadas.
                  </span>
                  <button
                    type="button"
                    onClick={clearBulkSelection}
                    className="shrink-0 font-semibold text-accent hover:underline"
                  >
                    Desmarcar tudo
                  </button>
                </div>
              )}
            </div>
          )}

          <div ref={listScrollRef} className="min-h-0 flex-1 overflow-y-auto">
            {listError && (
              <div className="m-3 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-3 text-xs text-status-err">
                {listError}
              </div>
            )}

            {loadingList && jobs.length === 0 ? (
              <div className="flex h-40 items-center justify-center gap-2 text-xs text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin text-accent" />
                <span>Carregando vagas...</span>
              </div>
            ) : jobs.length === 0 ? (
              <div className="flex h-48 flex-col items-center justify-center px-6 text-center">
                <p className="text-xs font-medium text-ink-secondary">
                  Nenhuma vaga encontrada
                </p>
                <p className="mt-1 text-xs text-ink-muted">
                  Ajuste os filtros ou execute o pipeline para ingerir novas vagas.
                </p>
              </div>
            ) : (
              <div
                style={{
                  height: `${rowVirtualizer.getTotalSize()}px`,
                  width: "100%",
                  position: "relative",
                }}
              >
                {virtualItems.map((virtualRow) => {
                  const job = jobs[virtualRow.index];
                  if (!job) return null;
                  const selected = job.id === selectedJobId;
                  const meta = JOB_STATUS_META[job.status];
                  const postedInfo = getPostedDateInfo(
                    job.posted_at,
                    job.posted_at_source,
                  );
                  const expiresInfo = getExpiresDateInfo(job.expires_at);
                  const scoreParts: string[] = [];
                  if (job.match_score !== null) {
                    scoreParts.push(`M ${formatScore(job.match_score)}`);
                  }
                  if (job.ats_score !== null) {
                    scoreParts.push(`ATS ${formatScore(job.ats_score)}`);
                  }

                  return (
                    <div
                      key={job.id}
                      data-index={virtualRow.index}
                      ref={rowVirtualizer.measureElement}
                      style={{
                        position: "absolute",
                        top: 0,
                        left: 0,
                        width: "100%",
                        transform: `translateY(${virtualRow.start}px)`,
                      }}
                      className="border-b border-hairline"
                    >
                      <div
                        role="button"
                        tabIndex={0}
                        onClick={() => setSelectedJobId(job.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setSelectedJobId(job.id);
                          }
                        }}
                        className={`flex w-full cursor-pointer items-start gap-2.5 border-l-2 px-3 py-3 text-left transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent ${
                          selected
                            ? "border-accent bg-surface-2"
                            : isJobChecked(job.id)
                              ? "border-accent/50 bg-accent-subtle/40"
                              : "border-transparent hover:bg-surface-2/50"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={isJobChecked(job.id)}
                          aria-label={`Selecionar vaga ${job.title || job.id}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleToggleJobSelection(
                              job.id,
                              virtualRow.index,
                              e.shiftKey,
                            );
                          }}
                          onChange={() => {}}
                          className="mt-0.5 h-3.5 w-3.5 shrink-0 cursor-pointer accent-accent"
                        />
                        <div className="min-w-0 flex-1">
                        {/* Line 1: Title */}
                        <div className="truncate text-sm font-medium text-ink-primary">
                          {job.title || "Vaga sem título"}
                        </div>

                        {/* Line 2: Company + Platform */}
                        <div className="mt-0.5 flex items-center gap-1.5 text-xs text-ink-secondary">
                          <span className="editorial-byline truncate text-sm">
                            {job.company || "Empresa não informada"}
                          </span>
                          <span className="shrink-0 text-ink-muted" aria-hidden="true">
                            ·
                          </span>
                          <span className="shrink-0 text-xs text-ink-meta">
                            {getPlatformLabel(job.source_platform)}
                          </span>
                        </div>

                        {/* Line 3: Subtle status + dot + right-aligned scores */}
                        <div className="mt-1.5 flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="inline-flex items-center gap-1.5 text-xs text-ink-secondary">
                              <span
                                className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                                aria-hidden="true"
                              />
                              <span className="truncate">{meta.shortLabel}</span>
                            </span>
                            {job.has_pdf && (
                              <span
                                title="Currículo PDF disponível"
                                className="inline-flex items-center gap-0.5 rounded-[var(--radius-control)] border border-hairline bg-surface-3/70 px-1.5 py-0.5 text-[0.6875rem] font-medium text-ink-secondary"
                              >
                                <FileText className="h-2.5 w-2.5 text-accent" />
                                PDF
                              </span>
                            )}
                          </div>

                          {scoreParts.length > 0 && (
                            <span className="tabular-nums-mono shrink-0 text-xs text-ink-meta">
                              {scoreParts.join(" · ")}
                            </span>
                          )}
                        </div>

                        {/* Line 4: Optional dates & possible duplicate badge */}
                        {(postedInfo ||
                          expiresInfo ||
                          job.possible_duplicate_of) && (
                          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[0.6875rem]">
                            {postedInfo && (
                              <span
                                title={postedInfo.tooltip}
                                className="tabular-nums-mono inline-flex items-center gap-1 text-ink-muted"
                              >
                                <Calendar className="h-2.5 w-2.5 shrink-0" />
                                <span>{postedInfo.label}</span>
                              </span>
                            )}
                            {expiresInfo && (
                              <span
                                title={expiresInfo.tooltip}
                                className={`tabular-nums-mono inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-0.5 ${
                                  expiresInfo.urgency === "expired"
                                    ? "border border-status-err/35 bg-status-err/12 font-medium text-status-err"
                                    : expiresInfo.urgency === "soon"
                                      ? "border border-status-warn/35 bg-status-warn/12 font-medium text-status-warn"
                                      : "text-ink-muted"
                                }`}
                              >
                                <Clock className="h-2.5 w-2.5 shrink-0" />
                                <span>{expiresInfo.label}</span>
                              </span>
                            )}
                            {job.possible_duplicate_of && (
                              <DuplicateBadge
                                duplicate={job.possible_duplicate_of}
                                size="xs"
                                dismissing={Boolean(
                                  dismissingDuplicateIds[job.id],
                                )}
                                onDismiss={() =>
                                  void handleDismissDuplicate(job.id)
                                }
                              />
                            )}
                          </div>
                        )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Discrete virtualized list footer */}
          <div className="flex shrink-0 items-center justify-between border-t border-hairline bg-surface-1 px-3.5 py-2 text-xs text-ink-meta">
            <span className="tabular-nums-mono">
              Exibindo {jobs.length} de {total} {total === 1 ? "vaga" : "vagas"}
            </span>
            {loadingMore ? (
              <span className="inline-flex items-center gap-1.5 text-ink-secondary">
                <Loader2 className="h-3 w-3 animate-spin text-accent" />
                <span>Carregando lote...</span>
              </span>
            ) : hasMore ? (
              <button
                type="button"
                onClick={() => void fetchBatch(jobs.length, "append")}
                className="text-accent hover:underline"
              >
                Carregar mais
              </button>
            ) : null}
          </div>
        </div>

        {/* Right editorial detail inspector (anchored sections, no floating card islands) */}
        <div className="min-w-0 flex-1 overflow-y-auto bg-canvas px-6 py-6 lg:px-8">
          {!selectedJobId ? (
            <div className="flex h-full items-center justify-center text-xs text-ink-muted">
              Selecione uma vaga na lista para inspecionar os detalhes.
            </div>
          ) : loadingDetail && !detail ? (
            <div className="flex h-full items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              <span>Carregando detalhes da vaga...</span>
            </div>
          ) : detailError ? (
            <div className="rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-4 text-xs text-status-err">
              {detailError}
            </div>
          ) : detail ? (
            <div className="mx-auto max-w-4xl space-y-6">
              {/* Editorial Header & Actions */}
              <section className="space-y-4 pb-2">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={detail.status} size="md" />
                  <PlatformBadge platform={detail.source_platform} />
                  {detail.possible_duplicate_of && (
                    <DuplicateBadge
                      duplicate={detail.possible_duplicate_of}
                      size="sm"
                      dismissing={Boolean(dismissingDuplicateIds[detail.id])}
                      onDismiss={() => void handleDismissDuplicate(detail.id)}
                    />
                  )}
                  <span className="ml-auto hidden font-mono text-[0.6875rem] text-ink-muted xl:inline">
                    j/k navegar · o abrir · p PDF
                  </span>
                </div>

                {editingMeta ? (
                  <div className="space-y-2 rounded-[var(--radius-control)] border border-accent/40 bg-surface-1 p-3.5">
                    <div>
                      <label className="mb-1 block text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                        Título / Cargo
                      </label>
                      <input
                        type="text"
                        value={titleDraft}
                        onChange={(e) => setTitleDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void handleSaveMeta();
                          } else if (e.key === "Escape") {
                            setEditingMeta(false);
                          }
                        }}
                        autoFocus
                        placeholder="Ex.: Desenvolvedor Python Júnior"
                        className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 text-sm font-medium text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                        Empresa (opcional)
                      </label>
                      <input
                        type="text"
                        value={companyDraft}
                        onChange={(e) => setCompanyDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void handleSaveMeta();
                          } else if (e.key === "Escape") {
                            setEditingMeta(false);
                          }
                        }}
                        placeholder="Nome da empresa"
                        className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <span className="text-xs text-ink-muted">
                        {detail.status === "TRIAGED_IN"
                          ? "Esse título será usado como headline ao gerar o CV."
                          : "Atualiza o título/empresa salvos no banco de dados."}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={savingMeta}
                          onClick={() => setEditingMeta(false)}
                          className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-secondary hover:text-ink-primary disabled:opacity-50"
                        >
                          Cancelar
                        </button>
                        <button
                          type="button"
                          disabled={savingMeta || !titleDraft.trim()}
                          onClick={() => void handleSaveMeta()}
                          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/50 bg-accent-subtle px-3 py-1 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                        >
                          {savingMeta ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Save className="h-3 w-3" />
                          )}
                          <span>Salvar</span>
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div>
                    <div className="flex items-start justify-between gap-3">
                      <h2 className="editorial-headline editorial-title-long min-w-0 break-words text-[1.625rem] text-ink-primary lg:text-[2rem]">
                        {detail.title || "Vaga sem título"}
                      </h2>
                      <button
                        type="button"
                        onClick={startEditingMeta}
                        title="Editar título/cargo e empresa desta vaga"
                        className="mt-1 inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/50 hover:bg-surface-2 hover:text-ink-primary"
                      >
                        <Pencil className="h-3 w-3" />
                        <span>Editar título</span>
                      </button>
                    </div>
                    <p className="editorial-byline mt-1 text-base">
                      {detail.company || "Empresa não informada"}
                    </p>
                  </div>
                )}

                {/* Clear action hierarchy: single solid primary CTA + optional HITL URL + PdfSplitButton */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    title="Abre a URL original da vaga no Chromium persistente (atalho: o)"
                    onClick={() =>
                      void onLaunchBrowser(detail.canonical_url || detail.hitl_url || "")
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition-opacity hover:opacity-90"
                  >
                    <Globe className="h-3.5 w-3.5" />
                    <span>Abrir Link da Vaga</span>
                  </button>

                  {detail.hitl_url &&
                    detail.hitl_url !== detail.canonical_url && (
                      <button
                        type="button"
                        title={`Abre a URL onde o HITL pausou: ${detail.hitl_url}`}
                        onClick={() => void onLaunchBrowser(detail.hitl_url!)}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3"
                      >
                        <Globe className="h-3.5 w-3.5 text-status-warn" />
                        <span>Abrir URL HITL</span>
                      </button>
                    )}

                  <PdfSplitButton
                    hasPdf={detail.has_pdf}
                    showInlinePdf={showInlinePdf}
                    onToggleInlinePdf={() => setShowInlinePdf((v) => !v)}
                    pdfPath={detail.pdf_path}
                    onRevealInFileManager={() => {
                      if (detail.pdf_path) {
                        void revealInFileManager(detail.pdf_path);
                      }
                    }}
                    onOpenInChromium={() => void onLaunchBrowser(pdfUrl)}
                    canReexport={Boolean(tailoredResumeId)}
                    reexporting={reexportingPdf}
                    onReexportPdf={() => void handleReexportPdf()}
                  />
                </div>

                {/* Metadata strip */}
                <div className="grid grid-cols-2 gap-3 border-y border-hairline py-3.5 text-xs sm:grid-cols-4">
                  <div>
                    <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                      Match Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-sm font-medium text-ink-primary">
                      {detail.match_score !== null
                        ? formatScore(detail.match_score)
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                      ATS Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-sm font-medium text-accent">
                      {detail.ats_score !== null
                        ? formatScore(detail.ats_score)
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                      Atualizada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.updated_at)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                      Aplicada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.applied_at)}
                    </div>
                  </div>
                </div>

                {(detailPostedInfo || detailExpiresInfo) && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    {detailPostedInfo && (
                      <span
                        title={detailPostedInfo.tooltip}
                        className="tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary"
                      >
                        <Calendar className="h-3 w-3 shrink-0 text-ink-muted" />
                        <span>{detailPostedInfo.label}</span>
                      </span>
                    )}
                    {detailExpiresInfo && (
                      <span
                        title={detailExpiresInfo.tooltip}
                        className={`tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 py-1 text-xs ${
                          detailExpiresInfo.urgency === "expired"
                            ? "border-status-err/35 bg-status-err/12 font-medium text-status-err"
                            : detailExpiresInfo.urgency === "soon"
                              ? "border-status-warn/35 bg-status-warn/12 font-medium text-status-warn"
                              : "border-hairline bg-surface-1 text-ink-secondary"
                        }`}
                      >
                        <Clock className="h-3 w-3 shrink-0" />
                        <span>{detailExpiresInfo.label}</span>
                      </span>
                    )}
                  </div>
                )}

                <div className="flex flex-col gap-1.5">
                  <CopyableText label="URL" value={detail.canonical_url} />
                  {detail.hitl_url && detail.hitl_url !== detail.canonical_url && (
                    <CopyableText label="URL HITL" value={detail.hitl_url} />
                  )}
                  <CopyableText label="ID" value={detail.id} />
                </div>
              </section>

              {/* Alerts: HITL reason & Actionable Last Error */}
              {detail.hitl_reason && (
                <section className="flex items-start gap-2.5 border-l-2 border-status-warn bg-status-warn/10 px-4 py-3 text-xs text-ink-primary">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-status-warn">
                      Motivo HITL
                    </div>
                    <p className="editorial-prose mt-1 whitespace-pre-wrap text-sm text-ink-primary">
                      {detail.hitl_reason}
                    </p>
                  </div>
                </section>
              )}

              {parsedError && (
                <section
                  aria-label="Último Erro"
                  className="space-y-3 border-l-2 border-status-err bg-status-err/10 px-4 py-3.5 text-xs text-ink-primary"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex min-w-0 flex-1 items-start gap-2">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-status-err">
                            {parsedError.code}
                          </span>
                          {parsedError.stageLabel && (
                            <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-err/30 bg-canvas/70 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                              {parsedError.stageLabel}
                            </span>
                          )}
                          {parsedError.model && (
                            <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline-strong bg-canvas/70 px-1.5 py-0.5 text-[0.6875rem] text-ink-primary">
                              {parsedError.model}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-sm leading-snug text-ink-primary">
                          {parsedError.summary}
                        </p>
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      {onRunStep && (
                        <button
                          type="button"
                          disabled={retryingError}
                          onClick={() => void handleRetryFailedJob()}
                          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3 disabled:opacity-50"
                        >
                          {retryingError ? (
                            <Loader2 className="h-3 w-3 animate-spin text-accent" />
                          ) : (
                            <RotateCcw className="h-3 w-3 text-accent" />
                          )}
                          <span>Retentar</span>
                        </button>
                      )}
                      {onNavigateToSettings && parsedError.suggestChangeModel && (
                        <button
                          type="button"
                          onClick={() => onNavigateToSettings("env")}
                          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/20"
                        >
                          <SlidersHorizontal className="h-3 w-3" />
                          <span>Trocar modelo</span>
                        </button>
                      )}
                    </div>
                  </div>

                  <details className="border-t border-status-err/20 pt-2">
                    <summary className="cursor-pointer select-none text-xs text-ink-secondary hover:text-ink-primary">
                      Ver detalhes técnicos brutos
                    </summary>
                    <div className="mt-2 space-y-1.5">
                      <div className="flex justify-end">
                        <button
                          type="button"
                          onClick={() => void handleCopyError()}
                          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:text-ink-primary"
                        >
                          {copiedError ? (
                            <>
                              <Check className="h-3 w-3 text-status-ok" />
                              <span>Copiado</span>
                            </>
                          ) : (
                            <>
                              <Copy className="h-3 w-3" />
                              <span>Copiar erro</span>
                            </>
                          )}
                        </button>
                      </div>
                      <pre className="max-h-48 overflow-auto rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5 font-mono text-xs whitespace-pre-wrap text-ink-secondary">
                        {parsedError.raw}
                      </pre>
                    </div>
                  </details>
                </section>
              )}

              {/* Unified status control */}
              <section className="border-t border-hairline pt-4">
                <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
                  Atualizar Status
                </h3>

                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  <Select
                    value={statusDraft}
                    onChange={(e) =>
                      setStatusDraft(e.target.value as JobStatus)
                    }
                    disabled={updatingStatus}
                    aria-label="Selecionar novo status"
                    className="min-w-[225px] rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                  >
                    {JOB_STATUSES.map((st) => (
                      <option key={st} value={st}>
                        {JOB_STATUS_META[st].label} ({st})
                      </option>
                    ))}
                  </Select>

                  <input
                    type="text"
                    value={statusNotes}
                    onChange={(e) => setStatusNotes(e.target.value)}
                    placeholder="Nota opcional..."
                    disabled={updatingStatus}
                    className="min-w-[180px] flex-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                  />

                  <button
                    type="button"
                    disabled={!canSaveStatus}
                    onClick={() => void handleStatusUpdate(statusDraft)}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-medium text-canvas transition-colors hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {updatingStatus && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    )}
                    <span>Salvar</span>
                  </button>
                </div>

                {actionFeedback && (
                  <p
                    className={`mt-2 text-xs ${
                      actionFeedback.kind === "ok"
                        ? "text-status-ok"
                        : "text-status-err"
                    }`}
                  >
                    {actionFeedback.text}
                  </p>
                )}
              </section>

              {/* Inline PDF preview when toggled */}
              {showInlinePdf && detail.has_pdf && (
                <section className="overflow-hidden border border-hairline bg-surface-1">
                  <div className="flex items-center justify-between border-b border-hairline bg-surface-1 px-4 py-2.5">
                    <span className="text-xs font-medium text-ink-primary">
                      Preview do Currículo (PDF)
                    </span>
                    <div className="flex items-center gap-1.5">
                      {tailoredResumeId && (
                        <button
                          type="button"
                          disabled={reexportingPdf}
                          onClick={() => void handleReexportPdf()}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:bg-surface-3 disabled:opacity-50"
                        >
                          <RefreshCw
                            className={`h-3.5 w-3.5 text-accent ${reexportingPdf ? "animate-spin" : ""}`}
                          />
                          <span>
                            {reexportingPdf ? "Re-exportando..." : "Re-exportar PDF"}
                          </span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void onLaunchBrowser(pdfUrl)}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:bg-surface-3"
                      >
                        <Globe className="h-3.5 w-3.5 text-accent" />
                        <span>Abrir no Chromium</span>
                      </button>
                    </div>
                  </div>
                  <PdfViewer url={pdfUrl} className="h-[600px]" />
                </section>
              )}

              {/* Triage reasoning & Missing requirements */}
              {(detail.triage_reasoning ||
                detail.missing_requirements.length > 0) && (
                <section className="editorial-rule space-y-4">
                  {detail.triage_reasoning && (
                    <div>
                      <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
                        Análise da Triagem
                      </h3>
                      <p className="editorial-prose mt-2 whitespace-pre-wrap text-sm text-ink-primary">
                        {detail.triage_reasoning}
                      </p>
                    </div>
                  )}

                  {detail.missing_requirements.length > 0 && (
                    <div className="border-t border-hairline pt-4">
                      <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
                        Requisitos Ausentes ({detail.missing_requirements.length})
                      </h3>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {detail.missing_requirements.map((req, idx) => (
                          <span
                            key={`${req}-${idx}`}
                            className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/10 px-2 py-0.5 text-xs text-status-warn"
                          >
                            {req}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* ATS Details */}
              {detail.ats_details &&
                Object.keys(detail.ats_details).length > 0 && (
                  <section className="border-t border-hairline pt-5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-baseline gap-2.5">
                        <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
                          Detalhes ATS
                        </h3>
                        {parsedAts.overallScore !== null && (
                          <span className="tabular-data text-xs font-medium text-accent">
                            {formatScore(parsedAts.overallScore)}/100
                          </span>
                        )}
                      </div>

                      {hasVisualAts && (
                        <button
                          type="button"
                          onClick={() => setShowAtsJson((v) => !v)}
                          className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2 py-0.5 font-mono text-xs transition-colors ${
                            showAtsJson
                              ? "border-accent/50 bg-accent-subtle text-accent"
                              : "border-hairline bg-surface-2 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                          }`}
                        >
                          <Code2 className="h-3 w-3" />
                          <span>JSON</span>
                        </button>
                      )}
                    </div>

                    {showAtsJson || !hasVisualAts ? (
                      <div className="mt-3">
                        <EditorialJsonView
                          data={detail.ats_details}
                          className="max-h-72 overflow-y-auto"
                        />
                      </div>
                    ) : (
                      <div className="mt-3.5 space-y-4">
                        {parsedAts.subScores.length > 0 && (
                          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            {parsedAts.subScores.map((item) => {
                              const barColor =
                                item.pct >= 75
                                  ? "bg-status-ok"
                                  : item.pct >= 50
                                    ? "bg-accent"
                                    : "bg-status-warn";
                              return (
                                <div key={item.key} className="space-y-1.5">
                                  <div className="flex items-baseline justify-between gap-2 text-xs">
                                    <span className="truncate text-ink-secondary">
                                      {item.label}
                                    </span>
                                    <span className="tabular-data shrink-0 font-medium text-ink-primary">
                                      {formatScore(item.value)}%
                                    </span>
                                  </div>
                                  <div className="h-1 w-full overflow-hidden bg-surface-3">
                                    <div
                                      className={`h-full transition-all ${barColor}`}
                                      style={{ width: `${item.pct}%` }}
                                    />
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}

                        {parsedAts.missingKeywords.length > 0 && (
                          <div className="border-t border-hairline pt-3.5">
                            <div className="text-xs font-medium uppercase tracking-wider text-ink-muted">
                              Keywords Ausentes ({parsedAts.missingKeywords.length})
                            </div>
                            <div className="mt-2 flex flex-wrap gap-1.5">
                              {parsedAts.missingKeywords.map((kw, idx) => (
                                <span
                                  key={`${kw}-${idx}`}
                                  className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-xs text-ink-secondary"
                                >
                                  {kw}
                                </span>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </section>
                )}

              {/* Cover Letter & Interview Prep (FUT-5) */}
              <JobCareerKitPanel
                jobId={detail.id}
                jobTitle={detail.title}
                company={detail.company}
                onRenderCoverLetterPdfLocal={
                  isTauri()
                    ? ({ coverLetter, kit }) =>
                        renderCoverLetterPdfTypst({
                          coverLetter,
                          personalInfo: kit.personal_info,
                          jobTitle: detail.title,
                          company: detail.company,
                          templateSettings: kit.template_settings,
                          lang: kit.language,
                        })
                    : undefined
                }
              />

              {/* Full raw_jd */}
              <section className="editorial-rule">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
                      Descrição da Vaga (JD)
                    </h3>
                    <span className="tabular-nums-mono text-[0.6875rem] text-ink-meta">
                      {detail.raw_jd_length} caracteres
                    </span>
                  </div>
                  {detail.raw_jd && (
                    <button
                      type="button"
                      onClick={() => void handleCopyJd()}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-2 hover:text-ink-primary"
                    >
                      {copiedJd ? (
                        <>
                          <Check className="h-3 w-3 text-status-ok" />
                          <span className="text-status-ok">Copiado</span>
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          <span>Copiar JD</span>
                        </>
                      )}
                    </button>
                  )}
                </div>

                {detail.raw_jd ? (
                  <div className="max-h-[520px] overflow-y-auto border-t border-hairline pt-4">
                    <div className="editorial-prose whitespace-pre-wrap text-sm text-ink-primary">
                      {detail.raw_jd}
                    </div>
                  </div>
                ) : (
                  <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
                    Descrição da vaga ainda não coletada.
                  </div>
                )}
              </section>
            </div>
          ) : null}
        </div>
      </div>

      {/* Bulk action summary banner (partial failures / success) */}
      {(bulkSummary || bulkError) && effectiveSelectedCount === 0 && (
        <div
          role="status"
          className={`shrink-0 border-t px-4 py-2.5 text-xs ${
            bulkError || (bulkSummary && bulkSummary.failed_count > 0)
              ? "border-status-warn/40 bg-status-warn/12 text-ink-primary"
              : "border-status-ok/35 bg-status-ok/12 text-ink-primary"
          }`}
        >
          <div className="flex items-start justify-between gap-3">
            <div className="space-y-1">
              {bulkError ? (
                <p className="font-medium text-status-err">{bulkError}</p>
              ) : bulkSummary ? (
                <>
                  <p className="font-medium">
                    Ação em massa concluída:{" "}
                    <span className="text-status-ok-fg">
                      {bulkSummary.updated_count} atualizada(s)
                    </span>{" "}
                    para {JOB_STATUS_META[bulkSummary.status].label}
                    {bulkSummary.failed_count > 0 && (
                      <>
                        {" · "}
                        <span className="text-status-warn-fg">
                          {bulkSummary.failed_count} falha(s)
                        </span>
                      </>
                    )}
                    .
                  </p>
                  {bulkSummary.failed.length > 0 && (
                    <ul className="list-disc space-y-0.5 pl-4 text-[0.6875rem] text-ink-secondary">
                      {bulkSummary.failed.slice(0, 5).map((f) => (
                        <li key={f.id}>
                          <span className="font-medium text-ink-primary">
                            {f.title || f.id.slice(0, 8)}
                          </span>
                          : {f.reason}
                        </li>
                      ))}
                      {bulkSummary.failed.length > 5 && (
                        <li>
                          ... e mais {bulkSummary.failed.length - 5} falha(s).
                        </li>
                      )}
                    </ul>
                  )}
                </>
              ) : null}
            </div>
            <button
              type="button"
              aria-label="Fechar resumo em massa"
              onClick={() => {
                setBulkSummary(null);
                setBulkError(null);
              }}
              className="rounded p-0.5 text-ink-muted hover:text-ink-primary"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Fixed Bulk Actions Bar (F4) */}
      {effectiveSelectedCount > 0 && (
        <div
          role="region"
          aria-label="Ações em massa"
          className="shrink-0 border-t border-accent/40 bg-surface-1 px-4 py-2.5 shadow-lg"
        >
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2 py-1 text-xs font-semibold text-accent">
              {effectiveSelectedCount}{" "}
              {effectiveSelectedCount === 1
                ? "vaga selecionada"
                : "vagas selecionadas"}
            </span>

            <Select
              value={bulkStatusTarget}
              onChange={(e) => {
                setBulkStatusTarget(e.target.value as JobStatus);
                setBulkConfirmOpen(false);
              }}
              aria-label="Novo status em massa"
              className="min-w-[165px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              {JOB_STATUSES.map((st) => (
                <option key={st} value={st}>
                  Mover para: {JOB_STATUS_META[st].label}
                </option>
              ))}
            </Select>

            <input
              type="text"
              value={bulkNotes}
              onChange={(e) => setBulkNotes(e.target.value)}
              placeholder="Nota opcional (motivo HITL/erro)..."
              aria-label="Nota para ação em massa"
              className="min-w-[180px] max-w-xs flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />

            {bulkConfirmOpen ? (
              <div className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/12 px-2.5 py-1 text-xs">
                <span className="font-medium text-ink-primary">
                  Confirmar {effectiveSelectedCount} vaga(s) →{" "}
                  {JOB_STATUS_META[bulkStatusTarget].label}?
                </span>
                <button
                  type="button"
                  disabled={bulkSubmitting}
                  onClick={() => void executeBulkStatusUpdate()}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] bg-accent px-2.5 py-1 text-xs font-medium text-accent-contrast hover:opacity-90 disabled:opacity-50"
                >
                  {bulkSubmitting && (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  )}
                  <span>Confirmar</span>
                </button>
                <button
                  type="button"
                  disabled={bulkSubmitting}
                  onClick={() => setBulkConfirmOpen(false)}
                  className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs text-ink-secondary hover:text-ink-primary"
                >
                  Cancelar
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={bulkSubmitting}
                onClick={() => {
                  if (bulkNeedsConfirmation) {
                    setBulkConfirmOpen(true);
                  } else {
                    void executeBulkStatusUpdate();
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                {bulkSubmitting && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                <span>Aplicar status</span>
              </button>
            )}

            <button
              type="button"
              onClick={clearBulkSelection}
              disabled={bulkSubmitting}
              className="ml-auto text-xs text-ink-muted hover:text-ink-primary"
            >
              Cancelar seleção
            </button>
          </div>
          {bulkError && (
            <p className="mt-1.5 text-xs text-status-err">{bulkError}</p>
          )}
        </div>
      )}

      <AddJobModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        onCreated={(res) => {
          setStatusFilter("ALL");
          setPlatformFilter("all");
          setSearchInput("");
          setDebouncedQuery("");
          setSelectedJobId(res.job.id);
          setDetail(res.job);
          setStatusDraft(res.job.status);
          if (res.pipeline_warning) {
            setActionFeedback({
              kind: "err",
              text: `Vaga salva, mas não foi possível iniciar o pipeline: ${res.pipeline_warning}`,
            });
          } else if (res.task) {
            setActionFeedback({
              kind: "ok",
              text: `Vaga ${res.overwritten ? "atualizada" : "adicionada"} e etapa "${res.task.step}" iniciada.`,
            });
          } else {
            setActionFeedback({
              kind: "ok",
              text: res.overwritten
                ? "Vaga existente atualizada com os novos dados."
                : "Vaga adicionada manualmente.",
            });
          }
          onSummaryChanged();
          void fetchBatch(0, "replace");
        }}
        onOpenExisting={(existingJob) => {
          setStatusFilter("ALL");
          setPlatformFilter("all");
          setSearchInput("");
          setDebouncedQuery("");
          setSelectedJobId(existingJob.id);
          setDetail(existingJob);
          setStatusDraft(existingJob.status);
        }}
      />
    </div>
  );
}
