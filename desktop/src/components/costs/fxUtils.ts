import { formatDate } from "../../lib/dateFormat";
import type { FxRateResponse } from "../../lib/types";

export const FX_IOF_STORAGE_KEY = "job_agent_costs_include_iof";

const brlFormatter = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function readIncludeIofPreference(): boolean {
  try {
    const raw = window.localStorage.getItem(FX_IOF_STORAGE_KEY);
    if (raw === null) return true;
    return raw !== "false" && raw !== "0";
  } catch {
    return true;
  }
}

export function writeIncludeIofPreference(includeIof: boolean): void {
  try {
    window.localStorage.setItem(FX_IOF_STORAGE_KEY, includeIof ? "true" : "false");
  } catch {
    // ignore storage errors in restricted environments
  }
}

export function formatBrl(value: number): string {
  // Normaliza NBSP (\u00a0) para espaço regular para consistência visual e de testes.
  return brlFormatter.format(value).replace(/\u00a0/g, " ");
}

export function formatIofPctPtBr(iofPct: number): string {
  return iofPct.toLocaleString("pt-BR", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  });
}

export function convertUsdToBrl(
  usd: number,
  rate: number,
  iofPct: number,
  includeIof: boolean,
): number {
  const multiplier = includeIof && iofPct > 0 ? 1 + iofPct / 100 : 1;
  return usd * rate * multiplier;
}

export function buildFxTooltip(
  fx: FxRateResponse,
  includeIof: boolean,
): string {
  if (fx.rate === null || !Number.isFinite(fx.rate) || fx.rate <= 0) {
    return "";
  }
  const dateLabel = fx.rate_date ? formatDate(fx.rate_date) : "—";
  const rateLabel = formatBrl(fx.rate);
  const iofLabel =
    includeIof && fx.iof_pct > 0
      ? `IOF ${formatIofPctPtBr(fx.iof_pct)}% incluído`
      : "sem IOF";
  return `Cotação USD/BRL de ${dateLabel}: ${rateLabel} · ${iofLabel} · não considera spread bancário`;
}

export interface BrlAnnotation {
  text: string;
  compactText: string;
  title: string;
}

export function formatUsdBrlAnnotation(
  usd: number | null | undefined,
  fx: FxRateResponse | null,
  includeIof: boolean,
): BrlAnnotation | null {
  if (
    !fx ||
    fx.rate === null ||
    !Number.isFinite(fx.rate) ||
    fx.rate <= 0 ||
    usd === null ||
    usd === undefined ||
    !Number.isFinite(usd)
  ) {
    return null;
  }

  const brl = convertUsdToBrl(usd, fx.rate, fx.iof_pct, includeIof);
  const formatted = formatBrl(brl);
  const hasIof = includeIof && fx.iof_pct > 0;
  const text = hasIof
    ? `~ ${formatted} (c/ IOF ${formatIofPctPtBr(fx.iof_pct)}%)`
    : `~ ${formatted}`;
  const compactText = `~ ${formatted}`;

  return {
    text,
    compactText,
    title: buildFxTooltip(fx, includeIof),
  };
}
