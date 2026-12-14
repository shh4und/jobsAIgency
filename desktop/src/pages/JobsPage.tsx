import {
  AlertTriangle,
  Building2,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  FileText,
  Filter,
  Globe,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import {
  JOB_STATUS_META,
  PLATFORM_LABELS,
  PlatformBadge,
  StatusBadge,
} from "../components/StatusBadge";
import { ApiError, api, getJobPdfUrl } from "../lib/api";
import { openExternalUrl } from "../lib/tauri";
import {
  JOB_STATUSES,
  SOURCE_PLATFORMS,
  type JobDetail,
  type JobRecord,
  type JobStatus,
  type SourcePlatform,
} from "../lib/types";

const PAGE_SIZE = 50;
const QUICK_STATUS_ACTIONS: JobStatus[] = [
  "APPLIED",
  "CV_READY",
  "HITL_PENDING",
  "TRIAGED_OUT",
];

function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export interface JobsPageProps {
  initialStatus?: JobStatus | "ALL";
  refreshSignal: number;
  onLaunchBrowser: (url: string) => Promise<void>;
  onSummaryChanged: () => void;
}

export function JobsPage({
  initialStatus = "ALL",
  refreshSignal,
  onLaunchBrowser,
  onSummaryChanged,
}: JobsPageProps) {
  const [statusFilter, setStatusFilter] = useState<JobStatus | "ALL">(
    initialStatus,
  );
  const [platformFilter, setPlatformFilter] = useState<SourcePlatform | "all">(
    "all",
  );
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [offset, setOffset] = useState(0);

  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingList, setLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [statusDraft, setStatusDraft] = useState<JobStatus>("NEW");
  const [statusNotes, setStatusNotes] = useState("");
  const [updatingStatus, setUpdatingStatus] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);

  const [showInlinePdf, setShowInlinePdf] = useState(false);
  const [copiedJd, setCopiedJd] = useState(false);

  // Sync external initialStatus navigation (e.g., from Dashboard funnel click)
  useEffect(() => {
    setStatusFilter(initialStatus);
    setOffset(0);
  }, [initialStatus]);

  // Debounce search query
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const fetchList = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingList(true);
      setListError(null);
      try {
        const res = await api.listJobs(
          {
            status: statusFilter,
            platform: platformFilter,
            q: debouncedQuery || undefined,
            limit: PAGE_SIZE,
            offset,
          },
          signal,
        );
        setJobs(res.items);
        setTotal(res.total);
        setSelectedJobId((prev) => {
          if (prev && res.items.some((j) => j.id === prev)) {
            return prev;
          }
          return res.items.length > 0 ? res.items[0].id : null;
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setListError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar lista de vagas.",
        );
      } finally {
        setLoadingList(false);
      }
    },
    [statusFilter, platformFilter, debouncedQuery, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchList(controller.signal);
    return () => controller.abort();
  }, [fetchList, refreshSignal]);

  const fetchDetail = useCallback(
    async (jobId: string, signal?: AbortSignal) => {
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const jobDetail = await api.getJobDetail(jobId, signal);
        setDetail(jobDetail);
        setStatusDraft(jobDetail.status);
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setDetailError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar detalhes da vaga.",
        );
      } finally {
        setLoadingDetail(false);
      }
    },
    [],
  );

  useEffect(() => {
    setShowInlinePdf(false);
    setActionFeedback(null);
    setStatusNotes("");
  }, [selectedJobId]);

  useEffect(() => {
    if (!selectedJobId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    void fetchDetail(selectedJobId, controller.signal);
    return () => controller.abort();
  }, [selectedJobId, fetchDetail, refreshSignal]);

  async function handleStatusUpdate(nextStatus: JobStatus) {
    if (!detail) return;
    setUpdatingStatus(true);
    setActionFeedback(null);
    try {
      const res = await api.updateJobStatus(detail.id, {
        status: nextStatus,
        notes: statusNotes.trim() || undefined,
      });
      if (res.job) {
        setDetail(res.job);
        setStatusDraft(res.job.status);
      }
      setStatusNotes("");
      setActionFeedback({
        kind: "ok",
        text: `Status atualizado para ${JOB_STATUS_META[nextStatus].label}.`,
      });
      onSummaryChanged();
      void fetchList();
    } catch (err) {
      setActionFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível atualizar o status.",
      });
    } finally {
      setUpdatingStatus(false);
    }
  }

  async function handleCopyJd() {
    if (!detail?.raw_jd) return;
    try {
      await navigator.clipboard.writeText(detail.raw_jd);
      setCopiedJd(true);
      setTimeout(() => setCopiedJd(false), 1800);
    } catch {
      // Clipboard may be unavailable
    }
  }

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Filter bar */}
      <div className="shrink-0 space-y-2.5 border-b border-border bg-surface/60 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          {/* Search input */}
          <div className="relative min-w-[220px] flex-1 max-w-md">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Buscar por título, empresa ou URL..."
              className="w-full rounded-lg border border-border bg-base py-1.5 pl-8 pr-7 text-xs text-ink placeholder:text-ink-muted focus:border-accent-blue focus:outline-none"
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput("")}
                aria-label="Limpar busca"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Platform select */}
          <div className="flex items-center gap-1.5">
            <Filter className="h-3.5 w-3.5 text-ink-muted" />
            <select
              value={platformFilter}
              onChange={(e) => {
                setPlatformFilter(e.target.value as SourcePlatform | "all");
                setOffset(0);
              }}
              aria-label="Filtrar por plataforma"
              className="rounded-lg border border-border bg-base px-2.5 py-1.5 text-xs text-ink focus:border-accent-blue focus:outline-none"
            >
              <option value="all">Todas plataformas</option>
              {SOURCE_PLATFORMS.map((p) => (
                <option key={p} value={p}>
                  {PLATFORM_LABELS[p]}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() => void fetchList()}
            disabled={loadingList}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-hover hover:text-ink disabled:opacity-60"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loadingList ? "animate-spin" : ""}`}
            />
            <span>Atualizar</span>
          </button>

          <div className="tabular-nums-mono ml-auto text-xs text-ink-muted">
            {total} {total === 1 ? "vaga" : "vagas"}
          </div>
        </div>

        {/* Status pills */}
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
          <button
            type="button"
            onClick={() => {
              setStatusFilter("ALL");
              setOffset(0);
            }}
            className={`shrink-0 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors ${
              statusFilter === "ALL"
                ? "border-blue-500/45 bg-blue-500/15 text-blue-200"
                : "border-border bg-base/70 text-ink-secondary hover:bg-elevated hover:text-ink"
            }`}
          >
            Todas
          </button>
          {JOB_STATUSES.map((st) => {
            const meta = JOB_STATUS_META[st];
            const active = statusFilter === st;
            return (
              <button
                key={st}
                type="button"
                onClick={() => {
                  setStatusFilter(st);
                  setOffset(0);
                }}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors ${
                  active
                    ? meta.badgeClass
                    : "border-border bg-base/70 text-ink-secondary hover:bg-elevated hover:text-ink"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
                <span>{meta.shortLabel}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Master-detail split */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left master list */}
        <div className="flex w-[360px] shrink-0 flex-col border-r border-border bg-base/40 xl:w-[410px]">
          <div className="flex-1 overflow-y-auto p-2">
            {listError && (
              <div className="m-2 rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-300">
                {listError}
              </div>
            )}

            {loadingList && jobs.length === 0 ? (
              <div className="flex h-40 items-center justify-center gap-2 text-xs text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>Carregando vagas...</span>
              </div>
            ) : jobs.length === 0 ? (
              <div className="flex h-48 flex-col items-center justify-center px-4 text-center">
                <p className="text-xs font-medium text-ink-secondary">
                  Nenhuma vaga encontrada
                </p>
                <p className="mt-1 text-[11px] text-ink-muted">
                  Ajuste os filtros ou execute o pipeline para ingerir novas vagas.
                </p>
              </div>
            ) : (
              <div className="space-y-1.5">
                {jobs.map((job) => {
                  const selected = job.id === selectedJobId;
                  return (
                    <button
                      key={job.id}
                      type="button"
                      onClick={() => setSelectedJobId(job.id)}
                      className={`w-full rounded-lg border p-3 text-left transition-colors ${
                        selected
                          ? "border-blue-500/50 bg-elevated shadow-xs"
                          : "border-border/80 bg-surface/80 hover:border-border-strong hover:bg-elevated/60"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <h3 className="line-clamp-2 text-[13px] font-medium leading-snug text-ink">
                          {job.title || "Vaga sem título"}
                        </h3>
                        <StatusBadge status={job.status} size="xs" />
                      </div>

                      <div className="mt-1.5 flex items-center gap-1.5 text-xs text-ink-secondary">
                        <Building2 className="h-3 w-3 shrink-0 text-ink-muted" />
                        <span className="truncate">
                          {job.company || "Empresa não informada"}
                        </span>
                      </div>

                      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <PlatformBadge platform={job.source_platform} />
                          {job.has_pdf && (
                            <span
                              title="Currículo PDF disponível"
                              className="inline-flex items-center gap-0.5 rounded border border-violet-500/30 bg-violet-500/12 px-1.5 py-0.5 text-[10px] font-medium text-violet-300"
                            >
                              <FileText className="h-2.5 w-2.5" />
                              PDF
                            </span>
                          )}
                        </div>

                        <div className="tabular-nums-mono flex items-center gap-2 text-[10.5px] text-ink-muted">
                          {job.match_score !== null && (
                            <span title="Match Score" className="text-cyan-300">
                              M:{job.match_score}
                            </span>
                          )}
                          {job.ats_score !== null && (
                            <span title="ATS Score" className="text-violet-300">
                              ATS:{job.ats_score}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Pagination footer */}
          {total > PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-border bg-surface px-3 py-2 text-xs text-ink-secondary">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-1 text-[11px] hover:bg-hover disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Anterior
              </button>
              <span className="tabular-nums-mono text-[11px] text-ink-muted">
                {currentPage} / {totalPages}
              </span>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="inline-flex items-center gap-1 rounded border border-border bg-elevated px-2 py-1 text-[11px] hover:bg-hover disabled:opacity-40"
              >
                Próxima
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* Right detail inspector */}
        <div className="min-w-0 flex-1 overflow-y-auto p-4 lg:p-5">
          {!selectedJobId ? (
            <div className="flex h-full items-center justify-center text-xs text-ink-muted">
              Selecione uma vaga na lista para inspecionar os detalhes.
            </div>
          ) : loadingDetail && !detail ? (
            <div className="flex h-full items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Carregando detalhes da vaga...</span>
            </div>
          ) : detailError ? (
            <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-rose-300">
              {detailError}
            </div>
          ) : detail ? (
            <div className="mx-auto max-w-4xl space-y-4">
              {/* Header & External actions */}
              <div className="panel-surface rounded-xl p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-[260px] flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge status={detail.status} size="md" />
                      <PlatformBadge platform={detail.source_platform} />
                      <span className="tabular-nums-mono rounded border border-border bg-base px-1.5 py-0.5 text-[10px] text-ink-muted">
                        ID: {detail.id}
                      </span>
                    </div>
                    <h2 className="mt-2 text-base font-semibold text-ink">
                      {detail.title || "Vaga sem título"}
                    </h2>
                    <p className="mt-0.5 text-sm text-ink-secondary">
                      {detail.company || "Empresa não informada"}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      title="Abre a vaga no Chromium persistente"
                      onClick={() =>
                        void onLaunchBrowser(
                          detail.hitl_url || detail.canonical_url,
                        )
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/35 bg-cyan-500/12 px-2.5 py-1.5 text-xs font-medium text-cyan-200 transition-colors hover:bg-cyan-500/20"
                    >
                      <Globe className="h-3.5 w-3.5" />
                      <span>Abrir Chromium</span>
                    </button>

                    <button
                      type="button"
                      onClick={() =>
                        void openExternalUrl(
                          detail.hitl_url || detail.canonical_url,
                        )
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-ink transition-colors hover:bg-hover"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      <span>Abrir URL</span>
                    </button>

                    {detail.has_pdf && (
                      <>
                        <button
                          type="button"
                          onClick={() => setShowInlinePdf((v) => !v)}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-violet-500/35 bg-violet-500/15 px-2.5 py-1.5 text-xs font-medium text-violet-200 transition-colors hover:bg-violet-500/25"
                        >
                          <FileText className="h-3.5 w-3.5" />
                          <span>
                            {showInlinePdf ? "Ocultar PDF" : "Preview PDF"}
                          </span>
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            void openExternalUrl(getJobPdfUrl(detail.id))
                          }
                          title="Abrir PDF em janela externa"
                          className="inline-flex items-center gap-1 rounded-lg border border-border bg-base px-2 py-1.5 text-xs text-ink-secondary transition-colors hover:bg-hover hover:text-ink"
                        >
                          <ExternalLink className="h-3 w-3" />
                          <span>PDF</span>
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {/* Metadata row */}
                <div className="mt-3 grid grid-cols-2 gap-2.5 border-t border-border pt-3 text-xs sm:grid-cols-4">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                      Match Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 font-semibold text-cyan-300">
                      {detail.match_score !== null ? detail.match_score : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                      ATS Score
                    </div>
                    <div className="tabular-nums-mono mt-0.5 font-semibold text-violet-300">
                      {detail.ats_score !== null ? detail.ats_score : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                      Atualizada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.updated_at)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                      Aplicada em
                    </div>
                    <div className="tabular-nums-mono mt-0.5 text-ink-secondary">
                      {formatDate(detail.applied_at)}
                    </div>
                  </div>
                </div>

                <div className="mt-2 truncate font-mono text-[10.5px] text-ink-muted">
                  {detail.canonical_url}
                </div>
              </div>

              {/* Alerts: HITL reason & Last error */}
              {detail.hitl_reason && (
                <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/40 bg-amber-500/12 p-3.5 text-xs text-amber-200">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <div>
                    <div className="font-semibold text-amber-300">
                      Motivo HITL
                    </div>
                    <p className="mt-0.5 whitespace-pre-wrap text-amber-100/90">
                      {detail.hitl_reason}
                    </p>
                  </div>
                </div>
              )}

              {detail.last_error && (
                <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/12 p-3.5 text-xs text-rose-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-rose-300">
                      Último Erro
                    </div>
                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-rose-200/90">
                      {detail.last_error}
                    </pre>
                  </div>
                </div>
              )}

              {/* Quick status transition panel */}
              <div className="panel-surface rounded-xl p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                    Alterar Status Manualmente
                  </h3>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {QUICK_STATUS_ACTIONS.map((st) => (
                      <button
                        key={st}
                        type="button"
                        disabled={updatingStatus || detail.status === st}
                        onClick={() => void handleStatusUpdate(st)}
                        className={`rounded-md border px-2 py-1 text-[11px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${JOB_STATUS_META[st].badgeClass} hover:brightness-110`}
                      >
                        {JOB_STATUS_META[st].label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <select
                    value={statusDraft}
                    onChange={(e) =>
                      setStatusDraft(e.target.value as JobStatus)
                    }
                    disabled={updatingStatus}
                    className="rounded-lg border border-border bg-base px-2.5 py-1.5 text-xs text-ink focus:border-accent-blue focus:outline-none"
                  >
                    {JOB_STATUSES.map((st) => (
                      <option key={st} value={st}>
                        {JOB_STATUS_META[st].label} ({st})
                      </option>
                    ))}
                  </select>

                  <input
                    type="text"
                    value={statusNotes}
                    onChange={(e) => setStatusNotes(e.target.value)}
                    placeholder="Notas opcionais da alteração..."
                    disabled={updatingStatus}
                    className="min-w-[180px] flex-1 rounded-lg border border-border bg-base px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-muted focus:border-accent-blue focus:outline-none"
                  />

                  <button
                    type="button"
                    disabled={updatingStatus}
                    onClick={() => void handleStatusUpdate(statusDraft)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-accent-blue px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-blue-500 disabled:opacity-50"
                  >
                    {updatingStatus && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    )}
                    <span>Aplicar Status</span>
                  </button>
                </div>

                {actionFeedback && (
                  <p
                    className={`mt-2 text-xs ${
                      actionFeedback.kind === "ok"
                        ? "text-emerald-300"
                        : "text-rose-300"
                    }`}
                  >
                    {actionFeedback.text}
                  </p>
                )}
              </div>

              {/* Inline PDF preview when toggled */}
              {showInlinePdf && detail.has_pdf && (
                <div className="panel-surface overflow-hidden rounded-xl">
                  <div className="flex items-center justify-between border-b border-border px-3.5 py-2">
                    <span className="text-xs font-medium text-ink">
                      Preview do Currículo (PDF)
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        void openExternalUrl(getJobPdfUrl(detail.id))
                      }
                      className="text-xs text-accent-blue hover:underline"
                    >
                      Abrir externamente
                    </button>
                  </div>
                  <iframe
                    src={getJobPdfUrl(detail.id)}
                    title={`Currículo PDF - ${detail.title ?? detail.id}`}
                    className="h-[520px] w-full bg-white"
                  />
                </div>
              )}

              {/* Triage reasoning & Missing requirements */}
              {(detail.triage_reasoning ||
                detail.missing_requirements.length > 0) && (
                <div className="panel-surface space-y-3 rounded-xl p-4">
                  {detail.triage_reasoning && (
                    <div>
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                        Análise da Triagem
                      </h3>
                      <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-ink">
                        {detail.triage_reasoning}
                      </p>
                    </div>
                  )}

                  {detail.missing_requirements.length > 0 && (
                    <div>
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                        Requisitos Ausentes ({detail.missing_requirements.length})
                      </h3>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {detail.missing_requirements.map((req, idx) => (
                          <span
                            key={`${req}-${idx}`}
                            className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-200"
                          >
                            {req}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* ATS Details */}
              {detail.ats_details &&
                Object.keys(detail.ats_details).length > 0 && (
                  <div className="panel-surface rounded-xl p-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                      Detalhes ATS
                    </h3>
                    <pre className="mt-2 max-h-60 overflow-auto rounded-lg border border-border bg-base p-3 font-mono text-[11px] leading-relaxed text-ink-secondary">
                      {JSON.stringify(detail.ats_details, null, 2)}
                    </pre>
                  </div>
                )}

              {/* Full raw_jd */}
              <div className="panel-surface rounded-xl p-4">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                      Descrição da Vaga (JD)
                    </h3>
                    <span className="tabular-nums-mono text-[10.5px] text-ink-muted">
                      {detail.raw_jd_length} caracteres
                    </span>
                  </div>
                  {detail.raw_jd && (
                    <button
                      type="button"
                      onClick={() => void handleCopyJd()}
                      className="inline-flex items-center gap-1 rounded-md border border-border bg-elevated px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:bg-hover hover:text-ink"
                    >
                      {copiedJd ? (
                        <>
                          <Check className="h-3 w-3 text-accent-emerald" />
                          <span>Copiado</span>
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          <span>Copiar JD</span>
                        </>
                      )}
                    </button>
                  )}
                </div>

                {detail.raw_jd ? (
                  <div className="max-h-[480px] overflow-y-auto rounded-lg border border-border bg-base p-3.5 text-xs leading-relaxed whitespace-pre-wrap text-ink">
                    {detail.raw_jd}
                  </div>
                ) : (
                  <div className="rounded-lg border border-dashed border-border bg-base/40 p-4 text-center text-xs text-ink-muted">
                    Descrição da vaga ainda não coletada.
                  </div>
                )}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
