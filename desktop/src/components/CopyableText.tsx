import { useState } from "react";
import { Check, Copy } from "lucide-react";

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to legacy fallback
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

interface CopyableTextProps {
  /** Full value copied to the clipboard. */
  value: string;
  /** Optional label shown before the value (e.g. "ID"). */
  label?: string;
  /** Compact inline style without heavy container border. */
  variant?: "field" | "inline";
  className?: string;
}

/** Truncated monospace value that copies itself to the clipboard on click. */
export function CopyableText({
  value,
  label,
  variant = "field",
  className = "",
}: CopyableTextProps) {
  const [copied, setCopied] = useState(false);

  async function handleClick() {
    if (await copyToClipboard(value)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  }

  const baseClass =
    variant === "inline"
      ? "group inline-flex max-w-full min-w-0 items-center gap-1.5 rounded-[var(--radius-control)] px-1.5 py-0.5 text-left font-mono text-[11px] text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink-primary"
      : "group flex w-full min-w-0 items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-left font-mono text-[11px] text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary";

  return (
    <button
      type="button"
      onClick={() => void handleClick()}
      title={copied ? "Copiado!" : `Clique para copiar: ${value}`}
      className={`${baseClass} ${className}`}
    >
      {label && <span className="shrink-0 text-ink-muted">{label}</span>}
      <span className="min-w-0 flex-1 truncate">{value}</span>
      {copied ? (
        <span className="ml-auto inline-flex shrink-0 items-center gap-1 text-status-ok">
          <Check className="h-3 w-3" />
          Copiado
        </span>
      ) : (
        <Copy className="ml-auto h-3.5 w-3.5 shrink-0 text-ink-muted opacity-70 transition-all group-hover:text-accent group-hover:opacity-100" />
      )}
    </button>
  );
}
