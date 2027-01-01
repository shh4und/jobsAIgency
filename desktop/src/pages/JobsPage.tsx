import { useVirtualizer } from "@tanstack/react-virtual";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BookOpenCheck,
  Calendar,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Code2,
  Copy,
  FileText,
  Globe,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AddJobModal } from "../components/AddJobModal";
import { CopyableText } from "../components/CopyableText";
import { DuplicateBadge } from "../components/DuplicateBadge";
import { EditorialJsonView } from "../components/EditorialJsonView";
import { JobCareerKitPanel } from "../components/JobCareerKitPanel";
import { JobsFiltersPopover } from "../components/jobs/JobsFiltersPopover";
import { JobsStatusPopover } from "../components/jobs/JobsStatusPopover";
import { PdfSplitButton } from "../components/PdfSplitButton";
import { PdfViewer } from "../components/PdfViewer";
import { Select } from "../components/Select";
import {
  DATE_ONLY_RE,
  formatDate as formatStandardDate,
  formatDateTime,
} from "../lib/dateFormat";
import {
  JOB_STATUS_META,
  PlatformBadge,
  StatusBadge,
  getPlatformLabel,
} from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import {
  hasAiPipelineStep,
  type AgentPromptRequest,
} from "../lib/agentPrompts";
import { parseJobError } from "../lib/errorParser";
import { pushNotification } from "../lib/notifications";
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
  return formatDateTime(iso, { fallback: iso });
}

const EXPIRING_SOON_MS = 3 * 24 * 60 * 60 * 1000;

function formatShortDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  return formatStandardDate(trimmed, { fallback: trimmed });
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

type InspectorTab = "overview" | "pdf" | "cover_letter" | "interview_prep";

const JOBS_QUEUE_COLLAPSED_KEY = "job-agent:jobs-queue-collapsed";

