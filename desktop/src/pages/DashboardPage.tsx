import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Briefcase,
  CheckCircle2,
  Clock,
  FileText,
  Gauge,
  Loader2,
  Mail,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  TerminalSquare,
  Workflow,
} from "lucide-react";
import type { ComponentType } from "react";
import { useState } from "react";
import { JOB_STATUS_META } from "../components/StatusBadge";
import { ApiError } from "../lib/api";
import {
  JOB_STATUSES,
  type JobStatus,
  type PipelineRunRequest,
  type PipelineStatusResponse,
  type PipelineStep,
  type SummaryResponse,
  type TaskRunState,
} from "../lib/types";

interface StepConfig {
  step: PipelineStep;
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
}

const STEP_CONFIGS: StepConfig[] = [
  {
    step: "ingest",
    label: "Ingerir E-mails",
    description: "Lê alertas do Gmail e cadastra vagas novas",
    icon: Mail,
  },
  {
    step: "fetch-jd",
    label: "Coletar JDs",
    description: "Extrai descrição completa das vagas pendentes",
    icon: FileText,
  },
  {
    step: "triage",
    label: "Triagem IA",
    description: "Pontua aderência e filtra requisitos",
    icon: Sparkles,
  },
  {
    step: "build-cv",
    label: "Gerar CVs",
    description: "Adapta e renderiza PDFs no Resume-Matcher",
    icon: Briefcase,
  },
  {
    step: "pipeline",
    label: "Pipeline Completo",
    description: "Executa ingest → fetch-jd → triage → build-cv",
    icon: Workflow,
  },
  {
    step: "apply",
    label: "Aplicar Vagas",
    description: "Preenche formulários via agente de navegador",
    icon: Send,
  },
];

interface NumericLimit {
  key: "max_emails" | "max_jobs" | "concurrency";
  min: number;
  max: number;
  hint: string;
}

const NUMERIC_LIMITS: Record<NumericLimit["key"], NumericLimit> = {
  max_emails: { key: "max_emails", min: 1, max: 500, hint: "E-mails lidos no ingest" },
  max_jobs: { key: "max_jobs", min: 1, max: 500, hint: "Vagas por etapa" },
  concurrency: { key: "concurrency", min: 1, max: 32, hint: "Chamadas LLM paralelas na triagem" },
};

/** Returns an error message when the raw value is outside the allowed range (empty = default, valid). */
function validateNumeric(raw: string, limit: NumericLimit): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (!/^\d+$/.test(trimmed)) return "Use apenas números inteiros.";
  const n = Number.parseInt(trimmed, 10);
  if (n < limit.min || n > limit.max) {
    return `Valor deve estar entre ${limit.min} e ${limit.max}.`;
  }
  return null;
}

function parseOptionalInt(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isFinite(parsed) || parsed <= 0) return null;
  return parsed;
}

function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return value.toFixed(1);
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatTaskStatus(status: TaskRunState["status"]): {
  label: string;
  className: string;
} {
  switch (status) {
    case "running":
      return {
        label: "Em execução",
        className: "border-blue-500/35 bg-blue-500/15 text-blue-300",
      };
    case "completed":
      return {
        label: "Concluído",
        className: "border-emerald-500/35 bg-emerald-500/15 text-emerald-300",
      };
    case "failed":
      return {
        label: "Falhou",
        className: "border-rose-500/35 bg-rose-500/15 text-rose-300",
      };
    case "cancelled":
      return {
        label: "Cancelado",
        className: "border-amber-500/35 bg-amber-500/15 text-amber-300",
      };
  }
}

export interface DashboardPageProps {
  summary: SummaryResponse | null;
  pipeline: PipelineStatusResponse | null;
  loading: boolean;
  onNavigateToJobs: (status?: JobStatus | "ALL") => void;
  onNavigateToHitl: () => void;
  onNavigateToSession: (sessionId: string) => void;
  onRunStep: (request: PipelineRunRequest) => Promise<void>;
  onCancelPipeline: () => Promise<void>;
  onRefresh: () => Promise<void>;
}

