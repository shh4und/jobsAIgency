import { AlertTriangle, X } from "lucide-react";
import type { PossibleDuplicateRef } from "../lib/types";

export interface DuplicateBadgeProps {
  duplicate: PossibleDuplicateRef;
  onDismiss?: () => void;
  dismissing?: boolean;
  size?: "xs" | "sm";
  className?: string;
}

export function formatDuplicateInfo(dup: PossibleDuplicateRef): {
  label: string;
  tooltip: string;
} {
  const title = dup.title || "Vaga sem título";
  const company = dup.company || "Empresa não informada";
  return {
    label: `Possível duplicata (${dup.status})`,
    tooltip: `Possível duplicata de "${title}" — ${company} (ID: ${dup.id}, status: ${dup.status})`,
  };
}

export function DuplicateBadge({
  duplicate,
  onDismiss,
  dismissing = false,
  size = "xs",
  className = "",
}: DuplicateBadgeProps) {
  const info = formatDuplicateInfo(duplicate);
  const sizeClass =
    size === "sm"
      ? "gap-1 px-2 py-0.5 text-xs"
      : "gap-1 px-1.5 py-0.5 text-[0.6875rem]";
  const iconClass = size === "sm" ? "h-3 w-3 shrink-0" : "h-2.5 w-2.5 shrink-0";

  return (
    <span
      title={info.tooltip}
      className={`group inline-flex items-center rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 font-medium text-status-warn ${sizeClass} ${className}`}
    >
      <AlertTriangle className={iconClass} aria-hidden="true" />
      <span>{info.label}</span>
      {onDismiss && (
        <button
          type="button"
          disabled={dismissing}
          onClick={(e) => {
            e.stopPropagation();
            onDismiss();
          }}
          aria-label="Dispensar alerta de duplicata"
          title="Dispensar alerta de duplicata"
          className="ml-0.5 inline-flex h-3.5 w-3.5 items-center justify-center rounded-sm text-status-warn/80 opacity-0 transition-opacity hover:bg-status-warn/25 hover:text-status-warn focus:opacity-100 focus:outline-none group-hover:opacity-100 group-focus-within:opacity-100 disabled:pointer-events-none disabled:opacity-40"
        >
          <X className="h-2.5 w-2.5" />
        </button>
      )}
    </span>
  );
}
