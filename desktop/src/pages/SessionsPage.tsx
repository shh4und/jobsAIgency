import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Check,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Clock,
  Copy,
  FileCheck2,
  FileJson,
  FileText,
  FolderOpen,
  Layers,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { EditorialJsonView } from "@/components/EditorialJsonView";
import {
  extractEventCostUsd,
  formatEventCostUsd,
} from "@/components/LiveLogDrawer";
import { Select } from "@/components/Select";
import {
  SessionReportView,
  formatReportDuration,
  getReportStepLabel,
} from "@/components/SessionReportView";
import { ApiError, api } from "@/lib/api";
import {
  formatDateTime,
  formatShortDate,
  formatTime,
  fromEpochSeconds,
} from "@/lib/dateFormat";
import { isTransportNoiseLogger } from "@/lib/logFilters";
import type {
  SessionDetailResponse,
  SessionLogEntry,
  SessionLogLevelCounts,
  SessionLogLevelFilter,
  SessionLogsQuery,
  SessionLogsResponse,
  SessionReportStatus,
  SessionSummary,
} from "@/lib/types";

export interface SessionsPageProps {
  activeSessionId?: string | null;
}

type DetailTab = "report" | "logs" | "artifacts";
type LogLevelFilter = SessionLogLevelFilter;

const LOG_LEVELS: readonly LogLevelFilter[] = [
  "INFO+",
  "ALL",
  "DEBUG",
  "INFO",
  "WARNING",
  "ERROR",
];

const SESSIONS_LIST_COLLAPSED_KEY = "job-agent.sessions.list-collapsed";

export { isTransportNoiseLogger };

const PAGE_SIZE = 200;
const LOG_SEARCH_DEBOUNCE_MS = 180;
const BASE_LOG_KEYS = new Set(["ts", "level", "logger", "message"]);

const SESSION_STEP_PATTERNS: Array<{ pattern: RegExp; label: string }> = [
  { pattern: /(?:^|[_-])fetch[_-]jd(?:$|[_-])/i, label: "Fetch JD" },
  { pattern: /(?:^|[_-])build[_-]cv(?:$|[_-])/i, label: "Build CV" },
  { pattern: /(?:^|[_-])pipeline(?:$|[_-])/i, label: "Pipeline" },
  { pattern: /(?:^|[_-])triage(?:$|[_-])/i, label: "Triage" },
  { pattern: /(?:^|[_-])ingest(?:$|[_-])/i, label: "Ingest" },
  { pattern: /(?:^|[_-])apply(?:$|[_-])/i, label: "Apply" },
];

function extractStepLabel(remainder?: string): string | null {
  if (!remainder) return null;
  const seqMatch = remainder.match(/^(?:ui|cli)[_-]seq[_-](.+?)(?:[_-]\d+)?$/i);
  if (seqMatch && seqMatch[1]) {
    const tokens = seqMatch[1].split("_").filter(Boolean);
    if (tokens.length > 1) {
      return `Sequência (${tokens.join(" → ")})`;
    }
  }
  for (const { pattern, label } of SESSION_STEP_PATTERNS) {
    if (pattern.test(remainder)) return label;
  }
  const cleaned = remainder
    .replace(/^(?:ui|cli)[_-]/i, "")
    .replace(/[_-]\d+$/, "")
    .replace(/[_-]+/g, " ")
    .trim();
  if (!cleaned) return null;
  return cleaned.replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function formatSessionHeader(sessionId: string): {
  title: string;
  isParsed: boolean;
} {
  // Pattern 1: 20261216_225906_ui_apply_17538 (generated in UTC by src/logging_utils.py)
  const stdMatch = sessionId.match(
    /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:_(.+))?$/,
  );
  if (stdMatch) {
    const [, yyyy, mm, dd, hh, min, ss, rest] = stdMatch;
    const monthIdx = Number(mm) - 1;
    const dayNum = Number(dd);
    if (monthIdx >= 0 && monthIdx < 12 && dayNum >= 1 && dayNum <= 31) {
      const localDate = new Date(
        Date.UTC(
          Number(yyyy),
          monthIdx,
          dayNum,
          Number(hh),
          Number(min),
          Number(ss),
        ),
      );
      const stepLabel = extractStepLabel(rest) ?? "Sessão";
      return {
        title: `${stepLabel} · ${formatShortDate(localDate)} ${formatTime(localDate, { seconds: false })}`,
        isParsed: true,
      };
    }
  }

  // Pattern 2: sess-20261212-010000 (UTC)
  const legacyMatch = sessionId.match(
    /^sess-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-(.+))?$/i,
  );
  if (legacyMatch) {
    const [, yyyy, mm, dd, hh, min, ss, rest] = legacyMatch;
    const monthIdx = Number(mm) - 1;
    const dayNum = Number(dd);
    if (monthIdx >= 0 && monthIdx < 12 && dayNum >= 1 && dayNum <= 31) {
      const localDate = new Date(
        Date.UTC(
          Number(yyyy),
          monthIdx,
          dayNum,
          Number(hh),
          Number(min),
          Number(ss),
        ),
      );
      const stepLabel = extractStepLabel(rest) ?? "Sessão";
      return {
        title: `${stepLabel} · ${formatShortDate(localDate)} ${formatTime(localDate, { seconds: false })}`,
        isParsed: true,
      };
    }
  }

  return { title: sessionId, isParsed: false };
}

function buildSessionDisplayTitle(
  sessionId: string,
  step?: string | null,
): { title: string; isParsed: boolean } {
  const header = formatSessionHeader(sessionId);
  if (!step) return header;
  const translatedStep = getReportStepLabel(step);
  if (header.isParsed) {
    const parts = header.title.split(" · ");
    if (parts.length >= 2) {
      return {
        title: `${translatedStep} · ${parts.slice(1).join(" · ")}`,
        isParsed: true,
      };
    }
  }
  return { title: translatedStep, isParsed: true };
}

function getSessionStatusMeta(status?: SessionReportStatus | null): {
  label: string;
  badgeClass: string;
} | null {
  if (!status) return null;
  const normalized = String(status).trim().toLowerCase();
  switch (normalized) {
    case "finished":
    case "completed":
      return {
        label: "Concluída",
        badgeClass: "border-status-ok/35 bg-status-ok/12 text-status-ok-fg",
      };
    case "failed":
      return {
        label: "Falhou",
        badgeClass: "border-status-err/35 bg-status-err/12 text-status-err-fg",
      };
    case "cancelled":
      return {
        label: "Cancelada",
        badgeClass: "border-status-warn/35 bg-status-warn/12 text-status-warn-fg",
      };
    case "running":
      return {
        label: "Em andamento",
        badgeClass: "border-accent/40 bg-accent-subtle text-accent",
      };
    default:
      return {
        label: String(status),
        badgeClass: "border-hairline bg-surface-2 text-ink-secondary",
      };
  }
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 KB";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) {
    return `${kb.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} KB`;
  }
  const mb = kb / 1024;
  return `${mb.toLocaleString("pt-BR", { maximumFractionDigits: 2 })} MB`;
}

function formatModifiedAt(epochSeconds: number): string {
  if (!Number.isFinite(epochSeconds) || epochSeconds <= 0) return "—";
  return formatDateTime(fromEpochSeconds(epochSeconds));
}

function formatLogTimestamp(ts?: string): { short: string; full: string } {
  if (!ts) return { short: "—", full: "" };
  const short = formatTime(ts, { ms: true, fallback: "" });
  if (!short) {
    return { short: ts.slice(0, 19), full: ts };
  }
  return {
    short,
    full: `${formatDateTime(ts, { seconds: true, fallback: ts })} (${ts})`,
  };
}

function normalizeLevel(level?: string): string {
  const upper = (level ?? "").trim().toUpperCase();
  if (upper === "WARN") return "WARNING";
  if (upper === "CRITICAL" || upper === "FATAL") return "ERROR";
  return upper || "INFO";
}

