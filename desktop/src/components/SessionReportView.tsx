import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Code2,
  FileText,
  Layers,
  Loader2,
  SlidersHorizontal,
  TerminalSquare,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";
import { formatDateTime } from "../lib/dateFormat";
import type {
  SessionReportDocument,
  SessionReportStatus,
  TaskRunState,
} from "../lib/types";
import { EditorialJsonView } from "./EditorialJsonView";

export interface SessionReportViewProps {
  report: SessionReportDocument | null | undefined;
  /** Layout mais compacto para cards (ex.: Última Execução no DashboardPage). */
  compact?: boolean;
  /** Atalho opcional para abrir a aba Logs (session.jsonl). */
  onOpenLogs?: () => void;
  /** Atalho opcional para navegar até a página Sessões & Logs nessa sessão. */
  onOpenSession?: () => void;
  /** Classes CSS extras no container raiz. */
  className?: string;
}

type MetricTone = "default" | "ok" | "warn" | "err" | "info";

interface MetricDescriptor {
  label: string;
  tone?: "ok" | "warn" | "err" | "info";
  format?: "number" | "usd" | "duration" | "score" | "boolean";
}

interface MetricItem {
  key: string;
  label: string;
  value: string;
  tone: MetricTone;
}

interface StageSection {
  id: string;
  label: string;
  metrics: MetricItem[];
  breakdowns: Array<{ key: string; label: string; pairs: Array<[string, string]> }>;
}

const STEP_LABELS: Record<string, string> = {
  ingest: "Ingestão",
  "fetch-jd": "Coleta de JD",
  fetch_jd: "Coleta de JD",
  fetch: "Coleta de JD",
  scrape: "Coleta de JD",
  triage: "Triagem",
  "build-cv": "Build CV",
  build_cv: "Build CV",
  resume: "Build CV",
  apply: "Aplicação",
  pipeline: "Pipeline Completo",
  all: "Pipeline Completo",
};

const KNOWN_STAGE_KEYS = new Set([
  "ingest",
  "fetch_jd",
  "fetch-jd",
  "fetch",
  "scrape",
  "triage",
  "build_cv",
  "build-cv",
  "resume",
  "apply",
]);

const STAGE_DISPLAY_ORDER = [
  "ingest",
  "fetch_jd",
  "fetch-jd",
  "fetch",
  "scrape",
  "triage",
  "build_cv",
  "build-cv",
  "resume",
  "apply",
];

const LEGACY_HIDDEN_FALSE_FLAGS = new Set([
  "proxy_spawned",
  "backend_spawned",
  "frontend_spawned",
  "aborted_by_auth_block",
]);

