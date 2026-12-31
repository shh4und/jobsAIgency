import {
  ArrowDownToLine,
  ChevronDown,
  ChevronUp,
  Filter,
  Search,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatTime } from "../lib/dateFormat";
import { isTransportNoiseLogger } from "../lib/logFilters";
import { EditorialJsonView } from "./EditorialJsonView";

export interface LiveLogEntry {
  id: number;
  ts: string;
  level: string;
  logger: string;
  message: string;
  extras?: Record<string, unknown>;
  exc_info?: string;
}

function parsePositiveCost(value: unknown): number | null {
  if (typeof value === "boolean" || value === null || value === undefined) {
    return null;
  }
  const num =
    typeof value === "number"
      ? value
      : typeof value === "string" && value.trim() !== ""
        ? Number(value)
        : Number.NaN;
  if (!Number.isFinite(num) || num <= 0) {
    return null;
  }
  return num;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value === "object" && value !== null && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return null;
}

/**
 * Extracts positive LLM cost in USD from a log entry (`cost_usd`, `usage.cost`,
 * `extras.cost_usd`, or `extras.usage.cost`). Returns `null` when absent or `<= 0`.
 */
export function extractEventCostUsd(entry: unknown): number | null {
  const rec = asRecord(entry);
  if (!rec) return null;

  const direct = parsePositiveCost(rec.cost_usd);
  if (direct !== null) return direct;

  const usage = asRecord(rec.usage);
  if (usage) {
    const usageCost =
      parsePositiveCost(usage.cost) ??
      parsePositiveCost(usage.cost_usd) ??
      parsePositiveCost(usage.total_cost);
    if (usageCost !== null) return usageCost;
  }

  const extras = asRecord(rec.extras);
  if (extras) {
    const extrasDirect = parsePositiveCost(extras.cost_usd);
    if (extrasDirect !== null) return extrasDirect;

    const extrasUsage = asRecord(extras.usage);
    if (extrasUsage) {
      const extrasUsageCost =
        parsePositiveCost(extrasUsage.cost) ??
        parsePositiveCost(extrasUsage.cost_usd) ??
        parsePositiveCost(extrasUsage.total_cost);
      if (extrasUsageCost !== null) return extrasUsageCost;
    }
  }

  return null;
}

export function formatEventCostUsd(costUsd: number): string {
  if (!Number.isFinite(costUsd) || costUsd <= 0) return "$0.0000";
  if (costUsd >= 0.0001) return `$${costUsd.toFixed(4)}`;
  if (costUsd >= 0.00001) return `$${costUsd.toFixed(5)}`;
  return `$${costUsd.toFixed(6)}`;
}

type LogLevelFilter = "INFO+" | "ALL" | "INFO" | "WARNING" | "ERROR";

const LEVEL_FILTERS: LogLevelFilter[] = [
  "INFO+",
  "ALL",
  "INFO",
  "WARNING",
  "ERROR",
];
const MIN_DRAWER_HEIGHT = 160;
const MAX_DRAWER_HEIGHT = 520;
const DEFAULT_DRAWER_HEIGHT = 224;
const AUTO_SCROLL_THRESHOLD_PX = 24;

function normalizeLevel(level: string): string {
  const upper = level.toUpperCase();
  if (upper === "WARN") return "WARNING";
  return upper;
}

function getLevelPillClass(level: string): string {
  const norm = normalizeLevel(level);
  if (norm === "ERROR" || norm === "CRITICAL") {
    return "border-status-err/35 bg-status-err/15 text-status-err-fg";
  }
  if (norm === "WARNING") {
    return "border-status-warn/35 bg-status-warn/15 text-status-warn-fg";
  }
  if (norm === "INFO") {
    return "border-status-info/30 bg-status-info/12 text-status-info-fg";
  }
  return "border-hairline bg-surface-2 text-ink-secondary";
}

function formatLogTime(ts: string): string {
  if (!ts) return "--:--:--";
  return formatTime(ts, {
    ms: true,
    fallback: ts.slice(11, 19) || ts.slice(0, 12),
  });
}

export interface LiveLogDrawerProps {
  logs: LiveLogEntry[];
  isOpen: boolean;
  onToggle: () => void;
  onClear: () => void;
}

