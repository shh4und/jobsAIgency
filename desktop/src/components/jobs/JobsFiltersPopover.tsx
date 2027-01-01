import { RotateCcw, SlidersHorizontal } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { HasPdfFilter, JobTagFilter } from "../../lib/types";
import { Select } from "../Select";

export interface FilterSelectOption {
  value: string;
  label: string;
}

export interface JobsFiltersPopoverProps {
  platformFilter: string;
  platformOptions: ReadonlyArray<FilterSelectOption>;
  hasPdfFilter: HasPdfFilter;
  tagFilter: JobTagFilter;
  onPlatformChange: (value: string) => void;
  onHasPdfChange: (value: HasPdfFilter) => void;
  onTagChange: (value: JobTagFilter) => void;
  onReset: () => void;
  onOpenChange?: (open: boolean) => void;
}

/**
 * Compact portalized filter popover for JobsPage secondary filters
 * (Platform, PDF presence, Duplicate tag) — matches HitlQueueFiltersPopover pattern.
 */
export function JobsFiltersPopover({
  platformFilter,
  platformOptions,
  hasPdfFilter,
  tagFilter,
  onPlatformChange,
  onHasPdfChange,
  onTagChange,
  onReset,
  onOpenChange,
}: JobsFiltersPopoverProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const activeFilterCount =
    (platformFilter !== "all" ? 1 : 0) +
    (hasPdfFilter !== "all" ? 1 : 0) +
    (tagFilter === "possible_duplicate" ? 1 : 0);

  useEffect(() => {
    onOpenChange?.(open);
  }, [open, onOpenChange]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const width = 280;
    const left = Math.max(8, Math.min(r.right - width, window.innerWidth - width - 8));
    const top = Math.min(r.bottom + 6, window.innerHeight - 280);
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

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={
          activeFilterCount > 0 ? `Filtros (${activeFilterCount})` : "Filtros"
        }
        title="Filtros de plataforma, PDF e duplicatas"
        className={`relative inline-flex h-[30px] items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 text-xs font-medium transition-colors ${
          activeFilterCount > 0 || open
            ? "border-accent/55 bg-accent-subtle text-accent"
            : "border-hairline bg-surface-2 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
        }`}
      >
        <SlidersHorizontal className="h-3.5 w-3.5 shrink-0" />
        <span>Filtros</span>
        {activeFilterCount > 0 && (
          <span className="tabular-nums-mono inline-flex min-w-4 items-center justify-center rounded-full bg-accent px-1 text-[0.625rem] font-semibold leading-tight text-canvas">
            {activeFilterCount}
          </span>
        )}
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={popoverRef}
            role="dialog"
            aria-label="Filtros de vagas"
            style={{
              position: "fixed",
              left: pos.left,
              top: pos.top,
              width: 280,
            }}
            className="z-[900] space-y-3 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-3 shadow-xl shadow-black/30"
          >
            <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2">
              <span className="text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-muted">
                Filtros
              </span>
              {activeFilterCount > 0 && (
                <button
                  type="button"
                  onClick={onReset}
                  className="inline-flex items-center gap-1 text-[0.6875rem] font-medium text-accent hover:underline"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>Limpar</span>
                </button>
              )}
            </div>

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Plataforma
              </label>
              <Select
                aria-label="Filtrar por plataforma"
                value={platformFilter}
                onChange={(e) => onPlatformChange(e.target.value)}
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                {platformOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <label className="block text-[0.6875rem] font-medium text-ink-secondary">
                Currículo PDF
              </label>
              <Select
                aria-label="Filtrar por PDF"
                value={hasPdfFilter}
                onChange={(e) => onHasPdfChange(e.target.value as HasPdfFilter)}
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                <option value="all">PDF: Todos</option>
                <option value="true">Com PDF</option>
                <option value="false">Sem PDF</option>
              </Select>
            </div>

            <div className="flex items-center justify-between gap-2 border-t border-hairline pt-2.5">
              <span className="text-xs text-ink-secondary">
                Somente possíveis duplicatas
              </span>
              <button
                type="button"
                aria-pressed={tagFilter === "possible_duplicate"}
                onClick={() =>
                  onTagChange(
                    tagFilter === "possible_duplicate"
                      ? "all"
                      : "possible_duplicate",
                  )
                }
                className={`rounded-[var(--radius-control)] border px-2 py-1 text-xs font-medium transition-colors ${
                  tagFilter === "possible_duplicate"
                    ? "border-status-warn/55 bg-status-warn/15 text-status-warn-fg"
                    : "border-hairline bg-surface-2 text-ink-secondary hover:text-ink-primary"
                }`}
              >
                Possível duplicata
              </button>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
