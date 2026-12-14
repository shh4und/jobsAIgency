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
  className?: string;
}

/** Truncated monospace value that copies itself to the clipboard on click. */
export function CopyableText({ value, label, className = "" }: CopyableTextProps) {
  const [copied, setCopied] = useState(false);

  async function handleClick() {
    if (await copyToClipboard(value)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  }

  return (
    <button
      type="button"
      onClick={() => void handleClick()}
      title={copied ? "Copiado!" : `Clique para copiar: ${value}`}
      className={`group flex w-full min-w-0 items-center gap-2 rounded-md border border-border bg-base px-2.5 py-1.5 text-left font-mono text-[10.5px] text-ink-secondary transition-colors hover:border-accent-blue/60 hover:text-ink ${className}`}
    >
      {label && <span className="shrink-0 text-ink-muted">{label}</span>}
      <span className="min-w-0 flex-1 truncate">{value}</span>
      {copied ? (
        <span className="ml-auto inline-flex shrink-0 items-center gap-1 text-emerald-300">
          <Check className="h-3 w-3" />
          Copiado
        </span>
      ) : (
        <Copy className="ml-auto h-3.5 w-3.5 shrink-0 text-ink-muted transition-colors group-hover:text-accent-blue" />
      )}
    </button>
  );
}
