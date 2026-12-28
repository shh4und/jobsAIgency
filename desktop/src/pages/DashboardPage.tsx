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
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Square,
  TerminalSquare,
  Workflow,
  X,
} from "lucide-react";
import type { ComponentType } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { EditorialJsonView } from "../components/EditorialJsonView";
import { Select } from "../components/Select";
import { JOB_STATUS_META } from "../components/StatusBadge";
import { ApiError, api } from "../lib/api";
import type {
  AtomicPipelineStep,
  JobRecord,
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
    description: "Adapta currículos e renderiza PDFs (motor nativo)",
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

const ATOMIC_STEP_ORDER: readonly AtomicPipelineStep[] = [
  "ingest",
  "fetch-jd",
  "triage",
  "build-cv",
  "apply",
];

const PIPELINE_ATOMIC_STEPS: readonly AtomicPipelineStep[] = [
  "ingest",
  "fetch-jd",
  "triage",
  "build-cv",
];

const STEP_PREFERRED_JOB_STATUSES: Record<AtomicPipelineStep, readonly JobStatus[]> = {
  ingest: [],
  "fetch-jd": ["NEW", "ERROR"],
  triage: ["JD_FETCHED", "ERROR"],
  "build-cv": ["TRIAGED_IN", "ERROR"],
  apply: ["CV_READY", "HITL_PENDING", "ERROR"],
};

const STEP_NUMERIC_KEYS: Record<PipelineStep, Array<NumericLimit["key"]>> = {
  pipeline: ["max_emails", "max_jobs", "concurrency"],
  ingest: ["max_emails"],
  "fetch-jd": ["max_jobs"],
  triage: ["max_jobs", "concurrency"],
  "build-cv": ["max_jobs"],
  apply: ["max_jobs"],
};

function sortAtomicSteps(steps: AtomicPipelineStep[]): AtomicPipelineStep[] {
  return [...steps].sort(
    (a, b) => ATOMIC_STEP_ORDER.indexOf(a) - ATOMIC_STEP_ORDER.indexOf(b),
  );
}

function getStepLabel(step: PipelineStep): string {
  return STEP_CONFIGS.find((cfg) => cfg.step === step)?.label ?? step;
}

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
  const [selectedSteps, setSelectedSteps] = useState<PipelineStep[]>(["pipeline"]);
  const [maxEmails, setMaxEmails] = useState("");
  const [markAsRead, setMarkAsRead] = useState(true);
  const [maxJobs, setMaxJobs] = useState("");
  const [headlessOption, setHeadlessOption] = useState<HeadlessOption>("default");
  const [concurrency, setConcurrency] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [autoSubmit, setAutoSubmit] = useState(false);
  const [retryHitl, setRetryHitl] = useState(false);
  const [retryErrors, setRetryErrors] = useState(false);

  // Existing job selector state (for job_id-capable stages)
  const [selectedJob, setSelectedJob] = useState<JobRecord | null>(null);
  const [jobSearch, setJobSearch] = useState("");
  const [jobPickerOpen, setJobPickerOpen] = useState(false);
  const [availableJobs, setAvailableJobs] = useState<JobRecord[]>([]);
  const [loadingJobs, setLoadingJobs] = useState(false);
  const jobPickerRef = useRef<HTMLDivElement | null>(null);

  const [triggering, setTriggering] = useState(false);
  const [triggerError, setTriggerError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [lastPersistedSession, setLastPersistedSession] =
    useState<SessionSummary | null>(null);
  const [envSettings, setEnvSettings] = useState<PublicSettings | null>(null);

  const isRunning = Boolean(pipeline?.running);
  const isPipelinePreset =
    selectedSteps.length === 1 && selectedSteps[0] === "pipeline";
  const effectiveAtomicSteps: AtomicPipelineStep[] = useMemo(() => {
    if (isPipelinePreset) return [...PIPELINE_ATOMIC_STEPS];
    return sortAtomicSteps(
      selectedSteps.filter((s): s is AtomicPipelineStep => s !== "pipeline"),
    );
  }, [isPipelinePreset, selectedSteps]);

  const isMultiSequence = !isPipelinePreset && effectiveAtomicSteps.length > 1;
  const singleStep: PipelineStep | null =
    isPipelinePreset
      ? "pipeline"
      : effectiveAtomicSteps.length === 1
        ? effectiveAtomicSteps[0]
        : null;
  const singleStepConfig =
    singleStep !== null
      ? (STEP_CONFIGS.find((cfg) => cfg.step === singleStep) ?? STEP_CONFIGS[0])
      : null;

  const hasIngest = effectiveAtomicSteps.includes("ingest");
  const hasFetchJd = effectiveAtomicSteps.includes("fetch-jd");
  const hasTriage = effectiveAtomicSteps.includes("triage");
  const hasBuildCv = effectiveAtomicSteps.includes("build-cv");
  const hasApply = effectiveAtomicSteps.includes("apply");
  const hasJobSteps = hasFetchJd || hasTriage || hasBuildCv || hasApply;
  const supportsJobId = !isPipelinePreset && hasJobSteps && !hasIngest;
  const effectiveJobId = supportsJobId ? selectedJob?.id ?? null : null;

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

  const selectedNumericKeys = useMemo(() => {
    const keys = new Set<NumericLimit["key"]>();
    const sourceSteps: PipelineStep[] = isPipelinePreset
      ? ["pipeline"]
      : effectiveAtomicSteps;
    for (const step of sourceSteps) {
      for (const k of STEP_NUMERIC_KEYS[step]) {
        if (k === "max_jobs" && effectiveJobId) continue;
        keys.add(k);
      }
    }
    return Array.from(keys);
  }, [isPipelinePreset, effectiveAtomicSteps, effectiveJobId]);

  const hasNumericErrors = selectedNumericKeys.some(
    (key) => numericFieldMap[key].error !== null,
  );

  // Close job picker dropdown when clicking outside
  useEffect(() => {
    if (!jobPickerOpen) return;
    function handleOutsideClick(e: MouseEvent) {
      if (
        jobPickerRef.current &&
        !jobPickerRef.current.contains(e.target as Node)
      ) {
        setJobPickerOpen(false);
      }
    }
    window.addEventListener("mousedown", handleOutsideClick);
    return () => window.removeEventListener("mousedown", handleOutsideClick);
  }, [jobPickerOpen]);

  // Fetch existing jobs when a job-targeted step is active and picker is opened or search changes
  useEffect(() => {
    if (!supportsJobId) {
      setJobPickerOpen(false);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      if (!api.listJobs) return;
      setLoadingJobs(true);
      Promise.resolve(
        api.listJobs(
          {
            q: jobSearch.trim() || undefined,
            limit: 40,
          },
          controller.signal,
        ),
      )
        .then((res) => {
          if (!controller.signal.aborted && res?.items) {
            setAvailableJobs(res.items);
          }
        })
        .catch(() => {})
        .finally(() => {
          if (!controller.signal.aborted) {
            setLoadingJobs(false);
          }
        });
    }, jobSearch.trim() ? 180 : 0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [supportsJobId, jobSearch, summary?.total_jobs]);

  const sortedAvailableJobs = useMemo(() => {
    const firstStep = effectiveAtomicSteps[0];
    const preferred = firstStep ? STEP_PREFERRED_JOB_STATUSES[firstStep] : [];
    if (preferred.length === 0) return availableJobs;
    return [...availableJobs].sort((a, b) => {
      const aIdx = preferred.indexOf(a.status);
      const bIdx = preferred.indexOf(b.status);
      const aRank = aIdx === -1 ? 99 : aIdx;
      const bRank = bIdx === -1 ? 99 : bIdx;
      return aRank - bRank;
    });
  }, [availableJobs, effectiveAtomicSteps]);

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

  function handleToggleStep(step: PipelineStep) {
    setTriggerError(null);
    if (step === "pipeline") {
      setSelectedSteps(["pipeline"]);
      return;
    }
    setSelectedSteps((prev) => {
      const prevIsPipeline = prev.length === 1 && prev[0] === "pipeline";
      if (prevIsPipeline) {
        return [step];
      }
      const currentAtomics = prev.filter(
        (s): s is AtomicPipelineStep => s !== "pipeline",
      );
      if (currentAtomics.includes(step)) {
        if (currentAtomics.length <= 1) {
          return currentAtomics;
        }
        return currentAtomics.filter((s) => s !== step);
      }
      return sortAtomicSteps([...currentAtomics, step]);
    });
  }

  function handleSelectExistingJob(job: JobRecord) {
    setSelectedJob(job);
    setJobSearch("");
    setJobPickerOpen(false);
    setTriggerError(null);
    if (hasApply) {
      if (job.status === "HITL_PENDING") {
        setRetryHitl(true);
      } else if (job.status === "ERROR") {
        setRetryErrors(true);
      }
    }
  }

  function buildRunRequest(): PipelineRunRequest {
    if (isPipelinePreset) {
      return {
        step: "pipeline",
        max_emails: parseOptionalInt(maxEmails),
        mark_as_read: markAsRead,
        max_jobs: parseOptionalInt(maxJobs),
        headless: parseHeadlessOption(headlessOption),
        concurrency: parseOptionalInt(concurrency),
      };
    }

    const req: PipelineRunRequest =
      effectiveAtomicSteps.length === 1
        ? { step: effectiveAtomicSteps[0] }
        : { steps: [...effectiveAtomicSteps] };

    if (hasIngest) {
      req.max_emails = parseOptionalInt(maxEmails);
      req.mark_as_read = markAsRead;
    }
    if (hasJobSteps) {
      req.max_jobs = effectiveJobId ? null : parseOptionalInt(maxJobs);
    }
    if (hasFetchJd) {
      req.headless = parseHeadlessOption(headlessOption);
    }
    if (hasTriage) {
      req.concurrency = parseOptionalInt(concurrency);
    }
    if (hasApply) {
      req.dry_run = dryRun;
      req.auto_submit = autoSubmit;
      req.retry_hitl = retryHitl;
      req.retry_errors = retryErrors;
    }
    if (effectiveJobId) {
      req.job_id = effectiveJobId;
    }

    return req;
  }

  async function handleTrigger() {
    setTriggerError(null);
    if (hasNumericErrors) {
      setTriggerError(
        "Corrija os parâmetros numéricos fora dos limites antes de executar.",
      );
      return;
    }
    setTriggering(true);
    try {
      const request = buildRunRequest();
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
      setTriggering(false);
    }
  }

  function getNumericPlaceholder(key: NumericLimit["key"]): string {
    switch (key) {
      case "max_emails":
        return "Padrão: todos (sem limite)";
      case "max_jobs": {
        if (singleStep === "apply") {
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
    const ignoredByJobId = key === "max_jobs" && Boolean(effectiveJobId);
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
          placeholder={
            ignoredByJobId ? "1 (vaga selecionada)" : getNumericPlaceholder(key)
          }
          disabled={isRunning || ignoredByJobId}
          aria-invalid={!ignoredByJobId && error !== null}
          className={`tabular-nums-mono w-full rounded-[var(--radius-control)] border bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none disabled:opacity-50 ${
            !ignoredByJobId && error
              ? "border-status-err/60 focus:border-status-err"
              : "border-hairline focus:border-accent"
          }`}
        />
        <span
          className={`mt-1 block text-[0.6875rem] ${
            !ignoredByJobId && error ? "text-status-err-fg" : "text-ink-muted"
          }`}
        >
          {ignoredByJobId
            ? "Ignorado quando um job_id específico está selecionado."
            : (error ?? `${limit.hint}.`)}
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

  function renderMarkAsReadField() {
    return (
      <div className="block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="font-mono text-xs text-ink-secondary">
            mark_as_read
          </span>
          <span className="text-[0.6875rem] text-ink-muted">Gmail</span>
        </span>
        <label
          className={`flex w-full cursor-pointer select-none items-center gap-2 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs transition-colors ${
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
            className="h-3.5 w-3.5 shrink-0"
          />
          <span>Marcar e-mails como lidos</span>
        </label>
        <span className="mt-1 block text-[0.6875rem] text-ink-muted">
          Marca os alertas processados como lidos no Gmail.
        </span>
      </div>
    );
  }

  function renderJobIdField() {
    const firstStep = effectiveAtomicSteps[0];
    const preferredStatuses = firstStep
      ? STEP_PREFERRED_JOB_STATUSES[firstStep]
      : [];

    return (
      <div ref={jobPickerRef} className="relative block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="font-mono text-xs text-ink-secondary">job_id</span>
          <span className="text-[0.6875rem] text-ink-muted">
            Opcional · apenas vagas existentes
          </span>
        </span>

        {selectedJob ? (
          <div className="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle px-2.5 py-1.5 text-xs">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <span
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${JOB_STATUS_META[selectedJob.status].dotClass}`}
              />
              <span className="truncate font-medium text-ink-primary">
                {selectedJob.title || "(sem título)"}
              </span>
              {selectedJob.company && (
                <span className="hidden truncate text-ink-secondary sm:inline">
                  · {selectedJob.company}
                </span>
              )}
              <span className="shrink-0 rounded-[var(--radius-control)] border border-hairline bg-canvas px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-muted">
                {selectedJob.id.slice(0, 12)}
              </span>
            </div>
            <button
              type="button"
              disabled={isRunning}
              onClick={() => setSelectedJob(null)}
              aria-label="Limpar vaga selecionada"
              className="shrink-0 rounded p-0.5 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <input
              type="text"
              value={jobSearch}
              disabled={isRunning}
              onFocus={() => setJobPickerOpen(true)}
              onChange={(e) => {
                setJobSearch(e.target.value);
                setJobPickerOpen(true);
              }}
              aria-label="Selecionar vaga existente (job_id)"
              placeholder="Buscar vaga existente por título, empresa ou job_id..."
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none disabled:opacity-50"
            />
            {jobSearch && (
              <button
                type="button"
                onClick={() => setJobSearch("")}
                aria-label="Limpar busca de vaga"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}

            {jobPickerOpen && !isRunning && (
              <div
                role="listbox"
                aria-label="Vagas existentes"
                className="panel-elevated absolute left-0 right-0 z-20 mt-1 max-h-56 overflow-y-auto rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 py-1 shadow-xl"
              >
                {loadingJobs && sortedAvailableJobs.length === 0 ? (
                  <div className="flex items-center gap-2 px-3 py-2 text-xs text-ink-muted">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Carregando vagas existentes...</span>
                  </div>
                ) : sortedAvailableJobs.length === 0 ? (
                  <div className="px-3 py-2 text-xs text-ink-muted">
                    Nenhuma vaga existente encontrada.
                  </div>
                ) : (
                  sortedAvailableJobs.map((job) => {
                    const meta = JOB_STATUS_META[job.status];
                    const isPreferred = preferredStatuses.includes(job.status);
                    return (
                      <button
                        key={job.id}
                        type="button"
                        role="option"
                        aria-selected={false}
                        onClick={() => handleSelectExistingJob(job)}
                        className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-surface-2"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                            />
                            <span className="truncate font-medium text-ink-primary">
                              {job.title || "(sem título)"}
                            </span>
                            {job.company && (
                              <span className="truncate text-ink-secondary">
                                · {job.company}
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 flex items-center gap-2 font-mono text-[0.6875rem] text-ink-muted">
                            <span className="truncate">{job.id}</span>
                          </div>
                        </div>
                        <span
                          className={`shrink-0 rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${
                            isPreferred
                              ? "border-accent/40 bg-accent-subtle text-accent"
                              : "border-hairline bg-canvas text-ink-muted"
                          }`}
                        >
                          {meta.shortLabel}
                        </span>
                      </button>
                    );
                  })
                )}
              </div>
            )}
          </div>
        )}

        <span className="mt-1 block text-[0.6875rem] text-ink-muted">
          {selectedJob
            ? `Executa ${isMultiSequence ? "a sequência" : "a etapa"} apenas na vaga selecionada (${JOB_STATUS_META[selectedJob.status].label}).`
            : "Deixe vazio para processar a fila padrão ou escolha uma vaga existente."}
        </span>
      </div>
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
                  Selecione uma ou mais etapas para executar em sequência e ajuste seus parâmetros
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
                  disabled={isRunning || triggering || hasNumericErrors}
                  onClick={() => void handleTrigger()}
                  title={
                    isRunning
                      ? "Aguarde a execução atual terminar ou cancele."
                      : hasNumericErrors
                        ? "Corrija os valores numéricos inválidos para habilitar."
                        : isMultiSequence
                          ? `Executar em sequência: ${effectiveAtomicSteps.map((s) => getStepLabel(s)).join(" → ")}`
                          : (singleStepConfig?.description ?? "")
                  }
                  className="inline-flex items-center gap-2 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition-opacity hover:opacity-92 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {triggering ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3 w-3 fill-current" />
                  )}
                  <span>
                    {isMultiSequence
                      ? `Executar Sequência (${effectiveAtomicSteps.length})`
                      : `Executar ${singleStepConfig?.label ?? "Etapa"}`}
                  </span>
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
                  const selected = selectedSteps.includes(cfg.step);
                  const orderIdx =
                    isMultiSequence && cfg.step !== "pipeline"
                      ? effectiveAtomicSteps.indexOf(cfg.step)
                      : -1;
                  const activeSteps = pipeline?.active?.steps;
                  const busyThis =
                    (triggering && selected) ||
                    (isRunning &&
                      (pipeline?.active?.step === cfg.step ||
                        (Array.isArray(activeSteps) &&
                          activeSteps.includes(cfg.step))));

                  return (
                    <button
                      key={cfg.step}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => handleToggleStep(cfg.step)}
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
                        {selected ? (
                          <span
                            aria-label={
                              orderIdx >= 0
                                ? `Etapa ${orderIdx + 1} da sequência`
                                : "Etapa selecionada"
                            }
                            className="tabular-nums-mono inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-[2px] bg-accent px-1 text-[0.6875rem] font-bold leading-none text-canvas"
                          >
                            {orderIdx >= 0 ? (
                              orderIdx + 1
                            ) : (
                              <Check className="h-2.5 w-2.5 stroke-[3]" />
                            )}
                          </span>
                        ) : cfg.step !== "pipeline" ? (
                          <span
                            aria-hidden="true"
                            className="inline-flex h-4 w-4 shrink-0 rounded-[2px] border border-hairline-strong/70 bg-canvas/50"
                          />
                        ) : null}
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

              {/* Dedicated merged parameter panel anchored directly below */}
              <div
                className="border-t border-hairline bg-surface-1"
                aria-label={
                  isMultiSequence
                    ? `Parâmetros da sequência ${effectiveAtomicSteps.join(" → ")}`
                    : `Parâmetros de ${singleStepConfig?.label ?? "Etapa"}`
                }
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-surface-2/40 px-4 py-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />
                    <span className="text-xs font-semibold text-ink-primary">
                      {isMultiSequence
                        ? "Parâmetros — Sequência"
                        : `Parâmetros — ${singleStepConfig?.label ?? "Etapa"}`}
                    </span>
                    <span className="rounded-[var(--radius-control)] border border-hairline bg-canvas px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-muted">
                      {isMultiSequence
                        ? effectiveAtomicSteps.join(" → ")
                        : (singleStepConfig?.step ?? "pipeline")}
                    </span>
                    {isMultiSequence && (
                      <button
                        type="button"
                        disabled={isRunning}
                        onClick={() => {
                          setSelectedSteps(["pipeline"]);
                          setTriggerError(null);
                        }}
                        className="text-[0.6875rem] font-medium text-accent hover:underline disabled:opacity-50"
                      >
                        Resetar
                      </button>
                    )}
                  </div>
                  <span className="text-xs text-ink-muted">
                    {hasNumericErrors
                      ? "Corrija os valores fora dos limites para executar."
                      : "Campos vazios usam o padrão do .env"}
                  </span>
                </div>

                <div className="space-y-4 px-4 py-4">
                  {/* Section 1: Ingestão */}
                  {hasIngest && (
                    <div className="space-y-2.5">
                      {hasJobSteps && (
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Ingestão de E-mails (ingest)
                        </div>
                      )}
                      <div className="grid grid-cols-1 items-start gap-3 sm:grid-cols-2">
                        {renderNumericField("max_emails")}
                        {renderMarkAsReadField()}
                      </div>
                    </div>
                  )}

                  {/* Section 2: Etapas sobre vagas (fetch-jd / triage / build-cv / apply) */}
                  {hasJobSteps && (
                    <div
                      className={`space-y-3 ${
                        hasIngest ? "border-t border-hairline pt-3.5" : ""
                      }`}
                    >
                      {(hasIngest || isMultiSequence) && (
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          {isPipelinePreset
                            ? "Coleta de JDs, Triagem e Geração de CVs (fetch-jd → triage → build-cv)"
                            : `Parâmetros das Etapas de Vagas (${effectiveAtomicSteps
                                .filter((s) => s !== "ingest")
                                .join(" → ")})`}
                        </div>
                      )}

                      {(() => {
                        const fieldCount =
                          1 + (hasFetchJd ? 1 : 0) + (hasTriage ? 1 : 0);
                        return (
                          <div
                            className={`grid grid-cols-1 items-start gap-3 ${
                              fieldCount >= 3 ? "sm:grid-cols-3" : "sm:grid-cols-2"
                            }`}
                          >
                            {renderNumericField("max_jobs")}
                            {hasFetchJd && renderHeadlessField()}
                            {hasTriage && renderNumericField("concurrency")}
                          </div>
                        );
                      })()}

                      {supportsJobId && renderJobIdField()}
                    </div>
                  )}

                  {/* Section 3: Candidatura (apply flags) */}
                  {hasApply && (
                    <div
                      className={`space-y-3 ${
                        effectiveAtomicSteps.length > 1
                          ? "border-t border-hairline pt-3.5"
                          : ""
                      }`}
                    >
                      {effectiveAtomicSteps.length > 1 && (
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Opções de Candidatura (apply)
                        </div>
                      )}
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
