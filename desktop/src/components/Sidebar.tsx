import {
  Briefcase,
  ChevronUp,
  Coins,
  Globe,
  LayoutDashboard,
  Loader2,
  MessageSquareText,
  RefreshCw,
  ScrollText,
  Settings,
  ShieldAlert,
} from "lucide-react";
import { useEffect, useRef, useState, type ComponentType } from "react";
import type { BackendSidecarStatus } from "../lib/types";
import type { WsConnectionState } from "../lib/ws";

export type NavView =
  | "dashboard"
  | "jobs"
  | "hitl"
  | "questions"
  | "sessions"
  | "costs"
  | "settings";

interface NavItem {
  id: NavView;
  folio: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  { id: "dashboard", folio: "01", label: "Dashboard", icon: LayoutDashboard },
  { id: "jobs", folio: "02", label: "Vagas", icon: Briefcase },
  { id: "hitl", folio: "03", label: "Revisão HITL", icon: ShieldAlert },
  { id: "questions", folio: "04", label: "Perguntas / Q&A", icon: MessageSquareText },
  { id: "sessions", folio: "05", label: "Sessões & Logs", icon: ScrollText },
  { id: "costs", folio: "06", label: "Custos & Créditos", icon: Coins },
  { id: "settings", folio: "07", label: "Configurações", icon: Settings },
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
  launchingBrowser?: boolean;
  onRestartBackend: () => void;
  onLaunchChromium?: () => void;
}

const WS_STATE_UI: Record<
  WsConnectionState,
  { label: string; dotClass: string; textClass: string }
