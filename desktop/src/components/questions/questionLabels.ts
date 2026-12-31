/**
 * Human-facing labels for Q&A categories and languages.
 *
 * The backend stores technical slugs (`experience`, `work_authorization`,
 * `pt-BR`…). The UI must never expose those raw values: known slugs map to an
 * editorial label and unknown ones fall back to a humanized version.
 */

export const QUESTION_CATEGORY_LABELS: Readonly<Record<string, string>> = {
  experience: "Experiência",
  motivation: "Motivação",
  salary: "Salário",
  work_authorization: "Autorização de trabalho",
  technical: "Técnica",
  diversity: "Diversidade",
  availability: "Disponibilidade",
  relocation: "Relocação",
  education: "Formação",
  other: "Outra",
};

export const QUESTION_LANGUAGE_LABELS: Readonly<Record<string, string>> = {
  "pt-BR": "Português (Brasil)",
  pt: "Português",
  en: "Inglês",
  "en-US": "Inglês (EUA)",
  es: "Espanhol",
  Outro: "Outro",
};

/** Ordered options for the category editor (value = slug persisted). */
export const CATEGORY_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Sem categoria" },
  { value: "experience", label: QUESTION_CATEGORY_LABELS.experience },
  { value: "motivation", label: QUESTION_CATEGORY_LABELS.motivation },
  { value: "salary", label: QUESTION_CATEGORY_LABELS.salary },
  {
    value: "work_authorization",
    label: QUESTION_CATEGORY_LABELS.work_authorization,
  },
  { value: "technical", label: QUESTION_CATEGORY_LABELS.technical },
  { value: "diversity", label: QUESTION_CATEGORY_LABELS.diversity },
  { value: "other", label: QUESTION_CATEGORY_LABELS.other },
];

/** Ordered options for the language editor (value = code persisted). */
export const LANGUAGE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Não definido" },
  { value: "pt-BR", label: QUESTION_LANGUAGE_LABELS["pt-BR"] },
  { value: "en", label: QUESTION_LANGUAGE_LABELS.en },
  { value: "es", label: QUESTION_LANGUAGE_LABELS.es },
  { value: "Outro", label: QUESTION_LANGUAGE_LABELS.Outro },
];

/** `work_authorization` → `Work authorization`; `remote-first` → `Remote first`. */
export function humanizeSlug(raw: string): string {
  const cleaned = raw.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  const lower = cleaned.toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

export function categoryLabel(slug: string | null | undefined): string {
  const value = (slug ?? "").trim();
  if (!value) return "Sem categoria";
  return QUESTION_CATEGORY_LABELS[value] ?? QUESTION_CATEGORY_LABELS[value.toLowerCase()] ?? humanizeSlug(value);
}

export function languageLabel(code: string | null | undefined): string {
  const value = (code ?? "").trim();
  if (!value) return "Não definido";
  const direct = QUESTION_LANGUAGE_LABELS[value];
  if (direct) return direct;
  const ci = Object.keys(QUESTION_LANGUAGE_LABELS).find(
    (key) => key.toLowerCase() === value.toLowerCase(),
  );
  if (ci) return QUESTION_LANGUAGE_LABELS[ci];
  return humanizeSlug(value);
}
