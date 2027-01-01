import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  RotateCcw,
  SlidersHorizontal,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type {
  HasPdfFilter,
  JobSortBy,
  JobTagFilter,
  SortDir,
} from "../../lib/types";
import { Select } from "../Select";

export interface HitlQueueFiltersPopoverProps {
  includeCvReady: boolean;
  onIncludeCvReadyChange: (next: boolean) => void;
  sortBy: JobSortBy;
  onSortByChange: (next: JobSortBy) => void;
  sortDir: SortDir;
  onToggleSortDir: () => void;
  hasPdfFilter: HasPdfFilter;
  onHasPdfFilterChange: (next: HasPdfFilter) => void;
  tagFilter: JobTagFilter;
  onToggleDuplicateTag: () => void;
  activeFilterCount: number;
  onReset: () => void;
  onOpenChange?: (open: boolean) => void;
}

export function HitlQueueFiltersPopover({
  includeCvReady,
  onIncludeCvReadyChange,
  sortBy,
  onSortByChange,
  sortDir,
  onToggleSortDir,
  hasPdfFilter,
  onHasPdfFilterChange,
  tagFilter,
  onToggleDuplicateTag,
  activeFilterCount,
  onReset,
  onOpenChange,
}: HitlQueueFiltersPopoverProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const setOpenSafe = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const width = 264;
    const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
    setPos({ left, top: r.bottom + 6 });
  }, [open]);

  useEffect(() => {
    if (!open) return;

    function onMouseDown(e: MouseEvent) {
      const target = e.target as Node;
      if (
        triggerRef.current?.contains(target) ||
        panelRef.current?.contains(target)
      ) {
        return;
      }
      // Keep popover open while interacting with portalized Select listboxes
      if (target instanceof Element && target.closest('[role="listbox"]')) {
        return;
      }
      setOpenSafe(false);
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        // Let open Select listbox consume Escape first if present
        if (document.querySelector('[role="listbox"]')) return;
        e.stopPropagation();
        setOpenSafe(false);
        triggerRef.current?.focus();
      }
    }

    function onResize() {
      setOpenSafe(false);
    }

    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label="Filtros e ordenação da fila"
        aria-haspopup="dialog"
        aria-expanded={open}
        title="Filtros e ordenação da fila"
        onClick={() => setOpenSafe(!open)}
        className={`relative inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-1.5 py-1 text-xs transition-colors ${
          open || activeFilterCount > 0
            ? "border-accent/55 bg-accent-subtle text-accent"
            : "border-hairline bg-surface-2 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
        }`}
      >
        <SlidersHorizontal className="h-3.5 w-3.5" />
        {activeFilterCount > 0 && (
          <span className="tabular-nums-mono text-[0.625rem] font-semibold leading-none">
            {activeFilterCount}
          </span>
        )}
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={panelRef}
            role="dialog"
            aria-label="Filtros e ordenação da fila HITL"
            style={{ position: "fixed", left: pos.left, top: pos.top, width: 264 }}
            className="z-[900] space-y-3 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-3 shadow-xl shadow-black/30"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-muted">
                Filtros &amp; Ordenação
              </span>
              {activeFilterCount > 0 && (
                <button
                  type="button"
                  onClick={onReset}
                  className="inline-flex items-center gap-1 text-[0.6875rem] font-medium text-accent hover:underline"
                >
                  <RotateCcw className="h-2.5 w-2.5" />
                  <span>Limpar</span>
                </button>
              )}
            </div>

            <label
              title="Incluir vagas com status CV_READY na fila"
              className="flex cursor-pointer select-none items-center justify-between rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-secondary transition-colors hover:border-hairline-strong"
            >
              <span>Incluir prontos para envio</span>
              <input
                type="checkbox"
                checked={includeCvReady}
                onChange={(e) => onIncludeCvReadyChange(e.target.checked)}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
            </label>

            <div className="space-y-1">
              <span className="block text-[0.6875rem] text-ink-muted">
                Ordenar por
              </span>
              <div className="flex items-center gap-1">
                <Select
                  value={sortBy}
                  onChange={(e) => onSortByChange(e.target.value as JobSortBy)}
                  aria-label="Ordenar fila HITL"
                  className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  <option value="updated_at">Atualização</option>
                  <option value="ats_score">ATS Score</option>
                  <option value="match_score">Match Score</option>
                  <option value="title">Título (A–Z)</option>
                  <option value="source_platform">Plataforma</option>
                  <option value="created_at">Criação</option>
                </Select>
                <button
                  type="button"
                  onClick={onToggleSortDir}
                  aria-label="Alternar direção da ordenação HITL"
                  title={sortDir === "desc" ? "Decrescente" : "Crescente"}
                  className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-1.5 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  {sortDir === "desc" ? (
                    <ArrowDown className="h-3.5 w-3.5" />
                  ) : (
                    <ArrowUp className="h-3.5 w-3.5" />
                  )}
                </button>
              </div>
            </div>

            <div className="space-y-1">
              <span className="block text-[0.6875rem] text-ink-muted">
                Currículo &amp; Duplicatas
              </span>
              <div className="flex items-center gap-1.5">
                <Select
                  value={hasPdfFilter}
                  onChange={(e) =>
                    onHasPdfFilterChange(e.target.value as HasPdfFilter)
                  }
                  aria-label="Filtrar fila HITL por PDF"
                  className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-1 text-xs text-ink-primary focus:border-accent focus:outline-none"
                >
                  <option value="all">PDF: Todos</option>
                  <option value="true">Com PDF</option>
                  <option value="false">Sem PDF</option>
                </Select>
                <button
                  type="button"
                  aria-pressed={tagFilter === "possible_duplicate"}
                  onClick={onToggleDuplicateTag}
                  title="Filtrar apenas possíveis duplicatas"
                  className={`inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border px-2 py-1 text-xs font-medium transition-colors ${
                    tagFilter === "possible_duplicate"
                      ? "border-status-warn/60 bg-status-warn/18 text-status-warn-fg"
                      : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                  }`}
                >
                  <AlertTriangle className="h-3 w-3" />
                  <span>Duplicatas</span>
                </button>
              </div>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
