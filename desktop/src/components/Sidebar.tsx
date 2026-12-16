import {
  Briefcase,
  LayoutDashboard,
  MessageSquareText,
  RefreshCw,
  ScrollText,
  Settings,
  ShieldAlert,
  Terminal,
} from "lucide-react";
import type { ComponentType } from "react";
import type { BackendSidecarStatus } from "../lib/types";
import type { WsConnectionState } from "../lib/ws";

export type NavView =
  | "dashboard"
  | "jobs"
  | "hitl"
  | "questions"
  | "sessions"
  | "settings";

interface NavItem {
  id: NavView;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "jobs", label: "Vagas", icon: Briefcase },
  { id: "hitl", label: "Revisão HITL", icon: ShieldAlert },
  { id: "questions", label: "Perguntas / Q&A", icon: MessageSquareText },
  { id: "sessions", label: "Sessões & Logs", icon: ScrollText },
  { id: "settings", label: "Configurações", icon: Settings },
];

export interface SidebarProps {
  activeView: NavView;
  onSelectView: (view: NavView) => void;
  hitlCount: number;
  pendingQuestionsCount?: number;
  totalJobs: number;
  wsState: WsConnectionState;
  sidecarStatus: BackendSidecarStatus | null;
  inTauri: boolean;
  restartingBackend: boolean;
  pipelineRunning: boolean;
  onRestartBackend: () => void;
}

const WS_STATE_UI: Record<
  WsConnectionState,
  { label: string; dotClass: string; textClass: string }
> = {
  connected: {
    label: "Conectado",
    dotClass: "bg-accent-emerald",
    textClass: "text-emerald-300",
  },
  connecting: {
    label: "Conectando...",
    dotClass: "bg-accent-amber animate-pulse",
    textClass: "text-amber-300",
  },
  reconnecting: {
    label: "Reconectando...",
    dotClass: "bg-accent-amber animate-pulse",
    textClass: "text-amber-300",
  },
  disconnected: {
    label: "Desconectado",
    dotClass: "bg-accent-rose",
    textClass: "text-rose-300",
  },
};

export function Sidebar({
  activeView,
  onSelectView,
  hitlCount,
  pendingQuestionsCount = 0,
  totalJobs,
  wsState,
  sidecarStatus,
  inTauri,
  restartingBackend,
  pipelineRunning,
  onRestartBackend,
}: SidebarProps) {
  const wsUi = WS_STATE_UI[wsState];
  const showRestartButton =
    wsState === "disconnected" ||
    wsState === "reconnecting" ||
    (inTauri && sidecarStatus !== null && !sidecarStatus.running);

  return (
    <aside className="flex h-full w-[224px] shrink-0 select-none flex-col border-r border-border bg-surface">
      {/* Brand header */}
      <div className="flex h-13 items-center gap-2.5 border-b border-border px-3.5">
        <div className="relative flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-blue-500/30 bg-blue-500/15 text-accent-blue">
          <Terminal className="h-4 w-4" />
          {pipelineRunning && (
            <span
              className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-accent-blue ring-2 ring-surface animate-pulse"
              title="Pipeline em execução"
            />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-sm font-semibold tracking-tight text-ink">
              Jobs AI-gency
            </span>
            <span className="rounded border border-border bg-elevated px-1 py-0.5 font-mono text-[9px] text-ink-muted">
              {inTauri ? "APP" : "WEB"}
            </span>
          </div>
          <p className="truncate text-[10px] text-ink-muted">
            Automação &amp; Revisão
          </p>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-3" aria-label="Principal">
        <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
          Navegação
        </div>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeView === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectView(item.id)}
              className={`group relative flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] font-medium transition-colors ${isActive
                ? "bg-elevated text-ink shadow-xs"
                : "text-ink-secondary hover:bg-hover/70 hover:text-ink"
                }`}
            >
              {isActive && (
                <span
                  className="absolute bottom-1.5 left-0 top-1.5 w-[2.5px] rounded-r-full bg-accent-blue"
                  aria-hidden="true"
                />
              )}
              <Icon
                className={`h-4 w-4 shrink-0 transition-colors ${isActive
                  ? "text-accent-blue"
                  : "text-ink-muted group-hover:text-ink-secondary"
                  }`}
              />
              <span className="flex-1 truncate">{item.label}</span>

              {item.id === "hitl" && hitlCount > 0 && (
                <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-full border border-amber-500/40 bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-amber-300">
                  {hitlCount}
                </span>
              )}

              {item.id === "questions" && pendingQuestionsCount > 0 && (
                <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-full border border-cyan-500/40 bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-cyan-300">
                  {pendingQuestionsCount}
                </span>
              )}

              {item.id === "jobs" && totalJobs > 0 && (
                <span className="tabular-nums-mono text-[10px] text-ink-muted">
                  {totalJobs}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Footer: backend connection + Tauri sidecar */}
      <div className="border-t border-border p-2.5">
        <div className="rounded-lg border border-border bg-base/80 p-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${wsUi.dotClass}`}
                aria-hidden="true"
              />
              <span className={`truncate text-[11px] font-medium ${wsUi.textClass}`}>
                {wsUi.label}
              </span>
            </div>
            <span className="tabular-nums-mono text-[10px] text-ink-muted">
              WS
            </span>
          </div>

          <div className="tabular-nums-mono mt-1 truncate text-[10px] text-ink-muted">
            127.0.0.1:8788
          </div>

          {inTauri && (
            <div className="mt-2 flex items-center justify-between border-t border-border/70 pt-2 text-[10px] text-ink-secondary">
              <span>Sidecar</span>
              <span className="tabular-nums-mono text-ink-muted">
                {sidecarStatus === null
                  ? "verificando..."
                  : sidecarStatus.running
                    ? sidecarStatus.managed
                      ? `PID ${sidecarStatus.pid ?? "?"}`
                      : "externo"
                    : "parado"}
              </span>
            </div>
          )}

          {showRestartButton && (
            <button
              type="button"
              disabled={restartingBackend}
              onClick={onRestartBackend}
              className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-md border border-border-strong bg-elevated px-2 py-1.5 text-[11px] font-medium text-ink transition-colors hover:bg-hover disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw
                className={`h-3 w-3 ${restartingBackend ? "animate-spin" : ""}`}
              />
              <span>
                {restartingBackend
                  ? "Reiniciando..."
                  : inTauri
                    ? "Reiniciar Backend"
                    : "Reconectar Backend"}
              </span>
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
