import {
  ArrowDownToLine,
  ChevronDown,
  ChevronUp,
  Search,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { WsConnectionState } from "../lib/ws";

export interface LiveLogEntry {
  id: number;
  ts: string;
  level: string;
  logger: string;
  message: string;
  extras?: Record<string, unknown>;
  exc_info?: string;
}

type LogLevelFilter = "ALL" | "INFO" | "WARNING" | "ERROR";

const LEVEL_FILTERS: LogLevelFilter[] = ["ALL", "INFO", "WARNING", "ERROR"];

function normalizeLevel(level: string): string {
  const upper = level.toUpperCase();
  if (upper === "WARN") return "WARNING";
  return upper;
}

function getLevelPillClass(level: string): string {
  const norm = normalizeLevel(level);
  if (norm === "ERROR" || norm === "CRITICAL") {
    return "border-rose-500/35 bg-rose-500/15 text-rose-300";
  }
  if (norm === "WARNING") {
    return "border-amber-500/35 bg-amber-500/15 text-amber-300";
  }
  if (norm === "INFO") {
    return "border-blue-500/30 bg-blue-500/12 text-blue-300";
  }
  return "border-slate-500/30 bg-slate-500/10 text-slate-400";
}

function formatLogTime(ts: string): string {
  if (!ts) return "--:--:--";
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) {
    return ts.slice(11, 19) || ts.slice(0, 12);
  }
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const ms = String(date.getMilliseconds()).padStart(3, "0");
  return `${hh}:${mm}:${ss}.${ms}`;
}

export interface LiveLogDrawerProps {
  logs: LiveLogEntry[];
  isOpen: boolean;
  onToggle: () => void;
  onClear: () => void;
  wsState: WsConnectionState;
}