function getLevelBadgeClass(level: string): string {
  switch (level) {
    case "DEBUG":
      return "bg-surface-2 text-ink-meta border-hairline";
    case "INFO":
      return "bg-status-info/12 text-status-info border-status-info/25";
    case "WARNING":
      return "bg-status-warn/14 text-status-warn border-status-warn/30";
    case "ERROR":
      return "bg-status-err/14 text-status-err border-status-err/35";
    default:
      return "bg-surface-2 text-ink-meta border-hairline";
  }
}

function getEntryMessage(entry: SessionLogEntry): string {
  if (typeof entry.message === "string" && entry.message.length > 0) {
    return entry.message;
  }
  if (typeof entry.event === "string" && entry.event.length > 0) {
    return entry.event;
  }
  if (typeof entry.raw === "string") {
    return entry.raw;
  }
  if (entry.raw !== undefined) {
    try {
      return JSON.stringify(entry.raw);
    } catch {
      return String(entry.raw);
    }
  }
  return "(sem mensagem)";
}

function extractExtras(entry: SessionLogEntry): Record<string, unknown> | null {
  const extras: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(entry)) {
    if (BASE_LOG_KEYS.has(key)) continue;
    if (value === undefined || value === null) continue;
    if (
      key === "extras" &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      Object.keys(value as Record<string, unknown>).length === 0
    ) {
      continue;
    }
    extras[key] = value;
  }
  return Object.keys(extras).length > 0 ? extras : null;
}

function formatErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    return `${err.message} (HTTP ${err.status})`;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "Erro inesperado ao comunicar com o servidor.";
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("[contenteditable='true']"));
}

function hasServerLogMetadata(res: SessionDetailResponse): boolean {
  return (
    res.total !== undefined ||
    res.unfiltered_total !== undefined ||
    res.level_counts !== undefined ||
    res.has_more !== undefined ||
    res.filtered_noise_count !== undefined
  );
}