const METRIC_CATALOG: Record<string, MetricDescriptor> = {
  // Ingestão
  emails_found: { label: "E-mails encontrados" },
  emails_processed: { label: "E-mails processados" },
  emails_marked_read: { label: "Marcados como lidos" },
  emails_failed: { label: "E-mails com falha", tone: "err" },
  emails_without_body: { label: "Sem corpo" },
  links_extracted: { label: "Links extraídos" },
  links_accepted: { label: "Links aceitos" },
  links_rejected: { label: "Links descartados" },
  links_failed: { label: "Links com falha", tone: "err" },
  jobs_inserted: { label: "Vagas inseridas", tone: "ok" },
  new_jobs: { label: "Novas vagas", tone: "ok" },
  jobs_duplicated: { label: "Duplicadas" },
  duplicates: { label: "Duplicadas" },
  jobs_skipped: { label: "Ignoradas" },

  // Coleta de JD
  jobs_pending: { label: "Pendentes" },
  jobs_fetched: { label: "JDs coletadas", tone: "ok" },
  jd_fetched: { label: "JDs coletadas", tone: "ok" },
  jobs_triaged_out_title: { label: "Descartadas pelo título" },
  jobs_deduplicated: { label: "Deduplicadas" },
  jobs_expired: { label: "Expiradas", tone: "warn" },
  expired: { label: "Expiradas", tone: "warn" },

  // Triagem
  jobs_evaluated: { label: "Vagas avaliadas" },
  jobs_approved: { label: "Aprovadas", tone: "ok" },
  triaged_in: { label: "Aprovadas", tone: "ok" },
  jobs_rejected: { label: "Rejeitadas" },
  triaged_out: { label: "Rejeitadas" },
  jobs_hitl: { label: "Revisão HITL", tone: "warn" },
  auto_rejected_rules: { label: "Rejeitadas por regra" },
  stage0_rejected_rules: { label: "Rejeitadas (Estágio 0)" },
  stage1_jev_rejected: { label: "Descartadas (Jev)" },
  stage1_jev_fail_open: { label: "Fail-open (Jev)" },
  stage2_llm_evaluated: { label: "Avaliadas pelo LLM" },

  // Build CV
  cvs_built: { label: "CVs gerados", tone: "ok" },
  cvs_generated: { label: "CVs gerados", tone: "ok" },
  cvs_failed: { label: "CVs com falha", tone: "err" },
  avg_ats_score: { label: "Score ATS médio", format: "score", tone: "info" },
  jobs_skipped_expired: { label: "Ignoradas (expiradas)" },
  jobs_skipped_duplicate: { label: "Ignoradas (duplicadas)" },
  exported_via_backend_pdf: { label: "Exportados via backend" },
  rendered_locally_pdf: { label: "Renderizados localmente" },

  // Aplicação
  jobs_ready: { label: "Vagas prontas" },
  applied: { label: "Candidaturas enviadas", tone: "ok" },
  already_applied: { label: "Já candidatadas" },
  hitl_pending: { label: "Pendentes HITL", tone: "warn" },
  hitl: { label: "Pendentes HITL", tone: "warn" },
  dry_run_count: { label: "Simulações (dry-run)", tone: "info" },
  dry_run: { label: "Simulações (dry-run)", tone: "info" },
  skipped: { label: "Puladas" },
  skipped_daily_limit: { label: "Puladas (limite diário)", tone: "warn" },
  daily_limit_reached: {
    label: "Limite diário atingido",
    format: "boolean",
    tone: "warn",
  },
  applied_today_start: { label: "Aplicadas antes do lote" },
  questions_captured: { label: "Perguntas capturadas", tone: "info" },

  // Transversais
  jobs_failed: { label: "Falhas", tone: "err" },
  failed: { label: "Falhas", tone: "err" },
  errors: { label: "Erros", tone: "err" },
  total_cost_usd: { label: "Custo total", format: "usd", tone: "info" },
  cost_usd: { label: "Custo", format: "usd", tone: "info" },
  duration_s: { label: "Duração da etapa", format: "duration" },
  duration_seconds: { label: "Duração", format: "duration" },
};

const PARAM_LABELS: Record<string, string> = {
  max_emails: "Máx. e-mails",
  max_jobs: "Máx. vagas",
  concurrency: "Concorrência",
  mark_as_read: "Marcar como lido",
  headless: "Navegador oculto",
  dry_run: "Simulação (dry-run)",
  auto_submit: "Envio automático",
  retry_hitl: "Retentar HITL",
  retry_errors: "Retentar erros",
  job_id: "Vaga alvo",
};

const BREAKDOWN_LABELS: Record<string, string> = {
  inserted_by_platform: "Inseridas por plataforma",
};

export function getReportStepLabel(step: string | null | undefined): string {
  if (!step) return "Execução";
  const cleaned = step.trim();
  const normalized = cleaned.toLowerCase();
  if (normalized in STEP_LABELS) {
    return STEP_LABELS[normalized];
  }
  if (cleaned.includes("→")) {
    return cleaned
      .split("→")
      .map((part) => getReportStepLabel(part.trim()))
      .join(" → ");
  }
  return humanizeKey(cleaned);
}

export function formatReportDuration(
  seconds: number | null | undefined,
): string | null {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  if (seconds < 60) {
    return `${seconds.toLocaleString("pt-BR", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    })}s`;
  }
  const totalRounded = Math.round(seconds);
  const hours = Math.floor(totalRounded / 3600);
  const minutes = Math.floor((totalRounded % 3600) / 60);
  const remSeconds = totalRounded % 60;
  if (hours > 0) {
    return `${hours}h ${String(minutes).padStart(2, "0")}m ${String(remSeconds).padStart(2, "0")}s`;
  }
  return `${minutes}m ${remSeconds}s`;
}

