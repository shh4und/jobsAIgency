import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  ShieldAlert,
} from "lucide-react";
import type { ParsedHitlReason } from "../../lib/hitlParser";

export interface HitlBlockerBannerProps {
  parsedHitl: ParsedHitlReason;
  lastError: string | null;
  expanded: boolean;
  onToggleExpanded: () => void;
}

export function HitlBlockerBanner({
  parsedHitl,
  lastError,
  expanded,
  onToggleExpanded,
}: HitlBlockerBannerProps) {
  const hasReason = Boolean(parsedHitl.summary);
  const hasError = Boolean(lastError);

  if (!hasReason && !hasError) {
    return null;
  }

  const canExpand =
    parsedHitl.isTruncatable ||
    hasError ||
    parsedHitl.summary.length > 72;

  const isErrorOnly = !hasReason && hasError;

  return (
    <div
      className={`shrink-0 border-b border-hairline px-4 py-1.5 text-xs ${
        isErrorOnly
          ? "bg-status-err/10 text-status-err-fg"
          : "bg-status-warn/10 text-status-warn-fg"
      }`}
    >
      <div className="flex items-start gap-2">
        {isErrorOnly ? (
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-err" />
        ) : (
          <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />
        )}

        <div className="min-w-0 flex-1">
          {!expanded ? (
            <div className="flex items-center gap-1.5 overflow-hidden">
              {parsedHitl.chips.length > 0 && (
                <div className="flex shrink-0 items-center gap-1">
                  {parsedHitl.chips.map((chip) => (
                    <span
                      key={chip}
                      className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-canvas/75 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-warn-fg"
                    >
                      {chip}
                    </span>
                  ))}
                </div>
              )}

              {hasReason ? (
                <p className="min-w-0 flex-1 truncate text-xs text-status-warn-fg/95">
                  {parsedHitl.summary}
                </p>
              ) : (
                <p className="min-w-0 flex-1 truncate font-mono text-xs text-status-err-fg">
                  {lastError}
                </p>
              )}

              {hasReason && hasError && (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/15 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-err-fg">
                  <AlertTriangle className="h-2.5 w-2.5" />
                  <span>Erro técnico</span>
                </span>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              {parsedHitl.chips.length > 0 && (
                <div className="flex flex-wrap items-center gap-1">
                  {parsedHitl.chips.map((chip) => (
                    <span
                      key={chip}
                      className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-canvas/75 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-warn-fg"
                    >
                      {chip}
                    </span>
                  ))}
                </div>
              )}

              {hasReason && (
                <p className="whitespace-pre-wrap leading-relaxed text-status-warn-fg">
                  <span className="font-medium">Motivo HITL: </span>
                  <span>{parsedHitl.summary}</span>
                </p>
              )}

              {hasError && (
                <div className="flex items-start gap-1.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-2.5 py-1.5 font-mono text-[0.75rem] text-status-err-fg">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">
                    {lastError}
                  </span>
                </div>
              )}
            </div>
          )}
        </div>

        {canExpand && (
          <button
            type="button"
            onClick={onToggleExpanded}
            className={`inline-flex shrink-0 items-center gap-0.5 rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium transition-colors ${
              isErrorOnly
                ? "border-status-err/35 bg-canvas/60 text-status-err-fg hover:bg-canvas"
                : "border-status-warn/35 bg-canvas/60 text-status-warn-fg hover:bg-canvas"
            }`}
          >
            {expanded ? (
              <>
                <span>Recolher</span>
                <ChevronUp className="h-3 w-3" />
              </>
            ) : (
              <>
                <span>Expandir</span>
                <ChevronDown className="h-3 w-3" />
              </>
            )}
          </button>
        )}
      </div>
    </div>
  );
}