function buildLogsQueryKey(
  sessionId: string,
  offset: number,
  level: LogLevelFilter,
  q: string,
  hideNoise: boolean,
): string {
  return `${sessionId}|${offset}|${level}|${q}|${hideNoise ? "1" : "0"}`;
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

export function SessionsPage({ activeSessionId }: SessionsPageProps) {
  // Left column: collapsible session list
  const [sessionsListCollapsed, setSessionsListCollapsed] = useState<boolean>(
    () => {
      try {
        return window.localStorage.getItem(SESSIONS_LIST_COLLAPSED_KEY) === "1";
      } catch {
        return false;
      }
    },
  );
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState<boolean>(true);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [sessionSearch, setSessionSearch] = useState<string>("");
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(
    activeSessionId ?? null,
  );

  // Right pane: active tab & detail state
  const [activeTab, setActiveTab] = useState<DetailTab>("logs");
  const [detail, setDetail] = useState<SessionDetailResponse | null>(null);
  const [entries, setEntries] = useState<SessionLogEntry[]>([]);
  const [pageOffset, setPageOffset] = useState<number>(0);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [logsLoading, setLogsLoading] = useState<boolean>(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Server-side log metadata (when backend returns enriched payload)
  const [serverMode, setServerMode] = useState<boolean>(false);
  const [serverTotal, setServerTotal] = useState<number | null>(null);
  const [unfilteredTotal, setUnfilteredTotal] = useState<number>(0);
  const [serverHasMore, setServerHasMore] = useState<boolean | null>(null);
  const [serverNoiseCount, setServerNoiseCount] = useState<number | null>(null);
  const [serverLevelCounts, setServerLevelCounts] =
    useState<SessionLogLevelCounts | null>(null);

  // Log filters & expanded rows (signal-focused defaults: INFO+ & hide CDP/WebSocket noise)
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>("INFO+");
  const [hideTransportNoise, setHideTransportNoise] = useState<boolean>(true);
  const [logSearch, setLogSearch] = useState<string>("");
  const [debouncedLogSearch, setDebouncedLogSearch] = useState<string>("");
  const [expandedRows, setExpandedRows] = useState<Set<string>>(
    () => new Set(),
  );

  // Artifacts state
  const [artifactSearch, setArtifactSearch] = useState<string>("");
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);
  const [artifactData, setArtifactData] = useState<unknown>(null);
  const [artifactLoading, setArtifactLoading] = useState<boolean>(false);
  const [artifactError, setArtifactError] = useState<string | null>(null);
  const [copiedArtifact, setCopiedArtifact] = useState<boolean>(false);

  const artifactCacheRef = useRef<Map<string, unknown>>(new Map());
  const copyTimerRef = useRef<number | null>(null);
  const lastFetchedActiveIdRef = useRef<string | null>(null);
  const loadedSessionIdRef = useRef<string | null>(null);
  const lastLogsQueryKeyRef = useRef<string>("");
  const filtersRef = useRef({
    levelFilter,
    debouncedLogSearch,
    hideTransportNoise,
  });
  filtersRef.current = {
    levelFilter,
    debouncedLogSearch,
    hideTransportNoise,
  };

  const toggleSessionsListCollapsed = useCallback(() => {
    setSessionsListCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(
          SESSIONS_LIST_COLLAPSED_KEY,
          next ? "1" : "0",
        );
      } catch {
        // ignore storage failures
      }
      return next;
    });
  }, []);

  // Keyboard shortcut '[' to toggle collapsible sessions list
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isEditableTarget(e.target)) return;
      if (e.key === "[") {
        e.preventDefault();
        toggleSessionsListCollapsed();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [toggleSessionsListCollapsed]);

  // Debounce log search query
  useEffect(() => {
    const trimmed = logSearch.trim();
    if (trimmed === debouncedLogSearch) return;
    if (trimmed === "") {
      setDebouncedLogSearch("");
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedLogSearch(trimmed);
    }, LOG_SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [logSearch, debouncedLogSearch]);

  const fetchSessions = useCallback(
    async (signal?: AbortSignal) => {
      setSessionsLoading(true);
      setSessionsError(null);
      try {
        const res = await api.listSessions(50, signal);
        setSessions(res.items);
        setSelectedSessionId((prev) => {
          if (prev && res.items.some((s) => s.session_id === prev)) {
            return prev;
          }
          if (
            activeSessionId &&
            res.items.some((s) => s.session_id === activeSessionId)
          ) {
            return activeSessionId;
          }
          return res.items[0]?.session_id ?? null;
        });
      } catch (err) {
        if (signal?.aborted) return;
        setSessionsError(formatErrorMessage(err));
      } finally {
        if (!signal?.aborted) {
          setSessionsLoading(false);
        }
      }
    },
    [activeSessionId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchSessions(controller.signal);
    return () => controller.abort();
  }, [fetchSessions]);

  // If a new activeSessionId arrives and is not yet in the list, refresh once
  useEffect(() => {
    if (!activeSessionId) {
      lastFetchedActiveIdRef.current = null;
      return;
    }
    if (sessions.some((s) => s.session_id === activeSessionId)) {
      lastFetchedActiveIdRef.current = activeSessionId;
      if (!selectedSessionId) {
        setSelectedSessionId(activeSessionId);
      }
      return;
    }
    if (lastFetchedActiveIdRef.current !== activeSessionId) {
      lastFetchedActiveIdRef.current = activeSessionId;
      void fetchSessions();
    }
  }, [activeSessionId, sessions, selectedSessionId, fetchSessions]);

  const applyDetailPayload = useCallback(
    (
      res: SessionDetailResponse,
      offset: number,
      options: { updateDefaultTab: boolean },
    ) => {
      const isServer = hasServerLogMetadata(res);
      setDetail(res);
      setServerMode(isServer);
      setEntries(res.entries);
      setPageOffset(offset);
      setExpandedRows(new Set());
      setUnfilteredTotal(
        res.unfiltered_total ?? res.total_lines ?? res.entries.length,
      );
      setServerTotal(typeof res.total === "number" ? res.total : null);
      setServerHasMore(
        typeof res.has_more === "boolean" ? res.has_more : null,
      );
      setServerNoiseCount(
        typeof res.filtered_noise_count === "number"
          ? res.filtered_noise_count
          : null,
      );
      setServerLevelCounts(res.level_counts ?? null);

      if (options.updateDefaultTab) {
        const hasReport = Boolean(res.has_report || res.report);
        setActiveTab(hasReport ? "report" : "logs");
      }
    },
    [],
  );

  const applyLogsPayload = useCallback(
    (res: SessionLogsResponse, offset: number) => {
      setServerMode(true);
      setEntries(res.entries);
      setPageOffset(offset);
      setExpandedRows(new Set());
      setServerTotal(res.total);
      setUnfilteredTotal(res.unfiltered_total);
      setServerHasMore(res.has_more);
      setServerNoiseCount(
        typeof res.filtered_noise_count === "number"
          ? res.filtered_noise_count
          : null,
      );
      setServerLevelCounts(res.level_counts ?? null);
    },
    [],
  );

  const loadSessionDetail = useCallback(
    async (
      sessionId: string,
      offset: number,
      query: {
        level: LogLevelFilter;
        q: string;
        hideTransportNoise: boolean;
      },
      options: { updateDefaultTab: boolean },
      signal?: AbortSignal,
    ) => {
      setDetailLoading(true);
      setDetailError(null);

      const apiQuery: SessionLogsQuery = {
        limit: PAGE_SIZE,
        offset,
        level: query.level,
        q: query.q || undefined,
        hide_transport_noise: query.hideTransportNoise,
      };
      const key = buildLogsQueryKey(
        sessionId,
        offset,
        query.level,
        query.q,
        query.hideTransportNoise,
      );
      lastLogsQueryKeyRef.current = key;

      try {
        const res = await api.getSessionDetail(sessionId, apiQuery, signal);
        if (signal?.aborted) return;
        loadedSessionIdRef.current = sessionId;
        applyDetailPayload(res, offset, options);
      } catch (err) {
        if (signal?.aborted) return;
        setDetailError(formatErrorMessage(err));
      } finally {
        if (!signal?.aborted) {
          setDetailLoading(false);
        }
      }
    },
    [applyDetailPayload],
  );

  const loadLogsPage = useCallback(
    async (
      sessionId: string,
      offset: number,
      query: {
        level: LogLevelFilter;
        q: string;
        hideTransportNoise: boolean;
      },
      signal?: AbortSignal,
    ) => {
      setLogsLoading(true);
      setDetailError(null);

      const apiQuery: SessionLogsQuery = {
        limit: PAGE_SIZE,
        offset,
        level: query.level,
        q: query.q || undefined,
        hide_transport_noise: query.hideTransportNoise,
      };
      const key = buildLogsQueryKey(
        sessionId,
        offset,
        query.level,
        query.q,
        query.hideTransportNoise,
      );
      lastLogsQueryKeyRef.current = key;

      try {
        if (typeof api.getSessionLogs === "function") {
          const res = await api.getSessionLogs(sessionId, apiQuery, signal);
          if (signal?.aborted) return;
          applyLogsPayload(res, offset);
        } else {
          const res = await api.getSessionDetail(sessionId, apiQuery, signal);
          if (signal?.aborted) return;
          applyDetailPayload(res, offset, { updateDefaultTab: false });
        }
      } catch (err) {
        if (signal?.aborted) return;
        setDetailError(formatErrorMessage(err));
      } finally {
        if (!signal?.aborted) {
          setLogsLoading(false);
        }
      }
    },
    [applyDetailPayload, applyLogsPayload],
  );

  // Load selected session detail when selectedSessionId changes
  useEffect(() => {
    if (!selectedSessionId) {
      loadedSessionIdRef.current = null;
      lastLogsQueryKeyRef.current = "";
      setDetail(null);
      setEntries([]);
      setServerMode(false);
      setServerTotal(null);
      setUnfilteredTotal(0);
      setServerHasMore(null);
      setServerNoiseCount(null);
      setServerLevelCounts(null);
      setPageOffset(0);
      setExpandedRows(new Set());
      setSelectedArtifact(null);
      setArtifactData(null);
      setArtifactError(null);
      return;
    }

    setSelectedArtifact(null);
    setArtifactData(null);
    setArtifactError(null);
    setArtifactSearch("");
    setPageOffset(0);
    setExpandedRows(new Set());

    const controller = new AbortController();
    const currentFilters = filtersRef.current;
    void loadSessionDetail(
      selectedSessionId,
      0,
      {
        level: currentFilters.levelFilter,
        q: currentFilters.debouncedLogSearch,
        hideTransportNoise: currentFilters.hideTransportNoise,
      },
      { updateDefaultTab: true },
      controller.signal,
    );
    return () => controller.abort();
  }, [selectedSessionId, loadSessionDetail]);

  // Re-query server-side logs whenever filters or pageOffset change on the loaded session
  useEffect(() => {
    if (!selectedSessionId) return;
    if (loadedSessionIdRef.current !== selectedSessionId) return;

    const key = buildLogsQueryKey(
      selectedSessionId,
      pageOffset,
      levelFilter,
      debouncedLogSearch,
      hideTransportNoise,
    );
    if (key === lastLogsQueryKeyRef.current) return;

    // Legacy mock fallback: when server did not return filter metadata and offset did not change,
    // client-side memo filtering handles level/search/noise without calling unmocked getSessionLogs.
    if (!serverMode && pageOffset === (detail?.offset ?? 0)) {
      lastLogsQueryKeyRef.current = key;
      return;
    }

    const controller = new AbortController();
    if (serverMode) {
      void loadLogsPage(
        selectedSessionId,
        pageOffset,
        {
          level: levelFilter,
          q: debouncedLogSearch,
          hideTransportNoise,
        },
        controller.signal,
      );
    } else {
      void loadSessionDetail(
        selectedSessionId,
        pageOffset,
        {
          level: levelFilter,
          q: debouncedLogSearch,
          hideTransportNoise,
        },
        { updateDefaultTab: false },
        controller.signal,
      );
    }
    return () => controller.abort();
  }, [
    selectedSessionId,
    pageOffset,
    levelFilter,
    debouncedLogSearch,
    hideTransportNoise,
    serverMode,
    detail?.offset,
    loadLogsPage,
    loadSessionDetail,
  ]);

  // Auto-select first artifact when switching to artifacts tab if none selected
  useEffect(() => {
    if (
      activeTab === "artifacts" &&
      detail &&
      detail.artifacts.length > 0 &&
      !selectedArtifact
    ) {
      setSelectedArtifact(detail.artifacts[0]);
    }
  }, [activeTab, detail, selectedArtifact]);

  // Fetch selected artifact JSON
  useEffect(() => {
    if (!selectedSessionId || !selectedArtifact) {
      setArtifactData(null);
      setArtifactError(null);
      return;
    }

    const cacheKey = `${selectedSessionId}::${selectedArtifact}`;
    if (artifactCacheRef.current.has(cacheKey)) {
      setArtifactData(artifactCacheRef.current.get(cacheKey));
      setArtifactError(null);
      setArtifactLoading(false);
      return;
    }

    const controller = new AbortController();
    setArtifactLoading(true);
    setArtifactError(null);

    api
      .getSessionArtifact(selectedSessionId, selectedArtifact, controller.signal)
      .then((payload) => {
        if (controller.signal.aborted) return;
        artifactCacheRef.current.set(cacheKey, payload);
        setArtifactData(payload);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setArtifactError(formatErrorMessage(err));
        setArtifactData(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setArtifactLoading(false);
        }
      });

    return () => controller.abort();
  }, [selectedSessionId, selectedArtifact]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const filteredSessions = useMemo(() => {
    const q = sessionSearch.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => {
      if (s.session_id.toLowerCase().includes(q)) return true;
      const display = buildSessionDisplayTitle(s.session_id, s.step);
      if (display.title.toLowerCase().includes(q)) return true;
      if (s.step && s.step.toLowerCase().includes(q)) return true;
      if (s.status) {
        const statusMeta = getSessionStatusMeta(s.status);
        if (statusMeta?.label.toLowerCase().includes(q)) return true;
      }
      return false;
    });
  }, [sessions, sessionSearch]);

  const selectedSummary = useMemo(
    () => sessions.find((s) => s.session_id === selectedSessionId) ?? null,
    [sessions, selectedSessionId],
  );

  const activeSessionSummary = useMemo(
    () =>
      activeSessionId
        ? (sessions.find((s) => s.session_id === activeSessionId) ?? null)
        : null,
    [sessions, activeSessionId],
  );

  const selectedStep = detail?.report?.step ?? selectedSummary?.step ?? null;
  const selectedStatus =
    detail?.report?.status ?? selectedSummary?.status ?? null;
  const selectedDuration =
    detail?.report?.duration_seconds ?? selectedSummary?.duration_seconds ?? null;
  const selectedHasReport = Boolean(
    detail?.has_report || detail?.report || selectedSummary?.has_report,
  );

  const selectedHeader = useMemo(
    () =>
      selectedSessionId
        ? buildSessionDisplayTitle(selectedSessionId, selectedStep)
        : null,
    [selectedSessionId, selectedStep],
  );

  const activeSessionHeader = useMemo(
    () =>
      activeSessionId
        ? buildSessionDisplayTitle(activeSessionId, activeSessionSummary?.step)
        : null,
    [activeSessionId, activeSessionSummary?.step],
  );

  const selectedStatusMeta = useMemo(
    () => getSessionStatusMeta(selectedStatus),
    [selectedStatus],
  );

  const selectedDurationLabel = useMemo(
    () => formatReportDuration(selectedDuration),
    [selectedDuration],
  );

  // Client-side fallback counts & filtering (used only when backend/mock doesn't provide server metadata)
  const localTransportNoiseCount = useMemo(() => {
    let count = 0;
    for (const entry of entries) {
      if (isTransportNoiseLogger(entry.logger)) {
        count += 1;
      }
    }
    return count;
  }, [entries]);

  const entriesAfterNoiseLocal = useMemo(() => {
    if (!hideTransportNoise) return entries;
    return entries.filter((entry) => !isTransportNoiseLogger(entry.logger));
  }, [entries, hideTransportNoise]);

  const localLevelCounts = useMemo(() => {
    const counts: SessionLogLevelCounts = {
      "INFO+": 0,
      ALL: entriesAfterNoiseLocal.length,
      DEBUG: 0,
      INFO: 0,
      WARNING: 0,
      ERROR: 0,
    };
    for (const entry of entriesAfterNoiseLocal) {
      const lvl = normalizeLevel(entry.level) as LogLevelFilter;
      if (lvl in counts) {
        counts[lvl] += 1;
      }
      if (lvl === "INFO" || lvl === "WARNING" || lvl === "ERROR") {
        counts["INFO+"] += 1;
      }
    }
    return counts;
  }, [entriesAfterNoiseLocal]);

  const displayedEntries = useMemo(() => {
    if (serverMode) return entries;
    const q = logSearch.trim().toLowerCase();
    return entriesAfterNoiseLocal.filter((entry) => {
      const lvl = normalizeLevel(entry.level);
      if (levelFilter === "INFO+") {
        if (lvl === "DEBUG") return false;
      } else if (levelFilter !== "ALL") {
        if (lvl !== levelFilter) return false;
      }
      if (!q) return true;
      const msg = getEntryMessage(entry).toLowerCase();
      if (msg.includes(q)) return true;
      if (entry.logger && String(entry.logger).toLowerCase().includes(q)) {
        return true;
      }
      if (entry.ts && String(entry.ts).toLowerCase().includes(q)) {
        return true;
      }
      const extras = extractExtras(entry);
      if (extras) {
        try {
          if (JSON.stringify(extras).toLowerCase().includes(q)) return true;
        } catch {
          // ignore circular
        }
      }
      return false;
    });
  }, [serverMode, entries, entriesAfterNoiseLocal, levelFilter, logSearch]);

  const transportNoiseCount = serverMode
    ? (serverNoiseCount ?? 0)
    : localTransportNoiseCount;

  const levelCounts: SessionLogLevelCounts = serverMode
    ? (serverLevelCounts ?? localLevelCounts)
    : localLevelCounts;

  const totalMatching = serverMode
    ? (serverTotal ?? displayedEntries.length)
    : displayedEntries.length;

  const totalLinesForPagination = serverMode
    ? (serverTotal ?? 0)
    : (detail?.total_lines ?? 0);

  const pageEnd = pageOffset + entries.length;
  const hasPrevPage = pageOffset > 0;
  const hasNextPage = serverMode
    ? Boolean(serverHasMore)
    : pageEnd < totalLinesForPagination;
  const currentPage = Math.floor(pageOffset / PAGE_SIZE) + 1;
  const totalPages = Math.max(
    1,
    Math.ceil(totalLinesForPagination / PAGE_SIZE),
  );

  const filteredArtifacts = useMemo(() => {
    const list = detail?.artifacts ?? [];
    const q = artifactSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter((name) => name.toLowerCase().includes(q));
  }, [detail, artifactSearch]);

  // Keep selectedArtifact valid when artifactSearch filters the list
  useEffect(() => {
    if (activeTab !== "artifacts") return;
    if (filteredArtifacts.length === 0) return;
    if (!selectedArtifact || !filteredArtifacts.includes(selectedArtifact)) {
      setSelectedArtifact(filteredArtifacts[0]);
    }
  }, [activeTab, filteredArtifacts, selectedArtifact]);

  const selectedArtifactIndex = useMemo(() => {
    if (!selectedArtifact) return -1;
    return filteredArtifacts.indexOf(selectedArtifact);
  }, [filteredArtifacts, selectedArtifact]);

  const formattedArtifactJson = useMemo(() => {
    if (artifactData === null || artifactData === undefined) return "";
    try {
      return JSON.stringify(artifactData, null, 2);
    } catch {
      return String(artifactData);
    }
  }, [artifactData]);

  const toggleRowExpanded = useCallback((rowKey: string) => {
    setExpandedRows((prev) => {
      const next = new Set(prev);
      if (next.has(rowKey)) {
        next.delete(rowKey);
      } else {
        next.add(rowKey);
      }
      return next;
    });
  }, []);

  const handleSelectSession = useCallback((sessionId: string) => {
    setSelectedSessionId(sessionId);
    setPageOffset(0);
  }, []);

  const handleLevelChange = useCallback((nextLevel: LogLevelFilter) => {
    setLevelFilter(nextLevel);
    setPageOffset(0);
  }, []);

  const handleToggleTransportNoise = useCallback((checked: boolean) => {
    setHideTransportNoise(checked);
    setPageOffset(0);
  }, []);

  const handleLogSearchChange = useCallback((value: string) => {
    setLogSearch(value);
    setPageOffset(0);
  }, []);

  const handleClearLogFilters = useCallback(() => {
    // Preserves hideTransportNoise preference while clearing level & search filters
    setLevelFilter("ALL");
    setLogSearch("");
    setDebouncedLogSearch("");
    setPageOffset(0);
  }, []);

  const handleRefreshDetail = useCallback(() => {
    if (!selectedSessionId) return;
    for (const key of Array.from(artifactCacheRef.current.keys())) {
      if (key.startsWith(`${selectedSessionId}::`)) {
        artifactCacheRef.current.delete(key);
      }
    }
    void loadSessionDetail(
      selectedSessionId,
      pageOffset,
      {
        level: levelFilter,
        q: debouncedLogSearch,
        hideTransportNoise,
      },
      { updateDefaultTab: false },
    );
    if (selectedArtifact) {
      const target = selectedArtifact;
      setArtifactLoading(true);
      setArtifactError(null);
      api
        .getSessionArtifact(selectedSessionId, target)
        .then((payload) => {
          artifactCacheRef.current.set(
            `${selectedSessionId}::${target}`,
            payload,
          );
          setArtifactData(payload);
        })
        .catch((err) => setArtifactError(formatErrorMessage(err)))
        .finally(() => setArtifactLoading(false));
    }
  }, [
    selectedSessionId,
    pageOffset,
    levelFilter,
    debouncedLogSearch,
    hideTransportNoise,
    selectedArtifact,
    loadSessionDetail,
  ]);

  const handlePrevPage = useCallback(() => {
    if (!selectedSessionId || !hasPrevPage || logsLoading || detailLoading) {
      return;
    }
    setPageOffset((prev) => Math.max(0, prev - PAGE_SIZE));
  }, [selectedSessionId, hasPrevPage, logsLoading, detailLoading]);

  const handleNextPage = useCallback(() => {
    if (!selectedSessionId || !hasNextPage || logsLoading || detailLoading) {
      return;
    }
    setPageOffset((prev) => prev + PAGE_SIZE);
  }, [selectedSessionId, hasNextPage, logsLoading, detailLoading]);

  const handleCopyArtifact = useCallback(async () => {
    if (!formattedArtifactJson) return;
    const ok = await copyTextToClipboard(formattedArtifactJson);
    if (ok) {
      setCopiedArtifact(true);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        setCopiedArtifact(false);
      }, 2000);
    }
  }, [formattedArtifactJson]);

  const hasClearableFilters =
    levelFilter !== "ALL" || logSearch.trim().length > 0;
  const isBusyLogs = detailLoading || logsLoading;

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-canvas text-ink-primary">
      {/* Main Split View (no top Utility Bar — ~40px reclaimed) */}
      <div
        className={`grid min-h-0 flex-1 grid-cols-1 overflow-hidden ${
          sessionsListCollapsed
            ? "lg:grid-cols-1"
            : "lg:grid-cols-[310px_minmax(0,1fr)]"
        }`}
      >
        {/* Left Column: Collapsible Sessions List */}
        {!sessionsListCollapsed && (
          <aside
            aria-label="Lista de sessões"
            className="flex min-h-0 flex-col border-b border-hairline bg-surface-1/70 lg:border-b-0 lg:border-r"
          >
            {/* Compact List Header with Refresh & Collapse */}
            <div className="shrink-0 border-b border-hairline p-3">
              <div className="mb-2 flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="text-xs font-semibold tracking-tight text-ink-primary">
                    Sessões
                  </span>
                  <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] text-ink-meta">
                    {filteredSessions.length}/{sessions.length}
                  </span>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => void fetchSessions()}
                    disabled={sessionsLoading}
                    title="Atualizar lista de sessões"
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${sessionsLoading ? "animate-spin" : ""}`}
                    />
                    <span>Atualizar</span>
                  </button>
                  <button
                    type="button"
                    onClick={toggleSessionsListCollapsed}
                    title="Recolher lista de sessões ([)"
                    aria-label="Recolher lista de sessões"
                    className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
                  >
                    <PanelLeftClose className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                <input
                  type="text"
                  value={sessionSearch}
                  onChange={(e) => setSessionSearch(e.target.value)}
                  placeholder="Buscar sessão ou etapa..."
                  className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted transition-colors focus:border-accent focus:outline-none"
                />
                {sessionSearch && (
                  <button
                    type="button"
                    onClick={() => setSessionSearch("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                    aria-label="Limpar busca de sessões"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>

            {/* Pinned Active Session Item */}
            {activeSessionId && (
              <button
                type="button"
                onClick={() => handleSelectSession(activeSessionId)}
                className={`flex w-full shrink-0 items-center justify-between gap-2 border-b border-status-ok/30 px-3.5 py-2 text-left text-xs transition-colors ${
                  selectedSessionId === activeSessionId
                    ? "bg-status-ok/16 text-ink-primary"
                    : "bg-status-ok/8 text-ink-primary hover:bg-status-ok/14"
                }`}
                title={`Ir para a sessão ativa (${activeSessionId})`}
              >
                <div className="flex min-w-0 items-center gap-2">
                  <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-status-ok" />
                  <div className="min-w-0">
                    <div className="font-medium text-status-ok-fg">
                      Ir para ativa
                    </div>
                    <div className="tabular-data truncate text-[0.6875rem] text-ink-secondary">
                      {activeSessionHeader?.title ?? activeSessionId}
                    </div>
                  </div>
                </div>
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-status-ok-fg" />
              </button>
            )}

            <div className="min-h-0 flex-1 overflow-y-auto">
              {sessionsError && (
                <div className="m-3 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-3 text-xs text-status-err">
                  <div className="flex items-start gap-2">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
                    <div className="min-w-0 flex-1">
                      <p className="font-medium text-ink-primary">
                        Erro ao listar sessões
                      </p>
                      <p className="mt-0.5 break-words text-ink-secondary">
                        {sessionsError}
                      </p>
                      <button
                        type="button"
                        onClick={() => void fetchSessions()}
                        className="mt-2 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-2 py-0.5 text-xs font-medium text-ink-primary hover:bg-status-err/25"
                      >
                        Tentar novamente
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {!sessionsError && sessionsLoading && sessions.length === 0 && (
                <div className="space-y-2 p-3">
                  {Array.from({ length: 6 }).map((_, idx) => (
                    <div
                      key={idx}
                      className="h-16 animate-pulse rounded-[var(--radius-control)] border border-hairline bg-surface-2/60"
                    />
                  ))}
                </div>
              )}

              {!sessionsError &&
                !sessionsLoading &&
                filteredSessions.length === 0 && (
                  <div className="flex flex-col items-center justify-center px-4 py-12 text-center">
                    <FolderOpen className="h-8 w-8 text-ink-muted" />
                    <p className="mt-2 text-xs font-medium text-ink-secondary">
                      {sessions.length === 0
                        ? "Nenhuma sessão registrada ainda"
                        : "Nenhuma sessão corresponde ao filtro"}
                    </p>
                    <p className="mt-1 text-xs text-ink-muted">
                      Execute uma etapa do pipeline para gerar relatórios, logs
                      e snapshots.
                    </p>
                  </div>
                )}

              <div className="divide-y divide-hairline">
                {filteredSessions.map((session) => {
                  const isSelected = session.session_id === selectedSessionId;
                  const isActive =
                    Boolean(activeSessionId) &&
                    session.session_id === activeSessionId;
                  const display = buildSessionDisplayTitle(
                    session.session_id,
                    session.step,
                  );
                  const statusMeta = getSessionStatusMeta(session.status);
                  const durationLabel = formatReportDuration(
                    session.duration_seconds,
                  );

                  return (
                    <button
                      key={session.session_id}
                      type="button"
                      onClick={() => handleSelectSession(session.session_id)}
                      className={`group w-full border-l-2 px-3.5 py-2.5 text-left transition-colors ${
                        isSelected
                          ? "border-accent bg-surface-2"
                          : "border-transparent hover:bg-surface-2/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`tabular-data truncate text-sm font-medium ${
                            isSelected
                              ? "text-ink-primary"
                              : "text-ink-primary/90"
                          }`}
                          title={session.session_id}
                        >
                          {display.title}
                        </span>
                        {isActive && (
                          <span className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-ok">
                            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-status-ok" />
                            Ativa
                          </span>
                        )}
                      </div>

                      {display.isParsed && (
                        <div
                          className="mt-0.5 truncate font-mono text-[0.6875rem] text-ink-muted"
                          title={session.session_id}
                        >
                          {session.session_id}
                        </div>
                      )}

                      {(statusMeta || durationLabel || session.has_report) && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          {statusMeta && (
                            <span
                              className={`inline-flex items-center rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none ${statusMeta.badgeClass}`}
                            >
                              {statusMeta.label}
                            </span>
                          )}
                          {durationLabel && (
                            <span className="tabular-nums-mono inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-1.5 py-0.5 text-[0.6875rem] leading-none text-ink-secondary">
                              <Clock className="h-2.5 w-2.5 text-ink-muted" />
                              {durationLabel}
                            </span>
                          )}
                          {session.has_report && (
                            <span
                              title="Possui relatório estruturado (report.json)"
                              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle/60 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-accent"
                            >
                              <FileCheck2 className="h-2.5 w-2.5" />
                              Relatório
                            </span>
                          )}
                        </div>
                      )}

                      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-meta">
                        <span className="tabular-nums-mono inline-flex items-center gap-1">
                          <FileText className="h-3 w-3 text-ink-muted" />
                          {session.line_count.toLocaleString("pt-BR")} linhas
                        </span>
                        <span className="tabular-nums-mono">
                          {formatBytes(session.size_bytes)}
                        </span>
                        <span
                          className={`tabular-nums-mono inline-flex items-center gap-1 ${
                            session.artifacts_count > 0
                              ? "text-accent"
                              : "text-ink-muted"
                          }`}
                        >
                          <FileJson className="h-3 w-3" />
                          {session.artifacts_count}
                        </span>
                        {typeof session.cost_usd === "number" &&
                          session.cost_usd > 0 && (
                            <span
                              title={`Custo total da sessão: $${session.cost_usd.toFixed(6)} USD`}
                              className="tabular-nums-mono ml-auto rounded-[var(--radius-control)] border border-status-ok/30 bg-status-ok/10 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-ok-fg"
                            >
                              {formatEventCostUsd(session.cost_usd)}
                            </span>
                          )}
                      </div>

                      <div className="mt-1 flex items-center gap-1 text-[0.6875rem] text-ink-muted">
                        <Clock className="h-2.5 w-2.5" />
                        <span className="tabular-nums-mono">
                          {formatModifiedAt(session.modified_at)}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </aside>
        )}

        {/* Right Pane: Detail Viewer */}
        <section className="flex min-h-0 min-w-0 flex-col overflow-hidden bg-canvas">
          {!selectedSessionId ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              {sessionsListCollapsed && (
                <button
                  type="button"
                  onClick={toggleSessionsListCollapsed}
                  className="mb-4 inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3"
                >
                  <PanelLeftOpen className="h-3.5 w-3.5" />
                  <span>Expandir lista de sessões</span>
                </button>
              )}
              <Layers className="h-10 w-10 text-ink-muted" />
              <p className="mt-3 text-sm font-medium text-ink-secondary">
                Selecione uma sessão à esquerda
              </p>
              <p className="mt-1 max-w-sm text-xs text-ink-muted">
                Inspecione o relatório estruturado, os logs de{" "}
                <code className="text-ink-secondary">session.jsonl</code> e os
                artefatos JSON salvos em{" "}
                <code className="text-ink-secondary">pages/</code>.
              </p>
            </div>
          ) : (
            <>
              {/* Merged Compact Header + Sub-tabs (Relatório | Logs | Artefatos) */}
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-hairline bg-surface-1 px-4 py-2">
                <div className="flex min-w-0 items-center gap-2.5">
                  {sessionsListCollapsed && (
                    <button
                      type="button"
                      onClick={toggleSessionsListCollapsed}
                      title="Expandir lista de sessões ([)"
                      aria-label="Expandir lista de sessões"
                      className="inline-flex shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1.5 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
                    >
                      <PanelLeftOpen className="h-3.5 w-3.5" />
                    </button>
                  )}

                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2
                        className="tabular-data truncate font-sans text-base font-semibold leading-tight tracking-tight text-ink-primary"
                        title={selectedSessionId}
                      >
                        {selectedHeader?.title ?? selectedSessionId}
                      </h2>
                      {activeSessionId === selectedSessionId && (
                        <span className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-ok">
                          <Activity className="h-3 w-3" />
                          Ativa
                        </span>
                      )}
                      {selectedStatusMeta && (
                        <span
                          className={`inline-flex items-center rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none ${selectedStatusMeta.badgeClass}`}
                        >
                          {selectedStatusMeta.label}
                        </span>
                      )}
                      {selectedDurationLabel && (
                        <span className="tabular-nums-mono hidden items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary sm:inline-flex">
                          <Clock className="h-2.5 w-2.5 text-ink-muted" />
                          {selectedDurationLabel}
                        </span>
                      )}
                      {selectedSummary &&
                        typeof selectedSummary.cost_usd === "number" &&
                        selectedSummary.cost_usd > 0 && (
                          <span
                            title={`Custo total registrado na sessão: $${selectedSummary.cost_usd.toFixed(6)} USD`}
                            className="tabular-nums-mono inline-flex items-center rounded-[var(--radius-control)] border border-status-ok/30 bg-status-ok/10 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-ok-fg"
                          >
                            {formatEventCostUsd(selectedSummary.cost_usd)}
                          </span>
                        )}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[0.6875rem] text-ink-muted">
                      <span
                        className="truncate font-mono"
                        title={selectedSessionId}
                      >
                        {selectedSessionId}
                      </span>
                      {selectedSummary && (
                        <span className="tabular-nums-mono hidden sm:inline">
                          · {formatBytes(selectedSummary.size_bytes)}
                        </span>
                      )}
                      {selectedSummary && (
                        <span className="tabular-nums-mono hidden md:inline">
                          · {formatModifiedAt(selectedSummary.modified_at)}
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                {/* Sub-tabs (exact order: Relatório | Logs | Artefatos) + Reload */}
                <div className="flex flex-wrap items-center gap-2">
                  <div
                    role="tablist"
                    aria-label="Visualizações da sessão"
                    className="inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={activeTab === "report"}
                      onClick={() => setActiveTab("report")}
                      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                        activeTab === "report"
                          ? "bg-surface-2 text-ink-primary shadow-sm"
                          : "text-ink-secondary hover:text-ink-primary"
                      }`}
                    >
                      <ClipboardList className="h-3.5 w-3.5" />
                      <span>Relatório</span>
                      {selectedHasReport && (
                        <span
                          className="h-1.5 w-1.5 rounded-full bg-accent"
                          aria-hidden="true"
                        />
                      )}
                    </button>

                    <button
                      type="button"
                      role="tab"
                      aria-selected={activeTab === "logs"}
                      onClick={() => setActiveTab("logs")}
                      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                        activeTab === "logs"
                          ? "bg-surface-2 text-ink-primary shadow-sm"
                          : "text-ink-secondary hover:text-ink-primary"
                      }`}
                    >
                      <FileText className="h-3.5 w-3.5" />
                      <span>Logs</span>
                      <span className="tabular-nums-mono rounded-[var(--radius-control)] bg-surface-1 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                        {unfilteredTotal.toLocaleString("pt-BR")}
                      </span>
                    </button>

                    <button
                      type="button"
                      role="tab"
                      aria-selected={activeTab === "artifacts"}
                      onClick={() => setActiveTab("artifacts")}
                      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                        activeTab === "artifacts"
                          ? "bg-surface-2 text-ink-primary shadow-sm"
                          : "text-ink-secondary hover:text-ink-primary"
                      }`}
                    >
                      <FileJson className="h-3.5 w-3.5" />
                      <span>Artefatos</span>
                      <span className="tabular-nums-mono rounded-[var(--radius-control)] bg-surface-1 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                        {detail?.artifacts.length ?? 0}
                      </span>
                    </button>
                  </div>

                  <button
                    type="button"
                    onClick={handleRefreshDetail}
                    disabled={isBusyLogs}
                    title="Recarregar sessão"
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${isBusyLogs ? "animate-spin" : ""}`}
                    />
                    <span className="hidden sm:inline">Recarregar</span>
                  </button>
                </div>
              </div>

              {detailError && (
                <div className="mx-4 mt-3 flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-xs text-status-err">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 text-status-err" />
                    <span>{detailError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleRefreshDetail}
                    className="shrink-0 rounded-[var(--radius-control)] border border-status-err/40 px-2 py-0.5 text-xs font-medium text-ink-primary hover:bg-status-err/20"
                  >
                    Tentar novamente
                  </button>
                </div>
              )}

              {/* Sub-tab 1: Relatório (1st priority when report.json exists) */}
              {activeTab === "report" && (
                <div className="min-h-0 flex-1 overflow-y-auto p-4">
                  {detailLoading && !detail ? (
                    <div className="space-y-3">
                      <div className="h-28 animate-pulse rounded-[var(--radius-card)] bg-surface-1" />
                      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        {Array.from({ length: 4 }).map((_, idx) => (
                          <div
                            key={idx}
                            className="h-20 animate-pulse rounded-[var(--radius-card)] bg-surface-1"
                          />
                        ))}
                      </div>
                    </div>
                  ) : (
                    <SessionReportView
                      report={detail?.report ?? null}
                      onOpenLogs={() => setActiveTab("logs")}
                    />
                  )}
                </div>
              )}

              {/* Sub-tab 2: Logs (session.jsonl) */}
              {activeTab === "logs" && (
                <div className="flex min-h-0 flex-1 flex-col">
                  {/* Compact Logs Filter Bar with Select instead of 6 wide pills */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1/60 px-4 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Select
                        value={levelFilter}
                        onChange={(e) =>
                          handleLevelChange(e.target.value as LogLevelFilter)
                        }
                        aria-label="Filtrar por nível de log"
                        title="Filtrar logs por nível mínimo/exato"
                        className="min-w-[8.5rem] border border-hairline bg-surface-1 px-2.5 py-1 text-xs font-medium text-ink-primary hover:border-hairline-strong"
                      >
                        {LOG_LEVELS.map((lvl) => (
                          <option key={lvl} value={lvl}>
                            {`${lvl} (${levelCounts[lvl]})`}
                          </option>
                        ))}
                      </Select>

                      <label
                        title="Oculta loggers de transporte ruidosos (websockets, cdp_use, httpx, httpcore, urllib3)"
                        className={`inline-flex cursor-pointer select-none items-center gap-1.5 rounded-[var(--radius-control)] border px-2 py-1 text-xs transition-colors ${
                          hideTransportNoise
                            ? "border-accent/40 bg-accent-subtle/60 text-ink-primary"
                            : "border-hairline bg-surface-1 text-ink-secondary hover:border-hairline-strong"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={hideTransportNoise}
                          onChange={(e) =>
                            handleToggleTransportNoise(e.target.checked)
                          }
                          className="h-3 w-3"
                        />
                        <span>Ocultar WebSocket/CDP</span>
                        {hideTransportNoise && transportNoiseCount > 0 && (
                          <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                            ({transportNoiseCount} ocult.)
                          </span>
                        )}
                      </label>

                      {displayedEntries.length > 0 &&
                        (levelFilter !== "INFO+" ||
                          logSearch.trim().length > 0) && (
                          <button
                            type="button"
                            onClick={handleClearLogFilters}
                            className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
                          >
                            Limpar filtros
                          </button>
                        )}
                    </div>

                    <div className="relative min-w-[200px] flex-1 sm:max-w-xs">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                      <input
                        type="text"
                        value={logSearch}
                        onChange={(e) => handleLogSearchChange(e.target.value)}
                        placeholder="Filtrar mensagem, logger ou JSON..."
                        className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                      {logSearch && (
                        <button
                          type="button"
                          onClick={() => {
                            setLogSearch("");
                            setDebouncedLogSearch("");
                            setPageOffset(0);
                          }}
                          className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                          aria-label="Limpar filtro de logs"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Dense single-line tabular logs list */}
                  <div className="min-h-0 flex-1 overflow-y-auto">
                    {isBusyLogs && displayedEntries.length === 0 ? (
                      <div className="space-y-1.5 p-4">
                        {Array.from({ length: 10 }).map((_, idx) => (
                          <div
                            key={idx}
                            className="h-7 animate-pulse rounded-[var(--radius-control)] bg-surface-1"
                          />
                        ))}
                      </div>
                    ) : displayedEntries.length === 0 ? (
                      <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
                        <FileText className="h-8 w-8 text-ink-muted" />
                        <p className="mt-2 text-xs font-medium text-ink-secondary">
                          {unfilteredTotal === 0
                            ? "Nenhum registro encontrado em session.jsonl"
                            : "Nenhuma linha corresponde aos filtros aplicados"}
                        </p>
                        {hasClearableFilters && (
                          <button
                            type="button"
                            onClick={handleClearLogFilters}
                            className="mt-2 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-primary hover:border-hairline-strong hover:bg-surface-3"
                          >
                            Limpar filtros
                          </button>
                        )}
                      </div>
                    ) : (
                      <div className="divide-y divide-hairline">
                        {displayedEntries.map((entry, idx) => {
                          const rowKey = `${pageOffset}-${idx}-${entry.ts ?? "na"}`;
                          const lvl = normalizeLevel(entry.level);
                          const ts = formatLogTimestamp(entry.ts);
                          const msg = getEntryMessage(entry);
                          const extras = extractExtras(entry);
                          const extraKeyCount = extras
                            ? Object.keys(extras).length
                            : 0;
                          const isExpanded =
                            Boolean(extras) && expandedRows.has(rowKey);
                          const eventCostUsd = extractEventCostUsd(entry);

                          return (
                            <div
                              key={rowKey}
                              className={`transition-colors ${
                                isExpanded
                                  ? "bg-surface-1"
                                  : "hover:bg-surface-1/80"
                              }`}
                            >
                              <div
                                onClick={
                                  extras
                                    ? () => toggleRowExpanded(rowKey)
                                    : undefined
                                }
                                className={`flex items-baseline gap-2.5 px-4 py-1.5 text-xs ${
                                  extras ? "cursor-pointer" : ""
                                }`}
                              >
                                <span
                                  className="tabular-nums-mono min-w-[12.5ch] shrink-0 whitespace-nowrap text-xs text-ink-meta"
                                  title={ts.full}
                                >
                                  {ts.short}
                                </span>

                                <span
                                  className={`tabular-nums-mono inline-flex min-w-[5rem] shrink-0 justify-center whitespace-nowrap rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none ${getLevelBadgeClass(lvl)}`}
                                >
                                  {lvl}
                                </span>

                                <span
                                  className="tabular-nums-mono w-[11rem] shrink-0 truncate text-xs text-ink-meta lg:w-[14rem]"
                                  title={entry.logger ?? "root"}
                                >
                                  {entry.logger || "root"}
                                </span>

                                <span className="min-w-0 flex-1 break-words font-mono text-xs leading-snug text-ink-primary">
                                  {msg}
                                </span>

                                {eventCostUsd !== null && (
                                  <span
                                    title={`Custo deste evento: $${eventCostUsd.toFixed(6)} USD`}
                                    className="tabular-nums-mono shrink-0 rounded-[var(--radius-control)] border border-status-ok/30 bg-status-ok/10 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-ok-fg"
                                  >
                                    {formatEventCostUsd(eventCostUsd)}
                                  </span>
                                )}

                                {extras && (
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleRowExpanded(rowKey);
                                    }}
                                    aria-expanded={isExpanded}
                                    className={`tabular-nums-mono shrink-0 rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] transition-colors ${
                                      isExpanded
                                        ? "border-accent/50 bg-accent-subtle text-accent"
                                        : "border-hairline bg-surface-2 text-ink-meta hover:border-hairline-strong hover:text-ink-primary"
                                    }`}
                                  >
                                    [+{extraKeyCount}{" "}
                                    {extraKeyCount === 1 ? "campo" : "campos"}]
                                  </button>
                                )}
                              </div>

                              {isExpanded && extras && (
                                <div className="px-4 pb-2.5 pt-1">
                                  <EditorialJsonView
                                    data={extras}
                                    className="max-h-72 overflow-y-auto"
                                  />
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Unified Page-based Pagination Footer (Anterior / Próxima) */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-hairline bg-surface-1 px-4 py-2 text-xs text-ink-secondary">
                    <div className="tabular-nums-mono text-xs">
                      {displayedEntries.length > 0 ? (
                        <>
                          Linhas{" "}
                          <span className="text-ink-primary">
                            {(pageOffset + 1).toLocaleString("pt-BR")}–
                            {(pageOffset + displayedEntries.length).toLocaleString(
                              "pt-BR",
                            )}
                          </span>{" "}
                          de{" "}
                          <span className="text-ink-primary">
                            {totalMatching.toLocaleString("pt-BR")}
                          </span>
                          {unfilteredTotal > totalMatching && (
                            <span className="ml-1.5 text-ink-meta">
                              (de {unfilteredTotal.toLocaleString("pt-BR")}{" "}
                              totais)
                            </span>
                          )}
                          {totalPages > 1 && (
                            <span className="ml-2 text-ink-meta">
                              · Página {currentPage} de {totalPages}
                            </span>
                          )}
                        </>
                      ) : (
                        <span>
                          0 de {totalMatching.toLocaleString("pt-BR")} linhas
                          {unfilteredTotal > 0 && (
                            <span className="ml-1.5 text-ink-meta">
                              (de {unfilteredTotal.toLocaleString("pt-BR")}{" "}
                              totais)
                            </span>
                          )}
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={handlePrevPage}
                        disabled={!hasPrevPage || isBusyLogs}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                        <span>Anterior</span>
                      </button>

                      <button
                        type="button"
                        onClick={handleNextPage}
                        disabled={!hasNextPage || isBusyLogs}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <span>Próxima</span>
                        <ChevronRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Sub-tab 3: Artifacts (full-width JSON viewer with compact top Select, no 3 fixed columns) */}
              {activeTab === "artifacts" && (
                <div className="flex min-h-0 flex-1 flex-col bg-canvas">
                  {(detail?.artifacts.length ?? 0) === 0 ? (
                    <div className="flex flex-1 flex-col items-center justify-center p-8 text-center text-xs text-ink-muted">
                      <FileJson className="h-8 w-8 text-ink-muted" />
                      <p className="mt-2 font-medium text-ink-secondary">
                        Nenhum artefato salvo em pages/ nesta sessão.
                      </p>
                      <p className="mt-1 max-w-sm text-xs text-ink-muted">
                        Snapshots de páginas e transcrições gravados durante o
                        pipeline aparecerão aqui.
                      </p>
                    </div>
                  ) : (
                    <>
                      {/* Compact Artifacts Toolbar */}
                      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1/70 px-4 py-2">
                        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                          <FileJson className="h-4 w-4 shrink-0 text-accent" />
                          <Select
                            value={selectedArtifact ?? ""}
                            onChange={(e) =>
                              setSelectedArtifact(e.target.value || null)
                            }
                            aria-label="Selecionar artefato"
                            title={
                              selectedArtifact
                                ? `pages/${selectedArtifact}`
                                : "Selecionar artefato"
                            }
                            className="min-w-[14rem] max-w-md flex-1 border border-hairline bg-canvas px-2.5 py-1 font-mono text-xs text-ink-primary hover:border-hairline-strong"
                          >
                            {filteredArtifacts.map((name) => (
                              <option key={name} value={name}>
                                {name}
                              </option>
                            ))}
                          </Select>

                          {filteredArtifacts.length > 1 && (
                            <div className="inline-flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => {
                                  if (selectedArtifactIndex > 0) {
                                    setSelectedArtifact(
                                      filteredArtifacts[
                                        selectedArtifactIndex - 1
                                      ],
                                    );
                                  }
                                }}
                                disabled={selectedArtifactIndex <= 0}
                                aria-label="Artefato anterior"
                                title="Artefato anterior"
                                className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                <ChevronLeft className="h-3.5 w-3.5" />
                              </button>
                              <span className="tabular-nums-mono px-1 text-xs text-ink-meta">
                                {selectedArtifactIndex >= 0
                                  ? `${selectedArtifactIndex + 1}/${filteredArtifacts.length}`
                                  : `0/${filteredArtifacts.length}`}
                              </span>
                              <button
                                type="button"
                                onClick={() => {
                                  if (
                                    selectedArtifactIndex >= 0 &&
                                    selectedArtifactIndex <
                                      filteredArtifacts.length - 1
                                  ) {
                                    setSelectedArtifact(
                                      filteredArtifacts[
                                        selectedArtifactIndex + 1
                                      ],
                                    );
                                  }
                                }}
                                disabled={
                                  selectedArtifactIndex < 0 ||
                                  selectedArtifactIndex >=
                                    filteredArtifacts.length - 1
                                }
                                aria-label="Próximo artefato"
                                title="Próximo artefato"
                                className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-40"
                              >
                                <ChevronRight className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          )}

                          {(detail?.artifacts.length ?? 0) > 4 && (
                            <div className="relative min-w-[160px] max-w-[220px]">
                              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                              <input
                                type="text"
                                value={artifactSearch}
                                onChange={(e) =>
                                  setArtifactSearch(e.target.value)
                                }
                                placeholder="Filtrar artefatos..."
                                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                              />
                              {artifactSearch && (
                                <button
                                  type="button"
                                  onClick={() => setArtifactSearch("")}
                                  className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                                  aria-label="Limpar filtro de artefatos"
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              )}
                            </div>
                          )}
                        </div>

                        <div className="flex shrink-0 items-center gap-2">
                          {formattedArtifactJson && (
                            <span className="tabular-nums-mono text-xs text-ink-meta">
                              {formatBytes(formattedArtifactJson.length)}
                            </span>
                          )}

                          <button
                            type="button"
                            onClick={() => void handleCopyArtifact()}
                            disabled={!formattedArtifactJson || artifactLoading}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:opacity-40"
                          >
                            {copiedArtifact ? (
                              <>
                                <Check className="h-3.5 w-3.5 text-status-ok" />
                                <span className="text-status-ok">Copiado!</span>
                              </>
                            ) : (
                              <>
                                <Copy className="h-3.5 w-3.5 text-ink-secondary" />
                                <span>Copiar JSON</span>
                              </>
                            )}
                          </button>
                        </div>
                      </div>

                      {/* Full-width Artifact JSON Viewer */}
                      <div className="min-h-0 flex-1 overflow-auto p-4">
                        {filteredArtifacts.length === 0 ? (
                          <div className="flex flex-col items-center justify-center py-12 text-center text-xs text-ink-muted">
                            <p>Nenhum artefato corresponde ao filtro.</p>
                            <button
                              type="button"
                              onClick={() => setArtifactSearch("")}
                              className="mt-2 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-primary hover:border-hairline-strong hover:bg-surface-3"
                            >
                              Limpar filtro
                            </button>
                          </div>
                        ) : !selectedArtifact ? (
                          <div className="flex flex-1 flex-col items-center justify-center p-8 text-center text-xs text-ink-muted">
                            <FileJson className="h-8 w-8 text-ink-muted" />
                            <p className="mt-2">
                              Selecione um arquivo JSON para inspecionar seu
                              conteúdo.
                            </p>
                          </div>
                        ) : artifactLoading ? (
                          <div className="space-y-2">
                            {Array.from({ length: 12 }).map((_, idx) => (
                              <div
                                key={idx}
                                className="h-4 animate-pulse rounded-[var(--radius-control)] bg-surface-1"
                                style={{
                                  width: `${55 + ((idx * 17) % 40)}%`,
                                }}
                              />
                            ))}
                          </div>
                        ) : artifactError ? (
                          <div className="rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-3 text-xs text-status-err">
                            <div className="flex items-center gap-2 font-medium text-ink-primary">
                              <AlertCircle className="h-4 w-4 text-status-err" />
                              <span>Falha ao carregar artefato</span>
                            </div>
                            <p className="mt-1 text-ink-secondary">
                              {artifactError}
                            </p>
                          </div>
                        ) : (
                          <EditorialJsonView
                            data={artifactData}
                            className="p-4 text-xs"
                          />
                        )}
                      </div>
                    </>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