export function taskRunStateToSessionReport(
  task: TaskRunState,
): SessionReportDocument {
  let durationSeconds: number | null = null;
  if (task.started_at && task.finished_at) {
    const startMs = Date.parse(task.started_at);
    const endMs = Date.parse(task.finished_at);
    if (Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs) {
      durationSeconds = Math.round(((endMs - startMs) / 1000) * 100) / 100;
    }
  }
  const steps =
    Array.isArray(task.steps) && task.steps.length > 0
      ? task.steps
      : task.step === "pipeline"
        ? ["ingest", "fetch-jd", "triage", "build-cv"]
        : [task.step];
  return {
    task_id: task.task_id,
    session_id: task.session_id,
    step: task.step,
    steps,
    status: task.status,
    started_at: task.started_at,
    finished_at: task.finished_at,
    duration_seconds: durationSeconds,
    params: task.params ?? {},
    report: task.report ?? null,
    error: task.error ?? null,
  };
}

function humanizeKey(key: string): string {
  const cleaned = key
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return key;
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function formatUsd(amount: number): string {
  if (!Number.isFinite(amount)) return "$0.00";
  if (amount === 0) return "$0.00";
  if (Math.abs(amount) < 0.01) return `$${amount.toFixed(4)}`;
  return `$${amount.toFixed(2)}`;
}

function formatMetricValue(
  key: string,
  value: unknown,
  descriptor?: MetricDescriptor,
): string {
  if (typeof value === "boolean") {
    return value ? "Sim" : "Não";
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    const fmt = descriptor?.format;
    if (fmt === "usd" || key.endsWith("_usd")) {
      return formatUsd(value);
    }
    if (fmt === "duration" || key === "duration_s" || key === "duration_seconds") {
      return formatReportDuration(value) ?? `${value}s`;
    }
    if (fmt === "score") {
      return `${value.toLocaleString("pt-BR", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      })}`;
    }
    if (Number.isInteger(value)) {
      return value.toLocaleString("pt-BR");
    }
    return value.toLocaleString("pt-BR", { maximumFractionDigits: 2 });
  }
  if (typeof value === "string") {
    return value;
  }
  if (Array.isArray(value)) {
    return `${value.length.toLocaleString("pt-BR")} ${value.length === 1 ? "item" : "itens"}`;
  }
  return String(value);
}

function resolveMetricTone(
  value: unknown,
  descriptor?: MetricDescriptor,
): MetricTone {
  if (!descriptor?.tone) return "default";
  if (typeof value === "number") {
    return value > 0 ? descriptor.tone : "default";
  }
  if (typeof value === "boolean") {
    return value ? descriptor.tone : "default";
  }
  return descriptor.tone;
}

function getToneValueClass(tone: MetricTone): string {
  switch (tone) {
    case "ok":
      return "text-status-ok-fg";
    case "warn":
      return "text-status-warn-fg";
    case "err":
      return "text-status-err-fg";
    case "info":
      return "text-accent";
    default:
      return "text-ink-primary";
  }
}

function getStatusMeta(status: SessionReportStatus): {
  label: string;
  badgeClass: string;
  icon: "ok" | "err" | "warn" | "running" | "neutral";
} {
  const normalized = String(status || "").trim().toLowerCase();
  switch (normalized) {
    case "finished":
    case "completed":
      return {
        label: "Concluída",
        badgeClass: "border-status-ok/35 bg-status-ok/14 text-status-ok-fg",
        icon: "ok",
      };
    case "failed":
      return {
        label: "Falhou",
        badgeClass: "border-status-err/35 bg-status-err/14 text-status-err-fg",
        icon: "err",
      };
    case "cancelled":
      return {
        label: "Cancelada",
        badgeClass:
          "border-status-warn/35 bg-status-warn/14 text-status-warn-fg",
        icon: "warn",
      };
    case "running":
      return {
        label: "Em andamento",
        badgeClass: "border-accent/40 bg-accent-subtle text-accent",
        icon: "running",
      };
    default:
      return {
        label: status ? humanizeKey(String(status)) : "Desconhecido",
        badgeClass: "border-hairline bg-surface-2 text-ink-secondary",
        icon: "neutral",
      };
  }
}

function parseStageMetrics(
  stageId: string,
  stageLabel: string,
  data: Record<string, unknown>,
): StageSection {
  const metrics: MetricItem[] = [];
  const breakdowns: StageSection["breakdowns"] = [];

  for (const [key, value] of Object.entries(data)) {
    if (value === null || value === undefined) continue;
    if (
      key === "auth_block_reason" ||
      key === "session_health_warnings" ||
      key === "dry_run_plans"
    ) {
      continue;
    }
    if (LEGACY_HIDDEN_FALSE_FLAGS.has(key) && value === false) {
      continue;
    }

    // Special handling for ats_scores list -> average ATS score card
    if (key === "ats_scores" && Array.isArray(value)) {
      if (value.length === 0) continue;
      const numericScores = value
        .map((item) => {
          if (typeof item === "number") return item;
          if (item && typeof item === "object") {
            const obj = item as Record<string, unknown>;
            const raw = obj.ats_score ?? obj.score;
            return typeof raw === "number" ? raw : Number.NaN;
          }
          return Number.NaN;
        })
        .filter((n) => Number.isFinite(n));
      if (numericScores.length > 0 && !("avg_ats_score" in data)) {
        const avg =
          numericScores.reduce((acc, n) => acc + n, 0) / numericScores.length;
        metrics.push({
          key: "avg_ats_score",
          label: "Score ATS médio",
          value: avg.toLocaleString("pt-BR", {
            minimumFractionDigits: 1,
            maximumFractionDigits: 1,
          }),
          tone: "info",
        });
      }
      continue;
    }

    // Record<string, primitive> breakdown (e.g. inserted_by_platform)
    if (typeof value === "object" && !Array.isArray(value)) {
      const obj = value as Record<string, unknown>;
      const pairs: Array<[string, string]> = [];
      for (const [subKey, subVal] of Object.entries(obj)) {
        if (subVal === null || subVal === undefined) continue;
        if (
          typeof subVal === "number" ||
          typeof subVal === "string" ||
          typeof subVal === "boolean"
        ) {
          pairs.push([humanizeKey(subKey), formatMetricValue(subKey, subVal)]);
        }
      }
      if (pairs.length > 0) {
        breakdowns.push({
          key,
          label: BREAKDOWN_LABELS[key] ?? humanizeKey(key),
          pairs,
        });
      }
      continue;
    }

    if (Array.isArray(value)) {
      if (value.length === 0) continue;
      const allPrimitives = value.every(
        (item) =>
          typeof item === "string" ||
          typeof item === "number" ||
          typeof item === "boolean",
      );
      const descriptor = METRIC_CATALOG[key];
      metrics.push({
        key,
        label: descriptor?.label ?? humanizeKey(key),
        value:
          allPrimitives && value.length <= 4
            ? value.map((item) => String(item)).join(", ")
            : formatMetricValue(key, value, descriptor),
        tone: resolveMetricTone(value.length, descriptor),
      });
      continue;
    }

    const descriptor = METRIC_CATALOG[key];
    metrics.push({
      key,
      label: descriptor?.label ?? humanizeKey(key),
      value: formatMetricValue(key, value, descriptor),
      tone: resolveMetricTone(value, descriptor),
    });
  }

  return { id: stageId, label: stageLabel, metrics, breakdowns };
}

function buildReportSections(reportDoc: SessionReportDocument): {
  sections: StageSection[];
  authBlockReason: string | null;
  warnings: string[];
} {
  const raw = reportDoc.report;
  if (!raw || typeof raw !== "object" || Object.keys(raw).length === 0) {
    return { sections: [], authBlockReason: null, warnings: [] };
  }

  const warnings: string[] = [];
  let authBlockReason: string | null = null;

  if (raw.aborted_by_auth_block === true) {
    authBlockReason =
      typeof raw.auth_block_reason === "string" && raw.auth_block_reason.trim()
        ? raw.auth_block_reason.trim()
        : "Execução interrompida por bloqueio de autenticação/login.";
  }

  if (Array.isArray(raw.session_health_warnings)) {
    for (const item of raw.session_health_warnings) {
      if (typeof item === "string" && item.trim()) {
        warnings.push(item.trim());
      }
    }
  }

  const nestedStageEntries: Array<[string, Record<string, unknown>]> = [];
  const topLevelExtras: Record<string, unknown> = {};

  for (const [key, value] of Object.entries(raw)) {
    if (
      KNOWN_STAGE_KEYS.has(key.toLowerCase()) &&
      value !== null &&
      typeof value === "object" &&
      !Array.isArray(value)
    ) {
      const stageObj = value as Record<string, unknown>;
      if (stageObj.aborted_by_auth_block === true && !authBlockReason) {
        authBlockReason =
          typeof stageObj.auth_block_reason === "string" &&
          stageObj.auth_block_reason.trim()
            ? stageObj.auth_block_reason.trim()
            : "Coleta interrompida por bloqueio de autenticação/login.";
      }
      if (Array.isArray(stageObj.session_health_warnings)) {
        for (const item of stageObj.session_health_warnings) {
          if (typeof item === "string" && item.trim()) {
            warnings.push(item.trim());
          }
        }
      }
      nestedStageEntries.push([key, stageObj]);
    } else {
      topLevelExtras[key] = value;
    }
  }

  if (nestedStageEntries.length > 0) {
    nestedStageEntries.sort(([a], [b]) => {
      const aIdx = STAGE_DISPLAY_ORDER.indexOf(a.toLowerCase());
      const bIdx = STAGE_DISPLAY_ORDER.indexOf(b.toLowerCase());
      return (aIdx === -1 ? 99 : aIdx) - (bIdx === -1 ? 99 : bIdx);
    });

    const sections: StageSection[] = [];
    for (const [stageKey, stageObj] of nestedStageEntries) {
      const parsed = parseStageMetrics(
        stageKey,
        getReportStepLabel(stageKey),
        stageObj,
      );
      if (parsed.metrics.length > 0 || parsed.breakdowns.length > 0) {
        sections.push(parsed);
      }
    }

    const extraSection = parseStageMetrics(
      "summary",
      "Resumo Geral",
      topLevelExtras,
    );
    if (extraSection.metrics.length > 0 || extraSection.breakdowns.length > 0) {
      sections.push(extraSection);
    }

    return { sections, authBlockReason, warnings };
  }

  // Flat report format (single step)
  const fallbackStageId =
    reportDoc.steps.length === 1
      ? reportDoc.steps[0]
      : reportDoc.step || "summary";
  const singleSection = parseStageMetrics(
    fallbackStageId,
    getReportStepLabel(fallbackStageId),
    raw,
  );
  const sections =
    singleSection.metrics.length > 0 || singleSection.breakdowns.length > 0
      ? [singleSection]
      : [];
  return { sections, authBlockReason, warnings };
}

function formatParamValue(key: string, value: unknown): string {
  if (typeof value === "boolean") return value ? "Sim" : "Não";
  if (typeof value === "number" && Number.isFinite(value)) {
    return value.toLocaleString("pt-BR");
  }
  if (key === "job_id" && typeof value === "string" && value.length > 14) {
    return `${value.slice(0, 12)}…`;
  }
  if (Array.isArray(value)) {
    return value.map((item) => String(item)).join(", ");
  }
  return String(value);
}

export function SessionReportView({
  report,
  compact = false,
  onOpenLogs,
  onOpenSession,
  className = "",
}: SessionReportViewProps) {
  const [showRawJson, setShowRawJson] = useState(false);

  const parsed = useMemo(() => {
    if (!report) return null;
    return buildReportSections(report);
  }, [report]);

  const paramChips = useMemo(() => {
    if (!report?.params || typeof report.params !== "object") return [];
    const items: Array<{ key: string; label: string; value: string }> = [];
    for (const [key, value] of Object.entries(report.params)) {
      if (value === null || value === undefined || value === "") continue;
      items.push({
        key,
        label: PARAM_LABELS[key] ?? humanizeKey(key),
        value: formatParamValue(key, value),
      });
    }
    return items;
  }, [report]);

  const durationLabel = useMemo(() => {
    if (!report) return null;
    if (
      typeof report.duration_seconds === "number" &&
      Number.isFinite(report.duration_seconds)
    ) {
      return formatReportDuration(report.duration_seconds);
    }
    if (report.started_at && report.finished_at) {
      const startMs = Date.parse(report.started_at);
      const endMs = Date.parse(report.finished_at);
      if (Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs) {
        return formatReportDuration((endMs - startMs) / 1000);
      }
    }
    return null;
  }, [report]);

  // Empty state for legacy sessions without report.json
  if (!report) {
    return (
      <div
        className={`flex flex-col items-center justify-center rounded-[var(--radius-card)] border border-dashed border-hairline bg-surface-1/40 text-center ${
          compact ? "px-4 py-6" : "px-6 py-12"
        } ${className}`}
      >
        <FileText className="h-7 w-7 text-ink-muted" />
        <p className="mt-2.5 text-sm font-medium text-ink-secondary">
          Relatório estruturado indisponível
        </p>
        <p className="mt-1 max-w-md text-xs text-ink-muted">
          Esta sessão não possui um relatório estruturado salvo ({" "}
          <code className="font-mono text-ink-secondary">report.json</code>{" "}
          ). Sessões legadas ou executadas diretamente via CLI continuam com os
          logs completos disponíveis.
        </p>
        {(onOpenLogs || onOpenSession) && (
          <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
            {onOpenLogs && (
              <button
                type="button"
                onClick={onOpenLogs}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle px-3 py-1.5 text-xs font-medium text-accent transition-colors hover:bg-accent/20"
              >
                <TerminalSquare className="h-3.5 w-3.5" />
                <span>Abrir Logs (session.jsonl)</span>
              </button>
            )}
            {onOpenSession && (
              <button
                type="button"
                onClick={onOpenSession}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3"
              >
                <Layers className="h-3.5 w-3.5 text-ink-secondary" />
                <span>Abrir sessão</span>
              </button>
            )}
          </div>
        )}
      </div>
    );
  }

  const statusMeta = getStatusMeta(report.status);
  const titleLabel = getReportStepLabel(report.step);

  const startedAtFormatted = report.started_at
    ? formatDateTime(report.started_at)
    : null;
  const finishedAtFormatted = report.finished_at
    ? formatDateTime(report.finished_at)
    : null;

  const sections = parsed?.sections ?? [];
  const authBlockReason = parsed?.authBlockReason ?? null;
  const warnings = parsed?.warnings ?? [];

  return (
    <div className={`space-y-3 ${className}`}>
      {/* Summary Header Card */}
      <div
        className={`rounded-[var(--radius-card)] border border-hairline bg-surface-1 ${
          compact ? "p-3" : "p-4"
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <h3
                className={`font-sans font-semibold tracking-tight text-ink-primary ${
                  compact ? "text-sm" : "text-base"
                }`}
              >
                {titleLabel}
              </h3>

              <span
                className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2 py-0.5 text-[0.6875rem] font-medium ${statusMeta.badgeClass}`}
              >
                {statusMeta.icon === "ok" && (
                  <CheckCircle2 className="h-3 w-3 shrink-0" />
                )}
                {statusMeta.icon === "err" && (
                  <XCircle className="h-3 w-3 shrink-0" />
                )}
                {statusMeta.icon === "warn" && (
                  <Ban className="h-3 w-3 shrink-0" />
                )}
                {statusMeta.icon === "running" && (
                  <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                )}
                <span>{statusMeta.label}</span>
              </span>

              {durationLabel && (
                <span className="tabular-nums-mono inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary">
                  <Clock className="h-3 w-3 text-ink-muted" />
                  <span>{durationLabel}</span>
                </span>
              )}
            </div>

            {report.steps.length > 1 && (
              <div className="flex flex-wrap items-center gap-1.5">
                {report.steps.map((stepItem, idx) => (
                  <span
                    key={`${stepItem}-${idx}`}
                    className="inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-0.5 text-[0.6875rem] font-medium text-ink-secondary"
                  >
                    {getReportStepLabel(stepItem)}
                  </span>
                ))}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
              {startedAtFormatted && (
                <span className="tabular-nums-mono">
                  Início: <span className="text-ink-secondary">{startedAtFormatted}</span>
                </span>
              )}
              {!compact &&
                finishedAtFormatted &&
                finishedAtFormatted !== startedAtFormatted && (
                  <span className="tabular-nums-mono">
                    Fim:{" "}
                    <span className="text-ink-secondary">
                      {finishedAtFormatted}
                    </span>
                  </span>
                )}
            </div>
          </div>

          {(onOpenSession || onOpenLogs) && (
            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              {onOpenLogs && (
                <button
                  type="button"
                  onClick={onOpenLogs}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  <TerminalSquare className="h-3 w-3" />
                  <span>Ver logs</span>
                </button>
              )}
              {onOpenSession && (
                <button
                  type="button"
                  onClick={onOpenSession}
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
                >
                  <Layers className="h-3 w-3" />
                  <span>Ver sessão</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Execution Parameters Chips */}
        {paramChips.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-hairline pt-2.5">
            <span className="inline-flex items-center gap-1 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
              <SlidersHorizontal className="h-3 w-3" />
              <span>Parâmetros:</span>
            </span>
            {paramChips.map((chip) => (
              <span
                key={chip.key}
                className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2 py-0.5 text-[0.6875rem] text-ink-secondary"
              >
                <span className="text-ink-muted">{chip.label}:</span>
                <span className="tabular-nums-mono font-medium text-ink-primary">
                  {chip.value}
                </span>
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Error Banner */}
      {report.error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 p-3 text-xs text-status-err-fg"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
          <div className="min-w-0 flex-1">
            <div className="font-medium text-ink-primary">
              Erro na execução
            </div>
            <p className="mt-0.5 whitespace-pre-wrap break-words font-mono text-xs text-status-err-fg">
              {report.error}
            </p>
          </div>
        </div>
      )}

      {/* Auth block or Health Warnings */}
      {(authBlockReason || warnings.length > 0) && (
        <div className="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-status-warn/35 bg-status-warn/10 p-3 text-xs text-status-warn-fg">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
          <div className="min-w-0 flex-1 space-y-1">
            {authBlockReason && (
              <p className="font-medium">{authBlockReason}</p>
            )}
            {warnings.map((warn, idx) => (
              <p key={idx} className="text-ink-secondary">
                {warn}
              </p>
            ))}
          </div>
        </div>
      )}

      {/* Structured Stage Metric Cards */}
      {sections.length > 0 ? (
        <div className="space-y-3">
          {sections.map((section) => (
            <div
              key={section.id}
              className={`rounded-[var(--radius-card)] border border-hairline bg-surface-1 ${
                compact ? "p-3" : "p-4"
              }`}
            >
              {(sections.length > 1 || section.label !== titleLabel) && (
                <div className="mb-2.5 flex items-center justify-between border-b border-hairline pb-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                    {section.label}
                  </span>
                </div>
              )}

              {section.metrics.length > 0 && (
                <div
                  className={`grid gap-2 ${
                    compact
                      ? "grid-cols-2 sm:grid-cols-3"
                      : "grid-cols-2 sm:grid-cols-3 lg:grid-cols-4"
                  }`}
                >
                  {section.metrics.map((metric) => (
                    <div
                      key={metric.key}
                      className="rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2"
                    >
                      <div className="truncate text-[0.6875rem] text-ink-muted">
                        {metric.label}
                      </div>
                      <div
                        className={`tabular-nums-mono mt-0.5 text-sm font-semibold ${getToneValueClass(metric.tone)}`}
                      >
                        {metric.value}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {section.breakdowns.length > 0 && (
                <div className="mt-2.5 space-y-2 border-t border-hairline pt-2.5">
                  {section.breakdowns.map((bd) => (
                    <div
                      key={bd.key}
                      className="flex flex-wrap items-center gap-1.5"
                    >
                      <span className="text-[0.6875rem] font-medium text-ink-muted">
                        {bd.label}:
                      </span>
                      {bd.pairs.map(([k, v]) => (
                        <span
                          key={k}
                          className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary"
                        >
                          {k}: <span className="font-medium text-ink-primary">{v}</span>
                        </span>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        !report.error && (
          <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1/60 px-4 py-3 text-xs text-ink-muted">
            {String(report.status).toLowerCase() === "running"
              ? "Execução em andamento — as métricas detalhadas serão exibidas ao finalizar."
              : "Nenhuma métrica numérica detalhada foi registrada neste relatório."}
          </div>
        )
      )}

      {/* Discreet Raw JSON Accordion */}
      <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1/60">
        <button
          type="button"
          onClick={() => setShowRawJson((prev) => !prev)}
          aria-expanded={showRawJson}
          className="flex w-full items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-ink-secondary transition-colors hover:text-ink-primary"
        >
          <span className="inline-flex items-center gap-1.5">
            <Code2 className="h-3.5 w-3.5 text-ink-muted" />
            <span>{showRawJson ? "Ocultar JSON bruto" : "Ver JSON bruto"}</span>
          </span>
          {showRawJson ? (
            <ChevronDown className="h-3.5 w-3.5 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-ink-muted" />
          )}
        </button>

        {showRawJson && (
          <div className="border-t border-hairline p-3">
            <EditorialJsonView
              data={report}
              className="max-h-96 overflow-y-auto"
            />
          </div>
        )}
      </div>
    </div>
  );
}
