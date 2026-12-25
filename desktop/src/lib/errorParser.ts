import type { PipelineStep } from "./types";

export type JobErrorKind =
  | "rate_limit"
  | "credits"
  | "auth"
  | "timeout"
  | "browser"
  | "network"
  | "unknown";

export interface ParsedJobError {
  stage: PipelineStep | null;
  stageLabel: string | null;
  kind: JobErrorKind;
  code: string;
  model: string | null;
  summary: string;
  raw: string;
  suggestChangeModel: boolean;
}

const STAGE_LABELS: Record<PipelineStep, string> = {
  pipeline: "Pipeline",
  ingest: "Ingestão (ingest)",
  "fetch-jd": "Extração de JD (fetch-jd)",
  triage: "Triagem (triage)",
  "build-cv": "Geração de CV (build-cv)",
  apply: "Candidatura (apply)",
};

const KNOWN_MODEL_PREFIX_RE =
  /\b(?:openrouter\/)?((?:google|openai|anthropic|deepseek|meta-llama|qwen|mistralai|x-ai|cohere|perplexity|nvidia|minimax|moonshotai|z-ai|stepfun|xiaomi|bytedance-seed)\/[a-zA-Z0-9._:-]+)\b/i;

const EXPLICIT_MODEL_FIELD_RE =
  /['"]?model(?:_name)?['"]?\s*[:=]\s*['"]?([a-zA-Z0-9._-]+\/[a-zA-Z0-9._:-]+)['"]?/i;

function detectStage(raw: string): PipelineStep | null {
  const lower = raw.toLowerCase();
  if (
    /\bapply\b|\bapplicator\b|\bbrowser[_-]?use\b|\bformul[aá]rio\b|\bsubmit\b|\bcandidat/i.test(
      lower,
    )
  ) {
    return "apply";
  }
  if (
    /\bbuild[_-]?cv\b|\bresume[_-]?matcher\b|\bpdf\b|\btailor/i.test(lower)
  ) {
    return "build-cv";
  }
  if (/\btriage\b|\btriagem\b|\bmatch_score\b/i.test(lower)) {
    return "triage";
  }
  if (/\bfetch[_-]?jd\b|\bscraper\b|\braw_jd\b/i.test(lower)) {
    return "fetch-jd";
  }
  if (/\bingest\b|\bgmail\b/i.test(lower)) {
    return "ingest";
  }
  return null;
}

function detectErrorKind(raw: string): { kind: JobErrorKind; code: string } {
  if (
    /\b429\b|rate[\s_-]?limit|too many requests|quota exceeded|temporarily rate-limited/i.test(
      raw,
    )
  ) {
    return { kind: "rate_limit", code: "429 Rate Limit" };
  }
  if (
    /\b402\b|insufficient credits|payment required|cr[eé]ditos insuficientes|afford/i.test(
      raw,
    )
  ) {
    return { kind: "credits", code: "402 Créditos Insuficientes" };
  }
  if (
    /\b401\b|unauthori[sz]ed|invalid api key|authentication failed|api key.*invalid/i.test(
      raw,
    )
  ) {
    return { kind: "auth", code: "401 Autenticação" };
  }
  if (/\b403\b|forbidden|access denied/i.test(raw)) {
    return { kind: "auth", code: "403 Acesso Negado" };
  }
  if (
    /timed?\s*out|timeout|readtimeout|connecttimeout|deadline exceeded/i.test(
      raw,
    )
  ) {
    return { kind: "timeout", code: "Timeout" };
  }
  if (
    /playwright|chromium|cdp|websocket|target page, context or browser has been closed|err_connection_refused.*9222/i.test(
      raw,
    )
  ) {
    return { kind: "browser", code: "Playwright / Browser" };
  }
  if (
    /connection refused|connectionerror|econnrefused|dns|getaddrinfo|network|502|503|504/i.test(
      raw,
    )
  ) {
    return { kind: "network", code: "Erro de Rede / Serviço" };
  }
  return { kind: "unknown", code: "Erro na Execução" };
}

function extractModel(raw: string): string | null {
  const explicit = EXPLICIT_MODEL_FIELD_RE.exec(raw);
  if (explicit?.[1]) return explicit[1];
  const known = KNOWN_MODEL_PREFIX_RE.exec(raw);
  if (known?.[1]) return known[1];
  return null;
}

function extractCleanSummary(raw: string, code: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return code;

  // Try to extract nested JSON/dict 'message' or 'raw' field first (common in OpenRouter errors)
  const nestedMsg =
    /['"]message['"]\s*:\s*['"]([^'"]{8,220})['"]/i.exec(trimmed) ??
    /['"]detail['"]\s*:\s*['"]([^'"]{8,220})['"]/i.exec(trimmed);
  if (nestedMsg?.[1]) {
    return nestedMsg[1].replace(/\s+/g, " ").trim();
  }

  // If it's a Python traceback, prefer the last meaningful non-indented exception line
  const lines = trimmed
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  if (lines.length > 1 && /^traceback\b/i.test(lines[0])) {
    const lastLine = lines[lines.length - 1];
    return truncateLine(lastLine, 180);
  }

  // Otherwise strip trailing Python dict payload if there's a readable prefix
  const firstLine = lines[0] ?? trimmed;
  const beforeDict = firstLine.split(/\s*-\s*\{/)[0]?.trim();
  const candidate =
    beforeDict && beforeDict.length >= 12 ? beforeDict : firstLine;

  return truncateLine(candidate.replace(/\s+/g, " "), 180);
}

function truncateLine(text: string, maxLen: number): string {
  if (text.length <= maxLen) return text;
  return `${text.slice(0, maxLen - 1).trimEnd()}…`;
}

/**
 * Parses a raw `job.last_error` string (often an OpenRouter HTTP error dict or
 * Python traceback) into actionable UI metadata: stage, error code, model, and
 * clean 1-line summary.
 */
export function parseJobError(rawError: string): ParsedJobError {
  const raw = rawError.trim();
  const stage = detectStage(raw);
  const { kind, code } = detectErrorKind(raw);
  const model = extractModel(raw);
  const summary = extractCleanSummary(raw, code);

  return {
    stage,
    stageLabel: stage ? STAGE_LABELS[stage] : null,
    kind,
    code,
    model,
    summary,
    raw,
    suggestChangeModel:
      Boolean(model) ||
      kind === "rate_limit" ||
      kind === "credits" ||
      kind === "auth",
  };
}
