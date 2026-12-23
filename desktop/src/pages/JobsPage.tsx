import {
  AlertTriangle,
  Calendar,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Code2,
  Copy,
  FileArchive,
  FileText,
  Filter,
  Globe,
  Loader2,
  Pencil,
  RefreshCw,
  Save,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CopyableText } from "../components/CopyableText";
import { EditorialJsonView } from "../components/EditorialJsonView";
import { PdfViewer } from "../components/PdfViewer";
import { Select } from "../components/Select";
import {
  JOB_STATUS_META,
  PLATFORM_LABELS,
  PlatformBadge,
  StatusBadge,
} from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { revealInFileManager } from "../lib/tauri";
import {
  JOB_STATUSES,
  SOURCE_PLATFORMS,
  type JobDetail,
  type JobRecord,
  type JobStatus,
  type PossibleDuplicateRef,
  type SourcePlatform,
  type SummaryResponse,
} from "../lib/types";

const PAGE_SIZE = 50;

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

function getDuplicateInfo(dup: PossibleDuplicateRef | null | undefined): {
  label: string;
  tooltip: string;
} | null {
  if (!dup) return null;
  const title = dup.title || "Vaga sem título";
  const company = dup.company || "Empresa não informada";
  return {
    label: `Possível duplicata (${dup.status})`,
    tooltip: `Possível duplicata de "${title}" — ${company} (ID: ${dup.id}, status: ${dup.status})`,
  };
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("[contenteditable='true']"));
}

export interface JobsPageProps {
  initialStatus?: JobStatus | "ALL";
  summary?: SummaryResponse | null;
  refreshSignal: number;
  onLaunchBrowser: (url: string) => Promise<void>;
  onSummaryChanged: () => void;
}

