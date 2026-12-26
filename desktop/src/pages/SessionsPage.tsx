import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  FileJson,
  FileText,
  FolderOpen,
  Layers,
  RefreshCw,
  Search,
  Terminal,
  X,
} from "lucide-react";
import { EditorialJsonView } from "@/components/EditorialJsonView";
import {
  extractEventCostUsd,
  formatEventCostUsd,
} from "@/components/LiveLogDrawer";
import { ApiError, api } from "@/lib/api";
import type {
  SessionDetailResponse,
  SessionLogEntry,
  SessionSummary,
} from "@/lib/types";

export interface SessionsPageProps {
  activeSessionId?: string | null;
}

type DetailTab = "logs" | "artifacts";
type LogLevelFilter = "INFO+" | "ALL" | "DEBUG" | "INFO" | "WARNING" | "ERROR";

const LOG_LEVELS: readonly LogLevelFilter[] = [
  "INFO+",
  "ALL",
  "DEBUG",
  "INFO",
  "WARNING",
  "ERROR",
];

const NOISY_TRANSPORT_LOGGER_RE =
  /^(?:websockets(?:\.|$)|cdp_use(?:\.|$)|httpx(?:\.|$)|httpcore(?:\.|$)|urllib3(?:\.|$))/i;

export function isTransportNoiseLogger(logger?: string | null): boolean {
  if (!logger) return false;
  return NOISY_TRANSPORT_LOGGER_RE.test(logger.trim());
}

const PAGE_SIZE = 200;
const BASE_LOG_KEYS = new Set(["ts", "level", "logger", "message"]);

