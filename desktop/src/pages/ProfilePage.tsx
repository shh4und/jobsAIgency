import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Code2,
  FileCode2,
  FileJson,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldAlert,
  Sliders,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { evaluateEssentialProfileFields } from "@/lib/profileValidation";
import { Select } from "../components/Select";
import { ProfileAiGeneratorPanel } from "../components/ProfileAiGeneratorPanel";
import { ProfileReviewChecklist } from "../components/ProfileReviewChecklist";
import {
  DEFAULT_DIVERSITY_INFO,
  IsoDateInput,
  ProfileFormSections,
  normalizeDiversity,
} from "../components/ProfileFormSections";
import type {
  CandidateProfile,
  ContractType,
  ExtractProfileResponse,
  SeniorityLevel,
  UnknownAnswerPolicy,
  WorkModel,
} from "@/lib/types";

type ProfileEditorMode = "form" | "json";

interface ParsedApiError {
  message: string;
  issues: string[];
}

interface PydanticIssue {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

const SENIORITY_OPTIONS: ReadonlyArray<{ value: SeniorityLevel; label: string }> =
  [
    { value: "intern", label: "Intern (Estágio)" },
    { value: "junior", label: "Junior" },
    { value: "mid", label: "Mid (Pleno)" },
    { value: "senior", label: "Senior" },
    { value: "staff", label: "Staff" },
    { value: "principal", label: "Principal" },
    { value: "lead", label: "Lead" },
  ];

const CONTRACT_TYPE_OPTIONS: ReadonlyArray<ContractType> = [
  "CLT",
  "PJ",
  "contractor",
  "internship",
  "other",
];

const WORK_MODEL_OPTIONS: ReadonlyArray<{ value: WorkModel; label: string }> = [
  { value: "remote", label: "Remoto" },
  { value: "hybrid", label: "Híbrido" },
  { value: "onsite", label: "Presencial" },
];

const DEFAULT_PROFILE_TEMPLATE: CandidateProfile = {
  schema_version: 2,
  target_seniority: ["Junior", "Pleno", "Mid-Level"],
  personal: {
    full_name: "",
    preferred_name: null,
    email: "",
    phone: "+55",
    date_of_birth: null,
    nationality: "Brasileira",
    pronouns: null,
    cpf: null,
    national_id: null,
    city: "",
    state: "",
    country: "Brasil",
    zip_code: "",
  },
  links: {
    github: null,
    linkedin: null,
    portfolio: null,
    other: {},
  },
  tech_stack: {
    primary_role: "Software Engineer",
    seniority: "mid",
    total_years_of_experience: 2,
    skills: [],
    certifications: [],
  },
  experience: [],
  education: [],
  projects: [],
  languages: [
    { language: "Português", proficiency: "native" },
    { language: "Inglês", proficiency: "advanced" },
  ],
  salary: {
    currency: "BRL",
    period: "monthly",
    contract_types: ["CLT"],
    minimum: null,
    target: null,
    pj_minimum: null,
    pj_target: null,
    has_active_cnpj: false,
    has_pj_experience: false,
    negotiable: true,
    usd_minimum: null,
    usd_target: null,
    usd_period: "monthly",
    usd_brl_rate: 5.5,
    eur_minimum: null,
    eur_target: null,
    eur_period: "monthly",
    eur_brl_rate: 6.2,
    accept_min_offer_above: null,
    last_remuneration: null,
    last_benefits: null,
    prefer_not_disclose_last_salary: true,
  },
  location: {
    current_location: "",
    work_models: ["remote"],
    hybrid_cities: [],
    onsite_cities: [],
    willing_to_relocate: false,
    relocation_targets: [],
    accepted_timezones: ["America/Sao_Paulo"],
    work_authorization: [
      { country: "Brasil", authorized: true, requires_sponsorship: false },
    ],
    notice_period_days: 30,
    available_from: null,
  },
  diversity: { ...DEFAULT_DIVERSITY_INFO },
  summary: null,
  open_questions: {},
  strict_constraints: {
    unknown_answer_policy: "leave_blank_and_flag_hitl",
    never_claim_skills: [],
    require_human_review_for: [],
    forbidden_actions: [],
    fixed_answers: {},
    rules: [],
  },
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function normalizeProfile(raw: CandidateProfile): CandidateProfile {
  return {
    ...raw,
    diversity: normalizeDiversity(raw.diversity),
  };
}

function getMissingProfileSections(obj: unknown): string[] {
  if (!isRecord(obj)) return ["root"];
  const required = [
    "personal",
    "links",
    "tech_stack",
    "salary",
    "location",
    "strict_constraints",
  ] as const;
  return required.filter((key) => !isRecord(obj[key]));
}

function parseApiError(err: unknown): ParsedApiError {
  if (err instanceof ApiError) {
    const issues: string[] = [];
    if (Array.isArray(err.details)) {
      for (const raw of err.details) {
        if (raw && typeof raw === "object") {
          const item = raw as PydanticIssue;
          const loc = Array.isArray(item.loc)
            ? item.loc.map(String).join(".")
            : "";
          const msg = item.msg ?? JSON.stringify(raw);
          issues.push(loc ? `${loc}: ${msg}` : msg);
        } else {
          issues.push(String(raw));
        }
      }
    } else if (typeof err.details === "string" && err.details.trim()) {
      issues.push(err.details.trim());
    } else if (err.details && typeof err.details === "object") {
      issues.push(JSON.stringify(err.details));
    }
    return {
      message: `${err.message} (HTTP ${err.status})`,
      issues,
    };
  }
  if (err instanceof Error) {
    return { message: err.message, issues: [] };
  }
  return { message: "Erro inesperado ao comunicar com o servidor.", issues: [] };
}

function ToggleSwitch({
  checked,
  onChange,
  label,
  description,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2.5 transition">
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-xs font-medium text-ink-primary">
          <span>{label}</span>
        </div>
        {description && (
          <p className="mt-0.5 text-xs text-ink-muted">{description}</p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition ${
          checked
            ? "border-accent bg-accent"
            : "border-hairline-strong bg-surface-2"
        }`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 transform rounded-full shadow-xs transition ${
            checked
              ? "translate-x-4 bg-canvas"
              : "translate-x-0.5 bg-ink-primary"
          }`}
        />
      </button>
    </div>
  );
}

function ErrorAlert({
  error,
  onDismiss,
}: {
  error: ParsedApiError;
  onDismiss?: () => void;
}) {
  return (
    <div className="rounded-[var(--radius-card)] border border-status-err/40 bg-status-err/10 p-3 text-xs text-status-err">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
          <div className="min-w-0">
            <p className="font-semibold text-ink-primary">{error.message}</p>
            {error.issues.length > 0 && (
              <ul className="mt-1.5 list-disc space-y-1 pl-4 font-mono text-xs text-status-err">
                {error.issues.map((issue, idx) => (
                  <li key={idx} className="break-words">
                    {issue}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="text-status-err hover:text-ink-primary"
            aria-label="Fechar alerta"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

function SuccessAlert({
  message,
  onDismiss,
}: {
  message: string;
  onDismiss?: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2 rounded-[var(--radius-card)] border border-status-ok/40 bg-status-ok/12 px-3 py-2 text-xs text-status-ok">
      <div className="flex items-center gap-2">
        <CheckCircle2 className="h-4 w-4 shrink-0 text-status-ok" />
        <span>{message}</span>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="text-status-ok hover:text-ink-primary"
          aria-label="Fechar aviso"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

function TagListInput({
  label,
  helper,
  values,
  placeholder,
  onChange,
  accent = "accent",
}: {
  label: string;
  helper?: string;
  values: string[];
  placeholder: string;
  onChange: (next: string[]) => void;
  accent?: "accent" | "err";
}) {
  const [input, setInput] = useState("");

  const addItems = () => {
    const parts = input
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s.length > 0);
    if (parts.length === 0) return;
    const existing = new Set(values.map((v) => v.toLowerCase()));
    const next = [...values];
    for (const part of parts) {
      if (!existing.has(part.toLowerCase())) {
        next.push(part);
        existing.add(part.toLowerCase());
      }
    }
    onChange(next);
    setInput("");
  };

  const removeItem = (idx: number) => {
    onChange(values.filter((_, i) => i !== idx));
  };

  const chipClass =
    accent === "err"
      ? "border-status-err/35 bg-status-err/12 text-status-err"
      : "border-accent/35 bg-accent-subtle text-accent";

  return (
    <div>
      <label className="block text-xs font-medium text-ink-secondary">
        {label}
      </label>
      {helper && <p className="mt-0.5 text-xs text-ink-muted">{helper}</p>}
      <div className="mt-1.5 flex gap-1.5">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              addItems();
            }
          }}
          placeholder={placeholder}
          className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          onClick={addItems}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition hover:border-hairline-strong hover:bg-surface-3"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>Adicionar</span>
        </button>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {values.length === 0 ? (
          <span className="text-xs text-ink-muted">Nenhum item adicionado.</span>
        ) : (
          values.map((item, idx) => (
            <span
              key={`${item}-${idx}`}
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${chipClass}`}
            >
              <span>{item}</span>
              <button
                type="button"
                onClick={() => removeItem(idx)}
                className="opacity-75 hover:opacity-100"
                aria-label={`Remover ${item}`}
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))
        )}
      </div>
    </div>
  );
}

export function ProfilePage() {
  const [profile, setProfile] = useState<CandidateProfile | null>(null);
  const [profileBaselineJson, setProfileBaselineJson] = useState<string>("");
  const [profileJsonText, setProfileJsonText] = useState<string>("");
  const [profileJsonError, setProfileJsonError] = useState<string | null>(null);
  const [profileMode, setProfileMode] = useState<ProfileEditorMode>("form");
  const [profileMissing, setProfileMissing] = useState<boolean>(false);
  const [profileLoading, setProfileLoading] = useState<boolean>(true);
  const [profileSaving, setProfileSaving] = useState<boolean>(false);
  const [profileError, setProfileError] = useState<ParsedApiError | null>(null);
  const [profileSuccess, setProfileSuccess] = useState<string | null>(null);
  const [showAiGenerator, setShowAiGenerator] = useState<boolean>(false);
  const [aiDraftMeta, setAiDraftMeta] = useState<ExtractProfileResponse | null>(
    null,
  );
  const [reviewConfirmed, setReviewConfirmed] = useState<boolean>(false);

  const loadProfileData = useCallback(async (signal?: AbortSignal) => {
    setProfileLoading(true);
    setProfileError(null);
    setProfileMissing(false);
    try {
      const data = await api.getProfile(signal);
      if (signal?.aborted) return;
      const normalized = normalizeProfile(data);
      const formatted = JSON.stringify(normalized, null, 2);
      setProfile(normalized);
      setProfileJsonText(formatted);
      setProfileBaselineJson(formatted);
      setProfileJsonError(null);
    } catch (err) {
      if (signal?.aborted) return;
      if (err instanceof ApiError && err.status === 404) {
        setProfile(null);
        setProfileJsonText("");
        setProfileBaselineJson("");
        setProfileMissing(true);
        setProfileError(null);
      } else {
        setProfileError(parseApiError(err));
      }
    } finally {
      if (!signal?.aborted) {
        setProfileLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadProfileData(controller.signal);
    return () => controller.abort();
  }, [loadProfileData]);

  const profileIsDirty = useMemo(() => {
    if (!profile && !profileJsonText) return false;
    if (profileMissing || aiDraftMeta !== null) return true;
    return profileJsonText.trim() !== profileBaselineJson.trim();
  }, [profile, profileJsonText, profileBaselineJson, profileMissing, aiDraftMeta]);

  const essentialChecks = useMemo(
    () => (profile ? evaluateEssentialProfileFields(profile) : []),
    [profile],
  );
  const hasMissingEssentials = useMemo(
    () => essentialChecks.some((item) => !item.ok),
    [essentialChecks],
  );
  const isReviewGated = aiDraftMeta !== null;
  const saveBlockedByReview =
    isReviewGated && (hasMissingEssentials || !reviewConfirmed);

  const handleDraftGenerated = useCallback((result: ExtractProfileResponse) => {
    const normalized = normalizeProfile(result.draft_profile);
    setProfile(normalized);
    setProfileJsonText(JSON.stringify(normalized, null, 2));
    setProfileJsonError(null);
    setProfileError(null);
    setProfileSuccess(null);
    setProfileMode("form");
    setAiDraftMeta(result);
    setReviewConfirmed(false);
    setShowAiGenerator(false);
  }, []);

  const updateProfile = useCallback(
    (updater: (prev: CandidateProfile) => CandidateProfile) => {
      setProfileSuccess(null);
      setProfile((prev) => {
        if (!prev) return prev;
        const next = updater(prev);
        setProfileJsonText(JSON.stringify(next, null, 2));
        setProfileJsonError(null);
        return next;
      });
    },
    [],
  );

  const handleCreateInitialProfile = () => {
    const cloned = JSON.parse(
      JSON.stringify(DEFAULT_PROFILE_TEMPLATE),
    ) as CandidateProfile;
    setProfile(cloned);
    setProfileJsonText(JSON.stringify(cloned, null, 2));
    setProfileJsonError(null);
    setProfileError(null);
    setProfileSuccess(null);
  };

  const handleJsonChange = (text: string) => {
    setProfileJsonText(text);
    setProfileSuccess(null);
    try {
      const parsed = JSON.parse(text) as unknown;
      if (!isRecord(parsed)) {
        setProfileJsonError("O JSON raiz deve ser um objeto CandidateProfile.");
        return;
      }
      setProfileJsonError(null);
      if (getMissingProfileSections(parsed).length === 0) {
        setProfile(normalizeProfile(parsed as unknown as CandidateProfile));
      }
    } catch (err) {
      setProfileJsonError(
        err instanceof Error ? err.message : "JSON inválido.",
      );
    }
  };

  const handleFormatProfileJson = () => {
    try {
      const parsed = JSON.parse(profileJsonText) as unknown;
      setProfileJsonText(JSON.stringify(parsed, null, 2));
      setProfileJsonError(null);
    } catch (err) {
      setProfileJsonError(
        err instanceof Error
          ? err.message
          : "Não foi possível formatar JSON inválido.",
      );
    }
  };

  const handleSwitchProfileMode = (nextMode: ProfileEditorMode) => {
    if (nextMode === "form") {
      if (profileJsonError) return;
      try {
        const parsed = JSON.parse(profileJsonText) as unknown;
        const missing = getMissingProfileSections(parsed);
        if (missing.length > 0) {
          setProfileError({
            message:
              "Não é possível abrir o Formulário Rápido enquanto seções obrigatórias estiverem ausentes no JSON.",
            issues: missing.map((sec) => `Seção ausente ou inválida: ${sec}`),
          });
          return;
        }
        setProfile(normalizeProfile(parsed as CandidateProfile));
        setProfileError(null);
      } catch {
        return;
      }
    }
    if (nextMode === "json" && profile) {
      setProfileJsonText(JSON.stringify(profile, null, 2));
      setProfileJsonError(null);
    }
    setProfileMode(nextMode);
  };

  const handleSaveProfile = async () => {
    if (saveBlockedByReview) return;
    setProfileError(null);
    setProfileSuccess(null);

    let payload: CandidateProfile;
    if (profileMode === "json") {
      try {
        const parsed = JSON.parse(profileJsonText) as unknown;
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          setProfileError({
            message: "JSON inválido: o conteúdo raiz deve ser um objeto.",
            issues: [],
          });
          return;
        }
        payload = normalizeProfile(parsed as CandidateProfile);
      } catch (err) {
        setProfileError({
          message: "Erro de sintaxe JSON antes de enviar.",
          issues: [err instanceof Error ? err.message : String(err)],
        });
        return;
      }
    } else {
      if (!profile) return;
      payload = normalizeProfile(profile);
    }

    const hadExistingProfile = !profileMissing && Boolean(profileBaselineJson);
    setProfileSaving(true);
    try {
      const saved = await api.saveProfile(payload);
      const normalizedSaved = normalizeProfile(saved);
      const formatted = JSON.stringify(normalizedSaved, null, 2);
      setProfile(normalizedSaved);
      setProfileJsonText(formatted);
      setProfileBaselineJson(formatted);
      setProfileMissing(false);
      setProfileJsonError(null);
      setAiDraftMeta(null);
      setReviewConfirmed(false);
      setProfileSuccess(
        hadExistingProfile
          ? "Perfil validado e salvo com sucesso em data/perfil.json (backup automático preservado em data/backups/)."
          : "Perfil validado e salvo com sucesso em data/perfil.json.",
      );
    } catch (err) {
      setProfileError(parseApiError(err));
    } finally {
      setProfileSaving(false);
    }
  };

  const handleDiscardProfile = () => {
    setAiDraftMeta(null);
    setReviewConfirmed(false);
    if (!profileBaselineJson) {
      setProfile(null);
      setProfileJsonText("");
      setProfileJsonError(null);
      setProfileError(null);
      return;
    }
    try {
      const parsed = normalizeProfile(
        JSON.parse(profileBaselineJson) as CandidateProfile,
      );
      setProfile(parsed);
      setProfileJsonText(profileBaselineJson);
      setProfileJsonError(null);
      setProfileError(null);
      setProfileSuccess(null);
    } catch {
      void loadProfileData();
    }
  };

  const nullableStr = (val: string): string | null =>
    val.trim() === "" ? null : val;

  const nullableNum = (val: string): number | null => {
    const trimmed = val.trim();
    if (!trimmed) return null;
    const n = Number(trimmed);
    return Number.isNaN(n) ? null : n;
  };

  const toggleContractType = (ct: ContractType) => {
    updateProfile((prev) => {
      const current = prev.salary.contract_types ?? [];
      const exists = current.includes(ct);
      const next = exists
        ? current.filter((item) => item !== ct)
        : [...current, ct];
      return {
        ...prev,
        salary: {
          ...prev.salary,
          contract_types: next,
        },
      };
    });
  };

  const toggleWorkModel = (wm: WorkModel) => {
    updateProfile((prev) => {
      const current = prev.location.work_models ?? [];
      const exists = current.includes(wm);
      const next = exists
        ? current.filter((item) => item !== wm)
        : [...current, wm];
      return {
        ...prev,
        location: {
          ...prev.location,
          work_models: next,
        },
      };
    });
  };

  const inputBaseClass = () =>
    "w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted transition focus:border-accent focus:outline-none";

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <div className="mx-auto max-w-5xl space-y-5 pb-6">
          {/* Header + Mode Switch */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-ink-primary">
                Perfil do Candidato (<code>data/perfil.json</code>)
              </h2>
              <p className="text-xs text-ink-muted">
                Fonte de verdade para triagem, geração de CV e preenchimento de
                formulários.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setShowAiGenerator((prev) => !prev)}
                disabled={profileLoading || profileSaving}
                className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                  showAiGenerator
                    ? "border-accent bg-accent-subtle text-ink-primary"
                    : "border-accent/50 bg-surface-1 text-accent hover:bg-accent-subtle/50"
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>
                  {showAiGenerator ? "Ocultar gerador IA" : "Gerar perfil com IA"}
                </span>
              </button>

              {profile && (
                <div className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-0.5">
                  <button
                    type="button"
                    onClick={() => handleSwitchProfileMode("form")}
                    disabled={Boolean(profileJsonError)}
                    title={
                      profileJsonError
                        ? "Corrija o erro de sintaxe JSON antes de alternar para o formulário"
                        : "Editar campos principais no formulário"
                    }
                    className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-45 ${
                      profileMode === "form"
                        ? "bg-surface-2 text-ink-primary"
                        : "text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <Sliders className="h-3.5 w-3.5" />
                    <span>Formulário Completo</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSwitchProfileMode("json")}
                    className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition ${
                      profileMode === "json"
                        ? "bg-surface-2 text-ink-primary"
                        : "text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    <span>Editor JSON Completo</span>
                  </button>
                </div>
              )}

              <button
                type="button"
                onClick={() => void loadProfileData()}
                disabled={profileLoading || profileSaving}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${profileLoading ? "animate-spin" : ""}`}
                />
                <span>Recarregar</span>
              </button>
            </div>
          </div>

          {profileError && (
            <ErrorAlert
              error={profileError}
              onDismiss={() => setProfileError(null)}
            />
          )}
          {profileSuccess && (
            <SuccessAlert
              message={profileSuccess}
              onDismiss={() => setProfileSuccess(null)}
            />
          )}

          {showAiGenerator && (
            <ProfileAiGeneratorPanel
              hasExistingProfile={!profileMissing && Boolean(profileBaselineJson)}
              onDraftGenerated={handleDraftGenerated}
              onClose={() => setShowAiGenerator(false)}
            />
          )}

          {profileLoading ? (
            <div className="space-y-4">
              {Array.from({ length: 3 }).map((_, idx) => (
                <div
                  key={idx}
                  className="h-40 animate-pulse rounded-[var(--radius-card)] border border-hairline bg-surface-1"
                />
              ))}
            </div>
          ) : !profile ? (
            <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-8 text-center">
              <FileJson className="mx-auto h-10 w-10 text-accent/80" />
              <h3 className="mt-3 text-sm font-semibold text-ink-primary">
                {profileMissing
                  ? "Arquivo data/perfil.json ainda não encontrado"
                  : "Não foi possível carregar o perfil atual"}
              </h3>
              <p className="mx-auto mt-1 max-w-md text-xs text-ink-muted">
                {profileMissing
                  ? "Crie um perfil inicial baseado no schema CandidateProfile v2, preencha seus dados e salve para gravar em data/perfil.json."
                  : "Corrija o arquivo existente ou inicialize um novo modelo para sobrescrever após validação."}
              </p>
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowAiGenerator(true)}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-2 text-xs font-semibold text-canvas transition hover:bg-accent/90"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>Gerar perfil com IA (Master CV + Contexto)</span>
                </button>
                <button
                  type="button"
                  onClick={handleCreateInitialProfile}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3.5 py-2 text-xs font-semibold text-ink-primary transition hover:bg-surface-3"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Criar perfil inicial</span>
                </button>
              </div>
            </div>
          ) : (
            <>
              {aiDraftMeta && (
                <ProfileReviewChecklist
                  draftMeta={aiDraftMeta}
                  checks={essentialChecks}
                  confirmed={reviewConfirmed}
                  onConfirmedChange={setReviewConfirmed}
                  onRegenerateClick={() => setShowAiGenerator(true)}
                />
              )}

              {profileMissing && !aiDraftMeta && (
                <div className="rounded-[var(--radius-card)] border border-status-warn/40 bg-status-warn/10 px-3.5 py-2.5 text-xs text-status-warn">
                  Modo rascunho: o arquivo <code>data/perfil.json</code> será
                  criado ao clicar em <strong>Salvar perfil</strong>.
                </div>
              )}

              {/* MODE A: Formulário Completo */}
              {profileMode === "form" && (
                <div className="space-y-5">
                  {/* Dados Pessoais */}
                  <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                    <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
                      Dados Pessoais (personal)
                    </h3>
                    <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
                      <div className="sm:col-span-2">
                        <label className="block text-xs font-medium text-ink-secondary">
                          Nome completo *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.full_name}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                full_name: e.target.value,
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Nome preferido
                        </label>
                        <input
                          type="text"
                          value={profile.personal.preferred_name ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                preferred_name: nullableStr(e.target.value),
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          E-mail *
                        </label>
                        <input
                          type="email"
                          value={profile.personal.email}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: { ...p.personal, email: e.target.value },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Telefone (E.164) *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.phone}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: { ...p.personal, phone: e.target.value },
                            }))
                          }
                          placeholder="+5511999999999"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Data de nascimento (YYYY-MM-DD)
                        </label>
                        <IsoDateInput
                          ariaLabel="Data de nascimento (YYYY-MM-DD)"
                          value={profile.personal.date_of_birth ?? ""}
                          onChange={(val) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                date_of_birth: val,
                              },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Cidade *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.city}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: { ...p.personal, city: e.target.value },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Estado *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.state}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: { ...p.personal, state: e.target.value },
                            }))
                          }
                          placeholder="SP"
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          País *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.country}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                country: e.target.value,
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          CEP *
                        </label>
                        <input
                          type="text"
                          value={profile.personal.zip_code}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                zip_code: e.target.value,
                              },
                            }))
                          }
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Nacionalidade
                        </label>
                        <input
                          type="text"
                          value={profile.personal.nationality ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                nationality: nullableStr(e.target.value),
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Pronomes
                        </label>
                        <input
                          type="text"
                          value={profile.personal.pronouns ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                pronouns: nullableStr(e.target.value),
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          CPF
                        </label>
                        <input
                          type="text"
                          value={profile.personal.cpf ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                cpf: nullableStr(e.target.value),
                              },
                            }))
                          }
                          placeholder="000.000.000-00"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>

                      <div className="sm:col-span-2">
                        <label className="block text-xs font-medium text-ink-secondary">
                          Documento de ID adicional (RG / Passaporte / National ID)
                        </label>
                        <input
                          type="text"
                          value={profile.personal.national_id ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              personal: {
                                ...p.personal,
                                national_id: nullableStr(e.target.value),
                              },
                            }))
                          }
                          placeholder="Opcional — usado se o formulário pedir outro documento além do CPF"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>
                    </div>
                  </section>

                  {/* Links Profissionais */}
                  <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                    <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
                      Links Profissionais (links)
                    </h3>
                    <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          GitHub
                        </label>
                        <input
                          type="url"
                          value={profile.links.github ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              links: {
                                ...p.links,
                                github: nullableStr(e.target.value),
                              },
                            }))
                          }
                          placeholder="https://github.com/usuario"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          LinkedIn
                        </label>
                        <input
                          type="url"
                          value={profile.links.linkedin ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              links: {
                                ...p.links,
                                linkedin: nullableStr(e.target.value),
                              },
                            }))
                          }
                          placeholder="https://linkedin.com/in/usuario"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Portfólio
                        </label>
                        <input
                          type="url"
                          value={profile.links.portfolio ?? ""}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              links: {
                                ...p.links,
                                portfolio: nullableStr(e.target.value),
                              },
                            }))
                          }
                          placeholder="https://seusite.dev"
                          className={`mt-1 font-mono ${inputBaseClass()}`}
                        />
                      </div>
                    </div>
                  </section>

                  {/* Stack & Senioridade Alvo */}
                  <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                    <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
                      Carreira &amp; Stack Principal (tech_stack &amp;
                      target_seniority)
                    </h3>
                    <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Cargo principal (primary_role) *
                        </label>
                        <input
                          type="text"
                          value={profile.tech_stack.primary_role}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              tech_stack: {
                                ...p.tech_stack,
                                primary_role: e.target.value,
                              },
                            }))
                          }
                          placeholder="Backend Engineer"
                          className={`mt-1 ${inputBaseClass()}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Senioridade atual (seniority)
                        </label>
                        <Select
                          value={profile.tech_stack.seniority}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              tech_stack: {
                                ...p.tech_stack,
                                seniority: e.target.value as SeniorityLevel,
                              },
                            }))
                          }
                          className={`mt-1 ${inputBaseClass()}`}
                        >
                          {SENIORITY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Anos totais de experiência
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={60}
                          step="0.5"
                          value={profile.tech_stack.total_years_of_experience}
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              tech_stack: {
                                ...p.tech_stack,
                                total_years_of_experience:
                                  Number(e.target.value) || 0,
                              },
                            }))
                          }
                          className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                        />
                      </div>

                      <div className="md:col-span-3">
                        <TagListInput
                          label="Senioridades alvo (target_seniority)"
                          helper="Níveis aceitos na triagem (ex.: Junior, Pleno, Mid-Level)."
                          values={profile.target_seniority}
                          placeholder="Digite e pressione Enter (ex.: Pleno)"
                          onChange={(next) =>
                            updateProfile((p) => ({
                              ...p,
                              target_seniority: next,
                            }))
                          }
                        />
                      </div>
                    </div>
                  </section>

                  {/* Pretensão Salarial & Localização */}
                  <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                    {/* Salary */}
                    <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                      <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        Pretensão Salarial (salary)
                      </h3>
                      <div className="grid grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Moeda (ISO 3 letras)
                          </label>
                          <input
                            type="text"
                            maxLength={3}
                            value={profile.salary.currency}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  currency: e.target.value.toUpperCase(),
                                },
                              }))
                            }
                            className={`mt-1 font-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Período
                          </label>
                          <Select
                            value={profile.salary.period}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  period: e.target.value as
                                    | "monthly"
                                    | "yearly"
                                    | "hourly",
                                },
                              }))
                            }
                            className={`mt-1 ${inputBaseClass()}`}
                          >
                            <option value="monthly">Mensal (monthly)</option>
                            <option value="yearly">Anual (yearly)</option>
                            <option value="hourly">Por hora (hourly)</option>
                          </Select>
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Mínimo (CLT)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="100"
                            value={profile.salary.minimum ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  minimum: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="Opcional"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Alvo (CLT)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="100"
                            value={profile.salary.target ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  target: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="Opcional"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Mínimo (PJ)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="100"
                            value={profile.salary.pj_minimum ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  pj_minimum: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="3000"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Alvo (PJ)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="100"
                            value={profile.salary.pj_target ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  pj_target: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="4500"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div className="col-span-2 border-t border-hairline pt-3">
                          <span className="block text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                            Valores em Dólar (USD) &amp; Câmbio
                          </span>
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            USD Mínimo (usd_minimum)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="50"
                            value={profile.salary.usd_minimum ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  usd_minimum: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="450"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            USD Alvo (usd_target)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="50"
                            value={profile.salary.usd_target ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  usd_target: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="550"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Período USD (usd_period)
                          </label>
                          <Select
                            value={profile.salary.usd_period ?? "monthly"}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  usd_period: e.target.value as
                                    | "monthly"
                                    | "yearly"
                                    | "hourly",
                                },
                              }))
                            }
                            className={`mt-1 ${inputBaseClass()}`}
                          >
                            <option value="monthly">Mensal (monthly)</option>
                            <option value="yearly">Anual (yearly)</option>
                            <option value="hourly">Por hora (hourly)</option>
                          </Select>
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Taxa USD/BRL (fallback)
                          </label>
                          <input
                            type="number"
                            min={0.1}
                            step="0.1"
                            value={profile.salary.usd_brl_rate ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  usd_brl_rate: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="5.5"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div className="col-span-2 border-t border-hairline pt-3">
                          <span className="block text-xs font-semibold uppercase tracking-wider text-ink-secondary">
                            Valores em Euro (EUR) &amp; Câmbio
                          </span>
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            EUR Mínimo (eur_minimum)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="50"
                            value={profile.salary.eur_minimum ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  eur_minimum: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="450"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            EUR Alvo (eur_target)
                          </label>
                          <input
                            type="number"
                            min={0}
                            step="50"
                            value={profile.salary.eur_target ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  eur_target: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="550"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Período EUR (eur_period)
                          </label>
                          <Select
                            value={profile.salary.eur_period ?? "monthly"}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  eur_period: e.target.value as
                                    | "monthly"
                                    | "yearly"
                                    | "hourly",
                                },
                              }))
                            }
                            className={`mt-1 ${inputBaseClass()}`}
                          >
                            <option value="monthly">Mensal (monthly)</option>
                            <option value="yearly">Anual (yearly)</option>
                            <option value="hourly">Por hora (hourly)</option>
                          </Select>
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Taxa EUR/BRL (fallback)
                          </label>
                          <input
                            type="number"
                            min={0.1}
                            step="0.1"
                            value={profile.salary.eur_brl_rate ?? ""}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: {
                                  ...p.salary,
                                  eur_brl_rate: nullableNum(e.target.value),
                                },
                              }))
                            }
                            placeholder="6.2"
                            className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                          />
                        </div>

                        <div className="col-span-2">
                          <span className="block text-xs font-medium text-ink-secondary">
                            Tipos de contrato
                          </span>
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {CONTRACT_TYPE_OPTIONS.map((ct) => {
                              const selected =
                                profile.salary.contract_types.includes(ct);
                              return (
                                <button
                                  key={ct}
                                  type="button"
                                  onClick={() => toggleContractType(ct)}
                                  className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2.5 py-1 text-xs font-medium transition ${
                                    selected
                                      ? "border-accent/60 bg-accent-subtle text-accent"
                                      : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                                  }`}
                                >
                                  {selected && <Check className="h-3 w-3" />}
                                  <span>{ct}</span>
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className="col-span-2 flex flex-wrap gap-4">
                          <ToggleSwitch
                            checked={profile.salary.negotiable}
                            onChange={(v) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: { ...p.salary, negotiable: v },
                              }))
                            }
                            label="Negociável"
                          />
                          <ToggleSwitch
                            checked={Boolean(profile.salary.has_active_cnpj)}
                            onChange={(v) =>
                              updateProfile((p) => ({
                                ...p,
                                salary: { ...p.salary, has_active_cnpj: v },
                              }))
                            }
                            label="Possui CNPJ aberto"
                          />
                        </div>
                      </div>
                    </section>

                    {/* Location */}
                    <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                      <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        Localização &amp; Disponibilidade (location)
                      </h3>
                      <div className="space-y-3.5">
                        <div>
                          <label className="block text-xs font-medium text-ink-secondary">
                            Localização atual *
                          </label>
                          <input
                            type="text"
                            value={profile.location.current_location}
                            onChange={(e) =>
                              updateProfile((p) => ({
                                ...p,
                                location: {
                                  ...p.location,
                                  current_location: e.target.value,
                                },
                              }))
                            }
                            placeholder="São Paulo, SP, Brasil"
                            className={`mt-1 ${inputBaseClass()}`}
                          />
                        </div>

                        <div>
                          <span className="block text-xs font-medium text-ink-secondary">
                            Modelos de trabalho
                          </span>
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {WORK_MODEL_OPTIONS.map((wm) => {
                              const selected =
                                profile.location.work_models.includes(wm.value);
                              return (
                                <button
                                  key={wm.value}
                                  type="button"
                                  onClick={() => toggleWorkModel(wm.value)}
                                  className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2.5 py-1 text-xs font-medium transition ${
                                    selected
                                      ? "border-status-ok/60 bg-status-ok/15 text-status-ok"
                                      : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                                  }`}
                                >
                                  {selected && <Check className="h-3 w-3" />}
                                  <span>{wm.label}</span>
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className="grid grid-cols-2 gap-3">
                          <div>
                            <label className="block text-xs font-medium text-ink-secondary">
                              Aviso prévio (dias)
                            </label>
                            <input
                              type="number"
                              min={0}
                              max={365}
                              value={profile.location.notice_period_days ?? ""}
                              onChange={(e) =>
                                updateProfile((p) => ({
                                  ...p,
                                  location: {
                                    ...p.location,
                                    notice_period_days: nullableNum(
                                      e.target.value,
                                    ),
                                  },
                                }))
                              }
                              className={`mt-1 tabular-nums-mono ${inputBaseClass()}`}
                            />
                          </div>
                          <div>
                            <label className="block text-xs font-medium text-ink-secondary">
                              Disponível a partir de (YYYY-MM-DD)
                            </label>
                            <IsoDateInput
                              ariaLabel="Disponível a partir de (YYYY-MM-DD)"
                              value={profile.location.available_from ?? ""}
                              onChange={(val) =>
                                updateProfile((p) => ({
                                  ...p,
                                  location: {
                                    ...p.location,
                                    available_from: val,
                                  },
                                }))
                              }
                            />
                          </div>
                        </div>

                        <TagListInput
                          label="Cidades aceitas — Híbrido (hybrid_cities)"
                          helper="Apenas vagas híbridas nestas cidades passam na triagem."
                          values={profile.location.hybrid_cities ?? []}
                          placeholder="Ex.: Aracaju, SE"
                          onChange={(next) =>
                            updateProfile((p) => ({
                              ...p,
                              location: { ...p.location, hybrid_cities: next },
                            }))
                          }
                        />

                        <TagListInput
                          label="Cidades aceitas — Presencial (onsite_cities)"
                          helper="Apenas vagas presenciais nestas cidades passam na triagem."
                          values={profile.location.onsite_cities ?? []}
                          placeholder="Ex.: Aracaju, SE"
                          onChange={(next) =>
                            updateProfile((p) => ({
                              ...p,
                              location: { ...p.location, onsite_cities: next },
                            }))
                          }
                        />

                        <TagListInput
                          label="Destinos de mudança (relocation_targets)"
                          values={profile.location.relocation_targets ?? []}
                          placeholder="Ex.: São Paulo, SP"
                          onChange={(next) =>
                            updateProfile((p) => ({
                              ...p,
                              location: {
                                ...p.location,
                                relocation_targets: next,
                              },
                            }))
                          }
                        />

                        <TagListInput
                          label="Fusos horários aceitos (accepted_timezones)"
                          values={profile.location.accepted_timezones ?? []}
                          placeholder="Ex.: America/Sao_Paulo"
                          onChange={(next) =>
                            updateProfile((p) => ({
                              ...p,
                              location: {
                                ...p.location,
                                accepted_timezones: next,
                              },
                            }))
                          }
                        />

                        <div className="space-y-2 border-t border-hairline pt-3">
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-medium text-ink-secondary">
                              Autorização de Trabalho (work_authorization)
                            </span>
                            <button
                              type="button"
                              onClick={() =>
                                updateProfile((p) => ({
                                  ...p,
                                  location: {
                                    ...p.location,
                                    work_authorization: [
                                      ...(p.location.work_authorization ?? []),
                                      {
                                        country: "Brasil",
                                        authorized: true,
                                        requires_sponsorship: false,
                                      },
                                    ],
                                  },
                                }))
                              }
                              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-xs text-ink-primary hover:bg-surface-3"
                            >
                              <Plus className="h-3 w-3" />
                              <span>País</span>
                            </button>
                          </div>
                          {(profile.location.work_authorization ?? []).map(
                            (wa, idx) => (
                              <div
                                key={idx}
                                className="flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2 text-xs"
                              >
                                <input
                                  type="text"
                                  value={wa.country}
                                  onChange={(e) =>
                                    updateProfile((p) => ({
                                      ...p,
                                      location: {
                                        ...p.location,
                                        work_authorization:
                                          p.location.work_authorization.map(
                                            (item, i) =>
                                              i === idx
                                                ? {
                                                    ...item,
                                                    country: e.target.value,
                                                  }
                                                : item,
                                          ),
                                      },
                                    }))
                                  }
                                  className={`w-28 ${inputBaseClass()}`}
                                />
                                <label className="inline-flex items-center gap-1 text-xs text-ink-secondary">
                                  <input
                                    type="checkbox"
                                    checked={wa.authorized}
                                    onChange={(e) =>
                                      updateProfile((p) => ({
                                        ...p,
                                        location: {
                                          ...p.location,
                                          work_authorization:
                                            p.location.work_authorization.map(
                                              (item, i) =>
                                                i === idx
                                                  ? {
                                                      ...item,
                                                      authorized:
                                                        e.target.checked,
                                                    }
                                                  : item,
                                            ),
                                        },
                                      }))
                                    }
                                  />
                                  <span>Autorizado</span>
                                </label>
                                <label className="inline-flex items-center gap-1 text-xs text-ink-secondary">
                                  <input
                                    type="checkbox"
                                    checked={wa.requires_sponsorship}
                                    onChange={(e) =>
                                      updateProfile((p) => ({
                                        ...p,
                                        location: {
                                          ...p.location,
                                          work_authorization:
                                            p.location.work_authorization.map(
                                              (item, i) =>
                                                i === idx
                                                  ? {
                                                      ...item,
                                                      requires_sponsorship:
                                                        e.target.checked,
                                                    }
                                                  : item,
                                            ),
                                        },
                                      }))
                                    }
                                  />
                                  <span>Precisa visto</span>
                                </label>
                                <button
                                  type="button"
                                  onClick={() =>
                                    updateProfile((p) => ({
                                      ...p,
                                      location: {
                                        ...p.location,
                                        work_authorization:
                                          p.location.work_authorization.filter(
                                            (_, i) => i !== idx,
                                          ),
                                      },
                                    }))
                                  }
                                  className="ml-auto text-status-err hover:text-ink-primary"
                                  aria-label={`Remover autorização ${wa.country}`}
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            ),
                          )}
                        </div>

                        <ToggleSwitch
                          checked={profile.location.willing_to_relocate}
                          onChange={(v) =>
                            updateProfile((p) => ({
                              ...p,
                              location: {
                                ...p.location,
                                willing_to_relocate: v,
                              },
                            }))
                          }
                          label="Disponível para mudança (relocate)"
                        />
                      </div>
                    </section>
                  </div>

                  {/* Strict Constraints */}
                  <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
                    <div className="mb-3.5 flex items-center gap-2 border-b border-hairline pb-2">
                      <ShieldAlert className="h-4 w-4 text-status-err" />
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        Restrições Anti-Alucinação (strict_constraints)
                      </h3>
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          Política para perguntas desconhecidas
                          (unknown_answer_policy)
                        </label>
                        <Select
                          value={
                            profile.strict_constraints.unknown_answer_policy
                          }
                          onChange={(e) =>
                            updateProfile((p) => ({
                              ...p,
                              strict_constraints: {
                                ...p.strict_constraints,
                                unknown_answer_policy: e.target
                                  .value as UnknownAnswerPolicy,
                              },
                            }))
                          }
                          className={`mt-1.5 ${inputBaseClass()}`}
                        >
                          <option value="leave_blank_and_flag_hitl">
                            leave_blank_and_flag_hitl (deixar em branco e
                            sinalizar HITL)
                          </option>
                          <option value="abort_application">
                            abort_application (abortar candidatura)
                          </option>
                        </Select>
                      </div>

                      <TagListInput
                        label="Tecnologias proibidas (never_claim_skills)"
                        helper="Skills que o agente NUNCA deve afirmar possuir."
                        values={profile.strict_constraints.never_claim_skills}
                        placeholder="Ex.: Rust, Kubernetes, SAP"
                        accent="err"
                        onChange={(next) =>
                          updateProfile((p) => ({
                            ...p,
                            strict_constraints: {
                              ...p.strict_constraints,
                              never_claim_skills: next,
                            },
                          }))
                        }
                      />
                    </div>
                  </section>

                  {/* Seções completas editáveis em formulário */}
                  <ProfileFormSections
                    profile={profile}
                    updateProfile={updateProfile}
                  />

                  {/* Summary Banner linking to JSON Mode for raw editing */}
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-hairline bg-surface-1 px-4 py-3 text-xs text-ink-secondary">
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                      <span className="inline-flex items-center gap-1.5 font-medium text-ink-primary">
                        <FileCode2 className="h-3.5 w-3.5 text-accent" />
                        Seções completas preservadas:
                      </span>
                      <span className="tabular-nums-mono">
                        skills: {profile.tech_stack.skills.length}
                      </span>
                      <span className="tabular-nums-mono">
                        experience: {profile.experience.length}
                      </span>
                      <span className="tabular-nums-mono">
                        education: {profile.education.length}
                      </span>
                      <span className="tabular-nums-mono">
                        projects: {profile.projects.length}
                      </span>
                      <span className="tabular-nums-mono">
                        fixed_answers:{" "}
                        {
                          Object.keys(
                            profile.strict_constraints.fixed_answers ?? {},
                          ).length
                        }
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleSwitchProfileMode("json")}
                      className="text-xs font-medium text-accent hover:underline"
                    >
                      Editar tudo no Editor JSON →
                    </button>
                  </div>
                </div>
              )}

              {/* MODE B: Editor JSON Completo */}
              {profileMode === "json" && (
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs text-ink-secondary">
                      Sincronizado com o Formulário Completo. Edite{" "}
                      <code>experience</code>, <code>education</code>,{" "}
                      <code>projects</code>, <code>skills</code> e{" "}
                      <code>strict_constraints.fixed_answers</code> livremente.
                    </p>
                    <button
                      type="button"
                      onClick={handleFormatProfileJson}
                      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition hover:border-hairline-strong hover:bg-surface-3"
                    >
                      <Code2 className="h-3.5 w-3.5 text-accent" />
                      <span>Formatar JSON</span>
                    </button>
                  </div>

                  {profileJsonError && (
                    <div className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/12 px-3 py-2 font-mono text-xs text-status-warn">
                      <AlertCircle className="h-4 w-4 shrink-0 text-status-warn" />
                      <span className="break-words">
                        Erro de sintaxe JSON: {profileJsonError}
                      </span>
                    </div>
                  )}

                  <textarea
                    value={profileJsonText}
                    onChange={(e) => handleJsonChange(e.target.value)}
                    spellCheck={false}
                    rows={26}
                    className={`w-full rounded-[var(--radius-card)] border bg-canvas p-4 font-mono text-xs leading-relaxed text-ink-primary focus:outline-none ${
                      profileJsonError
                        ? "border-status-warn"
                        : "border-hairline focus:border-accent"
                    }`}
                  />
                </div>
              )}

              {/* Sticky Profile Save Bar */}
              <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 px-4 py-3 shadow-lg">
                <div className="text-xs text-ink-secondary">
                  {profileJsonError ? (
                    <span className="text-status-warn">
                      Corrija a sintaxe JSON antes de salvar.
                    </span>
                  ) : isReviewGated && hasMissingEssentials ? (
                    <span className="text-status-warn">
                      Complete os campos essenciais pendentes no checklist antes
                      de confirmar e salvar.
                    </span>
                  ) : isReviewGated && !reviewConfirmed ? (
                    <span className="text-status-warn">
                      Marque a confirmação de revisão no checklist acima para
                      habilitar o salvamento.
                    </span>
                  ) : profileIsDirty ? (
                    <span className="text-accent">
                      {isReviewGated
                        ? "Rascunho revisado e pronto para confirmar e salvar em data/perfil.json."
                        : "Alterações não salvas em data/perfil.json."}
                    </span>
                  ) : (
                    <span>Perfil sincronizado com data/perfil.json.</span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={handleDiscardProfile}
                    disabled={!profileIsDirty || profileSaving}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>Descartar</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => void handleSaveProfile()}
                    disabled={
                      profileSaving ||
                      Boolean(profileJsonError) ||
                      saveBlockedByReview ||
                      (!profileIsDirty && !profileMissing)
                    }
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {profileSaving ? (
                      <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {profileSaving
                        ? "Validando e salvando..."
                        : isReviewGated
                          ? "Confirmar e Salvar Perfil"
                          : "Salvar perfil"}
                    </span>
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