export function LiveLogDrawer({
  logs,
  isOpen,
  onToggle,
  onClear,
  wsState,
}: LiveLogDrawerProps) {
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  const filteredLogs = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return logs.filter((entry) => {
      const norm = normalizeLevel(entry.level);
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
  }, [logs, levelFilter, searchQuery]);

  const latestLog = logs.length > 0 ? logs[logs.length - 1] : null;

  useEffect(() => {
    if (!isOpen || !autoScroll) return;
    const container = scrollContainerRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, [filteredLogs.length, isOpen, autoScroll]);

  return (
    <section
      aria-label="Logs ao vivo"
      className="flex shrink-0 flex-col border-t border-border bg-surface"
    >
      {/* Header bar */}
      <div
        role="button"
        tabIndex={0}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onToggle();
          }
        }}
        className="flex h-9 cursor-pointer select-none items-center justify-between gap-3 px-3 transition-colors hover:bg-hover/40"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {isOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronUp className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          <Terminal className="h-3.5 w-3.5 shrink-0 text-accent-cyan" />
          <span className="shrink-0 text-xs font-semibold text-ink">
            Console ao Vivo
          </span>

          <span className="tabular-nums-mono shrink-0 rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-ink-secondary">
            {logs.length}
          </span>

          <span
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
              wsState === "connected"
                ? "bg-accent-emerald"
                : wsState === "reconnecting" || wsState === "connecting"
                  ? "bg-accent-amber animate-pulse"
                  : "bg-accent-rose"
            }`}
            title={`WebSocket: ${wsState}`}
          />

          {latestLog && (
            <div className="hidden min-w-0 flex-1 items-center gap-2 overflow-hidden pl-2 font-mono text-[11px] text-ink-muted md:flex">
              <span
                className={`shrink-0 rounded border px-1 py-0.5 text-[9px] font-semibold leading-none ${getLevelPillClass(latestLog.level)}`}
              >
                {normalizeLevel(latestLog.level)}
              </span>
              <span className="truncate text-ink-secondary">
                {latestLog.message}
              </span>
            </div>
          )}
        </div>

        {/* Controls (stop propagation so clicking controls doesn't collapse drawer) */}
        {isOpen && (
          <div
            className="flex shrink-0 items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center rounded-md border border-border bg-base p-0.5">
              {LEVEL_FILTERS.map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  onClick={() => setLevelFilter(lvl)}
                  className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-medium transition-colors ${
                    levelFilter === lvl
                      ? "bg-elevated text-ink"
                      : "text-ink-muted hover:text-ink-secondary"
                  }`}
                >
                  {lvl}
                </button>
              ))}
            </div>

            <div className="relative hidden sm:block">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-ink-muted" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filtrar logs..."
                className="h-6 w-40 rounded-md border border-border bg-base pl-6 pr-6 font-mono text-[11px] text-ink placeholder:text-ink-muted focus:border-accent-blue focus:outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  aria-label="Limpar busca"
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>

            <button
              type="button"
              onClick={() => setAutoScroll((prev) => !prev)}
              title={autoScroll ? "Auto-scroll ativado" : "Auto-scroll pausado"}
              className={`inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[10px] font-medium transition-colors ${
                autoScroll
                  ? "border-blue-500/35 bg-blue-500/15 text-blue-300"
                  : "border-border bg-base text-ink-muted hover:text-ink-secondary"
              }`}
            >
              <ArrowDownToLine className="h-3 w-3" />
              <span className="hidden lg:inline">Auto</span>
            </button>

            <button
              type="button"
              onClick={onClear}
              title="Limpar console"
              className="inline-flex h-6 items-center gap-1 rounded-md border border-border bg-base px-2 text-[10px] font-medium text-ink-secondary transition-colors hover:bg-hover hover:text-ink"
            >
              <Trash2 className="h-3 w-3" />
              <span className="hidden lg:inline">Limpar</span>
            </button>
          </div>
        )}
      </div>

      {/* Log stream body */}
      {isOpen && (
        <div
          ref={scrollContainerRef}
          className="h-52 overflow-y-auto border-t border-border bg-base px-3 py-2 font-mono text-[11.5px] leading-relaxed"
        >
          {filteredLogs.length === 0 ? (
            <div className="flex h-full items-center justify-center text-xs text-ink-muted">
              {logs.length === 0
                ? "Nenhum evento de log recebido ainda."
                : "Nenhum log corresponde aos filtros atuais."}
            </div>
          ) : (
            <div className="space-y-0.5">
              {filteredLogs.map((entry) => {
                const norm = normalizeLevel(entry.level);
                const hasExtras =
                  Boolean(entry.exc_info) ||
                  (entry.extras && Object.keys(entry.extras).length > 0);
                return (
                  <div
                    key={entry.id}
                    className="group rounded px-1.5 py-0.5 hover:bg-surface/80"
                  >
                    <div className="flex items-start gap-2">
                      <span className="tabular-nums-mono shrink-0 text-[10.5px] text-ink-muted">
                        {formatLogTime(entry.ts)}
                      </span>
                      <span
                        className={`mt-0.5 inline-flex w-16 shrink-0 justify-center rounded border px-1 py-0.5 text-[9.5px] font-semibold leading-none ${getLevelPillClass(norm)}`}
                      >
                        {norm}
                      </span>
                      <span className="max-w-36 shrink-0 truncate text-[10.5px] text-cyan-400/80">
                        {entry.logger}
                      </span>
                      <span className="min-w-0 flex-1 break-words whitespace-pre-wrap text-ink">
                        {entry.message}
                      </span>
                    </div>
                    {hasExtras && (
                      <details className="ml-[10.5rem] mt-1 text-[10.5px] text-ink-secondary">
                        <summary className="cursor-pointer text-ink-muted hover:text-ink-secondary">
                          detalhes
                        </summary>
                        {entry.extras && Object.keys(entry.extras).length > 0 && (
                          <pre className="mt-1 overflow-x-auto rounded border border-border bg-surface p-2 text-[10px] text-ink-secondary">
                            {JSON.stringify(entry.extras, null, 2)}
                          </pre>
                        )}
                        {entry.exc_info && (
                          <pre className="mt-1 overflow-x-auto rounded border border-rose-500/30 bg-rose-950/20 p-2 text-[10px] text-rose-300">
                            {entry.exc_info}
                          </pre>
                        )}
                      </details>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
