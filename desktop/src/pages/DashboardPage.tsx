import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Briefcase,
  Check,
  Clock,
  FileText,
  Loader2,
  Mail,
  Play,
  RefreshCw,
  Send,
  SlidersHorizontal,
  Sparkles,
  Square,
  TerminalSquare,
  Workflow,
} from "lucide-react";
import type { ComponentType } from "react";
import { useEffect, useState } from "react";
import { EditorialJsonView } from "../components/EditorialJsonView";
import { Select } from "../components/Select";
import { JOB_STATUS_META } from "../components/StatusBadge";
import { ApiError, api } from "../lib/api";
import type {
  JobStatus,
  PipelineRunRequest,
  PipelineStatusResponse,
  PipelineStep,
  PublicSettings,
  SessionSummary,
  SummaryResponse,
  TaskRunState,
} from "../lib/types";

interface StepConfig {
  step: PipelineStep;
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
  primary?: boolean;
}

const STEP_CONFIGS: StepConfig[] = [
  {
    step: "pipeline",
    label: "Pipeline Completo",
    description: "Executa ingest → fetch-jd → triage → build-cv",
    icon: Workflow,
    primary: true,
  },
  {
    step: "ingest",
    label: "Ingestão",
    description: "Lê alertas do Gmail e cadastra vagas novas",
    icon: Mail,
  },
  {
    step: "fetch-jd",
    label: "Extrair JDs",
    description: "Extrai descrição completa das vagas pendentes",
    icon: FileText,
  },
  {
    step: "triage",
    label: "Triagem",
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
    step: "apply",
    label: "Candidatar",
    description: "Preenche formulários via agente de navegador",
    icon: Send,
  },
];

type HeadlessOption = "default" | "true" | "false";

const STEP_NUMERIC_KEYS: Record<PipelineStep, Array<NumericLimit["key"]>> = {
  pipeline: ["max_emails", "max_jobs", "concurrency"],
  ingest: ["max_emails"],
  "fetch-jd": ["max_jobs"],
  triage: ["max_jobs", "concurrency"],
  "build-cv": ["max_jobs"],
  apply: ["max_jobs"],
};

