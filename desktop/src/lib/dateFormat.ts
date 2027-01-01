export type DateLocale = "BR" | "USA";

export const DEFAULT_DATE_LOCALE: DateLocale = "BR";

export type DateInput = string | number | Date | null | undefined;

export const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const YEAR_MONTH_RE = /^(\d{4})-(\d{2})$/;
const SQLITE_DATETIME_RE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/;

const MONTHS_USA_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

let activeDateLocale: DateLocale = DEFAULT_DATE_LOCALE;

export function getActiveDateLocale(): DateLocale {
  return activeDateLocale;
}

export function setActiveDateLocale(locale: DateLocale): void {
  activeDateLocale = locale;
}

export function fromEpochSeconds(
  epochSeconds: number | null | undefined,
): Date | null {
  if (typeof epochSeconds !== "number" || !Number.isFinite(epochSeconds)) {
    return null;
  }
  const date = new Date(epochSeconds * 1000);
  return Number.isNaN(date.getTime()) ? null : date;
}

type ParsedDate =
  | { kind: "date-only"; year: number; month: number; day: number }
  | { kind: "datetime"; date: Date };

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function pad3(n: number): string {
  return String(n).padStart(3, "0");
}

function isValidCalendarDate(year: number, month: number, day: number): boolean {
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const check = new Date(Date.UTC(year, month - 1, day));
  return (
    check.getUTCFullYear() === year &&
    check.getUTCMonth() === month - 1 &&
    check.getUTCDate() === day
  );
}

function parseDateInput(input: DateInput): ParsedDate | null {
  if (input === null || input === undefined) return null;

  if (input instanceof Date) {
    return Number.isNaN(input.getTime()) ? null : { kind: "datetime", date: input };
  }

  if (typeof input === "number") {
    if (!Number.isFinite(input)) return null;
    const date = new Date(input);
    return Number.isNaN(date.getTime()) ? null : { kind: "datetime", date };
  }

  const trimmed = input.trim();
  if (!trimmed) return null;

  const dateOnlyMatch = DATE_ONLY_RE.exec(trimmed);
  if (dateOnlyMatch) {
    const year = Number(dateOnlyMatch[1]);
    const month = Number(dateOnlyMatch[2]);
    const day = Number(dateOnlyMatch[3]);
    if (!isValidCalendarDate(year, month, day)) return null;
    return { kind: "date-only", year, month, day };
  }

  const normalized = SQLITE_DATETIME_RE.test(trimmed)
    ? trimmed.replace(" ", "T")
    : trimmed;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return null;
  return { kind: "datetime", date };
}

function extractLocalParts(parsed: ParsedDate): {
  year: number;
  month: number;
  day: number;
} {
  if (parsed.kind === "date-only") {
    return { year: parsed.year, month: parsed.month, day: parsed.day };
  }
  return {
    year: parsed.date.getFullYear(),
    month: parsed.date.getMonth() + 1,
    day: parsed.date.getDate(),
  };
}

function formatClock(
  date: Date,
  locale: DateLocale,
  includeSeconds: boolean,
  includeMs: boolean,
): string {
  const hours24 = date.getHours();
  const minutes = pad2(date.getMinutes());
  const seconds = pad2(date.getSeconds());
  const ms = pad3(date.getMilliseconds());
  const withSec = includeSeconds || includeMs;

  if (locale === "USA") {
    const period = hours24 >= 12 ? "PM" : "AM";
    const hours12 = hours24 % 12 === 0 ? 12 : hours24 % 12;
    const base = `${pad2(hours12)}:${minutes}`;
    if (includeMs) return `${base}:${seconds}.${ms} ${period}`;
    if (withSec) return `${base}:${seconds} ${period}`;
    return `${base} ${period}`;
  }

  const base = `${pad2(hours24)}:${minutes}`;
  if (includeMs) return `${base}:${seconds}.${ms}`;
  if (withSec) return `${base}:${seconds}`;
  return base;
}

export interface FormatDateOptions {
  locale?: DateLocale;
  fallback?: string;
}

