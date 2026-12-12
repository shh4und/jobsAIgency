import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Check,
  ChevronDown,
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
type LogLevelFilter = "ALL" | "DEBUG" | "INFO" | "WARNING" | "ERROR";

const LOG_LEVELS: readonly LogLevelFilter[] = [
  "ALL",
  "DEBUG",
  "INFO",
  "WARNING",
  "ERROR",
];

const PAGE_SIZE = 200;
const BASE_LOG_KEYS = new Set(["ts", "level", "logger", "message"]);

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
      return "bg-[#1b2130] text-[#98a4bc] border-[#323e56]";
    case "INFO":
      return "bg-[#3b82f6]/15 text-[#60a5fa] border-[#3b82f6]/30";
    case "WARNING":
      return "bg-[#f59e0b]/15 text-[#fbbf24] border-[#f59e0b]/30";
    case "ERROR":
      return "bg-[#f43f5e]/15 text-[#fb7185] border-[#f43f5e]/35";
    default:
      return "bg-[#1b2130] text-[#98a4bc] border-[#232b3b]";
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

  // Log filters
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>("ALL");
  const [logSearch, setLogSearch] = useState<string>("");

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
    return sessions.filter((s) => s.session_id.toLowerCase().includes(q));
  }, [sessions, sessionSearch]);

  const selectedSummary = useMemo(
    () => sessions.find((s) => s.session_id === selectedSessionId) ?? null,
    [sessions, selectedSessionId],
  );

  const levelCounts = useMemo(() => {
    const counts: Record<LogLevelFilter, number> = {
      ALL: entries.length,
      DEBUG: 0,
      INFO: 0,
      WARNING: 0,
      ERROR: 0,
    };
    for (const entry of entries) {
      const lvl = normalizeLevel(entry.level) as LogLevelFilter;
      if (lvl in counts) {
        counts[lvl] += 1;
      }
    }
    return counts;
  }, [entries]);

  const filteredEntries = useMemo(() => {
    const q = logSearch.trim().toLowerCase();
    return entries.filter((entry) => {
      if (levelFilter !== "ALL") {
        if (normalizeLevel(entry.level) !== levelFilter) return false;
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
  }, [entries, levelFilter, logSearch]);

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

  const handleRefreshDetail = useCallback(() => {
    if (!selectedSessionId) return;
    // Clear cached artifacts for this session so fresh data is loaded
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
    <div className="flex h-full min-h-0 flex-col bg-[#0c0f14] text-[#e6edf7]">
      {/* Page Header */}
      <div className="flex shrink-0 items-center justify-between border-b border-[#232b3b] bg-[#131720] px-5 py-3">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-md border border-[#232b3b] bg-[#1b2130] text-[#3b82f6]">
            <Terminal className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-[#e6edf7]">
              Sessões &amp; Artefatos
            </h1>
            <p className="text-xs text-[#64718a]">
              Histórico estruturado em{" "}
              <code className="text-[#98a4bc]">data/logs/sessions/</code>
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {activeSessionId && (
            <button
              type="button"
              onClick={() => setSelectedSessionId(activeSessionId)}
              className="inline-flex items-center gap-1.5 rounded-md border border-[#10b981]/35 bg-[#10b981]/10 px-2.5 py-1 text-xs font-medium text-[#34d399] transition hover:bg-[#10b981]/20"
              title="Ir para a sessão ativa"
            >
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#10b981]" />
              <span>Ativa:</span>
              <span className="tabular-nums-mono">{activeSessionId}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => void fetchSessions()}
            disabled={sessionsLoading}
            className="inline-flex items-center gap-1.5 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1.5 text-xs font-medium text-[#e6edf7] transition hover:border-[#323e56] hover:bg-[#222a3d] disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${sessionsLoading ? "animate-spin" : ""}`}
            />
            <span>Atualizar</span>
          </button>
        </div>
      </div>

      {/* Main Split View */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[310px_1fr]">
        {/* Left Column: Sessions List */}
        <aside className="flex min-h-0 flex-col border-b border-[#232b3b] bg-[#131720]/70 lg:border-r lg:border-b-0">
          <div className="shrink-0 border-b border-[#232b3b] p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[#64718a]" />
              <input
                type="text"
                value={sessionSearch}
                onChange={(e) => setSessionSearch(e.target.value)}
                placeholder="Buscar sessão..."
                className="w-full rounded-md border border-[#232b3b] bg-[#0c0f14] py-1.5 pr-7 pl-8 text-xs text-[#e6edf7] placeholder-[#64718a] transition focus:border-[#3b82f6] focus:outline-none"
              />
              {sessionSearch && (
                <button
                  type="button"
                  onClick={() => setSessionSearch("")}
                  className="absolute top-1/2 right-2 -translate-y-1/2 text-[#64718a] hover:text-[#e6edf7]"
                  aria-label="Limpar busca de sessões"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <div className="mt-2 flex items-center justify-between text-[11px] text-[#64718a]">
              <span>
                {filteredSessions.length} de {sessions.length} sessões
              </span>
              <span className="tabular-nums-mono">limite 50</span>
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {sessionsError && (
              <div className="m-1 rounded-md border border-[#f43f5e]/35 bg-[#f43f5e]/10 p-3 text-xs text-[#fda4af]">
                <div className="flex items-start gap-2">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#f43f5e]" />
                  <div className="min-w-0 flex-1">
                    <p className="font-medium text-[#fecdd3]">
                      Erro ao listar sessões
                    </p>
                    <p className="mt-0.5 break-words text-[#fda4af]/90">
                      {sessionsError}
                    </p>
                    <button
                      type="button"
                      onClick={() => void fetchSessions()}
                      className="mt-2 rounded border border-[#f43f5e]/40 bg-[#f43f5e]/15 px-2 py-0.5 text-[11px] font-medium text-[#ffe4e6] hover:bg-[#f43f5e]/25"
                    >
                      Tentar novamente
                    </button>
                  </div>
                </div>
              </div>
            )}

            {!sessionsError && sessionsLoading && sessions.length === 0 && (
              <div className="space-y-2 p-1">
                {Array.from({ length: 6 }).map((_, idx) => (
                  <div
                    key={idx}
                    className="h-16 animate-pulse rounded-md border border-[#232b3b] bg-[#1b2130]/50"
                  />
                ))}
              </div>
            )}

            {!sessionsError &&
              !sessionsLoading &&
              filteredSessions.length === 0 && (
                <div className="flex flex-col items-center justify-center px-4 py-12 text-center">
                  <FolderOpen className="h-8 w-8 text-[#64718a]/60" />
                  <p className="mt-2 text-xs font-medium text-[#98a4bc]">
                    {sessions.length === 0
                      ? "Nenhuma sessão registrada ainda"
                      : "Nenhuma sessão corresponde ao filtro"}
                  </p>
                  <p className="mt-1 text-[11px] text-[#64718a]">
                    Execute uma etapa do pipeline para gerar logs e snapshots.
                  </p>
                </div>
              )}

            <div className="space-y-1">
              {filteredSessions.map((session) => {
                const isSelected = session.session_id === selectedSessionId;
                const isActive =
                  Boolean(activeSessionId) &&
                  session.session_id === activeSessionId;

                return (
                  <button
                    key={session.session_id}
                    type="button"
                    onClick={() => setSelectedSessionId(session.session_id)}
                    className={`group w-full rounded-md border px-3 py-2.5 text-left transition ${
                      isSelected
                        ? "border-[#3b82f6]/60 bg-[#1b2130] shadow-xs"
                        : "border-transparent bg-transparent hover:border-[#232b3b] hover:bg-[#1b2130]/55"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`tabular-nums-mono truncate text-xs font-medium ${
                          isSelected ? "text-[#e6edf7]" : "text-[#cbd5e1]"
                        }`}
                        title={session.session_id}
                      >
                        {session.session_id}
                      </span>
                      {isActive && (
                        <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#10b981]/40 bg-[#10b981]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[#34d399]">
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#10b981]" />
                          Ativa
                        </span>
                      )}
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[#64718a]">
                      <span className="tabular-nums-mono inline-flex items-center gap-1">
                        <FileText className="h-3 w-3 text-[#64718a]" />
                        {session.line_count.toLocaleString("pt-BR")} linhas
                      </span>
                      <span className="tabular-nums-mono">
                        {formatBytes(session.size_bytes)}
                      </span>
                      <span
                        className={`tabular-nums-mono inline-flex items-center gap-1 ${
                          session.artifacts_count > 0
                            ? "text-[#06b6d4]"
                            : "text-[#64718a]"
                        }`}
                      >
                        <FileJson className="h-3 w-3" />
                        {session.artifacts_count}
                      </span>
                    </div>

                    <div className="mt-1 flex items-center gap-1 text-[10px] text-[#64718a]">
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
        <section className="flex min-h-0 flex-col bg-[#0c0f14]">
          {!selectedSessionId ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <Layers className="h-10 w-10 text-[#64718a]/50" />
              <p className="mt-3 text-sm font-medium text-[#98a4bc]">
                Selecione uma sessão à esquerda
              </p>
              <p className="mt-1 max-w-sm text-xs text-[#64718a]">
                Inspecione os logs estruturados de{" "}
                <code>session.jsonl</code> e os artefatos JSON salvos em{" "}
                <code>pages/</code>.
              </p>
            </div>
          ) : (
            <>
              {/* Session Detail Header + Sub-tabs */}
              <div className="shrink-0 border-b border-[#232b3b] bg-[#131720] px-4 pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="tabular-nums-mono truncate text-sm font-semibold text-[#e6edf7]">
                      {selectedSessionId}
                    </span>
                    {activeSessionId === selectedSessionId && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-[#10b981]/40 bg-[#10b981]/15 px-2 py-0.5 text-[10px] font-semibold text-[#34d399]">
                        <Activity className="h-3 w-3" />
                        Ativa
                      </span>
                    )}
                    {selectedSummary && (
                      <span className="tabular-nums-mono hidden text-xs text-[#64718a] sm:inline">
                        • {formatBytes(selectedSummary.size_bytes)}
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={handleRefreshDetail}
                    disabled={detailLoading}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1 text-xs font-medium text-[#98a4bc] transition hover:border-[#323e56] hover:text-[#e6edf7] disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${detailLoading ? "animate-spin" : ""}`}
                    />
                    <span>Recarregar</span>
                  </button>
                </div>

                {/* Sub-tabs */}
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setActiveTab("logs")}
                    className={`inline-flex items-center gap-2 border-b-2 px-3 py-2 text-xs font-medium transition ${
                      activeTab === "logs"
                        ? "border-[#3b82f6] text-[#e6edf7]"
                        : "border-transparent text-[#98a4bc] hover:text-[#e6edf7]"
                    }`}
                  >
                    <FileText className="h-3.5 w-3.5" />
                    <span>Logs</span>
                    <code className="text-[10px] text-[#64718a]">
                      session.jsonl
                    </code>
                    <span className="tabular-nums-mono rounded bg-[#1b2130] px-1.5 py-0.5 text-[10px] text-[#98a4bc]">
                      {totalLines.toLocaleString("pt-BR")}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setActiveTab("artifacts")}
                    className={`inline-flex items-center gap-2 border-b-2 px-3 py-2 text-xs font-medium transition ${
                      activeTab === "artifacts"
                        ? "border-[#3b82f6] text-[#e6edf7]"
                        : "border-transparent text-[#98a4bc] hover:text-[#e6edf7]"
                    }`}
                  >
                    <FileJson className="h-3.5 w-3.5" />
                    <span>Artefatos</span>
                    <code className="text-[10px] text-[#64718a]">
                      pages/*.json
                    </code>
                    <span className="tabular-nums-mono rounded bg-[#1b2130] px-1.5 py-0.5 text-[10px] text-[#98a4bc]">
                      {detail?.artifacts.length ?? 0}
                    </span>
                  </button>
                </div>
              </div>

              {detailError && (
                <div className="mx-4 mt-3 flex items-center justify-between gap-3 rounded-md border border-[#f43f5e]/35 bg-[#f43f5e]/10 px-3 py-2 text-xs text-[#fda4af]">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 text-[#f43f5e]" />
                    <span>{detailError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleRefreshDetail}
                    className="shrink-0 rounded border border-[#f43f5e]/40 px-2 py-0.5 text-[11px] font-medium text-[#ffe4e6] hover:bg-[#f43f5e]/20"
                  >
                    Tentar novamente
                  </button>
                </div>
              )}

              {/* Sub-tab 1: Logs */}
              {activeTab === "logs" && (
                <div className="flex min-h-0 flex-1 flex-col">
                  {/* Logs Filter Bar */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#232b3b] bg-[#131720]/40 px-4 py-2.5">
                    <div className="flex flex-wrap items-center gap-1">
                      {LOG_LEVELS.map((lvl) => {
                        const selected = levelFilter === lvl;
                        return (
                          <button
                            key={lvl}
                            type="button"
                            onClick={() => setLevelFilter(lvl)}
                            className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                              selected
                                ? "border-[#3b82f6]/60 bg-[#3b82f6]/15 text-[#93c5fd]"
                                : "border-[#232b3b] bg-[#131720] text-[#98a4bc] hover:border-[#323e56] hover:text-[#e6edf7]"
                            }`}
                          >
                            <span>{lvl}</span>
                            <span className="tabular-nums-mono text-[10px] opacity-75">
                              {levelCounts[lvl]}
                            </span>
                          </button>
                        );
                      })}
                    </div>

                    <div className="relative min-w-[200px] flex-1 sm:max-w-xs">
                      <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[#64718a]" />
                      <input
                        type="text"
                        value={logSearch}
                        onChange={(e) => setLogSearch(e.target.value)}
                        placeholder="Filtrar mensagem, logger ou JSON..."
                        className="w-full rounded-md border border-[#232b3b] bg-[#0c0f14] py-1 pr-7 pl-8 text-xs text-[#e6edf7] placeholder-[#64718a] focus:border-[#3b82f6] focus:outline-none"
                      />
                      {logSearch && (
                        <button
                          type="button"
                          onClick={() => setLogSearch("")}
                          className="absolute top-1/2 right-2 -translate-y-1/2 text-[#64718a] hover:text-[#e6edf7]"
                          aria-label="Limpar filtro de logs"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Logs List */}
                  <div className="min-h-0 flex-1 overflow-y-auto">
                    {detailLoading && entries.length === 0 ? (
                      <div className="space-y-1.5 p-4">
                        {Array.from({ length: 10 }).map((_, idx) => (
                          <div
                            key={idx}
                            className="h-8 animate-pulse rounded bg-[#131720]"
                          />
                        ))}
                      </div>
                    ) : filteredEntries.length === 0 ? (
                      <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
                        <FileText className="h-8 w-8 text-[#64718a]/50" />
                        <p className="mt-2 text-xs font-medium text-[#98a4bc]">
                          {entries.length === 0
                            ? "Nenhum registro encontrado em session.jsonl"
                            : "Nenhuma linha corresponde aos filtros aplicados"}
                        </p>
                        {(levelFilter !== "ALL" || logSearch) && (
                          <button
                            type="button"
                            onClick={() => {
                              setLevelFilter("ALL");
                              setLogSearch("");
                            }}
                            className="mt-2 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1 text-xs text-[#e6edf7] hover:bg-[#222a3d]"
                          >
                            Limpar filtros
                          </button>
                        )}
                      </div>
                    ) : (
                      <div className="divide-y divide-[#232b3b]/60">
                        {filteredEntries.map((entry, idx) => {
                          const lvl = normalizeLevel(entry.level);
                          const ts = formatLogTimestamp(entry.ts);
                          const msg = getEntryMessage(entry);
                          const extras = extractExtras(entry);
                          const extraKeyCount = extras
                            ? Object.keys(extras).length
                            : 0;

                          return (
                            <div
                              key={`${pageOffset}-${idx}-${entry.ts ?? "na"}`}
                              className="px-4 py-2 text-xs transition hover:bg-[#131720]/70"
                            >
                              <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
                                <span
                                  className="tabular-nums-mono shrink-0 text-[11px] text-[#64718a]"
                                  title={ts.full}
                                >
                                  {ts.short}
                                </span>
                                <span
                                  className={`tabular-nums-mono inline-flex shrink-0 items-center rounded border px-1.5 py-0.2 text-[10px] font-semibold ${getLevelBadgeClass(lvl)}`}
                                >
                                  {lvl}
                                </span>
                                <span
                                  className="tabular-nums-mono max-w-[240px] truncate text-[11px] text-[#8b5cf6]"
                                  title={entry.logger ?? ""}
                                >
                                  {entry.logger || "root"}
                                </span>
                                <span className="min-w-0 flex-1 break-words font-mono text-[12px] text-[#e6edf7]">
                                  {msg}
                                </span>
                              </div>

                              {extras && (
                                <details className="mt-1.5 ml-1 group">
                                  <summary className="inline-flex cursor-pointer select-none items-center gap-1 text-[11px] text-[#64718a] hover:text-[#98a4bc]">
                                    <ChevronDown className="h-3 w-3 transition-transform group-open:rotate-180" />
                                    <span>
                                      Extras JSON ({extraKeyCount}{" "}
                                      {extraKeyCount === 1 ? "campo" : "campos"})
                                    </span>
                                  </summary>
                                  <pre className="mt-1.5 max-h-72 overflow-auto rounded-md border border-[#232b3b] bg-[#131720] p-2.5 font-mono text-[11px] leading-relaxed text-[#cbd5e1]">
                                    {JSON.stringify(extras, null, 2)}
                                  </pre>
                                </details>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Pagination Footer */}
                  <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-[#232b3b] bg-[#131720] px-4 py-2 text-xs text-[#98a4bc]">
                    <div className="tabular-nums-mono text-[11px]">
                      {entries.length > 0 ? (
                        <>
                          Linhas{" "}
                          <span className="text-[#e6edf7]">
                            {(pageOffset + 1).toLocaleString("pt-BR")}–
                            {loadedEnd.toLocaleString("pt-BR")}
                          </span>{" "}
                          de{" "}
                          <span className="text-[#e6edf7]">
                            {totalLines.toLocaleString("pt-BR")}
                          </span>
                          {(levelFilter !== "ALL" || logSearch.trim()) && (
                            <span className="ml-2 text-[#64718a]">
                              ({filteredEntries.length} exibidas após filtro)
                            </span>
                          )}
                        </>
                      ) : (
                        <span>0 de {totalLines.toLocaleString("pt-BR")} linhas</span>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={handlePrevPage}
                        disabled={!hasPrevPage || detailLoading}
                        className="inline-flex items-center gap-1 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1 text-xs font-medium text-[#e6edf7] transition hover:border-[#323e56] hover:bg-[#222a3d] disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                        <span>Anterior</span>
                      </button>

                      {hasNextPage && (
                        <button
                          type="button"
                          onClick={handleLoadMore}
                          disabled={loadingMore || detailLoading}
                          className="inline-flex items-center gap-1.5 rounded-md border border-[#3b82f6]/40 bg-[#3b82f6]/15 px-2.5 py-1 text-xs font-medium text-[#93c5fd] transition hover:bg-[#3b82f6]/25 disabled:cursor-not-allowed disabled:opacity-50"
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
                        className="inline-flex items-center gap-1 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1 text-xs font-medium text-[#e6edf7] transition hover:border-[#323e56] hover:bg-[#222a3d] disabled:cursor-not-allowed disabled:opacity-40"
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
                <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[270px_1fr]">
                  {/* Artifact List */}
                  <div className="flex min-h-0 flex-col border-b border-[#232b3b] bg-[#131720]/40 md:border-r md:border-b-0">
                    <div className="shrink-0 border-b border-[#232b3b] p-2.5">
                      <div className="relative">
                        <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[#64718a]" />
                        <input
                          type="text"
                          value={artifactSearch}
                          onChange={(e) => setArtifactSearch(e.target.value)}
                          placeholder="Filtrar artefatos..."
                          className="w-full rounded-md border border-[#232b3b] bg-[#0c0f14] py-1 pr-7 pl-8 text-xs text-[#e6edf7] placeholder-[#64718a] focus:border-[#3b82f6] focus:outline-none"
                        />
                        {artifactSearch && (
                          <button
                            type="button"
                            onClick={() => setArtifactSearch("")}
                            className="absolute top-1/2 right-2 -translate-y-1/2 text-[#64718a] hover:text-[#e6edf7]"
                            aria-label="Limpar filtro de artefatos"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="min-h-0 flex-1 overflow-y-auto p-2">
                      {filteredArtifacts.length === 0 ? (
                        <div className="px-3 py-10 text-center text-xs text-[#64718a]">
                          {(detail?.artifacts.length ?? 0) === 0
                            ? "Nenhum artefato salvo em pages/ nesta sessão."
                            : "Nenhum artefato corresponde ao filtro."}
                        </div>
                      ) : (
                        <div className="space-y-1">
                          {filteredArtifacts.map((name) => {
                            const selected = name === selectedArtifact;
                            const isTranscript = name.includes("transcript");
                            return (
                              <button
                                key={name}
                                type="button"
                                onClick={() => setSelectedArtifact(name)}
                                className={`flex w-full items-center gap-2 rounded-md border px-2.5 py-2 text-left text-xs transition ${
                                  selected
                                    ? "border-[#3b82f6]/60 bg-[#1b2130] text-[#e6edf7]"
                                    : "border-transparent text-[#98a4bc] hover:border-[#232b3b] hover:bg-[#1b2130]/50 hover:text-[#e6edf7]"
                                }`}
                                title={name}
                              >
                                <FileJson
                                  className={`h-3.5 w-3.5 shrink-0 ${
                                    isTranscript
                                      ? "text-[#8b5cf6]"
                                      : "text-[#06b6d4]"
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
                  <div className="flex min-h-0 flex-col bg-[#0c0f14]">
                    {!selectedArtifact ? (
                      <div className="flex flex-1 flex-col items-center justify-center p-8 text-center text-xs text-[#64718a]">
                        <FileJson className="h-8 w-8 text-[#64718a]/50" />
                        <p className="mt-2">
                          Selecione um arquivo JSON para inspecionar seu conteúdo.
                        </p>
                      </div>
                    ) : (
                      <>
                        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[#232b3b] bg-[#131720]/60 px-4 py-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <FileJson className="h-4 w-4 shrink-0 text-[#06b6d4]" />
                            <span className="tabular-nums-mono truncate text-xs font-medium text-[#e6edf7]">
                              pages/{selectedArtifact}
                            </span>
                            {formattedArtifactJson && (
                              <span className="tabular-nums-mono shrink-0 text-[11px] text-[#64718a]">
                                ({formatBytes(formattedArtifactJson.length)})
                              </span>
                            )}
                          </div>

                          <button
                            type="button"
                            onClick={() => void handleCopyArtifact()}
                            disabled={!formattedArtifactJson || artifactLoading}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-[#232b3b] bg-[#1b2130] px-2.5 py-1 text-xs font-medium text-[#e6edf7] transition hover:border-[#323e56] hover:bg-[#222a3d] disabled:opacity-40"
                          >
                            {copiedArtifact ? (
                              <>
                                <Check className="h-3.5 w-3.5 text-[#10b981]" />
                                <span className="text-[#34d399]">Copiado!</span>
                              </>
                            ) : (
                              <>
                                <Copy className="h-3.5 w-3.5 text-[#98a4bc]" />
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
                                  className="h-4 animate-pulse rounded bg-[#131720]"
                                  style={{ width: `${55 + ((idx * 17) % 40)}%` }}
                                />
                              ))}
                            </div>
                          ) : artifactError ? (
                            <div className="rounded-md border border-[#f43f5e]/35 bg-[#f43f5e]/10 p-3 text-xs text-[#fda4af]">
                              <div className="flex items-center gap-2 font-medium text-[#fecdd3]">
                                <AlertCircle className="h-4 w-4 text-[#f43f5e]" />
                                <span>Falha ao carregar artefato</span>
                              </div>
                              <p className="mt-1">{artifactError}</p>
                            </div>
                          ) : (
                            <pre className="rounded-lg border border-[#232b3b] bg-[#131720] p-4 font-mono text-xs leading-relaxed text-[#dbeafe]">
                              {formattedArtifactJson}
                            </pre>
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
