import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  Briefcase,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  FileText,
  Layers,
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
import type { ComponentType, KeyboardEvent } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Select } from "../components/Select";
import {
  SessionReportView,
  getReportStepLabel,
  taskRunStateToSessionReport,
} from "../components/SessionReportView";
import { JOB_STATUS_META } from "../components/StatusBadge";
import { ApiError, api } from "../lib/api";
import {
  formatDateTime as formatStandardDateTime,
  fromEpochSeconds,
} from "../lib/dateFormat";
import { pushNotification } from "../lib/notifications";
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

interface AtomicStepConfig {
  step: AtomicPipelineStep;
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
}

const ATOMIC_STEP_CONFIGS: readonly AtomicStepConfig[] = [
  {
    step: "ingest",
    label: "Ingestão",
    description: "Lê alertas do Gmail e cadastra vagas novas",
    icon: Mail,
  },
  {
    step: "fetch-jd",
    label: "Coleta de JD",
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
    label: "Build CV",
    description: "Adapta currículos e renderiza PDFs",
    icon: Briefcase,
  },
  {
    step: "apply",
    label: "Aplicação",
    description: "Preenche formulários via agente de navegador",
    icon: Send,
  },
];

type DispatchMode = "full" | "custom";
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

function getAtomicStepLabel(step: AtomicPipelineStep): string {
  return ATOMIC_STEP_CONFIGS.find((cfg) => cfg.step === step)?.label ?? step;
}