function loadQueueCollapsedPref(): boolean {
  try {
    return window.localStorage.getItem(JOBS_QUEUE_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function getNextPipelineAction(
  detail: JobDetail,
): { label: string; title: string; request: PipelineRunRequest } | null {
  switch (detail.status) {
    case "NEW":
      return {
        label: "Coletar JD",
        title: "Executar etapa fetch-jd para esta vaga",
        request: { step: "fetch-jd", job_id: detail.id },
      };
    case "JD_FETCHED":
      return {
        label: "Triar vaga",
        title: "Executar etapa triage para esta vaga",
        request: { step: "triage", job_id: detail.id },
      };
    case "TRIAGED_IN":
      return {
        label: "Gerar CV",
        title: "Executar etapa build-cv para esta vaga",
        request: { step: "build-cv", job_id: detail.id },
      };
    case "CV_READY":
      return {
        label: "Aplicar",
        title: "Executar etapa apply para esta vaga",
        request: { step: "apply", job_id: detail.id },
      };
    case "HITL_PENDING":
      return {
        label: "Retentar Apply",
        title: "Executar etapa apply (retry_hitl) para esta vaga",
        request: { step: "apply", retry_hitl: true, job_id: detail.id },
      };
    default:
      return null;
  }
}

export interface JobsPageProps {
  initialStatus?: JobStatus | "ALL";
  summary?: SummaryResponse | null;
  refreshSignal: number;
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  onLaunchBrowser: (url: string) => Promise<void>;
  onSummaryChanged: () => void;
  onRunStep?: (request: PipelineRunRequest) => Promise<void>;
  onNavigateToSettings?: (tab?: SettingsTab) => void;
}

export function JobsPage({
  initialStatus = "ALL",
  summary,
  refreshSignal,
  agentMode = false,
  onOpenAgentPrompt,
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
  const [runningNextStep, setRunningNextStep] = useState(false);
  const [retryingError, setRetryingError] = useState(false);
  const [copiedError, setCopiedError] = useState(false);

  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("overview");
  const [careerKitActivated, setCareerKitActivated] = useState(false);
  const [isCareerKitDirty, setIsCareerKitDirty] = useState(false);
  const [pendingJobSwitchId, setPendingJobSwitchId] = useState<string | null>(
    null,
  );
  const [pdfRefreshNonce, setPdfRefreshNonce] = useState(0);
  const [showAtsJson, setShowAtsJson] = useState(false);
  const [copiedJd, setCopiedJd] = useState(false);

  const [queueCollapsed, setQueueCollapsed] = useState<boolean>(
    loadQueueCollapsedPref,
  );
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [statusPopoverOpen, setStatusPopoverOpen] = useState(false);
  const [careerKitPopoverOpen, setCareerKitPopoverOpen] = useState(false);
  const [statusOverflow, setStatusOverflow] = useState<{
    left: boolean;
    right: boolean;
  }>({ left: false, right: false });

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
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const statusTabsRef = useRef<HTMLDivElement | null>(null);
  const selectAllCheckboxRef = useRef<HTMLInputElement | null>(null);
  const lastClickedIndexRef = useRef<number | null>(null);
  const loadingMoreRef = useRef(false);
  const prevDetailRef = useRef<{ id: string; updatedAt: string } | null>(null);
  const lastRefreshSignalRef = useRef(refreshSignal);

  const toggleQueueCollapsed = useCallback(() => {
    setQueueCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(JOBS_QUEUE_COLLAPSED_KEY, next ? "1" : "0");
      } catch {
        // ignore storage failures
      }
      return next;
    });
  }, []);

  const updateStatusTabsOverflow = useCallback(() => {
    const el = statusTabsRef.current;
    if (!el) return;
    const left = el.scrollLeft > 4;
    const right = el.scrollWidth - el.scrollLeft - el.clientWidth > 4;
    setStatusOverflow((prev) =>
      prev.left === left && prev.right === right ? prev : { left, right },
    );
  }, []);

  useEffect(() => {
    const el = statusTabsRef.current;
    if (!el) return;
    updateStatusTabsOverflow();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(updateStatusTabsOverflow);
    ro.observe(el);
    return () => ro.disconnect();
  }, [updateStatusTabsOverflow, summary]);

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
      if (!job) return 92;
      const expiresInfo = getExpiresDateInfo(job.expires_at);
      const hasUrgentDeadline =
        expiresInfo !== null && expiresInfo.urgency !== "normal";
      const hasMetaLine = Boolean(
        hasUrgentDeadline || job.possible_duplicate_of,
      );
      return hasMetaLine ? 114 : 84;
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

  const commitJobSelection = useCallback((jobId: string | null) => {
    setPendingJobSwitchId(null);
    setIsCareerKitDirty(false);
    setSelectedJobId(jobId);
  }, []);

  const requestSelectJob = useCallback(
    (jobId: string | null) => {
      if (jobId === selectedJobId) return;
      if (isCareerKitDirty && jobId !== null) {
        setPendingJobSwitchId(jobId);
        return;
      }
      commitJobSelection(jobId);
    },
    [selectedJobId, isCareerKitDirty, commitJobSelection],
  );

  const handleSelectInspectorTab = useCallback((tab: InspectorTab) => {
    setInspectorTab(tab);
    if (tab === "cover_letter" || tab === "interview_prep") {
      setCareerKitActivated(true);
    }
  }, []);

  useEffect(() => {
    setInspectorTab("overview");
    setCareerKitActivated(false);
    setIsCareerKitDirty(false);
    setPendingJobSwitchId(null);
    setPdfRefreshNonce(0);
    setShowAtsJson(false);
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

  const anyOverlayOpen =
    filtersOpen || statusPopoverOpen || careerKitPopoverOpen || addModalOpen;

  // Keyboard navigation: j/k, / (search), [ (collapse list), o (open), p (PDF tab), Esc (clear bulk selection)
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      if (e.key === "Escape") {
        if (pendingJobSwitchId) {
          e.preventDefault();
          setPendingJobSwitchId(null);
          return;
        }
        if (
          !anyOverlayOpen &&
          !editingMeta &&
          (selectAllMatching || selectedIds.size > 0)
        ) {
          e.preventDefault();
          setSelectedIds(new Set());
          setSelectAllMatching(false);
          setExcludedIds(new Set());
          setBulkConfirmOpen(false);
          lastClickedIndexRef.current = null;
        }
        return;
      }

      if (isEditableTarget(e.target)) return;
      if (anyOverlayOpen) return;

      if (e.key === "/") {
        e.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
        return;
      }

      if (e.key === "[") {
        e.preventDefault();
        toggleQueueCollapsed();
        return;
      }

      if (e.key === "j" || e.key === "ArrowDown") {
        if (jobs.length === 0) return;
        e.preventDefault();
        const idx = jobs.findIndex((j) => j.id === selectedJobId);
        const nextIdx = idx < 0 ? 0 : Math.min(jobs.length - 1, idx + 1);
        const nextId = jobs[nextIdx]?.id ?? null;
        if (!queueCollapsed) {
          rowVirtualizer.scrollToIndex(nextIdx, { align: "auto" });
        }
        if (
          hasMore &&
          !loadingMoreRef.current &&
          nextIdx >= jobs.length - LOAD_MORE_THRESHOLD
        ) {
          void fetchBatch(jobs.length, "append");
        }
        requestSelectJob(nextId);
        return;
      }

      if (e.key === "k" || e.key === "ArrowUp") {
        if (jobs.length === 0) return;
        e.preventDefault();
        const idx = jobs.findIndex((j) => j.id === selectedJobId);
        const nextIdx = idx <= 0 ? 0 : idx - 1;
        const nextId = jobs[nextIdx]?.id ?? null;
        if (!queueCollapsed) {
          rowVirtualizer.scrollToIndex(nextIdx, { align: "auto" });
        }
        requestSelectJob(nextId);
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
        setInspectorTab((t) => (t === "pdf" ? "overview" : "pdf"));
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [
    jobs,
    selectedJobId,
    detail,
    onLaunchBrowser,
    rowVirtualizer,
    hasMore,
    fetchBatch,
    anyOverlayOpen,
    editingMeta,
    pendingJobSwitchId,
    queueCollapsed,
    selectAllMatching,
    selectedIds.size,
    requestSelectJob,
    toggleQueueCollapsed,
  ]);

  function startEditingMeta() {
    if (!detail) return;
    setTitleDraft(detail.title ?? "");
    setCompanyDraft(detail.company ?? "");
    setEditingMeta(true);
  }

  async function handleSaveMeta() {
    if (!detail) return;
    const cleanedTitle = titleDraft.trim();
    if (!cleanedTitle) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Título obrigatório",
          body: "O título/cargo não pode ficar vazio.",
        },
        { durationMs: 3500, recordInHistory: false },
      );
      return;
    }
    setSavingMeta(true);
    try {
      const res = await api.updateJobDetails(detail.id, {
        title: cleanedTitle,
        company: companyDraft.trim() || null,
      });
      if (res.job) {
        setDetail(res.job);
      }
      setEditingMeta(false);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Dados da vaga atualizados",
          body: "Título e empresa salvos com sucesso.",
        },
        { durationMs: 3200, recordInHistory: false },
      );
      void fetchBatch(0, "replace");
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao atualizar vaga",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível atualizar os dados da vaga.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
    } finally {
      setSavingMeta(false);
    }
  }

  async function handleStatusUpdate(nextStatus: JobStatus): Promise<boolean> {
    if (!detail) return false;
    setUpdatingStatus(true);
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
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Status atualizado",
          body: `Vaga movida para ${JOB_STATUS_META[nextStatus].label}.`,
        },
        { durationMs: 3200, recordInHistory: false },
      );
      onSummaryChanged();
      void fetchBatch(0, "replace");
      return true;
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao atualizar status",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível atualizar o status.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
      return false;
    } finally {
      setUpdatingStatus(false);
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
          title: "PDF re-exportado",
          body: `Motor nativo gerou o currículo (${kb} KB).`,
        },
        { durationMs: 3500, recordInHistory: false },
      );
      onSummaryChanged();
      void fetchBatch(0, "replace");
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
        { durationMs: 4500, recordInHistory: false },
      );
    } finally {
      setReexportingPdf(false);
    }
  }

  async function handleRunNextPipelineStep(request: PipelineRunRequest) {
    if (agentMode && onOpenAgentPrompt && hasAiPipelineStep(request.step, request.steps)) {
      const targetJobId = request.job_id ?? detail?.id ?? null;
      const task =
        request.step === "triage"
          ? "triage_job"
          : request.step === "build-cv"
            ? "tailor_job"
            : request.step === "apply"
              ? "apply_assist"
              : "pipeline_agent";
      onOpenAgentPrompt({
        task,
        jobId: targetJobId,
        jobTitle: detail?.title ?? null,
        company: detail?.company ?? null,
        hitlReason: detail?.hitl_reason ?? null,
        hitlUrl: detail?.hitl_url ?? detail?.canonical_url ?? null,
      });
      return;
    }
    if (!onRunStep) return;
    setRunningNextStep(true);
    try {
      await onRunStep(request);
      pushNotification(
        {
          category: "system",
          kind: "info",
          title: `Etapa "${request.step}" disparada`,
        },
        { durationMs: 3200, recordInHistory: false },
      );
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Falha ao iniciar etapa",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível disparar a etapa do pipeline.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
    } finally {
      setRunningNextStep(false);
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
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro ao dispensar duplicata",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível dispensar o alerta de duplicata.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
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
      if (res.failed_count === 0) {
        setBulkSummary(null);
        pushNotification(
          {
            category: "system",
            kind: "success",
            title: `${res.updated_count} vaga(s) atualizada(s)`,
            body: `Status alterado para ${JOB_STATUS_META[res.status].label}.`,
          },
          { durationMs: 3800, recordInHistory: false },
        );
      } else {
        setBulkSummary(res);
        pushNotification(
          {
            category: "system",
            kind: "warning",
            title: `Ação em massa parcial: ${res.updated_count} OK · ${res.failed_count} falha(s)`,
          },
          { durationMs: 5000, recordInHistory: false },
        );
      }
      setBulkNotes("");
      clearBulkSelection();
      onSummaryChanged();
      void fetchBatch(0, "replace");
      if (selectedJobId && res.updated_ids.includes(selectedJobId)) {
        void fetchDetail(selectedJobId);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Não foi possível atualizar o status em massa.";
      setBulkError(msg);
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro na ação em massa",
          body: msg,
        },
        { durationMs: 4500, recordInHistory: false },
      );
    } finally {
      setBulkSubmitting(false);
    }
  }

  async function handleRetryFailedJob() {
    if (!detail) return;
    const req = inferRetryRequest(detail, parsedError?.stage ?? null);
    if (agentMode && onOpenAgentPrompt && hasAiPipelineStep(req.step, req.steps)) {
      onOpenAgentPrompt({
        task:
          req.step === "triage"
            ? "triage_job"
            : req.step === "build-cv"
              ? "tailor_job"
              : "apply_assist",
        jobId: detail.id,
        jobTitle: detail.title,
        company: detail.company,
      });
      return;
    }
    if (!onRunStep) return;
    setRetryingError(true);
    try {
      await onRunStep(req);
      pushNotification(
        {
          category: "system",
          kind: "info",
          title: `Nova tentativa iniciada (${req.step})`,
        },
        { durationMs: 3500, recordInHistory: false },
      );
    } catch (err) {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Falha ao retentar vaga",
          body:
            err instanceof ApiError
              ? err.message
              : "Não foi possível retentar esta vaga.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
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

  const statusSelectOptions = useMemo(
    () =>
      JOB_STATUSES.map((st) => ({
        value: st,
        label: `${JOB_STATUS_META[st].label} (${st})`,
      })),
    [],
  );

  const nextPipelineAction = useMemo(
    () => (detail && onRunStep ? getNextPipelineAction(detail) : null),
    [detail, onRunStep],
  );

  const selectedJobIndex = useMemo(
    () => jobs.findIndex((j) => j.id === selectedJobId),
    [jobs, selectedJobId],
  );

  const hasSecondaryFilters =
    platformFilter !== "all" ||
    Boolean(debouncedQuery) ||
    hasPdfFilter !== "all" ||
    tagFilter !== "all";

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

  const platformSelectOptions = useMemo(
    () => [
      { value: "all", label: "Todas plataformas" },
      ...platformOptions.map((p) => ({
        value: p.id,
        label: p.count !== null ? `${p.label} (${p.count})` : p.label,
      })),
    ],
    [platformOptions],
  );

  const pdfCacheKey = detail
    ? pdfRefreshNonce > 0
      ? `${detail.updated_at}-${pdfRefreshNonce}`
      : detail.updated_at
    : undefined;
  const pdfUrl = detail ? getJobPdfUrl(detail.id, { cacheKey: pdfCacheKey }) : "";

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      {/* Compact filter bar + typographic status tabs with overflow indicators */}
      <div className="shrink-0 border-b border-hairline bg-surface-1 px-4 pt-2.5">
        <div className="flex flex-wrap items-center gap-2 pb-2">
          {/* Search input with / shortcut */}
          <div className="relative min-w-[210px] max-w-md flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <input
              ref={searchInputRef}
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Buscar título, empresa ou URL... (/)"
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

          {/* Sort controls */}
          <div className="flex items-center gap-1">
            <Select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as JobSortBy)}
              aria-label="Ordenar por"
              className="min-w-[132px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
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
              className="inline-flex h-[30px] items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
            >
              {sortDir === "desc" ? (
                <ArrowDown className="h-3.5 w-3.5" />
              ) : (
                <ArrowUp className="h-3.5 w-3.5" />
              )}
            </button>
          </div>

          {/* Compact Filters Popover (Platform, PDF, Duplicates) */}
          <JobsFiltersPopover
            platformFilter={platformFilter}
            platformOptions={platformSelectOptions}
            hasPdfFilter={hasPdfFilter}
            tagFilter={tagFilter}
            onPlatformChange={(v) =>
              setPlatformFilter(v as SourcePlatform | "all")
            }
            onHasPdfChange={setHasPdfFilter}
            onTagChange={setTagFilter}
            onReset={() => {
              setPlatformFilter("all");
              setHasPdfFilter("all");
              setTagFilter("all");
            }}
            onOpenChange={setFiltersOpen}
          />

          <button
            type="button"
            onClick={() => setAddModalOpen(true)}
            className="inline-flex h-[30px] items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-2.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Adicionar vaga</span>
          </button>

          <button
            type="button"
            onClick={() => {
              onSummaryChanged();
              void fetchBatch(0, "replace");
              if (selectedJobId) {
                void fetchDetail(selectedJobId, undefined, {
                  forcePdfReload: true,
                });
              }
            }}
            disabled={loadingList}
            aria-label="Atualizar"
            title="Atualizar lista, contadores e detalhes da vaga"
            className="inline-flex h-[30px] items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loadingList ? "animate-spin" : ""}`}
            />
            <span className="hidden sm:inline">Atualizar</span>
          </button>

          <div
            className="tabular-nums-mono ml-auto text-xs text-ink-meta"
            title={
              hasSecondaryFilters
                ? "Quantidade de vagas correspondentes aos filtros ativos"
                : "Total de vagas neste status"
            }
          >
            {total} {total === 1 ? "vaga" : "vagas"}
            {hasSecondaryFilters ? " filtradas" : ""}
          </div>
        </div>

        {/* Horizontal typographic status tab bar with overflow fade indicators */}
        <div className="relative">
          {statusOverflow.left && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 left-0 z-10 flex w-7 items-center bg-gradient-to-r from-surface-1 via-surface-1/90 to-transparent"
            >
              <ChevronLeft className="h-3.5 w-3.5 text-ink-muted" />
            </div>
          )}
          <div
            ref={statusTabsRef}
            onScroll={updateStatusTabsOverflow}
            role="tablist"
            aria-label="Filtrar por status"
            className="-mb-px flex items-center gap-4 overflow-x-auto pr-4"
          >
            <button
              type="button"
              role="tab"
              aria-selected={statusFilter === "ALL"}
              onClick={() => setStatusFilter("ALL")}
              title={
                statusFilter === "ALL" && hasSecondaryFilters && summary
                  ? `Neste filtro: ${total} · Total geral: ${summary.total_jobs}`
                  : undefined
              }
              className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                statusFilter === "ALL"
                  ? "border-accent text-ink-primary"
                  : "border-transparent text-ink-secondary hover:text-ink-primary"
              }`}
            >
              <span>Todas</span>
              {(statusFilter === "ALL" || summary) && (
                <span
                  className={`tabular-data text-xs ${
                    statusFilter === "ALL"
                      ? "text-ink-secondary"
                      : hasSecondaryFilters
                        ? "text-ink-muted/65"
                        : "text-ink-muted"
                  }`}
                >
                  {statusFilter === "ALL" ? total : summary?.total_jobs}
                </span>
              )}
            </button>

            {JOB_STATUSES.map((st) => {
              const meta = JOB_STATUS_META[st];
              const active = statusFilter === st;
              const globalCount = summary?.counts?.[st];
              const displayedCount = active ? total : globalCount;
              return (
                <button
                  key={st}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setStatusFilter(st)}
                  title={
                    active && hasSecondaryFilters && globalCount !== undefined
                      ? `Neste filtro: ${total} · Total geral em ${meta.shortLabel}: ${globalCount}`
                      : hasSecondaryFilters && globalCount !== undefined
                        ? `Total geral em ${meta.shortLabel} (sem filtros adicionais): ${globalCount}`
                        : undefined
                  }
                  className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                    active
                      ? "border-accent text-ink-primary"
                      : "border-transparent text-ink-secondary hover:text-ink-primary"
                  }`}
                >
                  <span>{meta.shortLabel}</span>
                  {displayedCount !== undefined && (
                    <span
                      className={`tabular-data text-xs ${
                        active
                          ? "text-ink-secondary"
                          : hasSecondaryFilters
                            ? "text-ink-muted/65"
                            : "text-ink-muted"
                      }`}
                    >
                      {displayedCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          {statusOverflow.right && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 right-0 z-10 flex w-7 items-center justify-end bg-gradient-to-l from-surface-1 via-surface-1/90 to-transparent"
            >
              <ChevronRight className="h-3.5 w-3.5 text-ink-muted" />
            </div>
          )}
        </div>
      </div>

      {/* Master-detail split */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left master virtualized list (collapsible via button or `[`) */}
        {!queueCollapsed && (
          <div className="flex w-[320px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[350px]">
            <div className="shrink-0 border-b border-hairline bg-surface-1 px-3 py-2">
              <div className="flex items-center justify-between gap-2 text-xs">
                {jobs.length > 0 ? (
                  <label className="flex min-w-0 cursor-pointer select-none items-center gap-2 text-ink-secondary hover:text-ink-primary">
                    <input
                      ref={selectAllCheckboxRef}
                      type="checkbox"
                      checked={allLoadedChecked}
                      onChange={handleToggleSelectLoaded}
                      aria-label="Selecionar carregadas"
                      className="h-3.5 w-3.5 shrink-0 accent-accent"
                    />
                    <span className="truncate">
                      Selecionar carregadas ({jobs.length})
                    </span>
                  </label>
                ) : (
                  <span className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                    Lista de vagas
                  </span>
                )}

                <div className="flex shrink-0 items-center gap-1.5">
                  {effectiveSelectedCount > 0 && (
                    <>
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
                    </>
                  )}
                  <button
                    type="button"
                    onClick={toggleQueueCollapsed}
                    aria-label="Recolher lista de vagas"
                    title="Recolher lista de vagas (atalho: [)"
                    className="inline-flex h-6 w-6 items-center justify-center rounded-[var(--radius-control)] text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary"
                  >
                    <PanelLeftClose className="h-3.5 w-3.5" />
                  </button>
                </div>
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
                    Ajuste os filtros ou execute o pipeline para ingerir novas
                    vagas.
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
                    const expiresInfo = getExpiresDateInfo(job.expires_at);
                    const hasUrgentDeadline =
                      expiresInfo !== null && expiresInfo.urgency !== "normal";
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
                          className={`flex w-full items-start gap-2.5 border-l-2 px-3 py-2.5 transition-colors ${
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
                            <button
                              type="button"
                              onClick={() => requestSelectJob(job.id)}
                              aria-current={selected ? "true" : undefined}
                              className="block w-full text-left focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                            >
                              {/* Line 1: Title + right-aligned compact scores */}
                              <div className="flex items-baseline justify-between gap-2">
                                <span className="min-w-0 truncate text-sm font-medium text-ink-primary">
                                  {job.title || "Vaga sem título"}
                                </span>
                                {scoreParts.length > 0 && (
                                  <span className="tabular-nums-mono shrink-0 text-[0.6875rem] text-ink-meta">
                                    {scoreParts.join(" · ")}
                                  </span>
                                )}
                              </div>

                              {/* Line 2: Company · Platform + Status dot + PDF chip */}
                              <div className="mt-1 flex items-center justify-between gap-2 text-xs">
                                <div className="flex min-w-0 items-center gap-1.5 text-ink-secondary">
                                  <span className="editorial-byline truncate text-[0.8125rem]">
                                    {job.company || "Empresa não informada"}
                                  </span>
                                  <span
                                    className="shrink-0 text-ink-muted"
                                    aria-hidden="true"
                                  >
                                    ·
                                  </span>
                                  <span className="shrink-0 text-[0.6875rem] text-ink-meta">
                                    {getPlatformLabel(job.source_platform)}
                                  </span>
                                </div>

                                <div className="flex shrink-0 items-center gap-1.5">
                                  <span className="inline-flex items-center gap-1 text-[0.6875rem] text-ink-secondary">
                                    <span
                                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                                      aria-hidden="true"
                                    />
                                    <span>{meta.shortLabel}</span>
                                  </span>
                                  {job.has_pdf && (
                                    <span
                                      title="Currículo PDF disponível"
                                      className="inline-flex items-center gap-0.5 rounded-[var(--radius-control)] border border-hairline bg-surface-3/70 px-1 py-0.5 text-[0.625rem] font-medium text-ink-secondary"
                                    >
                                      <FileText className="h-2.5 w-2.5 text-accent" />
                                      PDF
                                    </span>
                                  )}
                                </div>
                              </div>
                            </button>

                            {/* Line 3 (only urgent deadline or duplicate alert; non-urgent dates live in detail) */}
                            {(hasUrgentDeadline ||
                              job.possible_duplicate_of) && (
                              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[0.6875rem]">
                                {hasUrgentDeadline && expiresInfo && (
                                  <span
                                    title={expiresInfo.tooltip}
                                    className={`tabular-nums-mono inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-0.5 ${
                                      expiresInfo.urgency === "expired"
                                        ? "border border-status-err/35 bg-status-err/12 font-medium text-status-err"
                                        : "border border-status-warn/35 bg-status-warn/12 font-medium text-status-warn"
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
                Exibindo {jobs.length} de {total}{" "}
                {total === 1 ? "vaga" : "vagas"}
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
        )}

        {/* Right editorial detail inspector — fixed compact header + 4 sub-tabs */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
          {!selectedJobId ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 text-xs text-ink-muted">
              {queueCollapsed && (
                <button
                  type="button"
                  onClick={toggleQueueCollapsed}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary hover:border-accent/50"
                >
                  <PanelLeftOpen className="h-3.5 w-3.5" />
                  <span>Expandir lista de vagas</span>
                </button>
              )}
              <span>Selecione uma vaga na lista para inspecionar os detalhes.</span>
            </div>
          ) : loadingDetail && !detail ? (
            <div className="flex flex-1 items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              <span>Carregando detalhes da vaga...</span>
            </div>
          ) : detailError ? (
            <div className="m-6 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-4 text-xs text-status-err">
              {detailError}
            </div>
          ) : detail ? (
            <>
              {/* Unsaved Cover Letter guard banner */}
              {pendingJobSwitchId && (
                <div
                  role="alertdialog"
                  aria-label="Confirmar descarte da Cover Letter"
                  className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-status-warn/45 bg-status-warn/12 px-5 py-2 text-xs text-status-warn-fg"
                >
                  <span>
                    Você tem alterações não salvas na Cover Letter desta vaga.
                    Descartar e trocar de vaga?
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setPendingJobSwitchId(null)}
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs font-medium text-ink-secondary hover:text-ink-primary"
                    >
                      Continuar editando
                    </button>
                    <button
                      type="button"
                      onClick={() => commitJobSelection(pendingJobSwitchId)}
                      className="rounded-[var(--radius-control)] bg-status-warn px-2.5 py-1 text-xs font-medium text-canvas hover:opacity-90"
                    >
                      Descartar e trocar
                    </button>
                  </div>
                </div>
              )}

              {/* Compact fixed inspector header */}
              <div className="shrink-0 border-b border-hairline bg-surface-1/50 px-5 pt-3">
                {/* Row 1: collapsed queue nav + badges + compact scores + shortcuts hint */}
                <div className="flex flex-wrap items-center gap-2">
                  {queueCollapsed && (
                    <div className="mr-1 flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1 py-0.5">
                      <button
                        type="button"
                        onClick={toggleQueueCollapsed}
                        aria-label="Expandir lista de vagas"
                        title="Expandir lista de vagas (atalho: [)"
                        className="inline-flex h-5 w-5 items-center justify-center rounded text-ink-secondary hover:bg-surface-3 hover:text-ink-primary"
                      >
                        <PanelLeftOpen className="h-3.5 w-3.5" />
                      </button>
                      {jobs.length > 0 && selectedJobIndex >= 0 && (
                        <>
                          <button
                            type="button"
                            disabled={selectedJobIndex <= 0}
                            onClick={() => {
                              const prev = jobs[selectedJobIndex - 1];
                              if (prev) requestSelectJob(prev.id);
                            }}
                            aria-label="Vaga anterior"
                            className="inline-flex h-5 w-5 items-center justify-center rounded text-ink-secondary hover:bg-surface-3 hover:text-ink-primary disabled:opacity-35"
                          >
                            <ChevronLeft className="h-3.5 w-3.5" />
                          </button>
                          <span className="tabular-nums-mono px-1 text-[0.6875rem] text-ink-secondary">
                            {selectedJobIndex + 1}/{total}
                          </span>
                          <button
                            type="button"
                            disabled={selectedJobIndex >= jobs.length - 1}
                            onClick={() => {
                              const next = jobs[selectedJobIndex + 1];
                              if (next) requestSelectJob(next.id);
                            }}
                            aria-label="Próxima vaga"
                            className="inline-flex h-5 w-5 items-center justify-center rounded text-ink-secondary hover:bg-surface-3 hover:text-ink-primary disabled:opacity-35"
                          >
                            <ChevronRight className="h-3.5 w-3.5" />
                          </button>
                        </>
                      )}
                    </div>
                  )}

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

                  <div className="tabular-nums-mono ml-auto flex items-center gap-3 text-xs">
                    {detail.match_score !== null && (
                      <span className="text-ink-secondary">
                        Match{" "}
                        <strong className="font-semibold text-ink-primary">
                          {formatScore(detail.match_score)}
                        </strong>
                      </span>
                    )}
                    {detail.ats_score !== null && (
                      <span className="text-ink-secondary">
                        ATS{" "}
                        <strong className="font-semibold text-accent">
                          {formatScore(detail.ats_score)}
                        </strong>
                      </span>
                    )}
                    <span className="hidden font-mono text-[0.6875rem] text-ink-muted 2xl:inline">
                      j/k · / busca · [ lista · o abrir · p PDF
                    </span>
                  </div>
                </div>

                {/* Row 2: Title / company (or inline edit form) */}
                {editingMeta ? (
                  <div className="mt-2.5 space-y-2 rounded-[var(--radius-control)] border border-accent/40 bg-surface-1 p-3">
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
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
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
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
                  <div className="mt-2 flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h2 className="editorial-headline editorial-title-long break-words text-[1.375rem] leading-tight text-ink-primary lg:text-[1.625rem]">
                        {detail.title || "Vaga sem título"}
                      </h2>
                      <p className="editorial-byline mt-0.5 text-sm">
                        {detail.company || "Empresa não informada"}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={startEditingMeta}
                      title="Editar título/cargo e empresa desta vaga"
                      className="mt-0.5 inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-accent/50 hover:bg-surface-2 hover:text-ink-primary"
                    >
                      <Pencil className="h-3 w-3" />
                      <span className="hidden sm:inline">Editar título</span>
                    </button>
                  </div>
                )}

                {/* Row 3: Primary CTA + Contextual Next Step + PdfSplitButton + Status Popover */}
                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    title="Abre a URL original da vaga no Chromium persistente (atalho: o)"
                    onClick={() =>
                      void onLaunchBrowser(
                        detail.canonical_url || detail.hitl_url || "",
                      )
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-semibold text-canvas transition-opacity hover:opacity-90"
                  >
                    <Globe className="h-3.5 w-3.5" />
                    <span>Abrir Link da Vaga</span>
                  </button>

                  {nextPipelineAction && (
                    <button
                      type="button"
                      disabled={runningNextStep}
                      title={nextPipelineAction.title}
                      onClick={() =>
                        void handleRunNextPipelineStep(
                          nextPipelineAction.request,
                        )
                      }
                      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/50 bg-accent-subtle px-2.5 py-1.5 text-xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:opacity-50"
                    >
                      {runningNextStep ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Play className="h-3 w-3 fill-current" />
                      )}
                      <span>{nextPipelineAction.label}</span>
                    </button>
                  )}

                  {detail.hitl_url &&
                    detail.hitl_url !== detail.canonical_url && (
                      <button
                        type="button"
                        title={`Abre a URL onde o HITL pausou: ${detail.hitl_url}`}
                        onClick={() => void onLaunchBrowser(detail.hitl_url!)}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3"
                      >
                        <Globe className="h-3.5 w-3.5 text-status-warn" />
                        <span>Abrir URL HITL</span>
                      </button>
                    )}

                  <PdfSplitButton
                    hasPdf={detail.has_pdf}
                    showInlinePdf={inspectorTab === "pdf"}
                    onToggleInlinePdf={() =>
                      setInspectorTab((t) => (t === "pdf" ? "overview" : "pdf"))
                    }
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

                  <JobsStatusPopover
                    currentStatus={detail.status}
                    statusDraft={statusDraft}
                    statusNotes={statusNotes}
                    statusOptions={statusSelectOptions}
                    updating={updatingStatus}
                    onStatusDraftChange={setStatusDraft}
                    onStatusNotesChange={setStatusNotes}
                    onSubmit={() => handleStatusUpdate(statusDraft)}
                    onOpenChange={setStatusPopoverOpen}
                  />
                </div>

                {/* Row 4: 4 Inspector Sub-tabs */}
                <div
                  role="tablist"
                  aria-label="Seções da vaga"
                  className="-mb-px mt-3 flex items-center gap-5 overflow-x-auto"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "overview"}
                    onClick={() => handleSelectInspectorTab("overview")}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                      inspectorTab === "overview"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <span>Visão Geral & JD</span>
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "pdf"}
                    onClick={() => handleSelectInspectorTab("pdf")}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                      inspectorTab === "pdf"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <FileText className="h-3.5 w-3.5" />
                    <span>Currículo PDF</span>
                    {detail.has_pdf && (
                      <span className="h-1.5 w-1.5 rounded-full bg-status-ok" />
                    )}
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "cover_letter"}
                    onClick={() => handleSelectInspectorTab("cover_letter")}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                      inspectorTab === "cover_letter"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    <span>Cover Letter</span>
                    {isCareerKitDirty && (
                      <span
                        title="Alterações não salvas"
                        className="h-1.5 w-1.5 rounded-full bg-status-warn"
                      />
                    )}
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={inspectorTab === "interview_prep"}
                    onClick={() => handleSelectInspectorTab("interview_prep")}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2 pt-1 text-xs font-medium transition-colors ${
                      inspectorTab === "interview_prep"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <BookOpenCheck className="h-3.5 w-3.5" />
                    <span>Interview Prep</span>
                  </button>
                </div>
              </div>

              {/* Sub-tab 1: Visão Geral & JD (continuous scroll, zero nested scroll traps) */}
              {inspectorTab === "overview" && (
                <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5 lg:px-8">
                  <div className="mx-auto max-w-4xl space-y-5">
                    {/* Metadata & Dates strip */}
                    <section className="space-y-3 border-b border-hairline pb-4">
                      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs">
                        <div>
                          <span className="text-[0.6875rem] uppercase tracking-wider text-ink-muted">
                            Atualizada:{" "}
                          </span>
                          <span className="tabular-nums-mono text-ink-secondary">
                            {formatDate(detail.updated_at)}
                          </span>
                        </div>
                        {detail.applied_at && (
                          <div>
                            <span className="text-[0.6875rem] uppercase tracking-wider text-ink-muted">
                              Aplicada:{" "}
                            </span>
                            <span className="tabular-nums-mono text-ink-secondary">
                              {formatDate(detail.applied_at)}
                            </span>
                          </div>
                        )}
                        {detailPostedInfo && (
                          <span
                            title={detailPostedInfo.tooltip}
                            className="tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-xs text-ink-secondary"
                          >
                            <Calendar className="h-3 w-3 shrink-0 text-ink-muted" />
                            <span>{detailPostedInfo.label}</span>
                          </span>
                        )}
                        {detailExpiresInfo && (
                          <span
                            title={detailExpiresInfo.tooltip}
                            className={`tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2 py-0.5 text-xs ${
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

                      <div className="flex flex-col gap-1">
                        <CopyableText label="URL" value={detail.canonical_url} />
                        {detail.hitl_url &&
                          detail.hitl_url !== detail.canonical_url && (
                            <CopyableText
                              label="URL HITL"
                              value={detail.hitl_url}
                            />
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
                            {onNavigateToSettings &&
                              parsedError.suggestChangeModel && (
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

                    {/* Triage reasoning & Missing requirements */}
                    {(detail.triage_reasoning ||
                      detail.missing_requirements.length > 0) && (
                      <section className="space-y-4">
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
                              Requisitos Ausentes (
                              {detail.missing_requirements.length})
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
                                    Keywords Ausentes (
                                    {parsedAts.missingKeywords.length})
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

                    {/* Full raw_jd — continuous flow (no nested max-h scroll trap) */}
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
                        <div className="border-t border-hairline pt-4">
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
                </div>
              )}

              {/* Sub-tab 2: Currículo PDF (full height with unified PdfViewer toolbar) */}
              {inspectorTab === "pdf" && (
                <div className="flex min-h-0 flex-1 flex-col">
                  {detail.has_pdf ? (
                    <PdfViewer
                      url={pdfUrl}
                      fill
                      className="min-h-0 flex-1"
                      headerLeading={
                        <div
                          className="flex items-center gap-1.5 text-xs font-medium text-ink-primary"
                          title={detail.pdf_path ?? undefined}
                        >
                          <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
                          <span>Currículo PDF</span>
                        </div>
                      }
                    />
                  ) : (
                    <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 text-center text-xs text-ink-muted">
                      <FileText className="h-8 w-8 text-ink-muted/60" />
                      <p className="max-w-sm">
                        Esta vaga ainda não possui currículo PDF gerado.
                      </p>
                      {tailoredResumeId ? (
                        <button
                          type="button"
                          disabled={reexportingPdf}
                          onClick={() => void handleReexportPdf()}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/50 bg-accent-subtle px-3 py-1.5 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50"
                        >
                          {reexportingPdf ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <RefreshCw className="h-3.5 w-3.5" />
                          )}
                          <span>Re-exportar PDF</span>
                        </button>
                      ) : onRunStep && detail.status === "TRIAGED_IN" ? (
                        <button
                          type="button"
                          disabled={runningNextStep}
                          onClick={() =>
                            void handleRunNextPipelineStep({
                              step: "build-cv",
                              job_id: detail.id,
                            })
                          }
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-50"
                        >
                          <Play className="h-3 w-3 fill-current" />
                          <span>Gerar CV</span>
                        </button>
                      ) : null}
                    </div>
                  )}
                </div>
              )}

              {/* Sub-tabs 3 & 4: Cover Letter & Interview Prep (lazy-loaded on first tab visit, state preserved across tab switches) */}
              {careerKitActivated && (
                <div
                  className={`min-h-0 flex-1 overflow-y-auto px-6 py-5 lg:px-8 ${
                    inspectorTab === "cover_letter" ||
                    inspectorTab === "interview_prep"
                      ? ""
                      : "hidden"
                  }`}
                >
                  <div className="mx-auto max-w-4xl">
                    <JobCareerKitPanel
                      jobId={detail.id}
                      jobTitle={detail.title}
                      company={detail.company}
                      agentMode={agentMode}
                      onOpenAgentPrompt={onOpenAgentPrompt}
                      mode={
                        inspectorTab === "interview_prep"
                          ? "interview_prep"
                          : "cover_letter"
                      }
                      enabled={careerKitActivated}
                      onDirtyChange={setIsCareerKitDirty}
                      onPopoverOpenChange={setCareerKitPopoverOpen}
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
                  </div>
                </div>
              )}
            </>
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
            pushNotification(
              {
                category: "system",
                kind: "warning",
                title: "Vaga salva com aviso",
                body: `Não foi possível iniciar o pipeline: ${res.pipeline_warning}`,
              },
              { durationMs: 5000, recordInHistory: false },
            );
          } else if (res.task) {
            pushNotification(
              {
                category: "system",
                kind: "success",
                title: `Vaga ${res.overwritten ? "atualizada" : "adicionada"}`,
                body: `Etapa "${res.task.step}" iniciada.`,
              },
              { durationMs: 3800, recordInHistory: false },
            );
          } else {
            pushNotification(
              {
                category: "system",
                kind: "success",
                title: res.overwritten
                  ? "Vaga existente atualizada"
                  : "Vaga adicionada manualmente",
              },
              { durationMs: 3500, recordInHistory: false },
            );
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