function parseHeadlessOption(value: HeadlessOption): boolean | null {
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

const ACTIVE_FUNNEL_STATUSES: JobStatus[] = [
  "NEW",
  "JD_FETCHED",
  "TRIAGED_IN",
  "CV_READY",
  "HITL_PENDING",
  "APPLIED",
];

const ARCHIVE_FUNNEL_STATUSES: JobStatus[] = [
  "EXPIRED",
  "TRIAGED_OUT",
  "ERROR",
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

function clampScorePct(value: number | null | undefined): number {
  if (value === null || value === undefined || Number.isNaN(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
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

function formatEpochDateTime(epochSeconds: number): string {
  if (!Number.isFinite(epochSeconds) || epochSeconds <= 0) return "—";
  const d = new Date(epochSeconds * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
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
        className: "border-accent/35 bg-accent-subtle text-accent",
      };
    case "completed":
      return {
        label: "Concluído",
        className: "border-status-ok/35 bg-status-ok/14 text-status-ok-fg",
      };
    case "failed":
      return {
        label: "Falhou",
        className: "border-status-err/35 bg-status-err/14 text-status-err-fg",
      };
    case "cancelled":
      return {
        label: "Cancelado",
        className: "border-status-warn/35 bg-status-warn/14 text-status-warn-fg",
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
  const [selectedStep, setSelectedStep] = useState<PipelineStep>("pipeline");
  const [maxEmails, setMaxEmails] = useState("");
  const [markAsRead, setMarkAsRead] = useState(true);
  const [maxJobs, setMaxJobs] = useState("");
  const [headlessOption, setHeadlessOption] = useState<HeadlessOption>("default");
  const [concurrency, setConcurrency] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [autoSubmit, setAutoSubmit] = useState(false);
  const [retryHitl, setRetryHitl] = useState(false);
  const [retryErrors, setRetryErrors] = useState(false);

  const [triggeringStep, setTriggeringStep] = useState<PipelineStep | null>(null);
  const [triggerError, setTriggerError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [lastPersistedSession, setLastPersistedSession] =
    useState<SessionSummary | null>(null);
  const [envSettings, setEnvSettings] = useState<PublicSettings | null>(null);

  const isRunning = Boolean(pipeline?.running);
  const selectedStepConfig =
    STEP_CONFIGS.find((cfg) => cfg.step === selectedStep) ?? STEP_CONFIGS[0];

  const numericFieldMap: Record<
    NumericLimit["key"],
    {
      limit: NumericLimit;
      value: string;
      setValue: (v: string) => void;
      error: string | null;
    }
  > = {
    max_emails: {
      limit: NUMERIC_LIMITS.max_emails,
      value: maxEmails,
      setValue: setMaxEmails,
      error: validateNumeric(maxEmails, NUMERIC_LIMITS.max_emails),
    },
    max_jobs: {
      limit: NUMERIC_LIMITS.max_jobs,
      value: maxJobs,
      setValue: setMaxJobs,
      error: validateNumeric(maxJobs, NUMERIC_LIMITS.max_jobs),
    },
    concurrency: {
      limit: NUMERIC_LIMITS.concurrency,
      value: concurrency,
      setValue: setConcurrency,
      error: validateNumeric(concurrency, NUMERIC_LIMITS.concurrency),
    },
  };

  const selectedNumericKeys = STEP_NUMERIC_KEYS[selectedStep];
  const hasNumericErrors = selectedNumericKeys.some(
    (key) => numericFieldMap[key].error !== null,
  );

  const counts = summary?.counts;
  const totalJobs = summary?.total_jobs ?? 0;
  const appliedToday = summary?.applied_today ?? 0;
  const maxDaily = summary?.max_daily_applications ?? 0;
  const hitlPending = counts?.HITL_PENDING ?? 0;
  const dailyPct =
    maxDaily > 0 ? Math.min(100, Math.round((appliedToday / maxDaily) * 100)) : 0;

  const activeOrLastRun: TaskRunState | null =
    pipeline?.active ?? pipeline?.recent?.[0] ?? null;

  // Load current .env settings so parameter placeholders show explicit default values
  useEffect(() => {
    const controller = new AbortController();
    Promise.resolve(api.getSettings?.(controller.signal))
      .then((res) => {
        if (!controller.signal.aborted && res) {
          setEnvSettings(res);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  // Fallback to latest persisted session on disk when no run occurred in current session
  useEffect(() => {
    if (activeOrLastRun) return;
    const controller = new AbortController();
    void api
      .listSessions(1, controller.signal)
      .then((res) => {
        setLastPersistedSession(res.items[0] ?? null);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [activeOrLastRun]);

  const activeFlowTotal = ACTIVE_FUNNEL_STATUSES.reduce(
    (acc, st) => acc + (counts?.[st] ?? 0),
    0,
  );

  async function handleRefresh() {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  }

  function buildStepRequest(step: PipelineStep): PipelineRunRequest {
    switch (step) {
      case "ingest":
        return {
          step,
          max_emails: parseOptionalInt(maxEmails),
          mark_as_read: markAsRead,
        };
      case "fetch-jd":
        return {
          step,
          max_jobs: parseOptionalInt(maxJobs),
          headless: parseHeadlessOption(headlessOption),
        };
      case "triage":
        return {
          step,
          max_jobs: parseOptionalInt(maxJobs),
          concurrency: parseOptionalInt(concurrency),
        };
      case "build-cv":
        return {
          step,
          max_jobs: parseOptionalInt(maxJobs),
        };
      case "apply":
        return {
          step,
          max_jobs: parseOptionalInt(maxJobs),
          dry_run: dryRun,
          auto_submit: autoSubmit,
          retry_hitl: retryHitl,
          retry_errors: retryErrors,
        };
      case "pipeline":
        return {
          step,
          max_emails: parseOptionalInt(maxEmails),
          mark_as_read: markAsRead,
          max_jobs: parseOptionalInt(maxJobs),
          headless: parseHeadlessOption(headlessOption),
          concurrency: parseOptionalInt(concurrency),
        };
    }
  }

  async function handleTrigger(step: PipelineStep) {
    setTriggerError(null);
    const stepHasErrors = STEP_NUMERIC_KEYS[step].some(
      (key) => numericFieldMap[key].error !== null,
    );
    if (stepHasErrors) {
      setTriggerError(
        "Corrija os parâmetros numéricos fora dos limites antes de executar.",
      );
      return;
    }
    setTriggeringStep(step);
    try {
      const request = buildStepRequest(step);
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

  function getNumericPlaceholder(key: NumericLimit["key"]): string {
    switch (key) {
      case "max_emails":
        return "Padrão: todos (sem limite)";
      case "max_jobs": {
        if (selectedStep === "apply") {
          const dailyLimit =
            envSettings?.MAX_DAILY_APPLICATIONS ??
            (maxDaily > 0 ? maxDaily : null);
          return dailyLimit
            ? `Padrão: até ${dailyLimit}/dia`
            : "Padrão: todas (cota diária)";
        }
        return "Padrão: todas (sem limite)";
      }
      case "concurrency": {
        const defaultConc = envSettings?.TRIAGE_CONCURRENCY ?? 4;
        return `Padrão: ${defaultConc}`;
      }
    }
  }

  function renderNumericField(key: NumericLimit["key"]) {
    const { limit, value, setValue, error } = numericFieldMap[key];
    return (
      <label key={limit.key} className="block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="font-mono text-xs text-ink-secondary">
            {limit.key}
          </span>
          <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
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
          placeholder={getNumericPlaceholder(key)}
          disabled={isRunning}
          aria-invalid={error !== null}
          className={`tabular-nums-mono w-full rounded-[var(--radius-control)] border bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none disabled:opacity-50 ${
            error
              ? "border-status-err/60 focus:border-status-err"
              : "border-hairline focus:border-accent"
          }`}
        />
        <span
          className={`mt-1 block text-[0.6875rem] ${
            error ? "text-status-err-fg" : "text-ink-muted"
          }`}
        >
          {error ?? `${limit.hint}.`}
        </span>
      </label>
    );
  }

  function renderHeadlessField() {
    const defaultHeadlessLabel = envSettings?.HEADLESS
      ? "Padrão: Headless"
      : "Padrão: Visível";
    return (
      <div className="block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="font-mono text-xs text-ink-secondary">
            headless
          </span>
          <span className="text-[0.6875rem] text-ink-muted">Chromium</span>
        </span>
        <Select
          value={headlessOption}
          onChange={(e) => setHeadlessOption(e.target.value as HeadlessOption)}
          disabled={isRunning}
          aria-label="Modo headless do navegador"
          className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
        >
          <option value="default">{defaultHeadlessLabel}</option>
          <option value="true">Headless (oculto)</option>
          <option value="false">Visível (com janela)</option>
        </Select>
        <span className="mt-1 block text-[0.6875rem] text-ink-muted">
          Modo de exibição do navegador na extração de JDs.
        </span>
      </div>
    );
  }

  function renderMarkAsReadCheckbox() {
    return (
      <label
        className={`inline-flex cursor-pointer select-none items-center gap-2 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs transition-colors ${
          markAsRead
            ? "border-accent/40 bg-accent-subtle text-ink-primary"
            : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong"
        } ${isRunning ? "pointer-events-none opacity-50" : ""}`}
      >
        <input
          type="checkbox"
          checked={markAsRead}
          onChange={(e) => setMarkAsRead(e.target.checked)}
          disabled={isRunning}
          className="h-3.5 w-3.5"
        />
        <span>Marcar e-mails como lidos</span>
      </label>
    );
  }

  const matchPct = clampScorePct(summary?.avg_match_score);
  const atsPct = clampScorePct(summary?.avg_ats_score);

  return (
    <div className="h-full overflow-y-auto px-5 py-6 lg:px-7">
      <div className="mx-auto max-w-6xl space-y-8">
        {/* Editorial KPI Strip — hairline dividers, no heavy cards */}
        <section
          aria-label="Indicadores principais"
          className="grid grid-cols-1 divide-y divide-hairline border-y border-hairline sm:grid-cols-2 sm:divide-y-0 xl:grid-cols-4 xl:divide-x"
        >
          {/* Total de Vagas */}
          <button
            type="button"
            onClick={() => onNavigateToJobs("ALL")}
            className="group flex flex-col justify-between px-4 py-4 text-left transition-colors hover:bg-surface-1/70 sm:border-b sm:border-hairline xl:border-b-0 first:pl-1"
          >
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Total de Vagas
            </span>
            <div className="mt-2 flex items-baseline justify-between gap-2">
              <span className="font-editorial tabular-data text-4xl font-normal tracking-tight text-ink-primary">
                {loading && !summary ? "…" : totalJobs}
              </span>
              <span className="inline-flex items-center gap-1 text-xs text-ink-muted transition-colors group-hover:text-accent">
                Catálogo
                <ArrowRight className="h-3 w-3" />
              </span>
            </div>
            <div className="mt-2.5 flex items-center gap-3 text-xs text-ink-muted">
              <span>
                CV Pronto:{" "}
                <strong className="tabular-nums-mono font-medium text-ink-secondary">
                  {counts?.CV_READY ?? 0}
                </strong>
              </span>
              <span>
                Aplicadas:{" "}
                <strong className="tabular-nums-mono font-medium text-status-ok">
                  {counts?.APPLIED ?? 0}
                </strong>
              </span>
            </div>
          </button>

          {/* Aplicadas Hoje */}
          <div className="flex flex-col justify-between px-4 py-4 sm:border-b sm:border-l sm:border-hairline xl:border-b-0 xl:border-l-0">
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Aplicadas Hoje
            </span>
            <div className="mt-2 flex items-baseline gap-1.5">
              <span className="font-editorial tabular-data text-4xl font-normal tracking-tight text-ink-primary">
                {loading && !summary ? "…" : appliedToday}
              </span>
              <span className="tabular-nums-mono text-sm text-ink-muted">
                / {maxDaily > 0 ? maxDaily : "—"}
              </span>
              {maxDaily > 0 && (
                <span className="tabular-nums-mono ml-auto text-xs text-ink-secondary">
                  {dailyPct}%
                </span>
              )}
            </div>
            <div className="mt-3">
              <div className="h-1 w-full overflow-hidden rounded-full bg-surface-2">
                <div
                  className={`h-full transition-all duration-300 ${
                    dailyPct >= 90 ? "bg-status-warn" : "bg-status-ok"
                  }`}
                  style={{ width: `${dailyPct}%` }}
                />
              </div>
              <p className="mt-1.5 text-xs text-ink-muted">
                Limite diário configurável no .env
              </p>
            </div>
          </div>

          {/* Pendentes HITL */}
          <button
            type="button"
            onClick={onNavigateToHitl}
            className="group flex flex-col justify-between px-4 py-4 text-left transition-colors hover:bg-surface-1/70"
          >
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Pendentes HITL
            </span>
            <div className="mt-2 flex items-baseline justify-between gap-2">
              <span
                className={`font-editorial tabular-data text-4xl font-normal tracking-tight ${
                  hitlPending > 0 ? "text-status-warn" : "text-ink-primary"
                }`}
              >
                {loading && !summary ? "…" : hitlPending}
              </span>
              <span
                className={`inline-flex items-center gap-1 text-xs transition-colors ${
                  hitlPending > 0
                    ? "text-status-warn group-hover:text-ink-primary"
                    : "text-ink-muted group-hover:text-ink-secondary"
                }`}
              >
                Abrir fila
                <ArrowRight className="h-3 w-3" />
              </span>
            </div>
            <p className="mt-2.5 text-xs text-ink-muted">
              {hitlPending > 0
                ? "Vagas aguardando revisão manual"
                : "Nenhuma pendência humana no momento"}
            </p>
          </button>

          {/* Média Match & ATS */}
          <div className="flex flex-col justify-between px-4 py-4 sm:border-l sm:border-hairline xl:border-l-0">
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Média Match &amp; ATS
            </span>
            <div className="mt-2 space-y-2.5">
              <div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-xs text-ink-muted">Match</span>
                  <span className="tabular-nums-mono text-sm font-medium text-ink-primary">
                    {formatScore(summary?.avg_match_score)}
                    <span className="text-xs font-normal text-ink-muted">
                      {" "}
                      / 100
                    </span>
                  </span>
                </div>
                <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-surface-2">
                  <div
                    className="h-full bg-accent transition-all duration-300"
                    style={{ width: `${matchPct}%` }}
                  />
                </div>
              </div>

              <div>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-xs text-ink-muted">ATS</span>
                  <span className="tabular-nums-mono text-sm font-medium text-ink-primary">
                    {formatScore(summary?.avg_ats_score)}
                    <span className="text-xs font-normal text-ink-muted">
                      {" "}
                      / 100
                    </span>
                  </span>
                </div>
                <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-surface-2">
                  <div
                    className="h-full bg-status-ok transition-all duration-300"
                    style={{ width: `${atsPct}%` }}
                  />
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Pipeline Funnel — split into Active Flow + Archive/Exceptions */}
        <section className="editorial-rule space-y-4 border-b border-hairline pb-7">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Funil do Pipeline
                </h2>
                <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-xs text-ink-secondary">
                  {activeFlowTotal} ativas de {totalJobs}
                </span>
              </div>
              <p className="editorial-byline mt-0.5 text-xs">
                Fluxo progressivo ativo à esquerda e estados terminais à direita. Clique para filtrar em Vagas.
              </p>
            </div>
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              />
              <span>Atualizar</span>
            </button>
          </div>

          {/* Segmented 4px editorial proportional strip for active flow */}
          <div
            className="flex h-1 w-full overflow-hidden rounded-none bg-surface-2"
            aria-label="Distribuição do fluxo ativo"
          >
            {ACTIVE_FUNNEL_STATUSES.map((status) => {
              const count = counts?.[status] ?? 0;
              if (count <= 0 || activeFlowTotal <= 0) return null;
              const widthPct = (count / activeFlowTotal) * 100;
              const meta = JOB_STATUS_META[status];
              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => onNavigateToJobs(status)}
                  title={`${meta.label}: ${count} (${Math.round(widthPct)}% do fluxo ativo)`}
                  className={`h-full opacity-80 transition-opacity hover:opacity-100 ${meta.barClass}`}
                  style={{ width: `${Math.max(widthPct, 1.5)}%` }}
                />
              );
            })}
          </div>

          {/* Pass-through conversion trail: Aprovada -> CV Pronto -> HITL -> Aplicada */}
          {(() => {
            const triagedIn = counts?.TRIAGED_IN ?? 0;
            const cvReady = counts?.CV_READY ?? 0;
            const hitl = counts?.HITL_PENDING ?? 0;
            const applied = counts?.APPLIED ?? 0;
            const approvedPool = triagedIn + cvReady + hitl + applied;
            const cvPool = cvReady + hitl + applied;
            const cvPassPct =
              approvedPool > 0 ? Math.round((cvPool / approvedPool) * 100) : 0;
            const hitlSharePct =
              cvPool > 0 ? Math.round((hitl / cvPool) * 100) : 0;
            const appliedPassPct =
              cvPool > 0 ? Math.round((applied / cvPool) * 100) : 0;

            return (
              <div
                aria-label="Taxas de passagem do funil"
                className="flex flex-wrap items-center gap-x-2 gap-y-1 border-y border-hairline/70 bg-surface-1/50 px-3 py-2 text-xs text-ink-secondary"
              >
                <span className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  Passagem
                </span>
                <span className="tabular-nums-mono text-ink-primary">
                  Aprovada{" "}
                  <span className="text-ink-muted">({approvedPool})</span>
                </span>
                <ArrowRight className="h-3 w-3 shrink-0 text-ink-muted" />
                <span
                  title="Percentual de vagas aprovadas que chegaram a CV Pronto ou adiante"
                  className="tabular-nums-mono text-ink-primary"
                >
                  CV Pronto{" "}
                  <span className="text-accent">{cvPassPct}%</span>
                </span>
                <ArrowRight className="h-3 w-3 shrink-0 text-ink-muted" />
                <span
                  title="Parcela de vagas com CV gerado atualmente em Revisão HITL"
                  className="tabular-nums-mono text-ink-primary"
                >
                  HITL{" "}
                  <span className="text-status-warn">{hitlSharePct}%</span>
                </span>
                <ArrowRight className="h-3 w-3 shrink-0 text-ink-muted" />
                <span
                  title="Percentual de vagas com CV gerado já marcadas como Aplicada"
                  className="tabular-nums-mono text-ink-primary"
                >
                  Aplicada{" "}
                  <span className="text-status-ok">{appliedPassPct}%</span>
                </span>
              </div>
            );
          })()}

          {/* Zone 1: Active Flow + Zone 2: Archive/Exceptions */}
          <div className="flex flex-col gap-4 xl:flex-row xl:items-end xl:justify-between">
            <div className="grid min-w-0 flex-1 grid-cols-2 gap-x-3 gap-y-3 sm:grid-cols-3 xl:grid-cols-6">
              {ACTIVE_FUNNEL_STATUSES.map((status) => {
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
                    className="group flex min-w-0 flex-col items-start overflow-hidden rounded-[var(--radius-control)] px-2 py-1.5 text-left transition-colors hover:bg-surface-1"
                  >
                    <div className="flex w-full min-w-0 items-center gap-1.5">
                      <span
                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                      />
                      <span className="truncate text-xs font-medium text-ink-secondary group-hover:text-ink-primary">
                        {meta.shortLabel}
                      </span>
                    </div>
                    <div className="mt-1 flex items-baseline gap-1.5">
                      <span className="tabular-nums-mono text-xl font-medium text-ink-primary">
                        {count}
                      </span>
                      <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                        {pct}%
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Archive / Exceptions compact links */}
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-hairline pt-3 xl:border-l xl:border-t-0 xl:pl-5 xl:pt-0">
              <span className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                Arquivo
              </span>
              {ARCHIVE_FUNNEL_STATUSES.map((status) => {
                const meta = JOB_STATUS_META[status];
                const count = counts?.[status] ?? 0;
                return (
                  <button
                    key={status}
                    type="button"
                    onClick={() => onNavigateToJobs(status)}
                    title={`${meta.label} (${status}): ${meta.description}`}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                  >
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                    />
                    <span>{meta.shortLabel}</span>
                    <span className="tabular-nums-mono text-xs text-ink-muted">
                      ({count})
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </section>

        {/* Bottom 2-column grid: Disparar Etapas + Última Execução */}
        <section className="grid grid-cols-1 gap-8 xl:grid-cols-12">
          {/* Disparar Etapas */}
          <div className="editorial-rule-accent space-y-4 xl:col-span-7">
            <div className="flex flex-wrap items-start justify-between gap-3 sm:flex-nowrap">
              <div className="min-w-0 flex-1">
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Disparar Etapas
                </h2>
                <p className="editorial-byline mt-0.5 text-xs">
                  Selecione uma etapa, ajuste seus parâmetros e execute acima da dobra
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {isRunning ? (
                  <button
                    type="button"
                    onClick={() => void onCancelPipeline()}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-2.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/25"
                  >
                    <Square className="h-3 w-3 fill-current" />
                    <span>Cancelar Execução</span>
                  </button>
                ) : null}
                <button
                  type="button"
                  disabled={
                    isRunning || triggeringStep !== null || hasNumericErrors
                  }
                  onClick={() => void handleTrigger(selectedStep)}
                  title={
                    isRunning
                      ? "Aguarde a execução atual terminar ou cancele."
                      : hasNumericErrors
                        ? "Corrija os valores numéricos inválidos para habilitar."
                        : selectedStepConfig.description
                  }
                  className="inline-flex items-center gap-2 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition-opacity hover:opacity-92 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {triggeringStep === selectedStep ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3 w-3 fill-current" />
                  )}
                  <span>Executar {selectedStepConfig.label}</span>
                </button>
              </div>
            </div>

            {triggerError && (
              <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 px-3 py-2 text-xs text-status-err-fg">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{triggerError}</span>
              </div>
            )}

            {/* Anchored contiguous tabular step grid + attached parameter panel */}
            <div className="border border-hairline bg-surface-1">
              <div
                className="grid grid-cols-1 gap-px bg-hairline sm:grid-cols-2 lg:grid-cols-3"
                role="group"
                aria-label="Selecionar etapa do pipeline"
              >
                {STEP_CONFIGS.map((cfg) => {
                  const Icon = cfg.icon;
                  const selected = selectedStep === cfg.step;
                  const busyThis =
                    triggeringStep === cfg.step ||
                    (isRunning && pipeline?.active?.step === cfg.step);

                  return (
                    <button
                      key={cfg.step}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => {
                        setSelectedStep(cfg.step);
                        setTriggerError(null);
                      }}
                      className={`relative flex flex-col items-start justify-between border-l-2 p-3 text-left transition-colors ${
                        selected
                          ? "border-l-accent bg-surface-2 text-ink-primary"
                          : "border-l-transparent bg-surface-1 text-ink-primary hover:bg-surface-2/60"
                      }`}
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {busyThis ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
                          ) : (
                            <Icon
                              className={`h-3.5 w-3.5 ${
                                selected ? "text-accent" : "text-ink-muted"
                              }`}
                            />
                          )}
                          <span className="text-xs font-semibold">
                            {cfg.label}
                          </span>
                        </div>
                        {selected && (
                          <span
                            aria-label="Etapa selecionada"
                            className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-[2px] bg-accent text-canvas"
                          >
                            <Check className="h-2.5 w-2.5 stroke-[3]" />
                          </span>
                        )}
                      </div>
                      <span className="mt-1 font-mono text-[0.6875rem] text-ink-muted">
                        {cfg.step}
                      </span>
                      <span className="mt-1 text-xs leading-snug text-ink-secondary">
                        {cfg.description}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Dedicated per-step parameter panel anchored directly below */}
              <div
                className="border-t border-hairline bg-surface-1"
                aria-label={`Parâmetros de ${selectedStepConfig.label}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-2/40 px-4 py-2.5">
                  <div className="flex items-center gap-2">
                    <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />
                    <span className="text-xs font-semibold text-ink-primary">
                      Parâmetros — {selectedStepConfig.label}
                    </span>
                    <span className="rounded-[var(--radius-control)] border border-hairline bg-canvas px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-muted">
                      {selectedStepConfig.step}
                    </span>
                  </div>
                  <span className="text-xs text-ink-muted">
                    {hasNumericErrors
                      ? "Corrija os valores fora dos limites para executar."
                      : "Campos vazios usam o padrão do .env"}
                  </span>
                </div>

                <div className="space-y-4 px-4 py-4">
                  {selectedStep === "ingest" && (
                    <div className="space-y-3">
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {renderNumericField("max_emails")}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {renderMarkAsReadCheckbox()}
                      </div>
                    </div>
                  )}

                  {selectedStep === "fetch-jd" && (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {renderNumericField("max_jobs")}
                      {renderHeadlessField()}
                    </div>
                  )}

                  {selectedStep === "triage" && (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {renderNumericField("max_jobs")}
                      {renderNumericField("concurrency")}
                    </div>
                  )}

                  {selectedStep === "build-cv" && (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {renderNumericField("max_jobs")}
                    </div>
                  )}

                  {selectedStep === "apply" && (
                    <div className="space-y-3">
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {renderNumericField("max_jobs")}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {(
                          [
                            ["dry_run", "dry_run (simulação)", dryRun, setDryRun],
                            ["auto_submit", "auto_submit (envio automático)", autoSubmit, setAutoSubmit],
                            ["retry_hitl", "retry_hitl", retryHitl, setRetryHitl],
                            ["retry_errors", "retry_errors", retryErrors, setRetryErrors],
                          ] as const
                        ).map(([key, label, checked, setter]) => (
                          <label
                            key={key}
                            className={`inline-flex cursor-pointer select-none items-center gap-2 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs transition-colors ${
                              checked
                                ? key === "auto_submit"
                                  ? "border-status-warn/50 bg-status-warn/15 text-status-warn"
                                  : "border-accent/40 bg-accent-subtle text-ink-primary"
                                : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong"
                            } ${isRunning ? "pointer-events-none opacity-50" : ""}`}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(e) => setter(e.target.checked)}
                              disabled={isRunning}
                              className="h-3.5 w-3.5"
                            />
                            <span className="font-mono text-xs">{label}</span>
                          </label>
                        ))}
                      </div>
                      {autoSubmit && (
                        <div
                          role="alert"
                          className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/12 px-3 py-2 text-xs text-status-warn"
                        >
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <span>
                            Atenção: com <code className="font-mono">auto_submit</code>{" "}
                            ativado, o agente enviará candidaturas automaticamente sem
                            pausar para revisão humana final.
                          </span>
                        </div>
                      )}
                    </div>
                  )}

                  {selectedStep === "pipeline" && (
                    <div className="space-y-4">
                      <div className="space-y-2.5">
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Ingestão de E-mails (ingest)
                        </div>
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          {renderNumericField("max_emails")}
                          <div className="flex items-center pt-1 sm:pt-5">
                            {renderMarkAsReadCheckbox()}
                          </div>
                        </div>
                      </div>

                      <div className="space-y-2.5 border-t border-hairline pt-3.5">
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Coleta de JDs, Triagem e Geração de CVs (fetch-jd → triage → build-cv)
                        </div>
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                          {renderNumericField("max_jobs")}
                          {renderHeadlessField()}
                          {renderNumericField("concurrency")}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Last Run Report / Persisted Session Fallback */}
          <div className="editorial-rule flex flex-col space-y-4 xl:col-span-5 xl:border-l xl:border-hairline xl:pl-7">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-accent" />
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Última Execução &amp; Relatório
                </h2>
              </div>
              {activeOrLastRun?.session_id && (
                <button
                  type="button"
                  onClick={() => onNavigateToSession(activeOrLastRun.session_id!)}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 font-mono text-[0.6875rem] text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  <TerminalSquare className="h-3 w-3" />
                  <span>Ver sessão</span>
                </button>
              )}
            </div>

            {!activeOrLastRun ? (
              lastPersistedSession ? (
                <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <span className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                        Última sessão salva em disco
                      </span>
                      <div className="mt-1 truncate font-mono text-xs font-medium text-ink-primary">
                        {lastPersistedSession.session_id}
                      </div>
                    </div>
                    <span className="tabular-nums-mono shrink-0 text-xs text-ink-muted">
                      {formatEpochDateTime(lastPersistedSession.modified_at)}
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-4 border-t border-hairline pt-2.5 text-xs text-ink-secondary">
                    <span className="tabular-nums-mono">
                      {lastPersistedSession.line_count} linhas de log
                    </span>
                    <span className="tabular-nums-mono">
                      {lastPersistedSession.artifacts_count} artefato
                      {lastPersistedSession.artifacts_count === 1 ? "" : "s"}
                    </span>
                  </div>

                  <button
                    type="button"
                    onClick={() =>
                      onNavigateToSession(lastPersistedSession.session_id)
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50"
                  >
                    <TerminalSquare className="h-3.5 w-3.5 text-accent" />
                    <span>Abrir logs desta sessão</span>
                  </button>
                </div>
              ) : (
                <div className="flex flex-1 flex-col items-center justify-center rounded-[var(--radius-card)] border border-dashed border-hairline bg-surface-1/40 p-6 text-center">
                  <Clock className="h-5 w-5 text-ink-muted" />
                  <p className="mt-2 text-xs font-medium text-ink-secondary">
                    Nenhuma execução registrada ainda
                  </p>
                  <p className="mt-1 max-w-[36ch] text-xs text-ink-muted">
                    Dispare uma etapa ao lado para acompanhar o relatório em tempo real.
                  </p>
                </div>
              )
            ) : (
              <div className="space-y-4">
                <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-medium text-ink-primary">
                        {activeOrLastRun.step}
                      </span>
                      <span
                        className={`rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${formatTaskStatus(activeOrLastRun.status).className}`}
                      >
                        {formatTaskStatus(activeOrLastRun.status).label}
                      </span>
                    </div>
                    <span className="tabular-nums-mono text-xs text-ink-muted">
                      {formatDateTime(activeOrLastRun.started_at)}
                    </span>
                  </div>

                  {activeOrLastRun.finished_at && (
                    <div className="tabular-nums-mono mt-1 text-xs text-ink-muted">
                      Finalizado: {formatDateTime(activeOrLastRun.finished_at)}
                    </div>
                  )}

                  {activeOrLastRun.error && (
                    <div className="mt-3 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-2.5 font-mono text-xs text-status-err-fg">
                      {activeOrLastRun.error}
                    </div>
                  )}

                  {activeOrLastRun.report &&
                    Object.keys(activeOrLastRun.report).length > 0 && (
                      <div className="mt-3">
                        <div className="mb-1.5 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Relatório
                        </div>
                        <EditorialJsonView
                          data={activeOrLastRun.report}
                          className="max-h-44"
                        />
                      </div>
                    )}
                </div>

                {/* Recent history list */}
                {pipeline && pipeline.recent.length > 1 && (
                  <div>
                    <div className="mb-2 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                      Execuções Recentes
                    </div>
                    <div className="divide-y divide-hairline border-y border-hairline">
                      {pipeline.recent.slice(1, 5).map((run) => {
                        const badge = formatTaskStatus(run.status);
                        return (
                          <div
                            key={run.task_id}
                            className="flex items-center justify-between gap-2 py-2 text-xs"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <span className="font-mono text-xs font-medium text-ink-primary">
                                {run.step}
                              </span>
                              <span
                                className={`rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${badge.className}`}
                              >
                                {badge.label}
                              </span>
                            </div>
                            <div className="flex items-center gap-2.5">
                              <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                                {formatDateTime(run.started_at)}
                              </span>
                              {run.session_id && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    onNavigateToSession(run.session_id!)
                                  }
                                  className="text-xs text-accent hover:underline"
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
