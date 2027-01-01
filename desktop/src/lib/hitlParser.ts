export interface ParsedHitlReason {
  summary: string;
  chips: string[];
  isTruncatable: boolean;
}

const MAX_CHIPS = 6;

const KNOWN_BLOCKER_PATTERNS: Array<{ pattern: RegExp; label: string }> = [
  { pattern: /\b(re)?captcha\b|\bhcaptcha\b|\bturnstile\b/i, label: "CAPTCHA" },
  {
    pattern: /\bpreferred\s+name\b|\bnome\s+(preferido|social)\b/i,
    label: "Preferred Name",
  },
  {
    pattern: /\bexport\s+controls?\b|\bitar\b|\bear\s+classification\b/i,
    label: "Export Controls",
  },
  {
    pattern:
      /\bsal[aá]ri[oa]l?\b|\bpretens[aã]o\s+salarial\b|\bsalary\b|\bcompensation\b|\bremunera[cç][aã]o\b/i,
    label: "Salário",
  },
  {
    pattern:
      /\bsponsorship\b|\bvisa\b|\bvisto\b|\bwork\s+authori[sz]ation\b|\bautoriza[cç][aã]o\s+de\s+trabalho\b/i,
    label: "Sponsorship",
  },
  {
    pattern:
      /\blogin\b|\bsign\s*-?\s*in\b|\bautentica[cç][aã]o\b|\b2fa\b|\botp\b|\bc[oó]digo\s+de\s+verifica[cç][aã]o\b|\bverification\s+code\b/i,
    label: "Login / 2FA",
  },
  {
    pattern:
      /\bdiversidade\b|\bdiversity\b|\beeo\b|\bdisability\b|\bveteran\b|\bpcd\b|\bpronouns?\b|\bg[eê]nero\b|\bra[cç]a\b/i,
    label: "Diversidade / EEO",
  },
  {
    pattern: /\bupload\b.*\b(cv|curr[ií]culo|resume)\b|\b(cv|curr[ií]culo|resume)\b.*\bupload\b/i,
    label: "Upload de CV",
  },
];

const LIST_PREFIX_RE =
  /(?:campos?\s+obrigat[oó]rios?|campos?\s+pendentes?|missing\s+fields?|required\s+fields?|bloqueios?|perguntas?\s+abertas?|open\s+questions?)\s*:\s*([^\n.;]+)/gi;

const QUOTED_TOKEN_RE = /[`"“”']([^`"“”'\n]{2,48})[`"“”']/g;

function cleanChip(raw: string): string | null {
  const cleaned = raw
    .replace(/^[\s\-•*]+/, "")
    .replace(/[\s.,;:!?]+$/, "")
    .replace(/\s+/g, " ")
    .trim();
  if (cleaned.length < 2 || cleaned.length > 48) return null;
  if (/^(e|ou|and|or|de|da|do|the|a|an)$/i.test(cleaned)) return null;
  return cleaned;
}

/**
 * Extracts a concise summary and up to 6 readable blocking-field chips from a
 * raw HITL reason string so the review header stays compact and scannable.
 */
export function parseHitlReason(reason: string): ParsedHitlReason {
  const summary = reason.trim();
  if (!summary) {
    return { summary: "", chips: [], isTruncatable: false };
  }

  const chips: string[] = [];
  const seen = new Set<string>();

  const pushChip = (candidate: string | null) => {
    if (!candidate || chips.length >= MAX_CHIPS) return;
    const key = candidate.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    chips.push(candidate);
  };

  // 1. Canonical known blockers (CAPTCHA, Salário, Sponsorship, etc.)
  for (const { pattern, label } of KNOWN_BLOCKER_PATTERNS) {
    if (pattern.test(summary)) {
      pushChip(label);
    }
  }

  // 2. Quoted or backticked field names
  let quotedMatch: RegExpExecArray | null;
  QUOTED_TOKEN_RE.lastIndex = 0;
  while ((quotedMatch = QUOTED_TOKEN_RE.exec(summary)) !== null) {
    pushChip(cleanChip(quotedMatch[1]));
    if (chips.length >= MAX_CHIPS) break;
  }

  // 3. Explicit comma/slash-separated lists after known prefixes
  let listMatch: RegExpExecArray | null;
  LIST_PREFIX_RE.lastIndex = 0;
  while ((listMatch = LIST_PREFIX_RE.exec(summary)) !== null) {
    const items = listMatch[1].split(/[,/|]|\s+e\s+|\s+and\s+/i);
    for (const item of items) {
      pushChip(cleanChip(item));
      if (chips.length >= MAX_CHIPS) break;
    }
    if (chips.length >= MAX_CHIPS) break;
  }

  const isTruncatable = summary.length > 140 || summary.includes("\n");

  return {
    summary,
    chips,
    isTruncatable,
  };
}

export type HitlOrigin = "apply" | "triage";

/**
 * Determines whether a job in the HITL queue came from an application attempt
 * (post-CV / apply stage) or from triage (pre-CV / JD_FETCHED stage).
 *
 * In the pipeline, `apply` only runs on jobs that already have a generated
 * resume PDF (`pdf_path` / `has_pdf`), whereas triage HITL rules (short JD,
 * cross-city clone, missing work model, salary outlier) stop before `build-cv`.
 */
export function getHitlOrigin(job: {
  status: string;
  has_pdf: boolean;
  pdf_path: string | null;
}): HitlOrigin {
  if (job.status === "CV_READY") return "apply";
  if (job.has_pdf || Boolean(job.pdf_path?.trim())) return "apply";
  return "triage";
}

