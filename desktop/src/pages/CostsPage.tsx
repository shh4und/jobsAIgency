import {
  AlertCircle,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Layers,
  Loader2,
  RefreshCw,
  RotateCcw,
  TerminalSquare,
  TrendingUp,
  Wallet,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BrlHint } from "../components/costs/BrlHint";
import { CostsActionsMenu } from "../components/costs/CostsActionsMenu";
import {
  buildFxTooltip,
  formatBrl,
  formatIofPctPtBr,
  readIncludeIofPreference,
  writeIncludeIofPreference,
} from "../components/costs/fxUtils";
import { formatEventCostUsd } from "../components/LiveLogDrawer";
import { Select } from "../components/Select";
import { ApiError, api, type CostsBackfillResponse } from "../lib/api";
import {
  formatDate,
  formatDateTime,
  formatPeriodBucket,
} from "../lib/dateFormat";
import { pushNotification } from "../lib/notifications";
import type {
  CostGroupBy,
  CostsSummaryResponse,
  FxRateResponse,
  LlmUsageEventsResponse,
  OpenRouterCreditsResponse,
} from "../lib/types";

export interface CostsPageProps {
  refreshSignal?: number;
  onNavigateToSession?: (sessionId: string) => void;
}

type QuickRangeId = "today" | "7d" | "30d" | "all" | "custom";

const EVENTS_PAGE_SIZE = 50;

const DEFAULT_STAGES = ["triage", "build-cv", "apply"] as const;

export const STAGE_META: Record<
  string,
  { label: string; badgeClass: string; barClass: string }
> = {
  triage: {
    label: "Triagem",
    badgeClass: "border-status-info/35 bg-status-info/12 text-status-info-fg",
    barClass: "bg-status-info",
  },
  "build-cv": {
    label: "Build CV",
    badgeClass: "border-accent/35 bg-accent-subtle text-accent",
    barClass: "bg-accent",
  },
  apply: {
    label: "Apply",
    badgeClass: "border-status-ok/35 bg-status-ok/12 text-status-ok-fg",
    barClass: "bg-status-ok",
  },
  jev: {
    label: "Jev Guard",
    badgeClass: "border-status-warn/35 bg-status-warn/12 text-status-warn-fg",
    barClass: "bg-status-warn",
  },
  "master-cv": {
    label: "Master CV",
    badgeClass: "border-accent/35 bg-accent-subtle text-accent",
    barClass: "bg-accent",
  },
  "cover-letter": {
    label: "Cover Letter",
    badgeClass: "border-status-info/35 bg-status-info/12 text-status-info-fg",
    barClass: "bg-status-info",
  },
  "interview-prep": {
    label: "Interview Prep",
    badgeClass: "border-status-warn/35 bg-status-warn/12 text-status-warn-fg",
    barClass: "bg-status-warn",
  },
  "onboarding-profile": {
    label: "Onboarding Perfil",
    badgeClass: "border-hairline bg-surface-2 text-ink-secondary",
    barClass: "bg-ink-secondary",
  },
  "onboarding-questions": {
    label: "Onboarding Q&A",
    badgeClass: "border-hairline bg-surface-2 text-ink-secondary",
    barClass: "bg-ink-secondary",
  },
};

export function getStageMeta(stage: string) {
  const key = stage.trim().toLowerCase();
  return (
    STAGE_META[key] ?? {
      label: stage || "Outro",
      badgeClass: "border-hairline bg-surface-2 text-ink-secondary",
      barClass: "bg-ink-secondary",
    }
  );
}

function toIsoDateLocal(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function computeQuickRangeDates(
  range: Exclude<QuickRangeId, "custom">,
): { dateFrom: string; dateTo: string } {
  if (range === "all") {
    return { dateFrom: "", dateTo: "" };
  }
  const now = new Date();
  const today = toIsoDateLocal(now);
  if (range === "today") {
    return { dateFrom: today, dateTo: today };
  }
  const start = new Date(now);
  start.setDate(start.getDate() - (range === "7d" ? 6 : 29));
  return { dateFrom: toIsoDateLocal(start), dateTo: today };
}

function formatUsd4(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "$0.0000";
  }
  if (value > 0 && value < 0.0001) {
    return formatEventCostUsd(value);
  }
  return `$${value.toFixed(4)}`;
}

function formatUsdBalance(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return `$${value.toFixed(2)}`;
}

function formatInt(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "0";
  }
  return Math.round(value).toLocaleString("pt-BR");
}

function formatEventTimestamp(ts: string): string {
  if (!ts) return "—";
  return formatDateTime(ts, { seconds: true, fallback: ts.slice(0, 19) });
}

