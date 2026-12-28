import {
  AlertTriangle,
  Bell,
  CheckCheck,
  CheckCircle2,
  ExternalLink,
  Info,
  Settings,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import {
  clearNotificationHistory,
  markAllNotificationsRead,
  markNotificationRead,
  useNotifications,
  type NotificationActionTarget,
  type NotificationKind,
} from "../lib/notifications";

function formatAlertTime(iso: string): string {
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return "";
    const diffMs = Date.now() - dt.getTime();
    const diffMin = Math.floor(diffMs / 60_000);
    if (diffMin < 1) return "agora";
    if (diffMin < 60) return `há ${diffMin} min`;
    const diffHours = Math.floor(diffMin / 60);
    if (diffHours < 24) return `há ${diffHours}h`;
    return dt.toLocaleDateString("pt-BR", {
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function KindIcon({ kind }: { kind: NotificationKind }) {
  if (kind === "error") {
    return <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-err" />;
  }
  if (kind === "warning") {
    return <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />;
  }
  if (kind === "success") {
    return <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok" />;
  }
  return <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />;
}

export interface NotificationCenterProps {
  onNavigateAction?: (action: NotificationActionTarget) => void;
  onOpenSettings?: () => void;
}

export function NotificationCenter({
  onNavigateAction,
  onOpenSettings,
}: NotificationCenterProps) {
  const { history, unreadCount } = useNotifications();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    function handleOutsideClick(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function handleEscape(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handleOutsideClick);
    window.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutsideClick);
      window.removeEventListener("keydown", handleEscape);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-label={
          unreadCount > 0
            ? `Central de alertas (${unreadCount} não lidas)`
            : "Central de alertas"
        }
        aria-expanded={open}
        title="Central de alertas e notificações"
        className={`relative inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-control)] border transition-colors ${
          open
            ? "border-accent/50 bg-accent-subtle text-accent"
            : "border-hairline bg-surface-1 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
        }`}
      >
        <Bell className="h-4 w-4" />
        {unreadCount > 0 && (
          <span
            data-testid="notification-unread-badge"
            className="tabular-nums-mono absolute -right-1 -top-1 flex min-w-[16px] items-center justify-center rounded-full bg-status-err px-1 text-[0.625rem] font-semibold leading-4 text-white shadow"
          >
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Histórico de notificações"
          className="panel-elevated absolute right-0 top-10 z-40 flex max-h-[460px] w-[360px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl"
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-2 border-b border-hairline bg-surface-2/50 px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-ink-primary">
                Central de alertas
              </span>
              {unreadCount > 0 && (
                <span className="tabular-nums-mono rounded-full bg-accent-subtle px-1.5 py-0.5 text-[0.625rem] font-semibold text-accent">
                  {unreadCount} nova(s)
                </span>
              )}
            </div>
            <div className="flex items-center gap-1">
              {unreadCount > 0 && (
                <button
                  type="button"
                  onClick={() => markAllNotificationsRead()}
                  title="Marcar todas como lidas"
                  aria-label="Marcar todas como lidas"
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-1 text-[0.6875rem] text-ink-secondary transition-colors hover:bg-surface-3 hover:text-ink-primary"
                >
                  <CheckCheck className="h-3.5 w-3.5" />
                </button>
              )}
              {history.length > 0 && (
                <button
                  type="button"
                  onClick={() => clearNotificationHistory()}
                  title="Limpar histórico"
                  aria-label="Limpar histórico"
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-1 text-[0.6875rem] text-ink-secondary transition-colors hover:bg-surface-3 hover:text-status-err"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
              {onOpenSettings && (
                <button
                  type="button"
                  onClick={() => {
                    setOpen(false);
                    onOpenSettings();
                  }}
                  title="Preferências de notificações"
                  aria-label="Preferências de notificações"
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-1 text-[0.6875rem] text-ink-secondary transition-colors hover:bg-surface-3 hover:text-ink-primary"
                >
                  <Settings className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* Body */}
          <div className="min-h-0 flex-1 overflow-y-auto divide-y divide-hairline">
            {history.length === 0 ? (
              <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
                <Bell className="h-6 w-6 text-ink-muted" />
                <p className="mt-2 text-xs font-medium text-ink-secondary">
                  Nenhum alerta recente
                </p>
                <p className="mt-1 text-[0.6875rem] text-ink-muted">
                  Eventos de HITL, pipeline, perguntas pendentes e prazos aparecerão aqui.
                </p>
              </div>
            ) : (
              history.map((item) => (
                <div
                  key={item.id}
                  onClick={() => markNotificationRead(item.id)}
                  className={`flex cursor-pointer items-start gap-2.5 px-3.5 py-2.5 transition-colors hover:bg-surface-2/60 ${
                    item.read ? "opacity-80" : "bg-accent-subtle/20"
                  }`}
                >
                  <KindIcon kind={item.kind} />
                  <div className="min-w-0 flex-1 text-xs">
                    <div className="flex items-start justify-between gap-2">
                      <span
                        className={`font-medium leading-snug ${
                          item.read ? "text-ink-secondary" : "text-ink-primary"
                        }`}
                      >
                        {item.title}
                      </span>
                      <span className="tabular-nums-mono shrink-0 text-[0.625rem] text-ink-muted">
                        {formatAlertTime(item.createdAt)}
                      </span>
                    </div>
                    {item.body && (
                      <p className="mt-0.5 line-clamp-2 text-[0.6875rem] text-ink-secondary">
                        {item.body}
                      </p>
                    )}
                    {item.action && onNavigateAction && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          markNotificationRead(item.id);
                          setOpen(false);
                          onNavigateAction(item.action!);
                        }}
                        className="mt-1.5 inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-0.5 text-[0.6875rem] font-medium text-accent transition-colors hover:border-accent/45 hover:bg-accent-subtle"
                      >
                        <span>{item.action.label}</span>
                        <ExternalLink className="h-2.5 w-2.5" />
                      </button>
                    )}
                  </div>
                  {!item.read && (
                    <span
                      aria-label="Não lida"
                      className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                    />
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
