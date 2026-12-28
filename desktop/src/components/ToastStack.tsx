import { AlertTriangle, CheckCircle2, Info, ShieldAlert, X } from "lucide-react";
import {
  dismissToast,
  type ActiveToast,
  type NotificationActionTarget,
} from "../lib/notifications";

export interface ToastStackProps {
  toasts: ActiveToast[];
  onNavigateAction: (action: NotificationActionTarget) => void;
}

export function ToastStack({ toasts, onNavigateAction }: ToastStackProps) {
  if (toasts.length === 0) return null;

  return (
    <div
      aria-label="Notificações ativas"
      className="pointer-events-none absolute bottom-4 right-4 z-30 flex w-full max-w-sm flex-col gap-2"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          role="status"
          className={`panel-elevated pointer-events-auto flex items-start gap-2.5 rounded-[var(--radius-card)] p-3.5 shadow-xl shadow-black/25 ${
            toast.kind === "error"
              ? "border-status-err/45"
              : toast.kind === "warning"
                ? "border-status-warn/45"
                : toast.kind === "success"
                  ? "border-status-ok/45"
                  : "border-hairline-strong"
          }`}
        >
          {toast.kind === "error" ? (
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
          ) : toast.kind === "warning" ? (
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
          ) : toast.kind === "success" ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-status-ok" />
          ) : (
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          )}

          <div className="min-w-0 flex-1 text-xs">
            <div className="font-medium text-ink-primary">{toast.title}</div>
            {toast.body && (
              <p className="mt-0.5 line-clamp-2 text-xs text-ink-secondary">
                {toast.body}
              </p>
            )}
            {toast.action && (
              <button
                type="button"
                onClick={() => {
                  onNavigateAction(toast.action!);
                  dismissToast(toast.id);
                }}
                className="mt-2 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2 py-0.5 text-xs font-medium text-accent transition-colors hover:bg-accent/20"
              >
                {toast.action.label}
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={() => dismissToast(toast.id)}
            aria-label="Fechar notificação"
            className="shrink-0 text-ink-muted hover:text-ink-primary"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
