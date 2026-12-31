import { Loader2, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

export interface DeleteQuestionButtonProps {
  disabled?: boolean;
  busy?: boolean;
  onConfirm: () => void;
}

/**
 * Destructive trash button guarded by an editorial confirmation popover.
 * Hard-deletes from SQLite, so it never fires on the first click.
 * Closes on `Esc`, on outside click and on `Cancelar`.
 */
export function DeleteQuestionButton({
  disabled = false,
  busy = false,
  onConfirm,
}: DeleteQuestionButtonProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    cancelRef.current?.focus();

    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    function handlePointer(e: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("keydown", handleKey, true);
    document.addEventListener("mousedown", handlePointer);
    return () => {
      document.removeEventListener("keydown", handleKey, true);
      document.removeEventListener("mousedown", handlePointer);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled || busy}
        onClick={() => setOpen((v) => !v)}
        title="Excluir definitivamente"
        aria-label="Excluir pergunta"
        aria-haspopup="dialog"
        aria-expanded={open}
        className={`inline-flex items-center justify-center rounded-[var(--radius-control)] border p-1.5 transition-colors disabled:opacity-50 ${
          open
            ? "border-status-err/45 bg-status-err/14 text-status-err-fg"
            : "border-transparent text-ink-muted hover:border-status-err/30 hover:bg-status-err/10 hover:text-status-err-fg"
        }`}
      >
        {busy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Trash2 className="h-3.5 w-3.5" />
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-modal="false"
          aria-label="Confirmar exclusão definitiva"
          className="absolute right-0 top-full z-30 mt-1.5 w-64 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 p-3 shadow-lg"
        >
          <p className="text-sm font-semibold text-ink-primary">
            Excluir definitivamente?
          </p>
          <p className="mt-1 text-xs leading-relaxed text-ink-muted">
            Remove a pergunta e a resposta do banco local. Esta ação não pode
            ser desfeita — use “Ignorar” para apenas ocultá-la.
          </p>
          <div className="mt-3 flex justify-end gap-2">
            <button
              ref={cancelRef}
              type="button"
              onClick={() => {
                setOpen(false);
                triggerRef.current?.focus();
              }}
              className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs text-ink-secondary hover:text-ink-primary"
            >
              Cancelar
            </button>
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onConfirm();
              }}
              className="rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/14 px-2.5 py-1 text-xs font-medium text-status-err-fg hover:bg-status-err/24"
            >
              Excluir
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
