import {
  Briefcase,
  ChevronUp,
  Coins,
  FileText,
  Globe,
  LayoutDashboard,
  Loader2,
  MessageSquareText,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  ScrollText,
  Settings,
  ShieldAlert,
  UserCheck,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ComponentType,
} from "react";
import { createPortal } from "react-dom";
import type { BackendSidecarStatus } from "../lib/types";
import type { WsConnectionState } from "../lib/ws";
import { BrandMark } from "./BrandMark";

export type NavView =
  | "dashboard"
  | "jobs"
  | "hitl"
  | "questions"
  | "sessions"
  | "costs"
  | "master-resumes"
  | "profile"
  | "settings";

interface NavItem {
  id: NavView;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

interface NavGroup {
  id: string;
  label: string;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    id: "operation",
    label: "Operação",
    items: [
      { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
      { id: "jobs", label: "Vagas", icon: Briefcase },
      { id: "hitl", label: "Revisão HITL", icon: ShieldAlert },
      { id: "questions", label: "Perguntas / Q&A", icon: MessageSquareText },
    ],
  },
  {
    id: "candidate",
    label: "Candidato",
    items: [
      { id: "master-resumes", label: "Currículos Master", icon: FileText },
      { id: "profile", label: "Perfil", icon: UserCheck },
    ],
  },
  {
    id: "system",
    label: "Sistema",
    items: [
      { id: "costs", label: "Custos & Créditos", icon: Coins },
      { id: "sessions", label: "Sessões & Logs", icon: ScrollText },
      { id: "settings", label: "Configurações", icon: Settings },
    ],
  },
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
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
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

interface RailTooltipState {
  label: string;
  top: number;
  left: number;
}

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
  collapsed = false,
  onToggleCollapsed,
  onRestartBackend,
  onLaunchChromium,
}: SidebarProps) {
  const [popoverOpen, setPopoverOpen] = useState(false);
  const [tooltip, setTooltip] = useState<RailTooltipState | null>(null);
  const footerRef = useRef<HTMLDivElement | null>(null);

  const wsUi = WS_STATE_UI[wsState];
  const hasConnectionIssue =
    wsState === "disconnected" ||
    wsState === "reconnecting" ||
    (inTauri && sidecarStatus !== null && !sidecarStatus.running);

  const showRailTooltip = useCallback(
    (label: string, el: HTMLElement | null) => {
      if (!collapsed || !el) return;
      const rect = el.getBoundingClientRect();
      setTooltip({
        label,
        top: rect.top + rect.height / 2,
        left: rect.right + 10,
      });
    },
    [collapsed],
  );

  const hideRailTooltip = useCallback(() => {
    setTooltip(null);
  }, []);

  useEffect(() => {
    if (!collapsed) {
      setTooltip(null);
    }
  }, [collapsed]);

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

  function getNavTooltip(item: NavItem): string {
    if (item.id === "hitl" && hitlCount > 0) {
      return `${item.label} · ${hitlCount}`;
    }
    if (item.id === "questions" && pendingQuestionsCount > 0) {
      return `${item.label} · ${pendingQuestionsCount}`;
    }
    if (item.id === "jobs" && totalJobs > 0) {
      return `${item.label} · ${totalJobs}`;
    }
    return item.label;
  }

  const sidecarLabel = `WS · ${inTauri ? "Sidecar" : "API"} :8788`;

  return (
    <aside
      data-collapsed={collapsed ? "true" : "false"}
      className={`surface-grain flex h-full shrink-0 select-none flex-col border-r border-hairline bg-surface-1 transition-[width] duration-150 ease-out ${
        collapsed ? "w-[56px]" : "w-[228px]"
      }`}
    >
      {/* Brand header — clean vector BrandMark without box/border */}
      {collapsed ? (
        <div className="flex min-h-16 flex-col items-center justify-center gap-1 border-b border-hairline px-1.5 py-2">
          <div className="relative inline-flex items-center justify-center text-ink-primary">
            <BrandMark />
            {pipelineRunning && (
              <span
                className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-accent ring-2 ring-surface-1 animate-pulse"
                title="Pipeline em execução"
              />
            )}
          </div>
          {onToggleCollapsed && (
            <button
              type="button"
              onClick={() => {
                hideRailTooltip();
                onToggleCollapsed();
              }}
              onMouseEnter={(e) =>
                showRailTooltip("Expandir barra lateral (Ctrl+B)", e.currentTarget)
              }
              onMouseLeave={hideRailTooltip}
              onFocus={(e) =>
                showRailTooltip("Expandir barra lateral (Ctrl+B)", e.currentTarget)
              }
              onBlur={hideRailTooltip}
              aria-label="Expandir barra lateral"
              title="Expandir barra lateral (Ctrl+B)"
              className="inline-flex h-6 w-7 items-center justify-center rounded-[var(--radius-control)] text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary"
            >
              <PanelLeftOpen className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      ) : (
        <div className="flex min-h-16 items-center justify-between gap-2 border-b border-hairline px-4">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="relative inline-flex shrink-0 items-center justify-center text-ink-primary">
              <BrandMark />
              {pipelineRunning && (
                <span
                  className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-accent ring-2 ring-surface-1 animate-pulse"
                  title="Pipeline em execução"
                />
              )}
            </span>
            <span className="truncate font-sans text-base font-semibold leading-none tracking-[-0.02em] text-ink-primary">
              Jobs AI-gency
            </span>
          </div>

          {onToggleCollapsed && (
            <button
              type="button"
              onClick={onToggleCollapsed}
              aria-label="Recolher barra lateral"
              title="Recolher barra lateral (Ctrl+B)"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-control)] text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary"
            >
              <PanelLeftClose className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}

      {/* Navigation */}
      <nav
        className={`flex-1 overflow-y-auto py-3 ${
          collapsed ? "space-y-1 px-1.5" : "space-y-3.5 px-2.5"
        }`}
        aria-label="Principal"
      >
        {NAV_GROUPS.map((group, groupIdx) => (
          <div
            key={group.id}
            role="group"
            aria-label={group.label}
            className={
              collapsed && groupIdx > 0
                ? "border-t border-hairline pt-1.5"
                : undefined
            }
          >
            {!collapsed && (
              <div className="px-2.5 pb-1 text-[0.6875rem] font-medium uppercase tracking-[0.12em] text-ink-muted">
                {group.label}
              </div>
            )}
            <div className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const isActive = activeView === item.id;
                const railTooltip = getNavTooltip(item);

                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      hideRailTooltip();
                      onSelectView(item.id);
                    }}
                    onMouseEnter={(e) =>
                      showRailTooltip(railTooltip, e.currentTarget)
                    }
                    onMouseLeave={hideRailTooltip}
                    onFocus={(e) =>
                      showRailTooltip(railTooltip, e.currentTarget)
                    }
                    onBlur={hideRailTooltip}
                    aria-label={item.label}
                    aria-current={isActive ? "page" : undefined}
                    title={collapsed ? railTooltip : undefined}
                    className={`group relative flex w-full items-center rounded-[var(--radius-control)] font-medium transition-colors ${
                      collapsed
                        ? "justify-center px-0 py-2.5"
                        : "gap-2.5 px-2.5 py-2 text-left text-[0.8125rem]"
                    } ${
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

                    <Icon
                      className={`h-4 w-4 shrink-0 transition-colors ${
                        collapsed ? "" : "h-3.5 w-3.5"
                      } ${
                        isActive
                          ? "text-accent"
                          : "text-ink-muted group-hover:text-ink-secondary"
                      }`}
                    />

                    <span className={collapsed ? "sr-only" : "flex-1 truncate"}>
                      {item.label}
                    </span>

                    {/* Badges in expanded mode */}
                    {!collapsed && item.id === "hitl" && hitlCount > 0 && (
                      <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-warn-fg">
                        {hitlCount}
                      </span>
                    )}

                    {!collapsed &&
                      item.id === "questions" &&
                      pendingQuestionsCount > 0 && (
                        <span className="tabular-nums-mono inline-flex min-w-5 items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-ink-secondary">
                          {pendingQuestionsCount}
                        </span>
                      )}

                    {!collapsed && item.id === "jobs" && totalJobs > 0 && (
                      <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                        {totalJobs}
                      </span>
                    )}

                    {/* Compact micro-badges in rail mode */}
                    {collapsed && item.id === "hitl" && hitlCount > 0 && (
                      <span
                        aria-hidden="true"
                        className="tabular-nums-mono absolute right-1 top-1 inline-flex min-w-3.5 items-center justify-center rounded-[var(--radius-control)] border border-status-warn/50 bg-surface-1 px-0.5 text-[0.625rem] font-semibold leading-tight text-status-warn-fg"
                      >
                        {hitlCount > 99 ? "99" : hitlCount}
                      </span>
                    )}

                    {collapsed &&
                      item.id === "questions" &&
                      pendingQuestionsCount > 0 && (
                        <span
                          aria-hidden="true"
                          className="tabular-nums-mono absolute right-1 top-1 inline-flex min-w-3.5 items-center justify-center rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-0.5 text-[0.625rem] font-semibold leading-tight text-ink-secondary"
                        >
                          {pendingQuestionsCount > 99
                            ? "99"
                            : pendingQuestionsCount}
                        </span>
                      )}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Footer: discrete Chromium shortcut + consolidated Sidecar/WS status popover */}
      <div
        ref={footerRef}
        className={`relative border-t border-hairline py-2.5 space-y-1.5 ${
          collapsed ? "px-1.5" : "px-2.5"
        }`}
      >
        {onLaunchChromium && (
          <button
            type="button"
            disabled={launchingBrowser}
            onClick={() => {
              hideRailTooltip();
              onLaunchChromium();
            }}
            onMouseEnter={(e) => showRailTooltip("Abrir Chromium", e.currentTarget)}
            onMouseLeave={hideRailTooltip}
            onFocus={(e) => showRailTooltip("Abrir Chromium", e.currentTarget)}
            onBlur={hideRailTooltip}
            aria-label="Abrir Chromium"
            title="Abre o Chromium persistente em uma janela normal"
            className={`flex w-full items-center rounded-[var(--radius-control)] text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-50 ${
              collapsed ? "justify-center px-0 py-2" : "gap-2 px-2.5 py-1.5 text-left"
            }`}
          >
            {launchingBrowser ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
            ) : (
              <Globe className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
            )}
            <span className={collapsed ? "sr-only" : "truncate"}>
              Abrir Chromium
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={() => {
            hideRailTooltip();
            setPopoverOpen((open) => !open);
          }}
          onMouseEnter={(e) =>
            showRailTooltip(`${sidecarLabel} (${wsUi.label})`, e.currentTarget)
          }
          onMouseLeave={hideRailTooltip}
          onFocus={(e) =>
            showRailTooltip(`${sidecarLabel} (${wsUi.label})`, e.currentTarget)
          }
          onBlur={hideRailTooltip}
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          aria-label="Status do backend e WebSocket"
          title={`${sidecarLabel} (${wsUi.label})`}
          className={`flex w-full items-center rounded-[var(--radius-control)] transition-colors ${
            collapsed
              ? "justify-center px-0 py-2"
              : "justify-between gap-2 px-2.5 py-1.5 text-left"
          } ${
            hasConnectionIssue
              ? "border border-status-err/35 bg-status-err/10 text-ink-primary"
              : popoverOpen
                ? "bg-surface-2 text-ink-primary"
                : "text-ink-secondary hover:bg-surface-2 hover:text-ink-primary"
          }`}
        >
          {collapsed ? (
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${wsUi.dotClass}`}
              aria-hidden="true"
            />
          ) : (
            <>
              <span className="flex min-w-0 items-center gap-2">
                <span
                  className={`h-1.5 w-1.5 shrink-0 rounded-full ${wsUi.dotClass}`}
                  aria-hidden="true"
                />
                <span className="tabular-nums-mono truncate text-xs">
                  {sidecarLabel}
                </span>
              </span>
              <ChevronUp
                className={`h-3.5 w-3.5 shrink-0 text-ink-muted transition-transform ${
                  popoverOpen ? "rotate-180" : ""
                }`}
              />
            </>
          )}
        </button>

        {/* Sidecar & WebSocket Popover */}
        {popoverOpen && (
          <div
            role="dialog"
            aria-label="Detalhes do Backend"
            className={`panel-elevated absolute z-40 rounded-[var(--radius-card)] p-3 shadow-xl shadow-black/25 ${
              collapsed
                ? "bottom-2 left-full ml-2 w-56"
                : "bottom-full left-2.5 right-2.5 mb-2"
            }`}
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

      {/* Portal Tooltip for rail mode (avoids overflow-y-auto clipping on nav) */}
      {collapsed &&
        tooltip &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            role="tooltip"
            style={{
              position: "fixed",
              top: tooltip.top,
              left: tooltip.left,
              transform: "translateY(-50%)",
            }}
            className="panel-elevated pointer-events-none z-50 whitespace-nowrap rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium text-ink-primary shadow-lg shadow-black/20"
          >
            {tooltip.label}
          </div>,
          document.body,
        )}
    </aside>
  );
}