export function JobsPage({
  initialStatus = "ALL",
  summary,
  refreshSignal,
  onLaunchBrowser,
  onSummaryChanged,
}: JobsPageProps) {
  const [statusFilter, setStatusFilter] = useState<JobStatus | "ALL">(
    initialStatus,
  );
  const [platformFilter, setPlatformFilter] = useState<SourcePlatform | "all">(
    "all",
  );
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [offset, setOffset] = useState(0);

  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingList, setLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [statusDraft, setStatusDraft] = useState<JobStatus>("NEW");
  const [statusNotes, setStatusNotes] = useState("");
  const [updatingStatus, setUpdatingStatus] = useState(false);
  const [reexportingPdf, setReexportingPdf] = useState(false);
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

  const itemRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const prevDetailRef = useRef<{ id: string; updatedAt: string } | null>(null);
  const lastRefreshSignalRef = useRef(refreshSignal);

  // Sync external initialStatus navigation (e.g., from Dashboard funnel click)
  useEffect(() => {
    setStatusFilter(initialStatus);
    setOffset(0);
  }, [initialStatus]);

  // Debounce search query
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const fetchList = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingList(true);
      setListError(null);
      try {
        const res = await api.listJobs(
          {
            status: statusFilter,
            platform: platformFilter,
            q: debouncedQuery || undefined,
            limit: PAGE_SIZE,
            offset,
          },
          signal,
        );
        setJobs(res.items);
        setTotal(res.total);
        setSelectedJobId((prev) => {
          if (prev && res.items.some((j) => j.id === prev)) {
            return prev;
          }
          return res.items.length > 0 ? res.items[0].id : null;
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setListError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar lista de vagas.",
        );
      } finally {
        setLoadingList(false);
      }
    },
    [statusFilter, platformFilter, debouncedQuery, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchList(controller.signal);
    return () => controller.abort();
  }, [fetchList, refreshSignal]);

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

  // Keyboard navigation: j/ArrowDown, k/ArrowUp, o (open browser), p (toggle PDF)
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
          const nextId = jobs[nextIdx]?.id ?? null;
          if (nextId) {
            itemRefs.current.get(nextId)?.scrollIntoView({ block: "nearest" });
          }
          return nextId;
        });
        return;
      }

      if (e.key === "k" || e.key === "ArrowUp") {
        if (jobs.length === 0) return;
        e.preventDefault();
        setSelectedJobId((prev) => {
          const idx = jobs.findIndex((j) => j.id === prev);
          const nextIdx = idx <= 0 ? 0 : idx - 1;
          const nextId = jobs[nextIdx]?.id ?? null;
          if (nextId) {
            itemRefs.current.get(nextId)?.scrollIntoView({ block: "nearest" });
          }
          return nextId;
        });
        return;
      }

      if (e.key === "o") {
        if (!detail) return;
        const targetUrl = detail.hitl_url || detail.canonical_url;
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
  }, [jobs, detail, onLaunchBrowser]);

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
      void fetchList();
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
      void fetchList();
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
        text: `PDF re-exportado pelo Resume-Matcher (${kb} KB).`,
      });
      onSummaryChanged();
      void fetchList();
    } catch (err) {
      setActionFeedback({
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
  const detailDuplicateInfo = useMemo(
    () => getDuplicateInfo(detail?.possible_duplicate_of),
    [detail?.possible_duplicate_of],
  );

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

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
                setOffset(0);
              }}
              aria-label="Filtrar por plataforma"
              className="min-w-[165px] rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
            >
              <option value="all">Todas plataformas</option>
              {SOURCE_PLATFORMS.map((p) => (
                <option key={p} value={p}>
                  {PLATFORM_LABELS[p]}
                </option>
              ))}
            </Select>
          </div>

          <button
            type="button"
            onClick={() => {
              void fetchList();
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
            onClick={() => {
              setStatusFilter("ALL");
              setOffset(0);
            }}
            className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
              statusFilter === "ALL"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <span>Todas</span>
            {summary && (
              <span
                className={`tabular-data text-[11px] ${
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
                onClick={() => {
                  setStatusFilter(st);
                  setOffset(0);
                }}
                className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
                  active
                    ? "border-accent text-ink-primary"
                    : "border-transparent text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <span>{meta.shortLabel}</span>
                {count !== undefined && (
                  <span
                    className={`tabular-data text-[11px] ${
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
        {/* Left master list */}
        <div className="flex w-[360px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[400px]">
          <div className="min-h-0 flex-1 overflow-y-auto">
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
                <p className="mt-1 text-[11px] text-ink-muted">
                  Ajuste os filtros ou execute o pipeline para ingerir novas vagas.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-hairline">
                {jobs.map((job) => {
                  const selected = job.id === selectedJobId;
                  const meta = JOB_STATUS_META[job.status];
                  const postedInfo = getPostedDateInfo(
                    job.posted_at,
                    job.posted_at_source,
                  );
                  const expiresInfo = getExpiresDateInfo(job.expires_at);
                  const duplicateInfo = getDuplicateInfo(
                    job.possible_duplicate_of,
                  );
                  const scoreParts: string[] = [];
                  if (job.match_score !== null) {
                    scoreParts.push(`M ${formatScore(job.match_score)}`);
                  }
                  if (job.ats_score !== null) {
                    scoreParts.push(`ATS ${formatScore(job.ats_score)}`);
                  }

                  return (
                    <button
                      key={job.id}
                      ref={(el) => {
                        if (el) {
                          itemRefs.current.set(job.id, el);
                        } else {
                          itemRefs.current.delete(job.id);
                        }
                      }}
                      type="button"
                      onClick={() => setSelectedJobId(job.id)}
                      className={`w-full border-l-2 px-4 py-3 text-left transition-colors ${
                        selected
                          ? "border-accent bg-surface-2"
                          : "border-transparent hover:bg-surface-2/50"
                      }`}
                    >
                      {/* Line 1: Title */}
                      <div className="truncate text-[13px] font-medium text-ink-primary">
                        {job.title || "Vaga sem título"}
                      </div>

                      {/* Line 2: Company + Platform */}
                      <div className="mt-0.5 flex items-center gap-1.5 text-xs text-ink-secondary">
                        <span className="truncate">
                          {job.company || "Empresa não informada"}
                        </span>
                        <span className="shrink-0 text-ink-muted" aria-hidden="true">
                          ·
                        </span>
                        <span className="shrink-0 text-ink-meta">
                          {PLATFORM_LABELS[job.source_platform] ?? job.source_platform}
                        </span>
                      </div>

                      {/* Line 3: Subtle status + dot + right-aligned scores */}
                      <div className="mt-1.5 flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 text-[11px] text-ink-secondary">
                            <span
                              className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                              aria-hidden="true"
                            />
                            <span className="truncate">{meta.shortLabel}</span>
                          </span>
                          {job.has_pdf && (
                            <span
                              title="Currículo PDF disponível"
                              className="inline-flex items-center gap-0.5 rounded-[var(--radius-control)] border border-hairline bg-surface-3/70 px-1.5 py-0.5 text-[10px] font-medium text-ink-secondary"
                            >
                              <FileText className="h-2.5 w-2.5 text-accent" />
                              PDF
                            </span>
                          )}
                        </div>

                        {scoreParts.length > 0 && (
                          <span className="tabular-nums-mono shrink-0 text-[11px] text-ink-meta">
                            {scoreParts.join(" · ")}
                          </span>
                        )}
                      </div>

                      {/* Line 4: Optional dates & possible duplicate badge */}
                      {(postedInfo || expiresInfo || duplicateInfo) && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10.5px]">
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
                          {duplicateInfo && (
                            <span
                              title={duplicateInfo.tooltip}
                              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 px-1.5 py-0.5 text-[10px] font-medium text-status-warn"
                            >
                              <AlertTriangle className="h-2.5 w-2.5 shrink-0" />
                              <span>{duplicateInfo.label}</span>
                            </span>
                          )}
                        </div>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Pagination footer */}
          {total > PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-hairline bg-surface-1 px-3 py-2 text-xs text-ink-secondary">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Anterior
              </button>
              <span className="tabular-nums-mono text-[11px] text-ink-meta">
                {currentPage} / {totalPages}
              </span>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:opacity-40"
              >
                Próxima
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* Right editorial detail inspector */}
        <div className="min-w-0 flex-1 overflow-y-auto bg-canvas p-5 lg:p-6">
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
            <div className="mx-auto max-w-4xl space-y-5">
              {/* Header & actions */}
              <div className="panel-surface rounded-[var(--radius-card)] p-5">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={detail.status} size="md" />
                  <PlatformBadge platform={detail.source_platform} />
                  {detailDuplicateInfo && (
                    <span
                      title={detailDuplicateInfo.tooltip}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 px-2 py-0.5 text-[11px] font-medium text-status-warn"
                    >
                      <AlertTriangle className="h-3 w-3 shrink-0" />
                      <span>{detailDuplicateInfo.label}</span>
                    </span>
                  )}
                  <span className="ml-auto hidden font-mono text-[10.5px] text-ink-muted xl:inline">
                    j/k navegar · o abrir · p PDF
                  </span>
                </div>

                {editingMeta ? (
                  <div className="mt-3 space-y-2 rounded-[var(--radius-control)] border border-accent/40 bg-canvas p-3">
                    <div>
                      <label className="mb-1 block text-[10px] font-medium uppercase tracking-wider text-ink-muted">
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
                        className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-sm font-medium text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-[10px] font-medium uppercase tracking-wider text-ink-muted">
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
                        className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <span className="text-[11px] text-ink-muted">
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
                  <>
                    <div className="mt-3 flex items-start justify-between gap-2">
                      <h2 className="min-w-0 break-words font-editorial text-2xl font-medium leading-tight text-ink-primary">
                        {detail.title || "Vaga sem título"}
                      </h2>
                      <button
                        type="button"
                        onClick={startEditingMeta}
                        title="Editar título/cargo e empresa desta vaga"
                        className="mt-1 inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-secondary transition-colors hover:border-accent/50 hover:bg-surface-3 hover:text-ink-primary"
                      >
                        <Pencil className="h-3 w-3" />
                        <span>Editar título</span>
                      </button>
                    </div>
                    <p className="mt-1 text-sm text-ink-secondary">
                      {detail.company || "Empresa não informada"}
                    </p>
                  </>
                )}

                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    title="Abre a vaga no Chromium persistente (atalho: o)"
                    onClick={() =>
                      void onLaunchBrowser(detail.hitl_url || detail.canonical_url)
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle px-3 py-1.5 text-xs font-medium text-accent transition-colors hover:border-accent/70 hover:bg-accent/20"
                  >
                    <Globe className="h-3.5 w-3.5" />
                    <span>Abrir Link da Vaga</span>
                  </button>

                  {detail.has_pdf && (
                    <>
                      <button
                        type="button"
                        title="Alternar preview do PDF (atalho: p)"
                        onClick={() => setShowInlinePdf((v) => !v)}
                        className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-3 py-1.5 text-xs font-medium transition-colors ${
                          showInlinePdf
                            ? "border-accent/50 bg-accent-subtle text-accent"
                            : "border-hairline-strong bg-surface-2 text-ink-primary hover:bg-surface-3"
                        }`}
                      >
                        <FileText className="h-3.5 w-3.5" />
                        <span>{showInlinePdf ? "Ocultar PDF" : "Preview PDF"}</span>
                      </button>
                      <button
                        type="button"
                        disabled={!detail.pdf_path}
                        onClick={() => {
                          if (detail.pdf_path) {
                            void revealInFileManager(detail.pdf_path);
                          }
                        }}
                        title="Abrir pasta do PDF no gerenciador de arquivos do sistema"
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-2 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <FileArchive className="h-3.5 w-3.5" />
                        <span>PDF no Gerenciador de Arquivos</span>
                      </button>
                    </>
                  )}
                  {tailoredResumeId && (
                    <button
                      type="button"
                      disabled={reexportingPdf}
                      onClick={() => void handleReexportPdf()}
                      title="Baixa novamente o PDF oficial do Resume-Matcher sem re-executar o LLM"
                      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {reexportingPdf ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5 text-accent" />
                      )}
                      <span>
                        {reexportingPdf ? "Re-exportando..." : "Re-exportar PDF"}
                      </span>
                    </button>
                  )}
                </div>

                {/* Metadata row */}
                <div className="mt-4 grid grid-cols-2 gap-3 border-t border-hairline pt-3.5 text-xs sm:grid-cols-4">
                  <div>
                    <div className="text-[10px] font-medium uppercase tracking-wider text-ink-muted">
                      Match Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-sm font-medium text-ink-primary">
                      {detail.match_score !== null
                        ? formatScore(detail.match_score)
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-medium uppercase tracking-wider text-ink-muted">
                      ATS Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-sm font-medium text-accent">
                      {detail.ats_score !== null
                        ? formatScore(detail.ats_score)
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-medium uppercase tracking-wider text-ink-muted">
                      Atualizada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.updated_at)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-medium uppercase tracking-wider text-ink-muted">
                      Aplicada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.applied_at)}
                    </div>
                  </div>
                </div>

                {(detailPostedInfo || detailExpiresInfo) && (
                  <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-hairline pt-3 text-xs">
                    {detailPostedInfo && (
                      <span
                        title={detailPostedInfo.tooltip}
                        className="tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] text-ink-secondary"
                      >
                        <Calendar className="h-3 w-3 shrink-0 text-ink-muted" />
                        <span>{detailPostedInfo.label}</span>
                      </span>
                    )}
                    {detailExpiresInfo && (
                      <span
                        title={detailExpiresInfo.tooltip}
                        className={`tabular-nums-mono inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 py-1 text-[11px] ${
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

                <div className="mt-3.5 flex flex-col gap-1.5">
                  <CopyableText label="URL" value={detail.canonical_url} />
                  <CopyableText label="ID" value={detail.id} />
                </div>
              </div>

              {/* Alerts: HITL reason & Last error */}
              {detail.hitl_reason && (
                <div className="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-status-warn/35 bg-status-warn/10 p-4 text-xs text-ink-primary">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-status-warn">
                      Motivo HITL
                    </div>
                    <p className="editorial-prose mt-1 whitespace-pre-wrap text-[13px] text-ink-primary">
                      {detail.hitl_reason}
                    </p>
                  </div>
                </div>
              )}

              {detail.last_error && (
                <div className="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-4 text-xs text-ink-primary">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-status-err">
                      Último Erro
                    </div>
                    <pre className="editorial-prose mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-[11.5px] text-ink-primary">
                      {detail.last_error}
                    </pre>
                  </div>
                </div>
              )}

              {/* Unified status control */}
              <div className="panel-surface rounded-[var(--radius-card)] p-4">
                <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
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
                    className="min-w-[225px] rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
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
                    className="min-w-[180px] flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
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
              </div>

              {/* Inline PDF preview when toggled */}
              {showInlinePdf && detail.has_pdf && (
                <div className="panel-surface overflow-hidden rounded-[var(--radius-card)]">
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
                </div>
              )}

              {/* Triage reasoning & Missing requirements */}
              {(detail.triage_reasoning ||
                detail.missing_requirements.length > 0) && (
                <div className="panel-surface space-y-4 rounded-[var(--radius-card)] p-5">
                  {detail.triage_reasoning && (
                    <div>
                      <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
                        Análise da Triagem
                      </h3>
                      <p className="editorial-prose mt-2 whitespace-pre-wrap text-[13px] text-ink-primary">
                        {detail.triage_reasoning}
                      </p>
                    </div>
                  )}

                  {detail.missing_requirements.length > 0 && (
                    <div>
                      <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
                        Requisitos Ausentes ({detail.missing_requirements.length})
                      </h3>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {detail.missing_requirements.map((req, idx) => (
                          <span
                            key={`${req}-${idx}`}
                            className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/10 px-2 py-0.5 text-[11px] text-status-warn"
                          >
                            {req}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* ATS Details */}
              {detail.ats_details &&
                Object.keys(detail.ats_details).length > 0 && (
                  <div className="panel-surface rounded-[var(--radius-card)] p-5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-baseline gap-2.5">
                        <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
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
                          className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2 py-0.5 font-mono text-[11px] transition-colors ${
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
                                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-3">
                                    <div
                                      className={`h-full rounded-full transition-all ${barColor}`}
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
                            <div className="text-[11px] font-medium uppercase tracking-wider text-ink-muted">
                              Keywords Ausentes ({parsedAts.missingKeywords.length})
                            </div>
                            <div className="mt-2 flex flex-wrap gap-1.5">
                              {parsedAts.missingKeywords.map((kw, idx) => (
                                <span
                                  key={`${kw}-${idx}`}
                                  className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[11px] text-ink-secondary"
                                >
                                  {kw}
                                </span>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}

              {/* Full raw_jd */}
              <div className="panel-surface rounded-[var(--radius-card)] p-5">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-secondary">
                      Descrição da Vaga (JD)
                    </h3>
                    <span className="tabular-nums-mono text-[10.5px] text-ink-meta">
                      {detail.raw_jd_length} caracteres
                    </span>
                  </div>
                  {detail.raw_jd && (
                    <button
                      type="button"
                      onClick={() => void handleCopyJd()}
                      className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-[11px] text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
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
                  <div className="max-h-[520px] overflow-y-auto rounded-[var(--radius-control)] border border-hairline bg-canvas p-4">
                    <div className="editorial-prose whitespace-pre-wrap text-[13px] text-ink-primary">
                      {detail.raw_jd}
                    </div>
                  </div>
                ) : (
                  <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-canvas/60 p-4 text-center text-xs text-ink-muted">
                    Descrição da vaga ainda não coletada.
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