function parseHeadlessOption(value: HeadlessOption): boolean | null {
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

// 2-layer funnel with consistent total-jobs denominator
const PRIMARY_FUNNEL_STATUSES: readonly JobStatus[] = [
  "NEW",
  "JD_FETCHED",
  "TRIAGED_IN",
  "CV_READY",
  "APPLIED",
];

const EXCEPTION_FUNNEL_STATUSES: readonly JobStatus[] = [
  "HITL_PENDING",
  "TRIAGED_OUT",
  "EXPIRED",
  "ERROR",
];

const ACTIVE_UNIVERSE_STATUSES: readonly JobStatus[] = [
  "NEW",
  "JD_FETCHED",
  "TRIAGED_IN",
  "CV_READY",
  "HITL_PENDING",
  "APPLIED",
];

interface NumericLimit {
  key: "max_emails" | "max_jobs" | "concurrency";
  label: string;
  ariaLabel?: string;
  min: number;
  max: number;
  hint: string;
}

const NUMERIC_LIMITS: Record<NumericLimit["key"], NumericLimit> = {
  max_emails: {
    key: "max_emails",
    label: "Máximo de e-mails",
    min: 1,
    max: 500,
    hint: "Limite de alertas lidos na ingestão",
  },
  max_jobs: {
    key: "max_jobs",
    label: "Limite de vagas",
    min: 1,
    max: 500,
    hint: "Quantidade máxima de vagas por etapa",
  },
  concurrency: {
    key: "concurrency",
    label: "Chamadas simultâneas",
    ariaLabel: "Chamadas simultâneas (concurrency)",
    min: 1,
    max: 32,
    hint: "Chamadas de IA paralelas na triagem",
  },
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
  return formatStandardDateTime(iso, { seconds: true, fallback: iso });
}

function formatEpochDateTime(epochSeconds: number): string {
  if (!Number.isFinite(epochSeconds) || epochSeconds <= 0) return "—";
  return formatStandardDateTime(fromEpochSeconds(epochSeconds));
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
  agentMode?: boolean;
  onOpenAgentSettings?: () => void;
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
  agentMode = false,
  onOpenAgentSettings,
  onNavigateToJobs,
  onNavigateToHitl,
  onNavigateToSession,
  onRunStep,
  onCancelPipeline,
  onRefresh,
}: DashboardPageProps) {
  const [dispatchMode, setDispatchMode] = useState<DispatchMode>("full");
  const [customSteps, setCustomSteps] = useState<AtomicPipelineStep[]>([
    "ingest",
  ]);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const [maxEmails, setMaxEmails] = useState("");
  const [markAsRead, setMarkAsRead] = useState(true);
  const [maxJobs, setMaxJobs] = useState("");
  const [headlessOption, setHeadlessOption] =
    useState<HeadlessOption>("default");
  const [concurrency, setConcurrency] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [autoSubmit, setAutoSubmit] = useState(false);
  const [retryHitl, setRetryHitl] = useState(false);
  const [retryErrors, setRetryErrors] = useState(false);

  // Existing job selector state (keyboard-accessible combobox)
  const [selectedJob, setSelectedJob] = useState<JobRecord | null>(null);
  const [jobSearch, setJobSearch] = useState("");
  const [jobPickerOpen, setJobPickerOpen] = useState(false);
  const [activeJobIndex, setActiveJobIndex] = useState(-1);
  const [availableJobs, setAvailableJobs] = useState<JobRecord[]>([]);
  const [loadingJobs, setLoadingJobs] = useState(false);
  const jobPickerRef = useRef<HTMLDivElement | null>(null);

  const [triggering, setTriggering] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [lastPersistedSession, setLastPersistedSession] =
    useState<SessionSummary | null>(null);
  const [envSettings, setEnvSettings] = useState<PublicSettings | null>(null);

  const isRunning = Boolean(pipeline?.running);
  const isPipelinePreset = dispatchMode === "full";

  const effectiveAtomicSteps: AtomicPipelineStep[] = useMemo(() => {
    if (isPipelinePreset) return [...PIPELINE_ATOMIC_STEPS];
    return sortAtomicSteps(customSteps);
  }, [isPipelinePreset, customSteps]);

  const isMultiSequence = !isPipelinePreset && effectiveAtomicSteps.length > 1;
  const singleStep: PipelineStep | null = isPipelinePreset
    ? "pipeline"
    : effectiveAtomicSteps.length === 1
      ? effectiveAtomicSteps[0]
      : null;

  const hasIngest = effectiveAtomicSteps.includes("ingest");
  const hasFetchJd = effectiveAtomicSteps.includes("fetch-jd");
  const hasTriage = effectiveAtomicSteps.includes("triage");
  const hasBuildCv = effectiveAtomicSteps.includes("build-cv");
  const hasApply = effectiveAtomicSteps.includes("apply");
  const hasJobSteps = hasFetchJd || hasTriage || hasBuildCv || hasApply;
  const supportsJobId = !isPipelinePreset && hasJobSteps && !hasIngest;
  const effectiveJobId = supportsJobId ? (selectedJob?.id ?? null) : null;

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

  // Active parameter override chips (human-readable Portuguese labels)
  const activeOverrides = useMemo(() => {
    const chips: Array<{ key: string; label: string; warn?: boolean }> = [];
    if (hasIngest) {
      const parsedEmails = parseOptionalInt(maxEmails);
      if (parsedEmails !== null) {
        chips.push({
          key: "max_emails",
          label: `Máx. ${parsedEmails} e-mails`,
        });
      }
      if (!markAsRead) {
        chips.push({
          key: "mark_as_read",
          label: "Manter e-mails não lidos",
        });
      }
    }
    if (hasJobSteps && !effectiveJobId) {
      const parsedJobs = parseOptionalInt(maxJobs);
      if (parsedJobs !== null) {
        chips.push({
          key: "max_jobs",
          label: `Máx. ${parsedJobs} vagas`,
        });
      }
    }
    if (hasFetchJd && headlessOption !== "default") {
      chips.push({
        key: "headless",
        label:
          headlessOption === "true"
            ? "Navegador oculto"
            : "Navegador visível",
      });
    }
    if (hasTriage) {
      const parsedConc = parseOptionalInt(concurrency);
      if (parsedConc !== null) {
        chips.push({
          key: "concurrency",
          label: `${parsedConc} simultâneas`,
        });
      }
    }
    if (effectiveJobId && selectedJob) {
      const shortTitle = selectedJob.title?.trim() || selectedJob.id.slice(0, 10);
      chips.push({
        key: "job_id",
        label: `Vaga: ${shortTitle.length > 26 ? `${shortTitle.slice(0, 25)}…` : shortTitle}`,
      });
    }
    if (hasApply) {
      if (dryRun) {
        chips.push({ key: "dry_run", label: "Simulação" });
      }
      if (autoSubmit) {
        chips.push({
          key: "auto_submit",
          label: "Envio automático",
          warn: true,
        });
      }
      if (retryHitl) {
        chips.push({ key: "retry_hitl", label: "Retentar HITL" });
      }
      if (retryErrors) {
        chips.push({ key: "retry_errors", label: "Retentar erros" });
      }
    }
    return chips;
  }, [
    hasIngest,
    maxEmails,
    markAsRead,
    hasJobSteps,
    effectiveJobId,
    maxJobs,
    hasFetchJd,
    headlessOption,
    hasTriage,
    concurrency,
    selectedJob,
    hasApply,
    dryRun,
    autoSubmit,
    retryHitl,
    retryErrors,
  ]);

  // Close job picker dropdown when clicking outside
  useEffect(() => {
    if (!jobPickerOpen) return;
    function handleOutsideClick(e: MouseEvent) {
      if (
        jobPickerRef.current &&
        !jobPickerRef.current.contains(e.target as Node)
      ) {
        setJobPickerOpen(false);
        setActiveJobIndex(-1);
      }
    }
    window.addEventListener("mousedown", handleOutsideClick);
    return () => window.removeEventListener("mousedown", handleOutsideClick);
  }, [jobPickerOpen]);

  // Fetch existing jobs when a job-targeted step is active
  useEffect(() => {
    if (!supportsJobId) {
      setJobPickerOpen(false);
      setActiveJobIndex(-1);
      return;
    }
    const controller = new AbortController();
    const fetchJobs = () => {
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
    };

    if (jobSearch.trim()) {
      const timer = window.setTimeout(fetchJobs, 180);
      return () => {
        window.clearTimeout(timer);
        controller.abort();
      };
    }

    fetchJobs();
    return () => {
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

  // Keep activeJobIndex within bounds as filtered options change
  useEffect(() => {
    if (!jobPickerOpen || sortedAvailableJobs.length === 0) {
      setActiveJobIndex(-1);
      return;
    }
    setActiveJobIndex((prev) => {
      if (prev < 0) return -1;
      if (prev >= sortedAvailableJobs.length) return 0;
      return prev;
    });
  }, [jobPickerOpen, sortedAvailableJobs]);

  const counts = summary?.counts;
  const totalJobs = summary?.total_jobs ?? 0;
  const appliedToday = summary?.applied_today ?? 0;
  const maxDaily = summary?.max_daily_applications ?? 0;
  const hitlPending = counts?.HITL_PENDING ?? 0;
  const dailyPct =
    maxDaily > 0 ? Math.min(100, Math.round((appliedToday / maxDaily) * 100)) : 0;

  const activeOrLastRun: TaskRunState | null =
    pipeline?.active ?? pipeline?.recent?.[0] ?? null;

  const activeOrLastReport = useMemo(
    () => (activeOrLastRun ? taskRunStateToSessionReport(activeOrLastRun) : null),
    [activeOrLastRun],
  );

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

  const activeFlowTotal = ACTIVE_UNIVERSE_STATUSES.reduce(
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

  function handleToggleCustomStep(step: AtomicPipelineStep) {
    setCustomSteps((prev) => {
      if (prev.includes(step)) {
        if (prev.length <= 1) return prev;
        return prev.filter((s) => s !== step);
      }
      return sortAtomicSteps([...prev, step]);
    });
  }

  function handleResetOverrides() {
    setMaxEmails("");
    setMarkAsRead(true);
    setMaxJobs("");
    setHeadlessOption("default");
    setConcurrency("");
    setDryRun(false);
    setAutoSubmit(false);
    setRetryHitl(false);
    setRetryErrors(false);
    setSelectedJob(null);
    setJobSearch("");
  }

  function handleSelectExistingJob(job: JobRecord) {
    setSelectedJob(job);
    setJobSearch("");
    setJobPickerOpen(false);
    setActiveJobIndex(-1);
    if (hasApply) {
      if (job.status === "HITL_PENDING") {
        setRetryHitl(true);
      } else if (job.status === "ERROR") {
        setRetryErrors(true);
      }
    }
  }

  function handleJobComboboxKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (isRunning) return;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!jobPickerOpen) {
        setJobPickerOpen(true);
        setActiveJobIndex(sortedAvailableJobs.length > 0 ? 0 : -1);
        return;
      }
      if (sortedAvailableJobs.length > 0) {
        setActiveJobIndex((prev) => (prev + 1) % sortedAvailableJobs.length);
      }
      return;
    }

    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!jobPickerOpen) {
        setJobPickerOpen(true);
        setActiveJobIndex(
          sortedAvailableJobs.length > 0 ? sortedAvailableJobs.length - 1 : -1,
        );
        return;
      }
      if (sortedAvailableJobs.length > 0) {
        setActiveJobIndex((prev) =>
          prev <= 0 ? sortedAvailableJobs.length - 1 : prev - 1,
        );
      }
      return;
    }

    if (e.key === "Enter") {
      if (
        jobPickerOpen &&
        activeJobIndex >= 0 &&
        sortedAvailableJobs[activeJobIndex]
      ) {
        e.preventDefault();
        handleSelectExistingJob(sortedAvailableJobs[activeJobIndex]);
      }
      return;
    }

    if (e.key === "Escape") {
      if (jobPickerOpen) {
        e.preventDefault();
        setJobPickerOpen(false);
        setActiveJobIndex(-1);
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
    if (hasNumericErrors) {
      setAdvancedOpen(true);
      pushNotification({
        category: "system",
        kind: "error",
        title: "Parâmetros inválidos",
        body: "Corrija os parâmetros numéricos fora dos limites antes de executar.",
      });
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
      pushNotification({
        category: "system",
        kind: "error",
        title: "Falha ao disparar execução",
        body: msg,
      });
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
          <span className="text-xs font-medium text-ink-secondary">
            {limit.label}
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
          aria-label={limit.ariaLabel}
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
            ? "Ignorado quando uma vaga específica está selecionada."
            : (error ?? `${limit.hint}.`)}
        </span>
      </label>
    );
  }

  function renderHeadlessField() {
    const defaultHeadlessLabel = envSettings?.HEADLESS
      ? "Padrão: Oculto"
      : "Padrão: Visível";
    return (
      <div className="block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="text-xs font-medium text-ink-secondary">
            Exibição do navegador
          </span>
          <span className="text-[0.6875rem] text-ink-muted">Chromium</span>
        </span>
        <Select
          value={headlessOption}
          onChange={(e) => setHeadlessOption(e.target.value as HeadlessOption)}
          disabled={isRunning}
          aria-label="Exibição do navegador"
          className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
        >
          <option value="default">{defaultHeadlessLabel}</option>
          <option value="true">Oculto (segundo plano)</option>
          <option value="false">Visível (com janela)</option>
        </Select>
        <span className="mt-1 block text-[0.6875rem] text-ink-muted">
          Como o Chromium é aberto durante a coleta de JDs.
        </span>
      </div>
    );
  }

  function renderMarkAsReadField() {
    return (
      <div className="block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="text-xs font-medium text-ink-secondary">
            Caixa de entrada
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
    const activeOption =
      jobPickerOpen &&
      activeJobIndex >= 0 &&
      sortedAvailableJobs[activeJobIndex]
        ? sortedAvailableJobs[activeJobIndex]
        : null;

    return (
      <div ref={jobPickerRef} className="relative block">
        <span className="mb-1 flex items-baseline justify-between gap-2">
          <span className="text-xs font-medium text-ink-secondary">
            Vaga específica (opcional)
          </span>
          <span className="text-[0.6875rem] text-ink-muted">
            Apenas vagas já cadastradas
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
              role="combobox"
              aria-autocomplete="list"
              aria-expanded={jobPickerOpen && !isRunning}
              aria-controls="dashboard-job-picker-listbox"
              aria-activedescendant={
                activeOption
                  ? `dashboard-job-option-${activeOption.id}`
                  : undefined
              }
              value={jobSearch}
              disabled={isRunning}
              onFocus={() => setJobPickerOpen(true)}
              onChange={(e) => {
                setJobSearch(e.target.value);
                setJobPickerOpen(true);
                setActiveJobIndex(0);
              }}
              onKeyDown={handleJobComboboxKeyDown}
              aria-label="Vaga específica (opcional)"
              placeholder="Buscar vaga por título, empresa ou identificador..."
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none disabled:opacity-50"
            />
            {jobSearch && (
              <button
                type="button"
                onClick={() => {
                  setJobSearch("");
                  setActiveJobIndex(-1);
                }}
                aria-label="Limpar busca de vaga"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}

            {jobPickerOpen && !isRunning && (
              <div
                id="dashboard-job-picker-listbox"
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
                  sortedAvailableJobs.map((job, idx) => {
                    const meta = JOB_STATUS_META[job.status];
                    const isPreferred = preferredStatuses.includes(job.status);
                    const isActive = idx === activeJobIndex;
                    return (
                      <button
                        key={job.id}
                        id={`dashboard-job-option-${job.id}`}
                        type="button"
                        role="option"
                        aria-selected={isActive}
                        data-active={isActive ? "true" : "false"}
                        onMouseEnter={() => setActiveJobIndex(idx)}
                        onClick={() => handleSelectExistingJob(job)}
                        className={`flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs transition-colors ${
                          isActive
                            ? "bg-surface-2 ring-1 ring-inset ring-accent/40"
                            : "hover:bg-surface-2"
                        }`}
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
            : "Deixe vazio para processar a fila padrão ou use ↑/↓ e Enter para escolher uma vaga."}
        </span>
      </div>
    );
  }

  const matchPct = clampScorePct(summary?.avg_match_score);
  const atsPct = clampScorePct(summary?.avg_ats_score);

  const customStepsTrail = effectiveAtomicSteps
    .map((step) => getAtomicStepLabel(step))
    .join(" → ");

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
                Limite diário configurável nas Configurações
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

        {/* Pipeline Funnel — Consolidated 2-layer layout with consistent % of total */}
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
                <span className="text-[0.6875rem] font-medium text-ink-muted">
                  % do total ({totalJobs} {totalJobs === 1 ? "vaga" : "vagas"})
                </span>
              </div>
              <p className="editorial-byline mt-0.5 text-xs">
                Fluxo principal de conversão acima e desvios ou estados terminais abaixo. Clique em qualquer estágio para filtrar em Vagas.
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

          {/* Layer 1: Primary linear conversion flow */}
          <div
            aria-label="Fluxo principal do funil"
            className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5"
          >
            {PRIMARY_FUNNEL_STATUSES.map((status) => {
              const meta = JOB_STATUS_META[status];
              const count = counts?.[status] ?? 0;
              const pct =
                totalJobs > 0 ? Math.round((count / totalJobs) * 100) : 0;

              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => onNavigateToJobs(status)}
                  title={`${meta.label}: ${count} de ${totalJobs} (${pct}% do total) — ${meta.description}`}
                  className="group flex min-w-0 flex-col justify-between rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-2.5 text-left transition-colors hover:border-hairline-strong hover:bg-surface-2/60"
                >
                  <div className="flex w-full min-w-0 items-center gap-1.5">
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                    />
                    <span className="truncate text-xs font-medium text-ink-secondary group-hover:text-ink-primary">
                      {meta.shortLabel}
                    </span>
                  </div>

                  <div className="mt-2 flex items-baseline justify-between gap-2">
                    <span className="tabular-nums-mono text-2xl font-medium text-ink-primary">
                      {count}
                    </span>
                    <span className="tabular-nums-mono text-xs text-ink-muted">
                      {pct}%
                    </span>
                  </div>

                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-surface-2">
                    <div
                      className={`h-full transition-all duration-300 ${meta.barClass}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </button>
              );
            })}
          </div>

          {/* Layer 2: Deviations & Terminal states with the same total-jobs % denominator */}
          <div
            aria-label="Desvios e estados terminais"
            className="flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-1/50 px-3 py-2.5"
          >
            <span className="mr-1 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
              Desvios &amp; Terminais
            </span>
            {EXCEPTION_FUNNEL_STATUSES.map((status) => {
              const meta = JOB_STATUS_META[status];
              const count = counts?.[status] ?? 0;
              const pct =
                totalJobs > 0 ? Math.round((count / totalJobs) * 100) : 0;

              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => onNavigateToJobs(status)}
                  title={`${meta.label}: ${count} de ${totalJobs} (${pct}% do total) — ${meta.description}`}
                  className="inline-flex items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                  />
                  <span className="font-medium">{meta.shortLabel}</span>
                  <span className="tabular-nums-mono font-medium text-ink-primary">
                    {count}
                  </span>
                  <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                    ({pct}%)
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        {/* Bottom 2-column grid: Disparar Etapas + Última Execução */}
        <section className="grid grid-cols-1 gap-8 xl:grid-cols-12">
          {/* Disparar Etapas */}
          <div className="editorial-rule-accent space-y-4 xl:col-span-7">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Disparar Etapas
                </h2>
                {agentMode && (
                  <div
                    data-testid="dashboard-agent-mode-banner"
                    className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle/60 px-3 py-2 text-xs text-ink-secondary"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <Bot className="h-3.5 w-3.5 shrink-0 text-accent" />
                      <span>
                        <strong className="text-ink-primary">
                          Modo Coding Agent ativo:
                        </strong>{" "}
                        Ingestão e Coleta de JD rodam localmente; etapas de IA
                        (Triagem, Build CV, Apply) abrem prompts prontos para
                        copiar e colar.
                      </span>
                    </span>
                    {onOpenAgentSettings && (
                      <button
                        type="button"
                        onClick={onOpenAgentSettings}
                        className="shrink-0 font-medium text-accent hover:underline"
                      >
                        Guia &amp; exemplos →
                      </button>
                    )}
                  </div>
                )}
                <p className="editorial-byline mt-0.5 text-xs">
                  Execute o pipeline completo em 1 clique ou monte uma sequência personalizada de etapas
                </p>
              </div>

              {/* Segmented Toggle: Pipeline Completo vs Etapas Personalizadas */}
              <div
                role="group"
                aria-label="Modo de execução do pipeline"
                className="inline-flex shrink-0 rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={dispatchMode === "full"}
                  onClick={() => setDispatchMode("full")}
                  className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                    dispatchMode === "full"
                      ? "bg-ink-primary text-canvas"
                      : "text-ink-secondary hover:text-ink-primary"
                  }`}
                >
                  <Workflow className="h-3.5 w-3.5" />
                  <span>Pipeline Completo</span>
                </button>
                <button
                  type="button"
                  aria-pressed={dispatchMode === "custom"}
                  onClick={() => setDispatchMode("custom")}
                  className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
                    dispatchMode === "custom"
                      ? "bg-ink-primary text-canvas"
                      : "text-ink-secondary hover:text-ink-primary"
                  }`}
                >
                  <Layers className="h-3.5 w-3.5" />
                  <span>Etapas Personalizadas</span>
                </button>
              </div>
            </div>

            {/* Mode Surface + Progressive Disclosure Parameters */}
            <div className="overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-surface-1">
              {dispatchMode === "full" ? (
                <div className="space-y-4 p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-2">
                      <div className="flex items-center gap-2">
                        <Workflow className="h-4 w-4 text-accent" />
                        <span className="text-sm font-semibold text-ink-primary">
                          Fluxo Completo Automático
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed text-ink-secondary">
                        Executa em sequência todas as etapas de preparação até deixar os currículos prontos para candidatura.
                      </p>
                      <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-xs text-ink-secondary">
                        {PIPELINE_ATOMIC_STEPS.map((step, idx) => (
                          <span
                            key={step}
                            className="inline-flex items-center gap-1.5"
                          >
                            <span className="rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-0.5 text-[0.6875rem] font-medium text-ink-primary">
                              {getAtomicStepLabel(step)}
                            </span>
                            {idx < PIPELINE_ATOMIC_STEPS.length - 1 && (
                              <ArrowRight className="h-3 w-3 text-ink-muted" />
                            )}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      {isRunning && (
                        <button
                          type="button"
                          onClick={() => void onCancelPipeline()}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-3 py-2 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/25"
                        >
                          <Square className="h-3 w-3 fill-current" />
                          <span>Cancelar</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={isRunning || triggering || hasNumericErrors}
                        onClick={() => void handleTrigger()}
                        title={
                          isRunning
                            ? "Aguarde a execução atual terminar ou cancele."
                            : hasNumericErrors
                              ? "Corrija os valores numéricos inválidos para habilitar."
                              : "Executar Ingestão → Coleta de JD → Triagem → Build CV"
                        }
                        className="inline-flex items-center gap-2 rounded-[var(--radius-control)] bg-ink-primary px-4 py-2 text-xs font-semibold text-canvas transition-opacity hover:opacity-92 disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        {triggering ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Play className="h-3 w-3 fill-current" />
                        )}
                        <span>Rodar Pipeline Completo</span>
                        <span className="sr-only">
                          {" "}
                          (Executar Pipeline Completo)
                        </span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="space-y-3 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs text-ink-secondary">
                      {isMultiSequence ? (
                        <span>
                          Sequência:{" "}
                          <strong className="font-medium text-ink-primary">
                            {customStepsTrail}
                          </strong>
                        </span>
                      ) : (
                        <span>
                          Selecione uma ou mais etapas para executar na ordem do funil
                        </span>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      {isRunning && (
                        <button
                          type="button"
                          onClick={() => void onCancelPipeline()}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-2.5 py-1.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/25"
                        >
                          <Square className="h-3 w-3 fill-current" />
                          <span>Cancelar</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={isRunning || triggering || hasNumericErrors}
                        onClick={() => void handleTrigger()}
                        title={
                          isRunning
                            ? "Aguarde a execução atual terminar ou cancele."
                            : hasNumericErrors
                              ? "Corrija os valores numéricos inválidos para habilitar."
                              : `Executar: ${customStepsTrail}`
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
                            ? `Disparar Etapas Selecionadas (${effectiveAtomicSteps.length})`
                            : "Disparar Etapas Selecionadas"}
                        </span>
                      </button>
                    </div>
                  </div>

                  {/* Selectable atomic step grid */}
                  <div
                    className="grid grid-cols-1 gap-px border border-hairline bg-hairline sm:grid-cols-2 lg:grid-cols-3"
                    role="group"
                    aria-label="Selecionar etapas personalizadas"
                  >
                    {ATOMIC_STEP_CONFIGS.map((cfg) => {
                      const Icon = cfg.icon;
                      const selected = customSteps.includes(cfg.step);
                      const orderIdx = isMultiSequence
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
                          onClick={() => handleToggleCustomStep(cfg.step)}
                          className={`relative flex flex-col items-start justify-between border-l-2 p-3 text-left transition-colors ${
                            selected
                              ? "border-l-accent bg-surface-2 text-ink-primary"
                              : "border-l-transparent bg-canvas text-ink-primary hover:bg-surface-2/60"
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
                            ) : (
                              <span
                                aria-hidden="true"
                                className="inline-flex h-4 w-4 shrink-0 rounded-[2px] border border-hairline-strong/70 bg-surface-1"
                              />
                            )}
                          </div>
                          <span className="mt-1.5 text-xs leading-snug text-ink-secondary">
                            {cfg.description}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Progressive Disclosure Accordion: Parâmetros avançados (collapsed by default) */}
              <div className="border-t border-hairline bg-surface-2/35">
                <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
                  <button
                    type="button"
                    aria-expanded={advancedOpen}
                    aria-controls="dashboard-advanced-params"
                    onClick={() => setAdvancedOpen((prev) => !prev)}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs font-semibold text-ink-primary transition-colors hover:text-accent"
                  >
                    {advancedOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    )}
                    <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-accent" />
                    <span>Parâmetros avançados</span>

                    {activeOverrides.length > 0 ? (
                      <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] font-medium text-accent">
                        {activeOverrides.length}{" "}
                        {activeOverrides.length === 1
                          ? "ajuste ativo"
                          : "ajustes ativos"}
                      </span>
                    ) : (
                      <span className="text-[0.6875rem] font-normal text-ink-muted">
                        Usando padrões
                      </span>
                    )}

                    {hasNumericErrors && (
                      <span className="rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-err-fg">
                        Valor inválido
                      </span>
                    )}
                  </button>

                  {activeOverrides.length > 0 && (
                    <button
                      type="button"
                      disabled={isRunning}
                      onClick={handleResetOverrides}
                      className="shrink-0 text-[0.6875rem] font-medium text-ink-muted transition-colors hover:text-ink-primary disabled:opacity-50"
                    >
                      Limpar ajustes
                    </button>
                  )}
                </div>

                {/* Compact summary chips of active overrides */}
                {activeOverrides.length > 0 && (
                  <div
                    aria-label="Resumo dos ajustes ativos"
                    className="flex flex-wrap items-center gap-1.5 px-4 pb-2.5"
                  >
                    {activeOverrides.map((chip) => (
                      <span
                        key={chip.key}
                        className={`inline-flex items-center rounded-[var(--radius-control)] border px-2 py-0.5 text-[0.6875rem] font-medium ${
                          chip.warn
                            ? "border-status-warn/45 bg-status-warn/14 text-status-warn-fg"
                            : "border-hairline bg-canvas text-ink-secondary"
                        }`}
                      >
                        {chip.label}
                      </span>
                    ))}
                  </div>
                )}

                {/* Collapsible Advanced Parameter Controls */}
                <div
                  id="dashboard-advanced-params"
                  className={
                    advancedOpen
                      ? "space-y-4 border-t border-hairline bg-surface-1 px-4 py-4"
                      : "hidden"
                  }
                >
                  {/* Section 1: Ingestão */}
                  {hasIngest && (
                    <div className="space-y-2.5">
                      {hasJobSteps && (
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          Ingestão de E-mails
                        </div>
                      )}
                      <div className="grid grid-cols-1 items-start gap-3 sm:grid-cols-2">
                        {renderNumericField("max_emails")}
                        {renderMarkAsReadField()}
                      </div>
                    </div>
                  )}

                  {/* Section 2: Etapas sobre vagas */}
                  {hasJobSteps && (
                    <div
                      className={`space-y-3 ${
                        hasIngest ? "border-t border-hairline pt-3.5" : ""
                      }`}
                    >
                      {(hasIngest || isMultiSequence) && (
                        <div className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                          {isPipelinePreset
                            ? "Coleta de JD, Triagem e Build CV"
                            : `Processamento de Vagas (${effectiveAtomicSteps
                                .filter((s) => s !== "ingest")
                                .map((s) => getAtomicStepLabel(s))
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

                  {/* Section 3: Opções de Candidatura */}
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
                          Opções de Aplicação
                        </div>
                      )}
                      <div className="flex flex-wrap gap-2">
                        {(
                          [
                            ["dry_run", "Modo simulação", dryRun, setDryRun],
                            [
                              "auto_submit",
                              "Envio automático",
                              autoSubmit,
                              setAutoSubmit,
                            ],
                            [
                              "retry_hitl",
                              "Retentar pendências HITL",
                              retryHitl,
                              setRetryHitl,
                            ],
                            [
                              "retry_errors",
                              "Retentar vagas com erro",
                              retryErrors,
                              setRetryErrors,
                            ],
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
                            <span className="font-medium">{label}</span>
                          </label>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>

            {/* Safety alert always visible when Envio automático is enabled */}
            {hasApply && autoSubmit && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/12 px-3 py-2 text-xs text-status-warn"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Atenção: com o envio automático ativado, o agente enviará
                  candidaturas automaticamente sem pausar para revisão humana
                  final.
                </span>
              </div>
            )}
          </div>

          {/* Last Run Report (SessionReportView) / Persisted Session Fallback */}
          <div className="editorial-rule flex flex-col space-y-4 xl:col-span-5 xl:border-l xl:border-hairline xl:pl-7">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-accent" />
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Última Execução
                </h2>
              </div>
            </div>

            {!activeOrLastReport || !activeOrLastRun ? (
              lastPersistedSession ? (
                <div className="space-y-3 rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <span className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                        Última sessão salva em disco
                      </span>
                      <div className="mt-1 truncate text-sm font-semibold text-ink-primary">
                        {lastPersistedSession.step
                          ? getReportStepLabel(lastPersistedSession.step)
                          : lastPersistedSession.session_id}
                      </div>
                      {lastPersistedSession.step && (
                        <div className="mt-0.5 truncate font-mono text-[0.6875rem] text-ink-muted">
                          {lastPersistedSession.session_id}
                        </div>
                      )}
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
                    <span>
                      {lastPersistedSession.has_report
                        ? "Abrir relatório da sessão"
                        : "Abrir logs desta sessão"}
                    </span>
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
                <SessionReportView
                  report={activeOrLastReport}
                  compact
                  onOpenSession={
                    activeOrLastRun.session_id
                      ? () => onNavigateToSession(activeOrLastRun.session_id!)
                      : undefined
                  }
                />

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
                              <span className="truncate text-xs font-medium text-ink-primary">
                                {getReportStepLabel(run.step)}
                              </span>
                              <span
                                className={`shrink-0 rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${badge.className}`}
                              >
                                {badge.label}
                              </span>
                            </div>
                            <div className="flex shrink-0 items-center gap-2.5">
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
                                  Sessão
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
