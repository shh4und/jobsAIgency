import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import {
  type FormEvent,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";

export type HitlDecisionVariant = "applied" | "approve" | "discard";

export interface HitlDecisionPopoverProps {
  variant: HitlDecisionVariant;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  disabled: boolean;
  busy: boolean;
  onConfirm: (notes?: string) => Promise<void> | void;
}

const VARIANT_META: Record<
  HitlDecisionVariant,
  {
    triggerLabel: string;
    triggerTitle: string;
    dialogLabel: string;
    heading: string;
    placeholder: string;
    confirmLabel: string;
    positive: boolean;
  }
> = {
  applied: {
    triggerLabel: "Confirmar envio",
    triggerTitle: "Marcar vaga como APPLIED",
    dialogLabel: "Confirmar candidatura",
    heading: "Confirmar envio",
    placeholder: "Nota opcional sobre o envio...",
    confirmLabel: "Confirmar",
    positive: true,
  },
  approve: {
    triggerLabel: "Aprovada",
    triggerTitle: "Aprovar vaga na triagem (mover para TRIAGED_IN)",
    dialogLabel: "Aprovar vaga na triagem",
    heading: "Aprovar vaga na triagem",
    placeholder: "Nota opcional sobre a aprovação...",
    confirmLabel: "Aprovar",
    positive: true,
  },
  discard: {
    triggerLabel: "Descartar",
    triggerTitle: "Mover vaga para TRIAGED_OUT",
    dialogLabel: "Descartar vaga da fila",
    heading: "Descartar vaga",
    placeholder: "Motivo ou nota opcional...",
    confirmLabel: "Confirmar descarte",
    positive: false,
  },
};

export function HitlDecisionPopover({
  variant,
  open,
  onOpenChange,
  disabled,
  busy,
  onConfirm,
}: HitlDecisionPopoverProps) {
  const [notes, setNotes] = useState("");
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const meta = VARIANT_META[variant];
  const isPositive = meta.positive;

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const width = 288;
    const left = Math.max(
      8,
      Math.min(r.right - width, window.innerWidth - width - 8),
    );
    setPos({ left, top: r.bottom + 6 });
  }, [open]);

  useEffect(() => {
    if (!open) {
      setNotes("");
      return;
    }

    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
    });

    function onMouseDown(e: MouseEvent) {
      const target = e.target as Node;
      if (
        triggerRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      onOpenChange(false);
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.stopPropagation();
        onOpenChange(false);
        triggerRef.current?.focus();
      }
    }

    function onResize() {
      onOpenChange(false);
    }

    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open, onOpenChange]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (disabled || busy) return;
    const trimmed = notes.trim() || undefined;
    onOpenChange(false);
    await onConfirm(trimmed);
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => onOpenChange(!open)}
        title={meta.triggerTitle}
        className={
          isPositive
            ? "inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-ok/40 bg-status-ok/14 px-2.5 py-1.5 text-xs font-medium text-status-ok-fg transition-colors hover:bg-status-ok/22 disabled:opacity-50"
            : "inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/30 bg-transparent px-2.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/14 disabled:opacity-50"
        }
      >
        {busy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : isPositive ? (
          <CheckCircle2 className="h-3.5 w-3.5" />
        ) : (
          <XCircle className="h-3.5 w-3.5" />
        )}
        <span>{meta.triggerLabel}</span>
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label={meta.dialogLabel}
            style={{ position: "fixed", left: pos.left, top: pos.top, width: 288 }}
            className="z-[920] rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-3 shadow-xl shadow-black/30"
          >
            <form onSubmit={(e) => void handleSubmit(e)} className="space-y-2.5">
              <div className="flex items-center gap-1.5">
                {isPositive ? (
                  <CheckCircle2 className="h-3.5 w-3.5 text-status-ok" />
                ) : (
                  <XCircle className="h-3.5 w-3.5 text-status-err" />
                )}
                <span className="text-xs font-semibold text-ink-primary">
                  {meta.heading}
                </span>
              </div>

              <input
                ref={inputRef}
                type="text"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder={meta.placeholder}
                aria-label="Nota opcional"
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />

              <div className="flex items-center justify-end gap-1.5">
                <button
                  type="button"
                  onClick={() => onOpenChange(false)}
                  className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={disabled || busy}
                  className={
                    isPositive
                      ? "rounded-[var(--radius-control)] border border-status-ok/50 bg-status-ok/20 px-2.5 py-1 text-xs font-medium text-status-ok-fg transition-colors hover:bg-status-ok/30 disabled:opacity-50"
                      : "rounded-[var(--radius-control)] border border-status-err/45 bg-status-err/18 px-2.5 py-1 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/28 disabled:opacity-50"
                  }
                >
                  {meta.confirmLabel}
                </button>
              </div>
            </form>
          </div>,
          document.body,
        )}
    </>
  );
}