function formatError(err: unknown): string {
  if (err instanceof ApiError) {
    return `${err.message} (HTTP ${err.status})`;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "Erro inesperado ao carregar dados de custos.";
}

export function CostsPage({
  refreshSignal = 0,
  onNavigateToSession,
}: CostsPageProps) {
  const [quickRange, setQuickRange] = useState<QuickRangeId>("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [modelFilter, setModelFilter] = useState("all");
  const [stageFilter, setStageFilter] = useState("all");
  const [groupBy, setGroupBy] = useState<CostGroupBy>("day");
  const [eventsOffset, setEventsOffset] = useState(0);

  const [summary, setSummary] = useState<CostsSummaryResponse | null>(null);
  const [eventsData, setEventsData] = useState<LlmUsageEventsResponse | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [backfilling, setBackfilling] = useState(false);

  const [credits, setCredits] = useState<OpenRouterCreditsResponse | null>(
    null,
  );
  const [creditsLoading, setCreditsLoading] = useState(false);

  const [fxRate, setFxRate] = useState<FxRateResponse | null>(null);
  const [includeIof, setIncludeIof] = useState<boolean>(() =>
    readIncludeIofPreference(),
  );

  const handleToggleIof = useCallback(() => {
    setIncludeIof((prev) => {
      const next = !prev;
      writeIncludeIofPreference(next);
      return next;
    });
  }, []);

  const fetchData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      const commonParams = {
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        model: modelFilter !== "all" ? modelFilter : undefined,
        stage: stageFilter !== "all" ? stageFilter : undefined,
      };
      try {
        const [summaryRes, eventsRes] = await Promise.all([
          api.getCostsSummary({ ...commonParams, group_by: groupBy }, signal),
          api.listCostEvents(
            {
              ...commonParams,
              limit: EVENTS_PAGE_SIZE,
              offset: eventsOffset,
            },
            signal,
          ),
        ]);
        if (signal?.aborted) return;
        setSummary(summaryRes);
        setEventsData(eventsRes);
      } catch (err) {
        if (signal?.aborted) return;
        const message = formatError(err);
        setError(message);
        pushNotification({
          category: "system",
          kind: "error",
          title: "Falha ao carregar custos",
          body: message,
        });
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
        }
      }
    },
    [dateFrom, dateTo, modelFilter, stageFilter, groupBy, eventsOffset],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchData(controller.signal);
    return () => controller.abort();
  }, [fetchData, refreshSignal]);

  const fetchCredits = useCallback(async (signal?: AbortSignal) => {
    setCreditsLoading(true);
    try {
      const res = await api.getOpenRouterCredits(signal);
      if (!signal?.aborted) {
        setCredits(res);
      }
    } catch {
      if (!signal?.aborted) {
        setCredits({
          configured: true,
          available: false,
          error: "Não foi possível consultar a OpenRouter.",
        });
      }
    } finally {
      if (!signal?.aborted) {
        setCreditsLoading(false);
      }
    }
  }, []);

  const fetchFxRate = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await api.getFxRate(signal);
      if (!signal?.aborted) {
        setFxRate(res);
      }
    } catch {
      // Falha silenciosa: não quebra a tela nem exibe anotações BRL.
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCredits(controller.signal);
    void fetchFxRate(controller.signal);
    return () => controller.abort();
  }, [fetchCredits, fetchFxRate]);

  const handleRefreshAll = useCallback(() => {
    void Promise.all([fetchData(), fetchCredits(), fetchFxRate()]);
  }, [fetchData, fetchCredits, fetchFxRate]);

  const handleQuickRange = useCallback(
    (range: Exclude<QuickRangeId, "custom">) => {
      const next = computeQuickRangeDates(range);
      setQuickRange(range);
      setDateFrom(next.dateFrom);
      setDateTo(next.dateTo);
      setEventsOffset(0);
    },
    [],
  );

  const hasActiveFilters =
    quickRange !== "all" ||
    dateFrom !== "" ||
    dateTo !== "" ||
    modelFilter !== "all" ||
    stageFilter !== "all";

  const handleClearFilters = useCallback(() => {
    setQuickRange("all");
    setDateFrom("");
    setDateTo("");
    setModelFilter("all");
    setStageFilter("all");
    setEventsOffset(0);
  }, []);

  const handleToggleStageFilter = useCallback((stageName: string) => {
    setStageFilter((prev) => (prev === stageName ? "all" : stageName));
    setEventsOffset(0);
  }, []);

  const handleToggleModelFilter = useCallback((modelName: string) => {
    setModelFilter((prev) => (prev === modelName ? "all" : modelName));
    setEventsOffset(0);
  }, []);

  const handleBackfill = useCallback(async () => {
    setBackfilling(true);
    try {
      const res: CostsBackfillResponse = await api.backfillCosts();
      pushNotification({
        category: "system",
        kind: "success",
        title: "Logs históricos importados",
        body: `${res.inserted} novos eventos importados (${res.sessions_scanned} sessões verificadas, ${res.skipped} já registrados).`,
      });
      setEventsOffset(0);
      await fetchData();
    } catch (err) {
      pushNotification({
        category: "system",
        kind: "error",
        title: "Falha ao importar logs históricos",
        body: formatError(err),
      });
    } finally {
      setBackfilling(false);
    }
  }, [fetchData]);

  const stageOptions = useMemo(() => {
    const set = new Set<string>(DEFAULT_STAGES);
    for (const s of summary?.available_stages ?? []) {
      if (s.trim()) set.add(s.trim());
    }
    return Array.from(set);
  }, [summary?.available_stages]);

  const modelOptions = useMemo(
    () => summary?.available_models ?? [],
    [summary?.available_models],
  );

  const maxSeriesCost = useMemo(() => {
    const vals = (summary?.series ?? []).map((pt) => pt.cost_usd);
    return Math.max(...vals, 0);
  }, [summary?.series]);

  const avgSeriesCost = useMemo(() => {
    const pts = summary?.series ?? [];
    if (pts.length === 0) return 0;
    const sum = pts.reduce((acc, pt) => acc + pt.cost_usd, 0);
    return sum / pts.length;
  }, [summary?.series]);

  const avgSeriesPct = useMemo(() => {
    if (maxSeriesCost <= 0 || avgSeriesCost <= 0) return 0;
    return Math.max(0, Math.min(100, (avgSeriesCost / maxSeriesCost) * 100));
  }, [avgSeriesCost, maxSeriesCost]);

  const openRouterDisplayUsd = useMemo(() => {
    if (!credits?.available) return null;
    if (
      credits.remaining_credits !== null &&
      credits.remaining_credits !== undefined
    ) {
      return credits.remaining_credits;
    }
    if (
      credits.limit_remaining !== null &&
      credits.limit_remaining !== undefined
    ) {
      return credits.limit_remaining;
    }
    if (credits.total_usage !== null && credits.total_usage !== undefined) {
      return credits.total_usage;
    }
    return null;
  }, [credits]);

  const iofPct = fxRate?.iof_pct ?? 3.5;
  const hasValidFx =
    fxRate !== null &&
    fxRate.rate !== null &&
    Number.isFinite(fxRate.rate) &&
    fxRate.rate > 0;

  const totalEvents = eventsData?.total ?? 0;
  const events = eventsData?.items ?? [];
  const hasPrevEvents = eventsOffset > 0;
  const hasNextEvents = eventsOffset + events.length < totalEvents;
  const isRefreshing = loading || creditsLoading;

  return (
    <div className="h-full overflow-y-auto bg-canvas text-ink-primary">
      <div className="mx-auto max-w-[1360px] space-y-6 px-6 py-5">
        {/* Clean Utility Bar: OpenRouter Balance + Cached FX Rate + IOF Toggle + Unified Refresh & Overflow Menu */}
        <section className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* OpenRouter live balance pill */}
            <button
              type="button"
              onClick={() => void fetchCredits()}
              disabled={creditsLoading}
              title={
                credits?.available
                  ? `Créditos totais: ${formatUsdBalance(credits.total_credits)} · Uso total: ${formatUsdBalance(credits.total_usage)} — clique para atualizar`
                  : credits?.error || "Consultar saldo ao vivo na OpenRouter"
              }
              className="inline-flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs transition-colors hover:border-hairline-strong hover:bg-surface-2 disabled:opacity-60"
            >
              {creditsLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
              ) : (
                <Wallet
                  className={`h-3.5 w-3.5 ${
                    credits?.available ? "text-status-ok" : "text-ink-muted"
                  }`}
                />
              )}
              <span className="text-ink-secondary">OpenRouter:</span>
              {credits?.available ? (
                <>
                  <span className="tabular-nums-mono font-medium text-status-ok-fg">
                    {credits.remaining_credits !== null &&
                    credits.remaining_credits !== undefined
                      ? `${formatUsdBalance(credits.remaining_credits)} restantes`
                      : credits.limit_remaining !== null &&
                          credits.limit_remaining !== undefined
                        ? `${formatUsdBalance(credits.limit_remaining)} restantes`
                        : `${formatUsdBalance(credits.total_usage)} usados`}
                  </span>
                  <BrlHint
                    usd={openRouterDisplayUsd}
                    fx={fxRate}
                    includeIof={includeIof}
                    compact
                  />
                </>
              ) : credits && !credits.configured ? (
                <span className="text-ink-muted">chave não configurada</span>
              ) : (
                <span className="text-ink-muted">indisponível</span>
              )}
            </button>

            {/* Cached FX Rate indicator (no manual force-refresh button) */}
            {hasValidFx && fxRate && fxRate.rate !== null && (
              <div
                title={buildFxTooltip(fxRate, includeIof)}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-secondary"
              >
                <span className="tabular-nums-mono">
                  1 USD ≈ {formatBrl(fxRate.rate)}
                </span>
                {fxRate.rate_date && (
                  <span className="tabular-nums-mono text-ink-muted">
                    · {formatDate(fxRate.rate_date)}
                  </span>
                )}
                {fxRate.stale && (
                  <span className="rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg">
                    desatualizada
                  </span>
                )}
              </div>
            )}

            {/* IOF toggle */}
            {hasValidFx && (
              <label className="inline-flex cursor-pointer select-none items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-secondary transition-colors hover:border-hairline-strong">
                <input
                  type="checkbox"
                  role="switch"
                  aria-checked={includeIof}
                  checked={includeIof}
                  onChange={handleToggleIof}
                  className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                />
                <span>Incluir IOF ({formatIofPctPtBr(iofPct)}%)</span>
              </label>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleRefreshAll}
              disabled={isRefreshing}
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
              />
              <span>Atualizar</span>
            </button>

            <CostsActionsMenu
              backfilling={backfilling}
              onBackfill={() => void handleBackfill()}
            />
          </div>
        </section>

        {/* Empty-state error fallback (transient feedback goes via ToastStack) */}
        {error && !summary && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-[var(--radius-card)] border border-status-err/35 bg-status-err/10 px-3.5 py-2.5 text-xs text-status-err"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* Top KPI Strip: Fixed Rolling Windows */}
        <section className="grid grid-cols-1 border-b border-hairline pb-6 sm:grid-cols-3 sm:divide-x sm:divide-hairline">
          <div className="flex flex-col justify-between px-4 py-3 first:pl-1">
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Hoje ($)
            </span>
            <div className="mt-2 flex flex-col gap-0.5">
              <span className="font-editorial tabular-data text-3xl font-normal tracking-tight text-ink-primary">
                {loading && !summary ? "…" : formatUsd4(summary?.today_usd)}
              </span>
              {(!loading || summary) && (
                <BrlHint
                  usd={summary?.today_usd}
                  fx={fxRate}
                  includeIof={includeIof}
                />
              )}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Consumo acumulado no dia atual (UTC)
            </p>
          </div>

          <div className="flex flex-col justify-between px-4 py-3">
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Últimos 7 dias ($)
            </span>
            <div className="mt-2 flex flex-col gap-0.5">
              <span className="font-editorial tabular-data text-3xl font-normal tracking-tight text-ink-primary">
                {loading && !summary ? "…" : formatUsd4(summary?.week_usd)}
              </span>
              {(!loading || summary) && (
                <BrlHint
                  usd={summary?.week_usd}
                  fx={fxRate}
                  includeIof={includeIof}
                />
              )}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Janela móvel dos últimos 7 dias (UTC)
            </p>
          </div>

          <div className="flex flex-col justify-between px-4 py-3">
            <span className="text-xs font-medium uppercase tracking-[0.08em] text-ink-secondary">
              Últimos 30 dias ($)
            </span>
            <div className="mt-2 flex flex-col gap-0.5">
              <span className="font-editorial tabular-data text-3xl font-normal tracking-tight text-ink-primary">
                {loading && !summary ? "…" : formatUsd4(summary?.month_usd)}
              </span>
              {(!loading || summary) && (
                <BrlHint
                  usd={summary?.month_usd}
                  fx={fxRate}
                  includeIof={includeIof}
                />
              )}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Janela móvel dos últimos 30 dias (UTC)
            </p>
          </div>
        </section>

        {/* Coupled Filter Bar + Total Filtrado ($) KPI */}
        <section className="editorial-grid divide-y divide-hairline">
          <div className="flex flex-wrap items-end justify-between gap-3 px-4 py-3.5">
            {/* Quick Range Buttons */}
            <div className="space-y-1.5">
              <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Período rápido
              </span>
              <div className="inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5">
                {(
                  [
                    { id: "today", label: "Hoje" },
                    { id: "7d", label: "7d" },
                    { id: "30d", label: "30d" },
                    { id: "all", label: "Tudo" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={quickRange === item.id}
                    onClick={() => handleQuickRange(item.id)}
                    className={`rounded-[3px] px-2.5 py-1 text-xs font-medium transition-colors ${
                      quickRange === item.id
                        ? "bg-surface-2 text-ink-primary"
                        : "text-ink-muted hover:text-ink-secondary"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Custom date_from / date_to */}
            <div className="flex flex-wrap items-end gap-2">
              <label className="space-y-1">
                <span className="flex items-center gap-1 text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  <Calendar className="h-3 w-3" />
                  De (UTC)
                </span>
                <input
                  type="date"
                  aria-label="Data inicial"
                  value={dateFrom}
                  onChange={(e) => {
                    setQuickRange("custom");
                    setDateFrom(e.target.value);
                    setEventsOffset(0);
                  }}
                  className="tabular-nums-mono h-8 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                />
              </label>

              <label className="space-y-1">
                <span className="flex items-center gap-1 text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  <Calendar className="h-3 w-3" />
                  Até (UTC)
                </span>
                <input
                  type="date"
                  aria-label="Data final"
                  value={dateTo}
                  onChange={(e) => {
                    setQuickRange("custom");
                    setDateTo(e.target.value);
                    setEventsOffset(0);
                  }}
                  className="tabular-nums-mono h-8 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                />
              </label>
            </div>

            {/* Model filter */}
            <div className="min-w-[180px] space-y-1">
              <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Modelo
              </span>
              <Select
                aria-label="Filtrar por modelo"
                value={modelFilter}
                onChange={(e) => {
                  setModelFilter(e.target.value);
                  setEventsOffset(0);
                }}
                className="h-8 w-full border border-hairline bg-canvas px-2.5 text-xs text-ink-primary"
              >
                <option value="all">Todos os modelos</option>
                {modelOptions.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </Select>
            </div>

            {/* Stage filter — displays STAGE_META.label */}
            <div className="min-w-[150px] space-y-1">
              <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Etapa
              </span>
              <Select
                aria-label="Filtrar por etapa"
                value={stageFilter}
                onChange={(e) => {
                  setStageFilter(e.target.value);
                  setEventsOffset(0);
                }}
                className="h-8 w-full border border-hairline bg-canvas px-2.5 text-xs text-ink-primary"
              >
                <option value="all">Todas as etapas</option>
                {stageOptions.map((st) => (
                  <option key={st} value={st}>
                    {getStageMeta(st).label}
                  </option>
                ))}
              </Select>
            </div>

            {/* Group By toggle */}
            <div className="space-y-1.5">
              <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                Agrupamento
              </span>
              <div className="inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5">
                {(
                  [
                    { id: "day", label: "Diário" },
                    { id: "week", label: "Semanal" },
                    { id: "month", label: "Mensal" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    aria-pressed={groupBy === item.id}
                    onClick={() => setGroupBy(item.id)}
                    className={`rounded-[3px] px-2.5 py-1 text-xs font-medium transition-colors ${
                      groupBy === item.id
                        ? "bg-surface-2 text-ink-primary"
                        : "text-ink-muted hover:text-ink-secondary"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Clear filters button */}
            {hasActiveFilters && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-2 hover:text-ink-primary"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>Limpar filtros</span>
              </button>
            )}
          </div>

          {/* Total Filtrado ($) directly paired with Filters */}
          <div className="flex flex-wrap items-center justify-between gap-4 bg-surface-1/60 px-4 py-3">
            <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
              <div>
                <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-secondary">
                  Total Filtrado ($)
                </span>
                <div className="mt-0.5 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
                  <span className="font-editorial tabular-data text-2xl font-normal tracking-tight text-accent">
                    {loading && !summary ? "…" : formatUsd4(summary?.total_usd)}
                  </span>
                  {(!loading || summary) && (
                    <BrlHint
                      usd={summary?.total_usd}
                      fx={fxRate}
                      includeIof={includeIof}
                    />
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-ink-muted">
                <span className="tabular-nums-mono">
                  <strong className="font-medium text-ink-secondary">
                    {formatInt(summary?.total_calls)}
                  </strong>{" "}
                  chamadas
                </span>
                <span className="tabular-nums-mono">
                  {formatInt(summary?.total_input_tokens)} in ·{" "}
                  {formatInt(summary?.total_output_tokens)} out
                </span>
              </div>
            </div>

            {/* Active cross-filter chips */}
            {(stageFilter !== "all" || modelFilter !== "all") && (
              <div className="flex flex-wrap items-center gap-1.5">
                {stageFilter !== "all" && (
                  <button
                    type="button"
                    onClick={() => handleToggleStageFilter(stageFilter)}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2 py-0.5 text-[0.6875rem] font-medium text-accent transition-colors hover:bg-accent/15"
                  >
                    <span>Etapa: {getStageMeta(stageFilter).label}</span>
                    <X className="h-3 w-3" />
                  </button>
                )}
                {modelFilter !== "all" && (
                  <button
                    type="button"
                    onClick={() => handleToggleModelFilter(modelFilter)}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2 py-0.5 font-mono text-[0.6875rem] font-medium text-accent transition-colors hover:bg-accent/15"
                  >
                    <span className="max-w-[200px] truncate">{modelFilter}</span>
                    <X className="h-3 w-3 shrink-0" />
                  </button>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Time-series Breakdown — Bounded Height + Horizontal Scroll */}
        <section className="editorial-rule space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-accent" />
              <h3 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                Evolução de Gastos (
                {groupBy === "day"
                  ? "Diário"
                  : groupBy === "week"
                    ? "Semanal"
                    : "Mensal"}
                )
              </h3>
            </div>
            <div className="tabular-nums-mono flex flex-wrap items-center gap-3 text-xs text-ink-muted">
              {(summary?.series ?? []).length > 0 && (
                <span className="inline-flex items-center gap-1.5 text-ink-secondary">
                  <span
                    aria-hidden="true"
                    className="inline-block h-3 w-px border-l border-dashed border-ink-secondary/75"
                  />
                  <span>Média: {formatUsd4(avgSeriesCost)}/período</span>
                </span>
              )}
              <span>
                {(summary?.series ?? []).length} período
                {(summary?.series ?? []).length === 1 ? "" : "s"}
              </span>
            </div>
          </div>

          {(summary?.series ?? []).length === 0 ? (
            <div className="border-y border-hairline bg-surface-1/40 px-4 py-8 text-center text-xs text-ink-muted">
              Nenhum dado de custo encontrado para os filtros selecionados.
            </div>
          ) : (
            <div className="editorial-grid overflow-x-auto px-4 py-3">
              <div className="min-w-[520px]">
                {/* Column labels */}
                <div className="mb-2 grid grid-cols-[100px_1fr_84px_82px_68px] items-center gap-3 border-b border-hairline pb-1.5 text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  <span>Período</span>
                  <span>Distribuição</span>
                  <span className="text-right">Custo</span>
                  <span className="text-right">$/call</span>
                  <span className="text-right">Chamadas</span>
                </div>

                <div
                  data-testid="costs-series-scroll"
                  className="relative max-h-[320px] space-y-2 overflow-y-auto py-1 pr-1"
                >
                  {(summary?.series ?? []).map((pt) => {
                    const widthPct =
                      maxSeriesCost > 0
                        ? Math.max(
                            2,
                            Math.round((pt.cost_usd / maxSeriesCost) * 100),
                          )
                        : 0;
                    const costPerCall = pt.calls > 0 ? pt.cost_usd / pt.calls : 0;
                    return (
                      <div
                        key={pt.bucket}
                        className="grid grid-cols-[100px_1fr_84px_82px_68px] items-center gap-3 text-xs"
                      >
                        <span
                          title={pt.bucket}
                          className="tabular-nums-mono text-xs text-ink-secondary"
                        >
                          {formatPeriodBucket(pt.bucket)}
                        </span>
                        <div className="relative flex h-4 items-center">
                          <div className="h-[5px] w-full overflow-hidden rounded-none bg-track">
                            <div
                              className="h-full rounded-none bg-accent transition-all duration-300"
                              style={{ width: `${widthPct}%` }}
                            />
                          </div>
                          {avgSeriesPct > 0 && (
                            <span
                              aria-hidden="true"
                              title={`Média do período: ${formatUsd4(avgSeriesCost)}`}
                              className="pointer-events-none absolute inset-y-0 border-l border-dashed border-ink-secondary/60"
                              style={{ left: `${avgSeriesPct}%` }}
                            />
                          )}
                        </div>
                        <span className="tabular-nums-mono text-right text-xs font-medium text-ink-primary">
                          {formatUsd4(pt.cost_usd)}
                        </span>
                        <span className="tabular-nums-mono text-right text-xs text-ink-secondary">
                          {formatUsd4(costPerCall)}
                        </span>
                        <span className="tabular-nums-mono text-right text-xs text-ink-muted">
                          {pt.calls} call{pt.calls === 1 ? "" : "s"}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </section>

        {/* Breakdown Grid: By Stage + By Model (Share-normalized + Clickable Cross-filtering) */}
        <section className="grid grid-cols-1 gap-8 lg:grid-cols-2">
          {/* Cost by Stage */}
          <div className="editorial-rule space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Layers className="h-4 w-4 text-accent" />
                <h3 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Custo por Etapa
                </h3>
              </div>
              <span className="text-[0.6875rem] text-ink-muted">
                Clique para filtrar
              </span>
            </div>

            {(summary?.by_stage ?? []).length === 0 ? (
              <p className="py-6 text-center text-xs text-ink-muted">
                Sem custos registrados por etapa.
              </p>
            ) : (
              <div className="space-y-2">
                {(summary?.by_stage ?? []).map((row) => {
                  const stageName = row.stage ?? "other";
                  const meta = getStageMeta(stageName);
                  const isActive = stageFilter === stageName;
                  const shareNum =
                    summary && summary.total_usd > 0
                      ? (row.cost_usd / summary.total_usd) * 100
                      : 0;
                  const shareLabel = shareNum.toFixed(1);
                  const barWidthPct =
                    row.cost_usd > 0
                      ? Math.max(2, Math.min(100, shareNum))
                      : 0;
                  return (
                    <button
                      key={stageName}
                      type="button"
                      aria-pressed={isActive}
                      onClick={() => handleToggleStageFilter(stageName)}
                      className={`block w-full space-y-1.5 rounded-[var(--radius-control)] px-2 py-1.5 text-left transition-colors ${
                        isActive
                          ? "bg-accent-subtle/60 ring-1 ring-accent"
                          : "hover:bg-surface-2/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="flex min-w-0 items-center gap-2">
                          <span
                            className={`shrink-0 rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${meta.badgeClass}`}
                          >
                            {meta.label}
                          </span>
                          <span className="tabular-nums-mono truncate text-xs text-ink-muted">
                            {formatInt(row.calls)} chamadas ·{" "}
                            {formatInt(row.input_tokens)} in /{" "}
                            {formatInt(row.output_tokens)} out
                          </span>
                        </div>
                        <div className="flex shrink-0 items-baseline gap-2">
                          <span className="tabular-nums-mono font-medium text-ink-primary">
                            {formatUsd4(row.cost_usd)}
                          </span>
                          <BrlHint
                            usd={row.cost_usd}
                            fx={fxRate}
                            includeIof={includeIof}
                            compact
                          />
                          <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                            {shareLabel}%
                          </span>
                        </div>
                      </div>
                      <div className="h-[5px] w-full overflow-hidden rounded-none bg-track">
                        <div
                          data-testid={`stage-bar-${stageName}`}
                          className={`h-full rounded-none transition-all duration-300 ${meta.barClass}`}
                          style={{ width: `${barWidthPct}%` }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Cost by Model */}
          <div className="editorial-rule space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-accent" />
                <h3 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Custo por Modelo
                </h3>
              </div>
              <span className="text-[0.6875rem] text-ink-muted">
                Clique para filtrar
              </span>
            </div>

            {(summary?.by_model ?? []).length === 0 ? (
              <p className="py-6 text-center text-xs text-ink-muted">
                Sem custos registrados por modelo.
              </p>
            ) : (
              <div className="space-y-2">
                {(summary?.by_model ?? []).map((row) => {
                  const modelName = row.model ?? "unknown";
                  const isActive = modelFilter === modelName;
                  const shareNum =
                    summary && summary.total_usd > 0
                      ? (row.cost_usd / summary.total_usd) * 100
                      : 0;
                  const shareLabel = shareNum.toFixed(1);
                  const barWidthPct =
                    row.cost_usd > 0
                      ? Math.max(2, Math.min(100, shareNum))
                      : 0;
                  return (
                    <button
                      key={modelName}
                      type="button"
                      aria-pressed={isActive}
                      onClick={() => handleToggleModelFilter(modelName)}
                      className={`block w-full space-y-1.5 rounded-[var(--radius-control)] px-2 py-1.5 text-left transition-colors ${
                        isActive
                          ? "bg-accent-subtle/60 ring-1 ring-accent"
                          : "hover:bg-surface-2/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="min-w-0 flex-1">
                          <div
                            className="truncate font-mono text-xs font-medium text-ink-primary"
                            title={modelName}
                          >
                            {modelName}
                          </div>
                          <div className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                            {formatInt(row.calls)} chamadas ·{" "}
                            {formatInt(row.input_tokens)} in /{" "}
                            {formatInt(row.output_tokens)} out
                          </div>
                        </div>
                        <div className="flex shrink-0 items-baseline gap-2">
                          <span className="tabular-nums-mono font-medium text-ink-primary">
                            {formatUsd4(row.cost_usd)}
                          </span>
                          <BrlHint
                            usd={row.cost_usd}
                            fx={fxRate}
                            includeIof={includeIof}
                            compact
                          />
                          <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                            {shareLabel}%
                          </span>
                        </div>
                      </div>
                      <div className="h-[5px] w-full overflow-hidden rounded-none bg-track">
                        <div
                          data-testid={`model-bar-${modelName}`}
                          className="h-full rounded-none bg-status-ok transition-all duration-300"
                          style={{ width: `${barWidthPct}%` }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* Recent Billable Events Table */}
        <section className="editorial-rule space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                Eventos Faturáveis Recentes
              </h3>
              <p className="editorial-byline mt-0.5 text-xs">
                Chamadas LLM individuais registradas no banco local
              </p>
            </div>
            <span className="tabular-nums-mono text-xs text-ink-secondary">
              {formatInt(totalEvents)} evento{totalEvents === 1 ? "" : "s"}
            </span>
          </div>

          <div className="editorial-grid overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-hairline bg-surface-2/40 text-[0.6875rem] font-medium uppercase tracking-[0.06em] text-ink-muted">
                  <th className="px-4 py-2.5">Data / Hora</th>
                  <th className="px-3 py-2.5">Etapa</th>
                  <th className="px-3 py-2.5">Evento</th>
                  <th className="px-3 py-2.5">Modelo</th>
                  <th className="px-3 py-2.5 text-right">Tokens (in / out)</th>
                  <th className="px-4 py-2.5 text-right">Custo ($)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {events.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6}
                      className="px-4 py-8 text-center text-xs text-ink-muted"
                    >
                      {loading
                        ? "Carregando eventos..."
                        : "Nenhum evento faturável encontrado."}
                    </td>
                  </tr>
                ) : (
                  events.map((evt) => {
                    const stageMeta = getStageMeta(evt.stage);
                    return (
                      <tr
                        key={evt.id}
                        className="transition-colors hover:bg-surface-2/35"
                      >
                        <td className="tabular-nums-mono whitespace-nowrap px-4 py-2 text-xs text-ink-meta">
                          {formatEventTimestamp(evt.ts)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          <span
                            className={`inline-flex rounded-[var(--radius-control)] border px-1.5 py-0.5 text-[0.6875rem] font-medium ${stageMeta.badgeClass}`}
                          >
                            {stageMeta.label}
                          </span>
                        </td>
                        <td className="max-w-[260px] px-3 py-2">
                          <div
                            className="truncate text-ink-primary"
                            title={evt.event_name}
                          >
                            {evt.event_name}
                          </div>
                          {evt.session_id && onNavigateToSession && (
                            <button
                              type="button"
                              onClick={() => onNavigateToSession(evt.session_id!)}
                              className="mt-0.5 inline-flex items-center gap-1 font-mono text-[0.6875rem] text-ink-muted hover:text-accent"
                              title={`Abrir sessão ${evt.session_id}`}
                            >
                              <TerminalSquare className="h-2.5 w-2.5" />
                              <span className="truncate">{evt.session_id}</span>
                            </button>
                          )}
                        </td>
                        <td className="max-w-[220px] truncate px-3 py-2 font-mono text-xs text-ink-secondary">
                          {evt.model || "—"}
                        </td>
                        <td className="tabular-nums-mono whitespace-nowrap px-3 py-2 text-right text-xs text-ink-meta">
                          {evt.input_tokens !== null ||
                          evt.output_tokens !== null
                            ? `${formatInt(evt.input_tokens)} / ${formatInt(evt.output_tokens)}`
                            : "—"}
                        </td>
                        <td className="tabular-nums-mono whitespace-nowrap px-4 py-2 text-right font-medium text-status-ok-fg">
                          {formatUsd4(evt.cost_usd)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {totalEvents > EVENTS_PAGE_SIZE && (
            <div className="flex items-center justify-between border-t border-hairline bg-surface-1 px-4 py-2.5 text-xs text-ink-secondary">
              <span className="tabular-nums-mono text-xs">
                Exibindo {eventsOffset + 1}–{eventsOffset + events.length} de{" "}
                {formatInt(totalEvents)}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={!hasPrevEvents || loading}
                  onClick={() =>
                    setEventsOffset((prev) =>
                      Math.max(0, prev - EVENTS_PAGE_SIZE),
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  <span>Anterior</span>
                </button>
                <button
                  type="button"
                  disabled={!hasNextEvents || loading}
                  onClick={() =>
                    setEventsOffset((prev) => prev + EVENTS_PAGE_SIZE)
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <span>Próxima</span>
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