const MONTHS_PT = [
  "Jan",
  "Fev",
  "Mar",
  "Abr",
  "Mai",
  "Jun",
  "Jul",
  "Ago",
  "Set",
  "Out",
  "Nov",
  "Dez",
] as const;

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
      const localDay = String(localDate.getDate()).padStart(2, "0");
      const localMonth = MONTHS_PT[localDate.getMonth()];
      const localHour = String(localDate.getHours()).padStart(2, "0");
      const localMin = String(localDate.getMinutes()).padStart(2, "0");
      return {
        title: `${stepLabel} · ${localDay} ${localMonth}, ${localHour}:${localMin}`,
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
      const localDay = String(localDate.getDate()).padStart(2, "0");
      const localMonth = MONTHS_PT[localDate.getMonth()];
      const localHour = String(localDate.getHours()).padStart(2, "0");
      const localMin = String(localDate.getMinutes()).padStart(2, "0");
      return {
        title: `${stepLabel} · ${localDay} ${localMonth}, ${localHour}:${localMin}`,
        isParsed: true,
      };
    }
  }

  return { title: sessionId, isParsed: false };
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
  const date = new Date(epochSeconds * 1000);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatLogTimestamp(ts?: string): { short: string; full: string } {
  if (!ts) return { short: "—", full: "" };
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) {
    return { short: ts.slice(0, 19), full: ts };
  }
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const ms = String(date.getMilliseconds()).padStart(3, "0");
  return {
    short: `${hh}:${mm}:${ss}.${ms}`,
    full: date.toLocaleString("pt-BR") + ` (${ts})`,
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
  // Left column: session list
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
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Log filters & expanded rows (signal-focused defaults: INFO+ & hide CDP/WebSocket noise)
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>("INFO+");
  const [hideTransportNoise, setHideTransportNoise] = useState<boolean>(true);
  const [logSearch, setLogSearch] = useState<string>("");
  const [expandedRows, setExpandedRows] = useState<Set<string>>(() => new Set());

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

  const fetchDetailPage = useCallback(
    async (
      sessionId: string,
      offset: number,
      mode: "replace" | "append",
      signal?: AbortSignal,
    ) => {
      if (mode === "append") {
        setLoadingMore(true);
      } else {
        setDetailLoading(true);
        setDetailError(null);
      }

      try {
        const res = await api.getSessionDetail(
          sessionId,
          { limit: PAGE_SIZE, offset },
          signal,
        );
        setDetail(res);
        if (mode === "append") {
          setEntries((prev) => [...prev, ...res.entries]);
        } else {
          setPageOffset(offset);
          setEntries(res.entries);
          setExpandedRows(new Set());
        }
      } catch (err) {
        if (signal?.aborted) return;
        setDetailError(formatErrorMessage(err));
      } finally {
        if (!signal?.aborted) {
          setDetailLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [],
  );

  // Load selected session detail when selectedSessionId changes
  useEffect(() => {
    if (!selectedSessionId) {
      setDetail(null);
      setEntries([]);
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
    void fetchDetailPage(selectedSessionId, 0, "replace", controller.signal);
    return () => controller.abort();
  }, [selectedSessionId, fetchDetailPage]);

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
      const header = formatSessionHeader(s.session_id);
      return header.title.toLowerCase().includes(q);
    });
  }, [sessions, sessionSearch]);

  const selectedSummary = useMemo(
    () => sessions.find((s) => s.session_id === selectedSessionId) ?? null,
    [sessions, selectedSessionId],
  );

  const selectedHeader = useMemo(
    () => (selectedSessionId ? formatSessionHeader(selectedSessionId) : null),
    [selectedSessionId],
  );

  const activeSessionHeader = useMemo(
    () => (activeSessionId ? formatSessionHeader(activeSessionId) : null),
    [activeSessionId],
  );

  const transportNoiseCount = useMemo(() => {
    let count = 0;
    for (const entry of entries) {
      if (isTransportNoiseLogger(entry.logger)) {
        count += 1;
      }
    }
    return count;
  }, [entries]);

  const entriesAfterNoise = useMemo(() => {
    if (!hideTransportNoise) return entries;
    return entries.filter((entry) => !isTransportNoiseLogger(entry.logger));
  }, [entries, hideTransportNoise]);

  const levelCounts = useMemo(() => {
    const counts: Record<LogLevelFilter, number> = {
      "INFO+": 0,
      ALL: entriesAfterNoise.length,
      DEBUG: 0,
      INFO: 0,
      WARNING: 0,
      ERROR: 0,
    };
    for (const entry of entriesAfterNoise) {
      const lvl = normalizeLevel(entry.level) as LogLevelFilter;
      if (lvl in counts) {
        counts[lvl] += 1;
      }
      if (lvl === "INFO" || lvl === "WARNING" || lvl === "ERROR") {
        counts["INFO+"] += 1;
      }
    }
    return counts;
  }, [entriesAfterNoise]);

  const filteredEntries = useMemo(() => {
    const q = logSearch.trim().toLowerCase();
    return entriesAfterNoise.filter((entry) => {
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
  }, [entriesAfterNoise, levelFilter, logSearch]);

  const filteredArtifacts = useMemo(() => {
    const list = detail?.artifacts ?? [];
    const q = artifactSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter((name) => name.toLowerCase().includes(q));
  }, [detail, artifactSearch]);

  const formattedArtifactJson = useMemo(() => {
    if (artifactData === null || artifactData === undefined) return "";
    try {
      return JSON.stringify(artifactData, null, 2);
    } catch {
      return String(artifactData);
    }
  }, [artifactData]);

  const totalLines = detail?.total_lines ?? 0;
  const loadedEnd = pageOffset + entries.length;
  const hasPrevPage = pageOffset > 0;
  const hasNextPage = loadedEnd < totalLines;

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

  const handleRefreshDetail = useCallback(() => {
    if (!selectedSessionId) return;
    for (const key of Array.from(artifactCacheRef.current.keys())) {
      if (key.startsWith(`${selectedSessionId}::`)) {
        artifactCacheRef.current.delete(key);
      }
    }
    void fetchDetailPage(selectedSessionId, pageOffset, "replace");
    if (selectedArtifact) {
      const target = selectedArtifact;
      setArtifactLoading(true);
      setArtifactError(null);
      api
        .getSessionArtifact(selectedSessionId, target)
        .then((payload) => {
          artifactCacheRef.current.set(`${selectedSessionId}::${target}`, payload);
          setArtifactData(payload);
        })
        .catch((err) => setArtifactError(formatErrorMessage(err)))
        .finally(() => setArtifactLoading(false));
    }
  }, [selectedSessionId, pageOffset, selectedArtifact, fetchDetailPage]);

  const handlePrevPage = useCallback(() => {
    if (!selectedSessionId || !hasPrevPage) return;
    const nextOffset = Math.max(0, pageOffset - PAGE_SIZE);
    void fetchDetailPage(selectedSessionId, nextOffset, "replace");
  }, [selectedSessionId, hasPrevPage, pageOffset, fetchDetailPage]);

  const handleNextPage = useCallback(() => {
    if (!selectedSessionId || !hasNextPage) return;
    void fetchDetailPage(selectedSessionId, loadedEnd, "replace");
  }, [selectedSessionId, hasNextPage, loadedEnd, fetchDetailPage]);

  const handleLoadMore = useCallback(() => {
    if (!selectedSessionId || !hasNextPage || loadingMore) return;
    void fetchDetailPage(selectedSessionId, loadedEnd, "append");
  }, [selectedSessionId, hasNextPage, loadingMore, loadedEnd, fetchDetailPage]);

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

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-canvas text-ink-primary">
      {/* Slim Utility Bar (TopBar already renders Sessões & Logs H1) */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-4 py-2">
        <div className="flex items-center gap-2 text-xs text-ink-muted">
          <Terminal className="h-3.5 w-3.5 text-accent" />
          <span>
            Diretório:{" "}
            <code className="font-mono text-ink-secondary">
              data/logs/sessions/
            </code>
          </span>
        </div>
        <div className="flex items-center gap-2">
          {activeSessionId && (
            <button
              type="button"
              onClick={() => setSelectedSessionId(activeSessionId)}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/12 px-2.5 py-1 text-xs font-medium text-status-ok transition-colors hover:bg-status-ok/20"
              title={`Ir para a sessão ativa (${activeSessionId})`}
            >
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-status-ok" />
              <span>Ativa:</span>
              <span className="tabular-data">
                {activeSessionHeader?.title ?? activeSessionId}
              </span>
            </button>
          )}
          <button
            type="button"
            onClick={() => void fetchSessions()}
            disabled={sessionsLoading}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${sessionsLoading ? "animate-spin" : ""}`}
            />
            <span>Atualizar</span>
          </button>
        </div>
      </div>

      {/* Main Split View (minmax(0,1fr) prevents right-pane min-content overflow clipping) */}
      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden lg:grid-cols-[310px_minmax(0,1fr)]">
        {/* Left Column: Sessions List */}
        <aside className="flex min-h-0 flex-col border-b border-hairline bg-surface-1/70 lg:border-b-0 lg:border-r">
          <div className="shrink-0 border-b border-hairline p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <input
                type="text"
                value={sessionSearch}
                onChange={(e) => setSessionSearch(e.target.value)}
                placeholder="Buscar sessão..."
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
            <div className="mt-2 flex items-center justify-between text-xs text-ink-meta">
              <span className="tabular-data">
                {filteredSessions.length} de {sessions.length} sessões
              </span>
              <span className="tabular-nums-mono text-ink-muted">limite 50</span>
            </div>
          </div>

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
                    Execute uma etapa do pipeline para gerar logs e snapshots.
                  </p>
                </div>
              )}

            <div className="divide-y divide-hairline">
              {filteredSessions.map((session) => {
                const isSelected = session.session_id === selectedSessionId;
                const isActive =
                  Boolean(activeSessionId) &&
                  session.session_id === activeSessionId;
                const header = formatSessionHeader(session.session_id);

                return (
                  <button
                    key={session.session_id}
                    type="button"
                    onClick={() => setSelectedSessionId(session.session_id)}
                    className={`group w-full border-l-2 px-3.5 py-2.5 text-left transition-colors ${
                      isSelected
                        ? "border-accent bg-surface-2"
                        : "border-transparent hover:bg-surface-2/50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`tabular-data truncate text-sm font-medium ${
                          isSelected ? "text-ink-primary" : "text-ink-primary/90"
                        }`}
                        title={session.session_id}
                      >
                        {header.title}
                      </span>
                      {isActive && (
                        <span className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-ok">
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-status-ok" />
                          Ativa
                        </span>
                      )}
                    </div>

                    {header.isParsed && (
                      <div
                        className="mt-0.5 truncate font-mono text-[0.6875rem] text-ink-muted"
                        title={session.session_id}
                      >
                        {session.session_id}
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

        {/* Right Pane: Detail Viewer */}
        <section className="flex min-h-0 min-w-0 flex-col overflow-hidden bg-canvas">
          {!selectedSessionId ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <Layers className="h-10 w-10 text-ink-muted" />
              <p className="mt-3 text-sm font-medium text-ink-secondary">
                Selecione uma sessão à esquerda
              </p>
              <p className="mt-1 max-w-sm text-xs text-ink-muted">
                Inspecione os logs estruturados de{" "}
                <code className="text-ink-secondary">session.jsonl</code> e os
                artefatos JSON salvos em{" "}
                <code className="text-ink-secondary">pages/</code>.
              </p>
            </div>
          ) : (
            <>
              {/* Session Detail Header + Sub-tabs */}
              <div className="shrink-0 border-b border-hairline bg-surface-1 px-4 pt-3">
                <div className="flex flex-wrap items-start justify-between gap-2 pb-2.5">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="tabular-data truncate font-sans text-xl font-semibold leading-tight tracking-tight text-ink-primary">
                        {selectedHeader?.title ?? selectedSessionId}
                      </h2>
                      {activeSessionId === selectedSessionId && (
                        <span className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/12 px-2 py-0.5 text-[0.6875rem] font-medium text-status-ok">
                          <Activity className="h-3 w-3" />
                          Ativa
                        </span>
                      )}
                      {selectedSummary && (
                        <span className="tabular-nums-mono hidden text-xs text-ink-meta sm:inline">
                          · {formatBytes(selectedSummary.size_bytes)}
                        </span>
                      )}
                      {selectedSummary &&
                        typeof selectedSummary.cost_usd === "number" &&
                        selectedSummary.cost_usd > 0 && (
                          <span
                            title={`Custo total registrado na sessão: $${selectedSummary.cost_usd.toFixed(6)} USD`}
                            className="tabular-nums-mono inline-flex items-center rounded-[var(--radius-control)] border border-status-ok/30 bg-status-ok/10 px-2 py-0.5 text-xs font-medium text-status-ok-fg"
                          >
                            {formatEventCostUsd(selectedSummary.cost_usd)}
                          </span>
                        )}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[0.6875rem] text-ink-muted">
                      {selectedSessionId}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={handleRefreshDetail}
                    disabled={detailLoading}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${detailLoading ? "animate-spin" : ""}`}
                    />
                    <span>Recarregar</span>
                  </button>
                </div>

                {/* Sub-tabs */}
                <div className="-mb-px flex items-center gap-4">
                  <button
                    type="button"
                    onClick={() => setActiveTab("logs")}
                    className={`inline-flex items-center gap-2 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
                      activeTab === "logs"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <FileText className="h-3.5 w-3.5" />
                    <span>Logs</span>
                    <code className="text-[0.6875rem] text-ink-muted">
                      session.jsonl
                    </code>
                    <span className="tabular-nums-mono rounded-[var(--radius-control)] bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                      {totalLines.toLocaleString("pt-BR")}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setActiveTab("artifacts")}
                    className={`inline-flex items-center gap-2 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
                      activeTab === "artifacts"
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <FileJson className="h-3.5 w-3.5" />
                    <span>Artefatos</span>
                    <code className="text-[0.6875rem] text-ink-muted">
                      pages/*.json
                    </code>
                    <span className="tabular-nums-mono rounded-[var(--radius-control)] bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                      {detail?.artifacts.length ?? 0}
                    </span>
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

              {/* Sub-tab 1: Logs */}
              {activeTab === "logs" && (
                <div className="flex min-h-0 flex-1 flex-col">
                  {/* Logs Filter Bar */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-1/60 px-4 py-2">
                    <div className="flex flex-wrap items-center gap-1">
                      {LOG_LEVELS.map((lvl) => {
                        const selected = levelFilter === lvl;
                        return (
                          <button
                            key={lvl}
                            type="button"
                            onClick={() => setLevelFilter(lvl)}
                            className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2 py-1 text-xs font-medium transition-colors ${
                              selected
                                ? "border-accent/50 bg-accent-subtle text-ink-primary"
                                : "border-hairline bg-surface-1 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                            }`}
                          >
                            <span>{lvl}</span>
                            <span className="tabular-nums-mono text-[0.6875rem] text-ink-meta">
                              {levelCounts[lvl]}
                            </span>
                          </button>
                        );
                      })}

                      <label
                        title="Oculta loggers de transporte ruidosos (websockets, cdp_use, httpx, httpcore, urllib3)"
                        className={`ml-1 inline-flex cursor-pointer select-none items-center gap-1.5 rounded-[var(--radius-control)] border px-2 py-1 text-xs transition-colors ${
                          hideTransportNoise
                            ? "border-accent/40 bg-accent-subtle/60 text-ink-primary"
                            : "border-hairline bg-surface-1 text-ink-secondary hover:border-hairline-strong"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={hideTransportNoise}
                          onChange={(e) => setHideTransportNoise(e.target.checked)}
                          className="h-3 w-3"
                        />
                        <span>Ocultar WebSocket/CDP</span>
                        {hideTransportNoise && transportNoiseCount > 0 && (
                          <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                            ({transportNoiseCount} ocult.)
                          </span>
                        )}
                      </label>
                    </div>

                    <div className="relative min-w-[200px] flex-1 sm:max-w-xs">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                      <input
                        type="text"
                        value={logSearch}
                        onChange={(e) => setLogSearch(e.target.value)}
                        placeholder="Filtrar mensagem, logger ou JSON..."
                        className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                      {logSearch && (
                        <button
                          type="button"
                          onClick={() => setLogSearch("")}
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
                    {detailLoading && entries.length === 0 ? (
                      <div className="space-y-1.5 p-4">
                        {Array.from({ length: 10 }).map((_, idx) => (
                          <div
                            key={idx}
                            className="h-7 animate-pulse rounded-[var(--radius-control)] bg-surface-1"
                          />
                        ))}
                      </div>
                    ) : filteredEntries.length === 0 ? (
                      <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
                        <FileText className="h-8 w-8 text-ink-muted" />
                        <p className="mt-2 text-xs font-medium text-ink-secondary">
                          {entries.length === 0
                            ? "Nenhum registro encontrado em session.jsonl"
                            : "Nenhuma linha corresponde aos filtros aplicados"}
                        </p>
                        {(levelFilter !== "ALL" || logSearch || hideTransportNoise) && (
                          <button
                            type="button"
                            onClick={() => {
                              setLevelFilter("ALL");
                              setHideTransportNoise(false);
                              setLogSearch("");
                            }}
                            className="mt-2 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-primary hover:border-hairline-strong hover:bg-surface-3"
                          >
                            Limpar filtros
                          </button>
                        )}
                      </div>
                    ) : (
                      <div className="divide-y divide-hairline">
                        {filteredEntries.map((entry, idx) => {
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

                  {/* Pagination Footer */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-hairline bg-surface-1 px-4 py-2 text-xs text-ink-secondary">
                    <div className="tabular-nums-mono text-xs">
                      {entries.length > 0 ? (
                        <>
                          Linhas{" "}
                          <span className="text-ink-primary">
                            {(pageOffset + 1).toLocaleString("pt-BR")}–
                            {loadedEnd.toLocaleString("pt-BR")}
                          </span>{" "}
                          de{" "}
                          <span className="text-ink-primary">
                            {totalLines.toLocaleString("pt-BR")}
                          </span>
                          {(levelFilter !== "ALL" || logSearch.trim()) && (
                            <span className="ml-2 text-ink-meta">
                              ({filteredEntries.length} exibidas após filtro)
                            </span>
                          )}
                        </>
                      ) : (
                        <span>
                          0 de {totalLines.toLocaleString("pt-BR")} linhas
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={handlePrevPage}
                        disabled={!hasPrevPage || detailLoading}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                        <span>Anterior</span>
                      </button>

                      {hasNextPage && (
                        <button
                          type="button"
                          onClick={handleLoadMore}
                          disabled={loadingMore || detailLoading}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/20 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          {loadingMore && (
                            <RefreshCw className="h-3 w-3 animate-spin" />
                          )}
                          <span>Carregar mais</span>
                        </button>
                      )}

                      <button
                        type="button"
                        onClick={handleNextPage}
                        disabled={!hasNextPage || detailLoading}
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <span>Próxima</span>
                        <ChevronRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {/* Sub-tab 2: Artifacts */}
              {activeTab === "artifacts" && (
                <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden md:grid-cols-[270px_minmax(0,1fr)]">
                  {/* Artifact List */}
                  <div className="flex min-h-0 flex-col border-b border-hairline bg-surface-1/50 md:border-b-0 md:border-r">
                    <div className="shrink-0 border-b border-hairline p-2.5">
                      <div className="relative">
                        <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                        <input
                          type="text"
                          value={artifactSearch}
                          onChange={(e) => setArtifactSearch(e.target.value)}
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
                    </div>

                    <div className="min-h-0 flex-1 overflow-y-auto">
                      {filteredArtifacts.length === 0 ? (
                        <div className="px-3 py-10 text-center text-xs text-ink-muted">
                          {(detail?.artifacts.length ?? 0) === 0
                            ? "Nenhum artefato salvo em pages/ nesta sessão."
                            : "Nenhum artefato corresponde ao filtro."}
                        </div>
                      ) : (
                        <div className="divide-y divide-hairline">
                          {filteredArtifacts.map((name) => {
                            const selected = name === selectedArtifact;
                            const isTranscript = name.includes("transcript");
                            return (
                              <button
                                key={name}
                                type="button"
                                onClick={() => setSelectedArtifact(name)}
                                className={`flex w-full items-center gap-2 border-l-2 px-3 py-2 text-left text-xs transition-colors ${
                                  selected
                                    ? "border-accent bg-surface-2 text-ink-primary"
                                    : "border-transparent text-ink-secondary hover:bg-surface-2/50 hover:text-ink-primary"
                                }`}
                                title={name}
                              >
                                <FileJson
                                  className={`h-3.5 w-3.5 shrink-0 ${
                                    isTranscript
                                      ? "text-accent"
                                      : "text-status-info"
                                  }`}
                                />
                                <span className="tabular-nums-mono truncate">
                                  {name}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Artifact JSON Viewer */}
                  <div className="flex min-h-0 flex-col bg-canvas">
                    {!selectedArtifact ? (
                      <div className="flex flex-1 flex-col items-center justify-center p-8 text-center text-xs text-ink-muted">
                        <FileJson className="h-8 w-8 text-ink-muted" />
                        <p className="mt-2">
                          Selecione um arquivo JSON para inspecionar seu conteúdo.
                        </p>
                      </div>
                    ) : (
                      <>
                        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-1/70 px-4 py-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <FileJson className="h-4 w-4 shrink-0 text-accent" />
                            <span className="tabular-nums-mono truncate text-xs font-medium text-ink-primary">
                              pages/{selectedArtifact}
                            </span>
                            {formattedArtifactJson && (
                              <span className="tabular-nums-mono shrink-0 text-xs text-ink-meta">
                                ({formatBytes(formattedArtifactJson.length)})
                              </span>
                            )}
                          </div>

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

                        <div className="min-h-0 flex-1 overflow-auto p-4">
                          {artifactLoading ? (
                            <div className="space-y-2">
                              {Array.from({ length: 12 }).map((_, idx) => (
                                <div
                                  key={idx}
                                  className="h-4 animate-pulse rounded-[var(--radius-control)] bg-surface-1"
                                  style={{ width: `${55 + ((idx * 17) % 40)}%` }}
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
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