export function formatDate(
  input: DateInput,
  options: FormatDateOptions = {},
): string {
  const { locale = activeDateLocale, fallback = "—" } = options;
  const parsed = parseDateInput(input);
  if (!parsed) return fallback;
  const { year, month, day } = extractLocalParts(parsed);
  if (locale === "USA") {
    return `${pad2(month)}/${pad2(day)}/${year}`;
  }
  return `${pad2(day)}/${pad2(month)}/${year}`;
}

export function formatShortDate(
  input: DateInput,
  options: FormatDateOptions = {},
): string {
  const { locale = activeDateLocale, fallback = "—" } = options;
  const parsed = parseDateInput(input);
  if (!parsed) return fallback;
  const { month, day } = extractLocalParts(parsed);
  if (locale === "USA") {
    return `${MONTHS_USA_SHORT[month - 1]} ${pad2(day)}`;
  }
  return `${pad2(day)}/${pad2(month)}`;
}

export interface FormatTimeOptions {
  locale?: DateLocale;
  seconds?: boolean;
  ms?: boolean;
  fallback?: string;
}

export function formatTime(
  input: DateInput,
  options: FormatTimeOptions = {},
): string {
  const {
    locale = activeDateLocale,
    seconds = true,
    ms = false,
    fallback = "—",
  } = options;
  const parsed = parseDateInput(input);
  if (!parsed || parsed.kind === "date-only") return fallback;
  return formatClock(parsed.date, locale, seconds, ms);
}

export interface FormatDateTimeOptions {
  locale?: DateLocale;
  seconds?: boolean;
  compact?: boolean;
  fallback?: string;
}

export function formatDateTime(
  input: DateInput,
  options: FormatDateTimeOptions = {},
): string {
  const {
    locale = activeDateLocale,
    seconds = false,
    compact = false,
    fallback = "—",
  } = options;
  const parsed = parseDateInput(input);
  if (!parsed) return fallback;
  const datePart = compact
    ? formatShortDate(input, { locale, fallback })
    : formatDate(input, { locale, fallback });
  if (parsed.kind === "date-only") {
    return datePart;
  }
  const timePart = formatClock(parsed.date, locale, seconds, false);
  return `${datePart} ${timePart}`;
}

export interface FormatRelativeDateOptions {
  locale?: DateLocale;
  now?: Date | number;
  fallback?: string;
}

export function formatRelativeDate(
  input: DateInput,
  options: FormatRelativeDateOptions = {},
): string {
  const { locale = activeDateLocale, now, fallback = "—" } = options;
  const parsed = parseDateInput(input);
  if (!parsed) return fallback;
  if (parsed.kind === "date-only") {
    return formatDate(input, { locale, fallback });
  }

  const nowMs =
    now instanceof Date
      ? now.getTime()
      : typeof now === "number"
        ? now
        : Date.now();
  const diffMs = nowMs - parsed.date.getTime();

  if (diffMs < 0) {
    return formatDateTime(parsed.date, { locale, fallback });
  }

  const diffMin = Math.floor(diffMs / 60_000);
  if (diffMin < 1) return locale === "USA" ? "just now" : "agora";
  if (diffMin < 60) {
    return locale === "USA" ? `${diffMin}m ago` : `há ${diffMin} min`;
  }
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) {
    return locale === "USA" ? `${diffHours}h ago` : `há ${diffHours}h`;
  }
  return formatDateTime(parsed.date, { locale, fallback });
}

export function formatPeriodBucket(
  bucket: string,
  options: { locale?: DateLocale } = {},
): string {
  const { locale = activeDateLocale } = options;
  const trimmed = bucket.trim();
  if (DATE_ONLY_RE.test(trimmed)) {
    return formatShortDate(trimmed, { locale, fallback: trimmed });
  }
  const ymMatch = YEAR_MONTH_RE.exec(trimmed);
  if (ymMatch) {
    const year = ymMatch[1];
    const monthNum = Number(ymMatch[2]);
    if (monthNum >= 1 && monthNum <= 12) {
      return locale === "USA"
        ? `${MONTHS_USA_SHORT[monthNum - 1]} ${year}`
        : `${pad2(monthNum)}/${year}`;
    }
  }
  return trimmed;
}