export function DashboardPage({
  summary,
  pipeline,
  loading,
  onNavigateToJobs,
  onNavigateToHitl,
  onNavigateToSession,
  onRunStep,
  onCancelPipeline,
  onRefresh,
}: DashboardPageProps) {
  const [maxEmails, setMaxEmails] = useState("");
  const [maxJobs, setMaxJobs] = useState("");
  const [concurrency, setConcurrency] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [retryHitl, setRetryHitl] = useState(false);
  const [retryErrors, setRetryErrors] = useState(false);
  const [headless, setHeadless] = useState(false);

  const [triggeringStep, setTriggeringStep] = useState<PipelineStep | null>(null);
  const [triggerError, setTriggerError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const isRunning = Boolean(pipeline?.running);
  const numericFields: Array<{
    limit: NumericLimit;
    value: string;
    setValue: (v: string) => void;
    error: string | null;
  }> = [
      { limit: NUMERIC_LIMITS.max_emails, value: maxEmails, setValue: setMaxEmails, error: validateNumeric(maxEmails, NUMERIC_LIMITS.max_emails) },
      { limit: NUMERIC_LIMITS.max_jobs, value: maxJobs, setValue: setMaxJobs, error: validateNumeric(maxJobs, NUMERIC_LIMITS.max_jobs) },
      { limit: NUMERIC_LIMITS.concurrency, value: concurrency, setValue: setConcurrency, error: validateNumeric(concurrency, NUMERIC_LIMITS.concurrency) },
    ];
  const hasNumericErrors = numericFields.some((f) => f.error !== null);
  const counts = summary?.counts;
  const totalJobs = summary?.total_jobs ?? 0;
  const appliedToday = summary?.applied_today ?? 0;
  const maxDaily = summary?.max_daily_applications ?? 0;
  const hitlPending = counts?.HITL_PENDING ?? 0;
  const dailyPct =
    maxDaily > 0 ? Math.min(100, Math.round((appliedToday / maxDaily) * 100)) : 0;

  const activeOrLastRun: TaskRunState | null =
    pipeline?.active ?? pipeline?.recent?.[0] ?? null;

  async function handleRefresh() {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  }

  async function handleTrigger(step: PipelineStep) {
    setTriggerError(null);
    if (hasNumericErrors) {
      setTriggerError("Corrija os parâmetros numéricos fora dos limites antes de executar.");
      return;
    }
    setTriggeringStep(step);
    try {
      const request: PipelineRunRequest = {
        step,
        max_emails: parseOptionalInt(maxEmails),
        max_jobs: parseOptionalInt(maxJobs),
        concurrency: parseOptionalInt(concurrency),
        dry_run: dryRun,
        retry_hitl: retryHitl,
        retry_errors: retryErrors,
        headless,
      };
      await onRunStep(request);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Falha ao iniciar etapa.";
      setTriggerError(msg);
    } finally {
      setTriggeringStep(null);
    }
  }

  return (
    <div className="h-full overflow-y-auto p-4 lg:p-5">
      <div className="mx-auto max-w-7xl space-y-5">
        {/* Top KPI cards */}
        <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {/* Total de Vagas */}
          <button
            type="button"
            onClick={() => onNavigateToJobs("ALL")}
            className="panel-surface group flex flex-col justify-between rounded-xl p-4 text-left transition-colors hover:border-border-strong"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Total de Vagas
              </span>
              <Briefcase className="h-4 w-4 text-accent-blue" />
            </div>
            <div className="mt-2.5 flex items-baseline justify-between gap-2">
              <span className="tabular-nums-mono text-2xl font-semibold tracking-tight text-ink">
                {loading && !summary ? "…" : totalJobs}
              </span>
              <span className="inline-flex items-center gap-1 text-[11px] text-ink-muted transition-colors group-hover:text-ink-secondary">
                Ver catálogo
                <ArrowRight className="h-3 w-3" />
              </span>
            </div>
            <div className="mt-2 flex items-center gap-3 text-[11px] text-ink-muted">
              <span>
                CV Pronto:{" "}
                <strong className="tabular-nums-mono text-violet-300">
                  {counts?.CV_READY ?? 0}
                </strong>
              </span>
              <span>
                Aplicadas:{" "}
                <strong className="tabular-nums-mono text-emerald-300">
                  {counts?.APPLIED ?? 0}
                </strong>
              </span>
            </div>
          </button>

          {/* Aplicadas Hoje */}
          <div className="panel-surface flex flex-col justify-between rounded-xl p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Aplicadas Hoje
              </span>
              <CheckCircle2 className="h-4 w-4 text-accent-emerald" />
            </div>
            <div className="mt-2.5 flex items-baseline gap-1.5">
              <span className="tabular-nums-mono text-2xl font-semibold tracking-tight text-ink">
                {loading && !summary ? "…" : appliedToday}
              </span>
              <span className="tabular-nums-mono text-sm text-ink-muted">
                / {maxDaily > 0 ? maxDaily : "—"}
              </span>
              {maxDaily > 0 && (
                <span className="tabular-nums-mono ml-auto text-xs font-medium text-ink-secondary">
                  {dailyPct}%
                </span>
              )}
            </div>
            <div className="mt-2.5">
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-base">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${dailyPct >= 90 ? "bg-accent-amber" : "bg-accent-emerald"
                    }`}
                  style={{ width: `${dailyPct}%` }}
                />
              </div>
              <p className="mt-1 text-[10.5px] text-ink-muted">
                Limite diário de candidaturas configurável no .env
              </p>
            </div>
          </div>

          {/* Pendentes HITL */}
          <button
            type="button"
            onClick={onNavigateToHitl}
            className={`panel-surface group flex flex-col justify-between rounded-xl p-4 text-left transition-colors ${hitlPending > 0
              ? "border-amber-500/35 hover:border-amber-500/60"
              : "hover:border-border-strong"
              }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Pendentes HITL
              </span>
              <ShieldAlert
                className={`h-4 w-4 ${hitlPending > 0 ? "text-accent-amber" : "text-ink-muted"
                  }`}
              />
            </div>
            <div className="mt-2.5 flex items-baseline justify-between gap-2">
              <span
                className={`tabular-nums-mono text-2xl font-semibold tracking-tight ${hitlPending > 0 ? "text-amber-300" : "text-ink"
                  }`}
              >
                {loading && !summary ? "…" : hitlPending}
              </span>
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber-300/90 transition-colors group-hover:text-amber-200">
                Abrir fila
                <ArrowRight className="h-3 w-3" />
              </span>
            </div>
            <p className="mt-2 text-[11px] text-ink-muted">
              {hitlPending > 0
                ? "Vagas aguardando sua revisão manual"
                : "Nenhuma pendência humana no momento"}
            </p>
          </button>

          {/* Média Match & ATS Score */}
          <div className="panel-surface flex flex-col justify-between rounded-xl p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-ink-secondary">
                Média Match &amp; ATS
              </span>
              <Gauge className="h-4 w-4 text-accent-violet" />
            </div>
            <div className="mt-2.5 grid grid-cols-2 gap-3">
              <div>
                <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                  Match Score
                </div>
                <div className="tabular-nums-mono mt-0.5 text-xl font-semibold text-cyan-300">
                  {formatScore(summary?.avg_match_score)}
                </div>
              </div>
              <div className="border-l border-border pl-3">
                <div className="text-[10px] uppercase tracking-wider text-ink-muted">
                  ATS Score
                </div>
                <div className="tabular-nums-mono mt-0.5 text-xl font-semibold text-violet-300">
                  {formatScore(summary?.avg_ats_score)}
                </div>
              </div>
            </div>
            <p className="mt-2 text-[11px] text-ink-muted">
              Pontuação média das vagas triadas e currículos gerados
            </p>
          </div>
        </section>

        {/* Pipeline Funnel Grid */}
        <section className="panel-surface rounded-xl p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-ink">
                Funil do Pipeline
              </h2>
              <p className="text-xs text-ink-muted">
                Clique em qualquer status para abrir o catálogo de vagas pré-filtrado
              </p>
            </div>
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-hover hover:text-ink disabled:opacity-60"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              />
              <span>Atualizar</span>
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-9">
            {JOB_STATUSES.map((status) => {
              const meta = JOB_STATUS_META[status];
              const count = counts?.[status] ?? 0;
              const pct =
                totalJobs > 0 ? Math.round((count / totalJobs) * 100) : 0;

              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => onNavigateToJobs(status)}
                  title={`${meta.label} (${status}): ${meta.description}`}
                  className={`group flex flex-col justify-between rounded-lg border border-border bg-base/70 p-3 text-left transition-all hover:bg-elevated/70 ${meta.tileHoverClass}`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${meta.dotClass}`}
                    />
                    <span className="tabular-nums-mono text-[10px] text-ink-muted">
                      {pct}%
                    </span>
                  </div>
                  <div className="tabular-nums-mono mt-2.5 text-xl font-semibold text-ink">
                    {count}
                  </div>
                  <div className="mt-1 truncate text-[11px] font-medium text-ink-secondary group-hover:text-ink">
                    {meta.shortLabel}
                  </div>
                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-surface">
                    <div
                      className={`h-full rounded-full ${meta.barClass}`}
                      style={{ width: `${count > 0 ? Math.max(pct, 6) : 0}%` }}
                    />
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* Bottom 2-column grid: Disparar Etapas + Última Execução */}
        <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Disparar Etapas */}
          <div className="panel-surface rounded-xl p-4 xl:col-span-7">
            <div className="mb-4 flex items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-ink">
                  Disparar Etapas
                </h2>
                <p className="text-xs text-ink-muted">
                  Configure parâmetros opcionais e execute etapas isoladas ou o pipeline completo
                </p>
              </div>
              {isRunning && (
                <button
                  type="button"
                  onClick={() => void onCancelPipeline()}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1.5 text-xs font-medium text-rose-300 transition-colors hover:bg-rose-500/25"
                >
                  <Square className="h-3 w-3 fill-current" />
                  <span>Cancelar Execução</span>
                </button>
              )}
            </div>

            {/* Numeric inputs */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {numericFields.map(({ limit, value, setValue, error }) => (
                <label key={limit.key} className="block">
                  <span className="mb-1 flex items-baseline justify-between gap-2">
                    <span className="font-mono text-[11px] text-ink-secondary">
                      {limit.key}
                    </span>
                    <span className="tabular-nums-mono text-[10px] text-ink-muted">
                      {limit.min}–{limit.max}
                    </span>
                  </span>
                  <input
                    type="number"
                    inputMode="numeric"
                    min={limit.min}
                    max={limit.max}
                    step={1}
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                    placeholder={`Padrão (.env)`}
                    disabled={isRunning}
                    aria-invalid={error !== null}
                    className={`tabular-nums-mono w-full rounded-lg border bg-base px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:outline-none disabled:opacity-50 ${error
                      ? "border-rose-500/60 focus:border-rose-400"
                      : "border-border focus:border-accent-blue"
                      }`}
                  />
                  <span
                    className={`mt-1 block text-[10.5px] ${error ? "text-rose-300" : "text-ink-muted"
                      }`}
                  >
                    {error ?? `${limit.hint}.`}
                  </span>
                </label>
              ))}
            </div>

            {/* Boolean toggles */}
            <div className="mt-3 flex flex-wrap gap-2">
              {(
                [
                  ["dry_run", dryRun, setDryRun],
                  ["retry_hitl", retryHitl, setRetryHitl],
                  ["retry_errors", retryErrors, setRetryErrors],
                  ["headless", headless, setHeadless],
                ] as const
              ).map(([key, checked, setter]) => (
                <label
                  key={key}
                  className={`inline-flex cursor-pointer select-none items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs transition-colors ${checked
                    ? "border-blue-500/40 bg-blue-500/15 text-blue-200"
                    : "border-border bg-base/80 text-ink-secondary hover:border-border-strong"
                    } ${isRunning ? "pointer-events-none opacity-50" : ""}`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(e) => setter(e.target.checked)}
                    disabled={isRunning}
                    className="h-4 w-4"
                  />
                  <span className="font-mono text-[11px]">{key}</span>
                </label>
              ))}
            </div>

            {triggerError && (
              <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{triggerError}</span>
              </div>
            )}

            {/* Step buttons */}
            <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {STEP_CONFIGS.map((cfg) => {
                const Icon = cfg.icon;
                const busyThis = triggeringStep === cfg.step;
                const disabled = isRunning || triggeringStep !== null;

                return (
                  <button
                    key={cfg.step}
                    type="button"
                    disabled={disabled}
                    onClick={() => void handleTrigger(cfg.step)}
                    className={`flex flex-col items-start rounded-lg border p-3 text-left transition-all disabled:cursor-not-allowed disabled:opacity-50 ${busyThis
                      ? "border-blue-500/45 bg-blue-500/15 text-ink"
                      : "border-border bg-base/80 text-ink hover:border-border-strong hover:bg-elevated/80"
                      }`}
                  >
                    <div className="flex w-full items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        {busyThis ? (
                          <Loader2 className="h-4 w-4 animate-spin text-accent-blue" />
                        ) : (
                          <Icon
                            className={`h-4 w-4 ${"text-accent-cyan"
                              }`}
                          />
                        )}
                        <span className="text-xs font-semibold">
                          {cfg.label}
                        </span>
                      </div>
                      <Play className="h-3 w-3 text-ink-muted" />
                    </div>
                    <span className="mt-1 font-mono text-[10px] text-ink-muted">
                      {cfg.step}
                    </span>
                    <span className="mt-1 text-[11px] leading-snug text-ink-secondary">
                      {cfg.description}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Last Run Report / Recent Executions */}
          <div className="panel-surface flex flex-col rounded-xl p-4 xl:col-span-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-accent-blue" />
                <h2 className="text-sm font-semibold text-ink">
                  Última Execução &amp; Relatório
                </h2>
              </div>
              {activeOrLastRun?.session_id && (
                <button
                  type="button"
                  onClick={() => onNavigateToSession(activeOrLastRun.session_id!)}
                  className="inline-flex items-center gap-1 rounded-md border border-border bg-elevated px-2 py-1 font-mono text-[10.5px] text-ink-secondary transition-colors hover:bg-hover hover:text-ink"
                >
                  <TerminalSquare className="h-3 w-3" />
                  <span>Ver sessão</span>
                </button>
              )}
            </div>

            {!activeOrLastRun ? (
              <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-border bg-base/40 p-6 text-center">
                <Clock className="h-6 w-6 text-ink-muted" />
                <p className="mt-2 text-xs font-medium text-ink-secondary">
                  Nenhuma execução registrada nesta sessão
                </p>
                <p className="mt-1 text-[11px] text-ink-muted">
                  Dispare uma etapa ao lado para acompanhar o relatório em tempo real.
                </p>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="rounded-lg border border-border bg-base/80 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-ink">
                        {activeOrLastRun.step}
                      </span>
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${formatTaskStatus(activeOrLastRun.status).className}`}
                      >
                        {formatTaskStatus(activeOrLastRun.status).label}
                      </span>
                    </div>
                    <span className="tabular-nums-mono text-[10.5px] text-ink-muted">
                      {formatDateTime(activeOrLastRun.started_at)}
                    </span>
                  </div>

                  {activeOrLastRun.finished_at && (
                    <div className="tabular-nums-mono mt-1 text-[10.5px] text-ink-muted">
                      Finalizado: {formatDateTime(activeOrLastRun.finished_at)}
                    </div>
                  )}

                  {activeOrLastRun.error && (
                    <div className="mt-2.5 rounded-md border border-rose-500/35 bg-rose-500/10 p-2.5 font-mono text-[11px] text-rose-300">
                      {activeOrLastRun.error}
                    </div>
                  )}

                  {activeOrLastRun.report &&
                    Object.keys(activeOrLastRun.report).length > 0 && (
                      <div className="mt-2.5">
                        <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
                          Relatório
                        </div>
                        <pre className="max-h-40 overflow-auto rounded-md border border-border bg-surface p-2 font-mono text-[10.5px] leading-relaxed text-ink-secondary">
                          {JSON.stringify(activeOrLastRun.report, null, 2)}
                        </pre>
                      </div>
                    )}
                </div>

                {/* Recent history list */}
                {pipeline && pipeline.recent.length > 1 && (
                  <div>
                    <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
                      Execuções Recentes
                    </div>
                    <div className="space-y-1.5">
                      {pipeline.recent.slice(1, 5).map((run) => {
                        const badge = formatTaskStatus(run.status);
                        return (
                          <div
                            key={run.task_id}
                            className="flex items-center justify-between gap-2 rounded-lg border border-border/80 bg-base/60 px-2.5 py-1.5 text-xs"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <span className="font-mono text-[11px] font-medium text-ink">
                                {run.step}
                              </span>
                              <span
                                className={`rounded border px-1.5 py-0.5 text-[9.5px] font-medium ${badge.className}`}
                              >
                                {badge.label}
                              </span>
                            </div>
                            <div className="flex items-center gap-2">
                              <span className="tabular-nums-mono text-[10px] text-ink-muted">
                                {formatDateTime(run.started_at)}
                              </span>
                              {run.session_id && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    onNavigateToSession(run.session_id!)
                                  }
                                  className="text-[10px] text-accent-blue hover:underline"
                                >
                                  Logs
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
