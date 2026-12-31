import type { FxRateResponse } from "../../lib/types";
import { formatUsdBrlAnnotation } from "./fxUtils";

export interface BrlHintProps {
  usd: number | null | undefined;
  fx: FxRateResponse | null;
  includeIof: boolean;
  compact?: boolean;
  className?: string;
}

export function BrlHint({
  usd,
  fx,
  includeIof,
  compact = false,
  className = "",
}: BrlHintProps) {
  const annotation = formatUsdBrlAnnotation(usd, fx, includeIof);
  if (!annotation) {
    return null;
  }

  return (
    <span
      title={annotation.title}
      className={`tabular-nums-mono text-[0.6875rem] text-ink-muted ${className}`.trim()}
    >
      {compact ? annotation.compactText : annotation.text}
    </span>
  );
}
