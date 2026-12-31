import { ChevronDown, Loader2, Save, Tag } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { JobStatus } from "../../lib/types";
import { Select } from "../Select";

export interface StatusSelectOption {
  value: JobStatus;
  label: string;
}

export interface JobsStatusPopoverProps {
  currentStatus: JobStatus;
  statusDraft: JobStatus;
  statusNotes: string;
  statusOptions: ReadonlyArray<StatusSelectOption>;
  updating: boolean;
  onStatusDraftChange: (status: JobStatus) => void;
  onStatusNotesChange: (notes: string) => void;
  onSubmit: () => Promise<boolean>;
  onOpenChange?: (open: boolean) => void;
}

/**
 * Compact popover in the JobsPage inspector header to manually override job status
 * and attach an optional note without consuming vertical body space.
 */
export function JobsStatusPopover({
  currentStatus,
  statusDraft,
  statusNotes,
  statusOptions,
  updating,
  onStatusDraftChange,
  onStatusNotesChange,
  onSubmit,
  onOpenChange,
}: JobsStatusPopoverProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    onOpenChange?.(open);
  }, [open, onOpenChange]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const width = 304;
    const left = Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 230);
    setPos({ left, top: Math.max(8, top) });
  }, [open]);

  useEffect(() => {
    if (!open) return;

    function onDocPointer(e: MouseEvent) {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (
        triggerRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      if (target.closest('[role="listbox"]')) return;
      setOpen(false);
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (document.querySelector('[role="listbox"]')) return;
        e.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener("mousedown", onDocPointer);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocPointer);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const canSave =
    !updating && (statusDraft !== currentStatus || statusNotes.trim().length > 0);

  async function handleSave() {
    const ok = await onSubmit();
    if (ok) {
      setOpen(false);
    }
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label="Alterar status"
        title="Alterar status manualmente ou registrar nota"
        className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs font-medium transition-colors ${
          open
            ? "border-accent/55 bg-accent-subtle text-accent"
            : "border-hairline-strong bg-surface-2 text-ink-secondary hover:bg-surface-3 hover:text-ink-primary"
        }`}
      >
        <Tag className="h-3.5 w-3.5 shrink-0" />
        <span>Status</span>
        <ChevronDown
          className={`h-3 w-3 shrink-0 transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label="Atualizar status da vaga"
            style={{
              position: "fixed",
              left: pos.left,
              top: pos.top,
              width: 304,
            }}
            className="z-[900] space-y-2.5 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-3 shadow-xl shadow-black/30"
          >
            <div className="border-b border-hairline pb-2 text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-muted">
              Atualizar Status
            </div>

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Novo status
              </label>
              <Select
                aria-label="Selecionar novo status"
                value={statusDraft}
                onChange={(e) =>
                  onStatusDraftChange(e.target.value as JobStatus)
                }
                disabled={updating}
                className="w-full rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                {statusOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Nota opcional
              </label>
              <input
                type="text"
                value={statusNotes}
                onChange={(e) => onStatusNotesChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && canSave) {
                    e.preventDefault();
                    void handleSave();
                  }
                }}
                placeholder="Nota opcional (motivo, observação...)"
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
              >
                Cancelar
              </button>
              <button
                type="button"
                disabled={!canSave}
                onClick={() => void handleSave()}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1 text-xs font-medium text-canvas transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
              >
                {updating ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                <span>Salvar</span>
              </button>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