> = {
  connected: {
    label: "Conectado",
    dotClass: "bg-status-ok",
    textClass: "text-status-ok",
  },
  connecting: {
    label: "Conectando...",
    dotClass: "bg-status-warn animate-pulse",
    textClass: "text-status-warn",
  },
  reconnecting: {
    label: "Reconectando...",
    dotClass: "bg-status-warn animate-pulse",
    textClass: "text-status-warn",
  },
  disconnected: {
    label: "Desconectado",
    dotClass: "bg-status-err",
    textClass: "text-status-err",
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
  launchingBrowser = false,
  onRestartBackend,
  onLaunchChromium,
}: SidebarProps) {
  const [popoverOpen, setPopoverOpen] = useState(false);
  const footerRef = useRef<HTMLDivElement | null>(null);

  const wsUi = WS_STATE_UI[wsState];
  const hasConnectionIssue =
    wsState === "disconnected" ||
    wsState === "reconnecting" ||
    (inTauri && sidecarStatus !== null && !sidecarStatus.running);

  useEffect(() => {
    if (!popoverOpen) return;
    function onDocPointer(e: MouseEvent) {
      if (footerRef.current?.contains(e.target as Node)) return;
      setPopoverOpen(false);
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setPopoverOpen(false);
    }
    document.addEventListener("mousedown", onDocPointer);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocPointer);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [popoverOpen]);

  return (
    <aside className="surface-grain flex h-full w-[228px] shrink-0 select-none flex-col border-r border-hairline bg-surface-1">
      {/* Brand header */}
      <div className="flex h-16 items-center gap-3 border-b border-hairline px-4">
        <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-[2px] border border-accent/60 bg-surface-2">
          <span className="font-editorial text-base leading-none tracking-tight text-ink-primary">
            JA<span className="text-accent">.</span>
          </span>
          {pipelineRunning && (
            <span
              className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-accent ring-2 ring-surface-1 animate-pulse"
              title="Pipeline em execução"
            />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <div className="font-editorial truncate text-[1.0625rem] font-normal leading-none tracking-[-0.02em] text-ink-primary">
            Jobs AI-gency
          </div>
          <div className="mt-1.5 border-t border-hairline/80 pt-1">
            <p className="editorial-byline truncate text-xs leading-none">
              Mesa de Operações
            </p>
          </div>
        </div>
      </div>

      {/* Navigation */}
      <nav
        className="flex-1 space-y-0.5 overflow-y-auto px-2.5 py-3.5"
        aria-label="Principal"
      >
        <div className="px-2 pb-1.5 text-[0.6875rem] font-medium uppercase tracking-[0.12em] text-ink-muted">
          Índice
        </div>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeView === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectView(item.id)}
              className={`group relative flex w-full items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-left text-[0.8125rem] font-medium transition-colors ${
                isActive
                  ? "bg-surface-2 text-ink-primary"
                  : "text-ink-secondary hover:bg-surface-2/60 hover:text-ink-primary"
              }`}
            >
              {isActive && (
                <span
                  className="absolute bottom-1.5 left-0 top-1.5 w-[2px] bg-accent"
                  aria-hidden="true"
                />
              )}
              <span
                aria-hidden="true"
                className={`tabular-nums-mono w-4 shrink-0 text-[0.6875rem] ${
                  isActive ? "text-accent" : "text-ink-muted/80"
                }`}
              >
                {item.folio}
              </span>
              <Icon
                className={`h-3.5 w-3.5 shrink-0 transition-colors ${
                  isActive
                    ? "text-accent"
                    : "text-ink-muted group-hover:text-ink-secondary"
                }`}
              />
              <span className="flex-1 truncate">{item.label}</span>

              {item.id === "hitl" && hitlCount > 0 && (
                <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-warn-fg">
                  {hitlCount}
                </span>
              )}

              {item.id === "questions" && pendingQuestionsCount > 0 && (
                <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-ink-secondary">
                  {pendingQuestionsCount}
                </span>
              )}

              {item.id === "jobs" && totalJobs > 0 && (
                <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                  {totalJobs}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Footer: discrete Chromium shortcut + consolidated Sidecar/WS status popover */}
      <div
        ref={footerRef}
        className="relative border-t border-hairline px-2.5 py-2.5 space-y-1.5"
      >
        {onLaunchChromium && (
          <button
            type="button"
            disabled={launchingBrowser}
            onClick={onLaunchChromium}
            title="Abre o Chromium persistente em uma janela normal"
            className="flex w-full items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-1.5 text-left text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-50"
          >
            {launchingBrowser ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
            ) : (
              <Globe className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
            )}
            <span className="truncate">Abrir Chromium</span>
          </button>
        )}

        <button
          type="button"
          onClick={() => setPopoverOpen((open) => !open)}
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          title="Status do backend e WebSocket"
          className={`flex w-full items-center justify-between gap-2 rounded-[var(--radius-control)] px-2.5 py-1.5 text-left transition-colors ${
            hasConnectionIssue
              ? "border border-status-err/35 bg-status-err/10 text-ink-primary"
              : popoverOpen
                ? "bg-surface-2 text-ink-primary"
                : "text-ink-secondary hover:bg-surface-2 hover:text-ink-primary"
          }`}
        >
          <span className="flex min-w-0 items-center gap-2">
            <span
              className={`h-1.5 w-1.5 shrink-0 rounded-full ${wsUi.dotClass}`}
              aria-hidden="true"
            />
            <span className="tabular-nums-mono truncate text-xs">
              WS · {inTauri ? "Sidecar" : "API"} :8788
            </span>
          </span>
          <ChevronUp
            className={`h-3.5 w-3.5 shrink-0 text-ink-muted transition-transform ${
              popoverOpen ? "rotate-180" : ""
            }`}
          />
        </button>

        {/* Sidecar & WebSocket Popover */}
        {popoverOpen && (
          <div
            role="dialog"
            aria-label="Detalhes do Backend"
            className="panel-elevated absolute bottom-full left-2.5 right-2.5 z-40 mb-2 rounded-[var(--radius-card)] p-3 shadow-2xl shadow-black/60"
          >
            <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2">
              <span className="text-xs font-medium uppercase tracking-wider text-ink-secondary">
                Backend Local
              </span>
              <span className={`text-xs font-medium ${wsUi.textClass}`}>
                {wsUi.label}
              </span>
            </div>

            <dl className="mt-2 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <dt className="text-ink-muted">Endpoint</dt>
                <dd className="tabular-nums-mono text-ink-secondary">
                  127.0.0.1:8788
                </dd>
              </div>
              {inTauri && (
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-ink-muted">Sidecar</dt>
                  <dd className="tabular-nums-mono text-ink-secondary">
                    {sidecarStatus === null
                      ? "verificando..."
                      : sidecarStatus.running
                        ? sidecarStatus.managed
                          ? `PID ${sidecarStatus.pid ?? "?"}`
                          : "externo"
                        : "parado"}
                  </dd>
                </div>
              )}
            </dl>

            <button
              type="button"
              disabled={restartingBackend}
              onClick={() => {
                onRestartBackend();
              }}
              className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-3 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:cursor-not-allowed disabled:opacity-60"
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
          </div>
        )}
      </div>
    </aside>
  );
}
