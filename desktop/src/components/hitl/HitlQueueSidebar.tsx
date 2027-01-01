import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  Loader2,
  PanelLeftClose,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { parseHitlReason } from "../../lib/hitlParser";
import type {
  HasPdfFilter,
  JobRecord,
  JobSortBy,
  JobTagFilter,
  SortDir,
} from "../../lib/types";
import { StatusBadge } from "../StatusBadge";
import { HitlQueueFiltersPopover } from "./HitlQueueFiltersPopover";

export interface HitlQueueSidebarProps {
  queue: JobRecord[];
  hitlCount: number;
  selectedJobId: string | null;
  onSelectJob: (jobId: string) => void;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onCollapse: () => void;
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
  onResetFilters: () => void;
  onFiltersOpenChange?: (open: boolean) => void;
}

export function HitlQueueSidebar({
  queue,
  hitlCount,
  selectedJobId,
  onSelectJob,
  loading,
  error,
  onRefresh,
  onCollapse,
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
  onResetFilters,
  onFiltersOpenChange,
}: HitlQueueSidebarProps) {
  return (
    <aside
      aria-label="Fila de Revisão HITL"
      className="flex w-[256px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[272px]"
    >
      {/* Compact single-line queue header */}
      <div className="flex shrink-0 items-center justify-between gap-1.5 border-b border-hairline bg-surface-1 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-status-warn" />
          <span className="truncate text-xs font-medium text-ink-primary">
            Fila
          </span>
          <span
            title={
              includeCvReady
                ? `${hitlCount} HITL · ${queue.length} na fila`
                : `${hitlCount} aguardando revisão HITL`
            }
            className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[0.6875rem] font-medium leading-none text-status-warn-fg"
          >
            {includeCvReady ? queue.length : hitlCount}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <HitlQueueFiltersPopover
            includeCvReady={includeCvReady}
            onIncludeCvReadyChange={onIncludeCvReadyChange}
            sortBy={sortBy}
            onSortByChange={onSortByChange}
            sortDir={sortDir}
            onToggleSortDir={onToggleSortDir}
            hasPdfFilter={hasPdfFilter}
            onHasPdfFilterChange={onHasPdfFilterChange}
            tagFilter={tagFilter}
            onToggleDuplicateTag={onToggleDuplicateTag}
            activeFilterCount={activeFilterCount}
            onReset={onResetFilters}
            onOpenChange={onFiltersOpenChange}
          />
          <button
            type="button"
            disabled={loading}
            onClick={onRefresh}
            aria-label="Atualizar fila"
            title="Atualizar fila"
            className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            />
          </button>
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Recolher fila"
            title="Recolher fila (atalho: [)"
            className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
          >
            <PanelLeftClose className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Queue list */}
      <div className="flex-1 overflow-y-auto">
        {error && (
          <div className="m-2.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-2.5 text-xs text-status-err-fg">
            {error}
          </div>
        )}

        {loading && queue.length === 0 ? (
          <div className="flex h-36 items-center justify-center gap-2 text-xs text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>Carregando fila...</span>
          </div>
        ) : queue.length === 0 ? (
          <div className="flex h-48 flex-col items-center justify-center px-4 text-center">
            <CheckCircle2 className="h-6 w-6 text-status-ok" />
            <p className="mt-2 text-xs font-medium text-ink-primary">
              Fila HITL zerada
            </p>
            <p className="mt-1 text-xs text-ink-muted">
              {includeCvReady
                ? "Nenhuma vaga aguardando revisão ou pronta para envio."
                : "Abra Filtros para incluir vagas prontas para envio."}
            </p>
          </div>
        ) : (
          <div className="divide-y divide-hairline">
            {queue.map((job) => {
              const selected = job.id === selectedJobId;
              const parsed = job.hitl_reason
                ? parseHitlReason(job.hitl_reason)
                : null;
              const primaryBlocker =
                parsed?.chips[0] || parsed?.summary || null;

              return (
                <div
                  key={job.id}
                  role="button"
                  tabIndex={0}
                  aria-current={selected ? "true" : undefined}
                  onClick={() => onSelectJob(job.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectJob(job.id);
                    }
                  }}
                  className={`w-full cursor-pointer border-l-2 px-3 py-2.5 text-left transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent ${
                    selected
                      ? "border-l-accent bg-surface-2"
                      : "border-l-transparent bg-transparent hover:bg-surface-2/50"
                  }`}
                >
                  {/* Line 1: Title + non-HITL status badge when CV_READY is mixed in */}
                  <div className="flex items-start justify-between gap-1.5">
                    <span className="line-clamp-2 text-xs font-medium leading-snug text-ink-primary">
                      {job.title || "Vaga sem título"}
                    </span>
                    {includeCvReady && job.status !== "HITL_PENDING" && (
                      <StatusBadge
                        status={job.status}
                        size="xs"
                        showDot={false}
                      />
                    )}
                  </div>

                  {/* Line 2: Company + compact scores / PDF icon */}
                  <div className="mt-1 flex items-center justify-between gap-2 text-[0.75rem]">
                    <span className="editorial-byline min-w-0 truncate text-xs text-ink-secondary">
                      {job.company || "Empresa não informada"}
                    </span>
                    <div className="tabular-nums-mono flex shrink-0 items-center gap-1.5 text-[0.6875rem] text-ink-muted">
                      {job.has_pdf && (
                        <FileText
                          aria-label="Possui PDF"
                          className="h-3 w-3 text-accent"
                        />
                      )}
                      {job.match_score !== null && (
                        <span className="text-ink-secondary">
                          M{job.match_score}
                        </span>
                      )}
                      {job.ats_score !== null && (
                        <span className="text-ink-secondary">
                          A{job.ats_score}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Line 3 (optional): Primary blocker pill + subtle duplicate indicator */}
                  {(primaryBlocker || job.possible_duplicate_of) && (
                    <div className="mt-1.5 flex items-center gap-1.5">
                      {primaryBlocker && (
                        <span
                          title={job.hitl_reason ?? undefined}
                          className="min-w-0 truncate rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/10 px-1.5 py-0.5 text-[0.6875rem] leading-tight text-status-warn-fg"
                        >
                          {primaryBlocker}
                        </span>
                      )}
                      {job.possible_duplicate_of && (
                        <span
                          title={`Possível duplicata de ${job.possible_duplicate_of.title || job.possible_duplicate_of.id}`}
                          className="inline-flex shrink-0 items-center gap-0.5 rounded-[var(--radius-control)] border border-status-warn/30 bg-canvas px-1 py-0.5 text-[0.625rem] font-medium text-status-warn-fg"
                        >
                          <AlertTriangle className="h-2.5 w-2.5" />
                          <span>Dup</span>
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