export function LiveLogDrawer({
  logs,
  isOpen,
  onToggle,
  onClear,
}: LiveLogDrawerProps) {
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>("INFO+");
  const [hideTransportNoise, setHideTransportNoise] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const [drawerHeight, setDrawerHeight] = useState(DEFAULT_DRAWER_HEIGHT);
  const [lastSeenLogId, setLastSeenLogId] = useState<number>(0);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  const transportNoiseCount = useMemo(
    () => logs.filter((entry) => isTransportNoiseLogger(entry.logger)).length,
    [logs],
  );

  const noiseFilteredLogs = useMemo(() => {
    if (!hideTransportNoise) return logs;
    return logs.filter((entry) => !isTransportNoiseLogger(entry.logger));
  }, [logs, hideTransportNoise]);

  const latestLog =
    noiseFilteredLogs.length > 0
      ? noiseFilteredLogs[noiseFilteredLogs.length - 1]
      : null;

  // Mark logs as seen whenever drawer is open or logs are cleared
  useEffect(() => {
    if (logs.length === 0) {
      setLastSeenLogId(0);
      return;
    }
    const lastId = logs[logs.length - 1]?.id ?? 0;
    if (isOpen && lastId > 0) {
      setLastSeenLogId(lastId);
    }
  }, [isOpen, logs]);

  const { unreadCount, unreadErrors } = useMemo(() => {
    if (isOpen) return { unreadCount: 0, unreadErrors: 0 };
    let count = 0;
    let errors = 0;
    for (const entry of noiseFilteredLogs) {
      if (entry.id > lastSeenLogId) {
        const norm = normalizeLevel(entry.level);
        if (levelFilter === "INFO+" && norm === "DEBUG") continue;
        count += 1;
        if (norm === "ERROR" || norm === "CRITICAL") {
          errors += 1;
        }
      }
    }
    return { unreadCount: count, unreadErrors: errors };
  }, [isOpen, noiseFilteredLogs, lastSeenLogId, levelFilter]);

  const filteredLogs = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return noiseFilteredLogs.filter((entry) => {
      const norm = normalizeLevel(entry.level);
      if (levelFilter === "INFO+" && norm === "DEBUG") return false;
      if (levelFilter === "INFO" && norm !== "INFO") return false;
      if (levelFilter === "WARNING" && norm !== "WARNING") return false;
      if (levelFilter === "ERROR" && norm !== "ERROR" && norm !== "CRITICAL") {
        return false;
      }
      if (!query) return true;
      return (
        entry.message.toLowerCase().includes(query) ||
        entry.logger.toLowerCase().includes(query) ||
        norm.toLowerCase().includes(query)
      );
    });
  }, [noiseFilteredLogs, levelFilter, searchQuery]);

  useEffect(() => {
    if (!isOpen || !autoScroll) return;
    const container = scrollContainerRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, [filteredLogs.length, isOpen, autoScroll]);

  const handleLogScroll = useCallback(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    const distanceFromBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    if (distanceFromBottom > AUTO_SCROLL_THRESHOLD_PX) {
      setAutoScroll((prev) => (prev ? false : prev));
    } else {
      setAutoScroll((prev) => (prev ? prev : true));
    }
  }, []);

  const jumpToLive = useCallback(() => {
    setAutoScroll(true);
    const container = scrollContainerRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, []);

  function handleResizeStart(e: React.MouseEvent) {
    e.preventDefault();
    const startY = e.clientY;
    const startHeight = drawerHeight;

    function onMouseMove(moveEvent: MouseEvent) {
      const delta = startY - moveEvent.clientY;
      const maxAllowed = Math.min(
        MAX_DRAWER_HEIGHT,
        Math.round(window.innerHeight * 0.6),
      );
      setDrawerHeight(
        Math.max(MIN_DRAWER_HEIGHT, Math.min(maxAllowed, startHeight + delta)),
      );
    }

    function onMouseUp() {
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    }

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  }

  function toggleExpand(id: number) {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <section
      aria-label="Logs ao vivo"
      className="relative flex shrink-0 flex-col border-t border-hairline bg-surface-1"
    >
      {/* Top resize handle when open */}
      {isOpen && (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="Redimensionar console"
          onMouseDown={handleResizeStart}
          className="h-1 cursor-ns-resize bg-transparent transition-colors hover:bg-accent/50"
        />
      )}

      {/* Header bar — separate toggle button and sibling controls (valid ARIA) */}
      <div className="flex h-9 select-none items-center justify-between gap-2 px-3">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={isOpen}
          aria-controls="live-log-drawer-body"
          className="flex min-w-0 flex-1 items-center gap-2 rounded-[var(--radius-control)] px-1 py-1 text-left transition-colors hover:bg-surface-2/60"
        >
          {isOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronUp className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          <Terminal className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
          <span className="shrink-0 text-xs font-medium text-ink-primary">
            Console ao Vivo
          </span>

          {unreadErrors > 0 ? (
            <span className="tabular-nums-mono shrink-0 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-err-fg">
              {unreadErrors} erro{unreadErrors > 1 ? "s" : ""}
            </span>
          ) : unreadCount > 0 ? (
            <span className="tabular-nums-mono shrink-0 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] font-medium text-accent">
              +{unreadCount}
            </span>
          ) : null}

          {latestLog && !isOpen && (
            <div className="hidden min-w-0 flex-1 items-center gap-2 overflow-hidden pl-2 font-mono text-xs text-ink-meta md:flex">
              <span
                className={`shrink-0 rounded-[var(--radius-control)] border px-1 py-0.5 text-[0.6875rem] font-medium leading-none ${getLevelPillClass(latestLog.level)}`}
              >
                {normalizeLevel(latestLog.level)}
              </span>
              <span className="truncate text-ink-secondary">
                {latestLog.message}
              </span>
            </div>
          )}
        </button>

        <div className="flex shrink-0 items-center gap-1.5">
          {!isOpen && (
            <kbd className="hidden rounded-[var(--radius-control)] border border-hairline bg-canvas px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-muted sm:inline-block">
              Ctrl+`
            </kbd>
          )}

          {/* Sibling controls when open */}
          {isOpen && (
            <>
              <div className="flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5">
                {LEVEL_FILTERS.map((lvl) => (
                  <button
                    key={lvl}
                    type="button"
                    onClick={() => setLevelFilter(lvl)}
                    className={`rounded-[3px] px-1.5 py-0.5 font-mono text-[0.6875rem] font-medium transition-colors ${
                      levelFilter === lvl
                        ? "bg-surface-2 text-ink-primary"
                        : "text-ink-muted hover:text-ink-secondary"
                    }`}
                  >
                    {lvl}
                  </button>
                ))}
              </div>

              <button
                type="button"
                aria-pressed={hideTransportNoise}
                onClick={() => setHideTransportNoise((prev) => !prev)}
                title="Oculta loggers de transporte ruidosos (websockets, cdp_use, httpx, httpcore, urllib3)"
                className={`inline-flex h-6 items-center gap-1 rounded-[var(--radius-control)] border px-2 text-[0.6875rem] font-medium transition-colors ${
                  hideTransportNoise
                    ? "border-accent/40 bg-accent-subtle text-accent"
                    : "border-hairline bg-canvas text-ink-muted hover:text-ink-secondary"
                }`}
              >
                <Filter className="h-3 w-3" />
                <span className="hidden xl:inline">Sem WS/CDP</span>
                {hideTransportNoise && transportNoiseCount > 0 && (
                  <span className="tabular-nums-mono text-[0.625rem] opacity-80">
                    ({transportNoiseCount})
                  </span>
                )}
              </button>

              <div className="relative hidden sm:block">
                <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-ink-muted" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Filtrar logs..."
                  aria-label="Filtrar logs"
                  className="h-6 w-36 rounded-[var(--radius-control)] border border-hairline bg-canvas pl-6 pr-6 font-mono text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none lg:w-40"
                />
                {searchQuery && (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    aria-label="Limpar busca"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </div>

              <button
                type="button"
                aria-pressed={autoScroll}
                onClick={() => {
                  if (!autoScroll) {
                    jumpToLive();
                  } else {
                    setAutoScroll(false);
                  }
                }}
                title={autoScroll ? "Auto-scroll ativado" : "Auto-scroll pausado"}
                className={`inline-flex h-6 items-center gap-1 rounded-[var(--radius-control)] border px-2 text-[0.6875rem] font-medium transition-colors ${
                  autoScroll
                    ? "border-accent/40 bg-accent-subtle text-accent"
                    : "border-hairline bg-canvas text-ink-muted hover:text-ink-secondary"
                }`}
              >
                <ArrowDownToLine className="h-3 w-3" />
                <span className="hidden lg:inline">Auto</span>
              </button>

              <button
                type="button"
                onClick={onClear}
                title="Limpar console"
                className="inline-flex h-6 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 text-[0.6875rem] font-medium text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink-primary"
              >
                <Trash2 className="h-3 w-3" />
                <span className="hidden lg:inline">Limpar</span>
              </button>
            </>
          )}
        </div>
      </div>

      {/* Log stream body */}
      {isOpen && (
        <div className="relative">
          <div
            id="live-log-drawer-body"
            ref={scrollContainerRef}
            onScroll={handleLogScroll}
            style={{ height: `${drawerHeight}px` }}
            className="overflow-y-auto border-t border-hairline bg-canvas px-4 py-2 font-mono text-xs leading-[1.55]"
          >
            {filteredLogs.length === 0 ? (
              <div className="flex h-full items-center justify-center text-xs text-ink-muted">
                {logs.length === 0
                  ? "Nenhum evento de log recebido ainda."
                  : "Nenhum log corresponde aos filtros atuais."}
              </div>
            ) : (
              <div className="divide-y divide-hairline/50">
                {filteredLogs.map((entry) => {
                  const norm = normalizeLevel(entry.level);
                  const extrasKeys = entry.extras
                    ? Object.keys(entry.extras).length
                    : 0;
                  const hasExtras = Boolean(entry.exc_info) || extrasKeys > 0;
                  const isExpanded = expandedIds.has(entry.id);
                  const costUsd = extractEventCostUsd(entry);
                  return (
                    <div
                      key={entry.id}
                      className={`rounded-[var(--radius-control)] px-1.5 py-1 transition-colors hover:bg-surface-1 ${
                        hasExtras ? "cursor-pointer" : ""
                      }`}
                      onClick={
                        hasExtras ? () => toggleExpand(entry.id) : undefined
                      }
                    >
                      <div className="flex items-start gap-2.5">
                        <span className="tabular-nums-mono min-w-[12.5ch] shrink-0 whitespace-nowrap text-xs text-ink-meta">
                          {formatLogTime(entry.ts)}
                        </span>
                        <span
                          className={`mt-0.5 inline-flex min-w-[5rem] shrink-0 justify-center whitespace-nowrap rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none ${getLevelPillClass(norm)}`}
                        >
                          {norm}
                        </span>
                        <span className="max-w-[11rem] shrink-0 truncate text-xs text-ink-meta">
                          {entry.logger}
                        </span>
                        <span className="min-w-0 flex-1 break-words whitespace-pre-wrap text-ink-primary">
                          {entry.message}
                        </span>
                        {costUsd !== null && (
                          <span
                            title={`Custo deste evento: $${costUsd.toFixed(6)} USD`}
                            className="tabular-nums-mono shrink-0 rounded-[var(--radius-control)] border border-status-ok/30 bg-status-ok/10 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-ok-fg"
                          >
                            {formatEventCostUsd(costUsd)}
                          </span>
                        )}
                        {hasExtras && (
                          <span className="shrink-0 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                            {isExpanded
                              ? "ocultar"
                              : entry.exc_info
                                ? "+trace"
                                : `+${extrasKeys} campo${extrasKeys > 1 ? "s" : ""}`}
                          </span>
                        )}
                      </div>
                      {hasExtras && isExpanded && (
                        <div
                          className="mt-2 space-y-2 pl-4"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {entry.extras && extrasKeys > 0 && (
                            <EditorialJsonView data={entry.extras} />
                          )}
                          {entry.exc_info && (
                            <pre className="overflow-x-auto rounded-[var(--radius-control)] border border-status-err/30 bg-status-err/10 p-2.5 text-[0.6875rem] text-status-err-fg">
                              {entry.exc_info}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {!autoScroll && filteredLogs.length > 0 && (
            <button
              type="button"
              onClick={jumpToLive}
              className="panel-elevated absolute bottom-3 right-5 z-10 inline-flex items-center gap-1.5 rounded-full border border-accent/45 bg-surface-2 px-3 py-1 text-xs font-medium text-accent shadow-lg shadow-black/25 transition-colors hover:bg-accent-subtle"
            >
              <ArrowDownToLine className="h-3 w-3" />
              <span>Voltar ao vivo</span>
            </button>
          )}
        </div>
      )}
    </section>
  );
}
