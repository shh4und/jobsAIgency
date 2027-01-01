import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowUpRight,
  FileJson,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import type { AgentPromptRequest } from "@/lib/agentPrompts";
import { pushNotification } from "@/lib/notifications";
import { evaluateEssentialProfileFields } from "@/lib/profileValidation";
import { ProfileAiGeneratorPanel } from "../components/ProfileAiGeneratorPanel";
import { ProfileReviewChecklist } from "../components/ProfileReviewChecklist";
import {
  DEFAULT_DIVERSITY_INFO,
  normalizeDiversity,
} from "../components/ProfileFormSections";
import { ProfileCareerTab } from "../components/profile/ProfileCareerTab";
import { ProfileDiversityTab } from "../components/profile/ProfileDiversityTab";
import { ProfileIdentityTab } from "../components/profile/ProfileIdentityTab";
import { ProfileJsonTab } from "../components/profile/ProfileJsonTab";
import { ProfileRulesTab } from "../components/profile/ProfileRulesTab";
import { ProfileSalaryTab } from "../components/profile/ProfileSalaryTab";
import {
  PROFILE_TABS,
  focusAndScrollProfileField,
  parseProfileApiError,
  resolveEssentialCheckTarget,
  type ParsedApiError,
  type ProfileFieldTarget,
  type ProfileSectionKey,
  type ProfileTabId,
  type SalaryConditionalKey,
} from "../components/profile/profileNavigation";
import type { CandidateProfile, ExtractProfileResponse } from "@/lib/types";

export interface ProfilePageProps {
  onDirtyChange?: (dirty: boolean) => void;
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  refreshSignal?: number;
}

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
    familiar_concepts: [],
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
    max_salary_multiplier_hitl: null,
  },
  location: {
    current_location: "",
    work_models: ["remote"],
    hybrid_cities: [],
    onsite_cities: [],
    willing_to_relocate: false,
    willing_to_travel: false,
    require_explicit_work_model_for_remote: false,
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

const INITIAL_SECTION_OPEN: Record<ProfileSectionKey, boolean> = {
  other_links: false,
  summary: true,
  skills: false,
  experience: false,
  projects: false,
  education: true,
  languages: false,
  open_questions: true,
  advanced_rules: false,
  salary_advanced: false,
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

function deriveInitialSalaryToggles(
  profile: CandidateProfile,
): Record<SalaryConditionalKey, boolean> {
  const s = profile.salary;
  return {
    pj:
      (s.contract_types ?? []).includes("PJ") ||
      (s.pj_minimum !== null && s.pj_minimum !== undefined) ||
      (s.pj_target !== null && s.pj_target !== undefined) ||
      Boolean(s.has_active_cnpj) ||
      Boolean(s.has_pj_experience),
    usd:
      (s.usd_minimum !== null && s.usd_minimum !== undefined) ||
      (s.usd_target !== null && s.usd_target !== undefined),
    eur:
      (s.eur_minimum !== null && s.eur_minimum !== undefined) ||
      (s.eur_target !== null && s.eur_target !== undefined),
  };
}

function ProfileErrorAlert({
  error,
  alertRef,
  onDismiss,
  onNavigateTarget,
}: {
  error: ParsedApiError;
  alertRef: React.RefObject<HTMLDivElement | null>;
  onDismiss?: () => void;
  onNavigateTarget?: (target: ProfileFieldTarget) => void;
}) {
  return (
    <div
      ref={alertRef}
      role="alert"
      className="rounded-[var(--radius-card)] border border-status-err/40 bg-status-err/10 p-3 text-xs text-status-err"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
          <div className="min-w-0">
            <p className="font-semibold text-ink-primary">{error.message}</p>
            {error.issues.length > 0 && (
              <ul className="mt-1.5 space-y-1 font-mono text-xs text-status-err">
                {error.issues.map((issue, idx) => (
                  <li key={idx} className="break-words">
                    {issue.target && onNavigateTarget ? (
                      <button
                        type="button"
                        onClick={() => onNavigateTarget(issue.target!)}
                        className="inline-flex items-center gap-1 text-left underline decoration-status-err/50 underline-offset-2 transition hover:text-ink-primary"
                      >
                        <span>{issue.text}</span>
                        <ArrowUpRight className="h-3 w-3 shrink-0" />
                      </button>
                    ) : (
                      <span>{issue.text}</span>
                    )}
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

export function ProfilePage({
  onDirtyChange,
  agentMode = false,
  onOpenAgentPrompt,
}: ProfilePageProps = {}) {
  const [profile, setProfile] = useState<CandidateProfile | null>(null);
  const [profileBaselineJson, setProfileBaselineJson] = useState<string>("");
  const [profileJsonText, setProfileJsonText] = useState<string>("");
  const [profileJsonError, setProfileJsonError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<ProfileTabId>("identity");
  const [sectionOpen, setSectionOpen] =
    useState<Record<ProfileSectionKey, boolean>>(INITIAL_SECTION_OPEN);
  const [salaryToggles, setSalaryToggles] = useState<
    Record<SalaryConditionalKey, boolean>
  >({ pj: false, usd: false, eur: false });

  const [profileMissing, setProfileMissing] = useState<boolean>(false);
  const [profileLoading, setProfileLoading] = useState<boolean>(true);
  const [profileSaving, setProfileSaving] = useState<boolean>(false);
  const [profileError, setProfileError] = useState<ParsedApiError | null>(null);

  const [showAiGeneratorModal, setShowAiGeneratorModal] =
    useState<boolean>(false);
  const [showReloadConfirm, setShowReloadConfirm] = useState<boolean>(false);
  const [aiDraftMeta, setAiDraftMeta] = useState<ExtractProfileResponse | null>(
    null,
  );
  const [reviewConfirmed, setReviewConfirmed] = useState<boolean>(false);
  const [pendingFocusId, setPendingFocusId] = useState<string | null>(null);

  const errorAlertRef = useRef<HTMLDivElement | null>(null);

  const loadProfileData = useCallback(
    async (opts?: { signal?: AbortSignal; notifyOnSuccess?: boolean }) => {
      const signal = opts?.signal;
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
        setSalaryToggles(deriveInitialSalaryToggles(normalized));
        setAiDraftMeta(null);
        setReviewConfirmed(false);
        if (opts?.notifyOnSuccess) {
          pushNotification({
            category: "system",
            kind: "info",
            title: "Perfil recarregado",
            body: "Dados atualizados a partir de data/perfil.json.",
          });
        }
      } catch (err) {
        if (signal?.aborted) return;
        if (err instanceof ApiError && err.status === 404) {
          setProfile(null);
          setProfileJsonText("");
          setProfileBaselineJson("");
          setProfileMissing(true);
          setProfileError(null);
        } else {
          setProfileError(parseProfileApiError(err));
        }
      } finally {
        if (!signal?.aborted) {
          setProfileLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadProfileData({ signal: controller.signal });
    return () => controller.abort();
  }, [loadProfileData]);

  // Close AI generator modal or reload confirmation on Esc
  useEffect(() => {
    if (!showAiGeneratorModal && !showReloadConfirm) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (showReloadConfirm) {
          setShowReloadConfirm(false);
        } else if (showAiGeneratorModal) {
          setShowAiGeneratorModal(false);
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [showAiGeneratorModal, showReloadConfirm]);

  // Auto-scroll validation errors into view
  useEffect(() => {
    if (!profileError) return;
    const el = errorAlertRef.current;
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [profileError]);

  // Execute deferred focus + scroll after tab/section state settles
  useEffect(() => {
    if (!pendingFocusId) return;
    const targetId = pendingFocusId;
    const timer = window.setTimeout(() => {
      focusAndScrollProfileField(targetId);
      setPendingFocusId((current) => (current === targetId ? null : current));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [pendingFocusId, activeTab, sectionOpen, salaryToggles]);

  const profileIsDirty = useMemo(() => {
    if (!profile && !profileJsonText) return false;
    if (profileMissing || aiDraftMeta !== null) return true;
    return profileJsonText.trim() !== profileBaselineJson.trim();
  }, [
    profile,
    profileJsonText,
    profileBaselineJson,
    profileMissing,
    aiDraftMeta,
  ]);

  // Notify parent App.tsx global navigation guard
  useEffect(() => {
    onDirtyChange?.(profileIsDirty);
  }, [onDirtyChange, profileIsDirty]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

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

  // Per-tab pending review badges (when AI draft is active)
  const pendingReviewByTab = useMemo(() => {
    const counts: Record<ProfileTabId, number> = {
      identity: 0,
      career: 0,
      salary: 0,
      diversity: 0,
      rules: 0,
      json: 0,
    };
    if (!isReviewGated || !profile) return counts;
    for (const check of essentialChecks) {
      if (!check.ok) {
        const target = resolveEssentialCheckTarget(check.id, profile);
        counts[target.tab] += 1;
      }
    }
    return counts;
  }, [isReviewGated, essentialChecks, profile]);

  // Per-tab Pydantic validation errors + field highlight set
  const { errorCountByTab, errorFields } = useMemo(() => {
    const counts: Record<ProfileTabId, number> = {
      identity: 0,
      career: 0,
      salary: 0,
      diversity: 0,
      rules: 0,
      json: 0,
    };
    const fields = new Set<string>();
    if (profileError) {
      for (const issue of profileError.issues) {
        if (issue.target) {
          counts[issue.target.tab] += 1;
          if (issue.target.elementId) {
            fields.add(issue.target.elementId);
          }
        }
      }
    }
    if (profileJsonError) {
      counts.json += 1;
    }
    return { errorCountByTab: counts, errorFields: fields };
  }, [profileError, profileJsonError]);

  const navigateToTarget = useCallback((target: ProfileFieldTarget) => {
    setActiveTab(target.tab);
    if (target.section) {
      setSectionOpen((prev) => ({ ...prev, [target.section!]: true }));
    }
    if (target.salaryToggle) {
      setSalaryToggles((prev) => ({ ...prev, [target.salaryToggle!]: true }));
    }
    if (target.elementId) {
      setPendingFocusId(target.elementId);
    }
  }, []);

  const handleSelectChecklistField = useCallback(
    (checkId: string) => {
      const target = resolveEssentialCheckTarget(checkId, profile);
      navigateToTarget(target);
    },
    [profile, navigateToTarget],
  );

  const handleSectionOpenChange = useCallback(
    (key: ProfileSectionKey, open: boolean) => {
      setSectionOpen((prev) => ({ ...prev, [key]: open }));
    },
    [],
  );

  const handleSalaryToggleChange = useCallback(
    (key: SalaryConditionalKey, next: boolean) => {
      setSalaryToggles((prev) => ({ ...prev, [key]: next }));
    },
    [],
  );

  const handleDraftGenerated = useCallback((result: ExtractProfileResponse) => {
    const normalized = normalizeProfile(result.draft_profile);
    setProfile(normalized);
    setProfileJsonText(JSON.stringify(normalized, null, 2));
    setProfileJsonError(null);
    setProfileError(null);
    setActiveTab("identity");
    setSalaryToggles(deriveInitialSalaryToggles(normalized));
    setAiDraftMeta(result);
    setReviewConfirmed(false);
    setShowAiGeneratorModal(false);

    const pendingCount = evaluateEssentialProfileFields(normalized).filter(
      (c) => !c.ok,
    ).length;
    pushNotification({
      category: "system",
      kind: "success",
      title: "Rascunho gerado por IA aplicado",
      body:
        pendingCount > 0
          ? `${pendingCount} campo(s) essencial(is) pendente(s) de revisão antes de salvar.`
          : "Revise os dados e confirme na barra inferior para salvar.",
    });
  }, []);

  const updateProfile = useCallback(
    (updater: (prev: CandidateProfile) => CandidateProfile) => {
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
    setSalaryToggles(deriveInitialSalaryToggles(cloned));
    setActiveTab("identity");
  };

  const handleJsonChange = (text: string) => {
    setProfileJsonText(text);
    try {
      const parsed = JSON.parse(text) as unknown;
      if (!isRecord(parsed)) {
        setProfileJsonError("O JSON raiz deve ser um objeto de perfil válido.");
        return;
      }
      setProfileJsonError(null);
      if (getMissingProfileSections(parsed).length === 0) {
        const normalized = normalizeProfile(
          parsed as unknown as CandidateProfile,
        );
        setProfile(normalized);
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
      pushNotification({
        category: "system",
        kind: "info",
        title: "JSON formatado",
      });
    } catch (err) {
      setProfileJsonError(
        err instanceof Error
          ? err.message
          : "Não foi possível formatar JSON inválido.",
      );
    }
  };

  const handleSelectTab = (nextTab: ProfileTabId) => {
    if (activeTab === "json" && nextTab !== "json") {
      if (profileJsonError) return;
      try {
        const parsed = JSON.parse(profileJsonText) as unknown;
        const missing = getMissingProfileSections(parsed);
        if (missing.length > 0) {
          setProfileError({
            message:
              "Não é possível alternar para as abas do formulário enquanto seções obrigatórias estiverem ausentes no JSON.",
            issues: missing.map((sec) => ({
              text: `Seção ausente ou inválida: ${sec}`,
              loc: [sec],
            })),
          });
          return;
        }
        const normalized = normalizeProfile(parsed as CandidateProfile);
        setProfile(normalized);
        setSalaryToggles((prev) => {
          const derived = deriveInitialSalaryToggles(normalized);
          return {
            pj: prev.pj || derived.pj,
            usd: prev.usd || derived.usd,
            eur: prev.eur || derived.eur,
          };
        });
        setProfileError(null);
      } catch {
        return;
      }
    }
    if (nextTab === "json" && profile) {
      setProfileJsonText(JSON.stringify(profile, null, 2));
      setProfileJsonError(null);
    }
    setActiveTab(nextTab);
  };

  const handleSaveProfile = async () => {
    if (saveBlockedByReview) return;
    setProfileError(null);

    let payload: CandidateProfile;
    if (activeTab === "json") {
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
          issues: [
            {
              text: err instanceof Error ? err.message : String(err),
              loc: [],
            },
          ],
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
      pushNotification({
        category: "system",
        kind: "success",
        title: "Perfil salvo com sucesso",
        body: hadExistingProfile
          ? "Validado e salvo em data/perfil.json (backup automático preservado em data/backups/)."
          : "Validado e salvo em data/perfil.json.",
      });
    } catch (err) {
      setProfileError(parseProfileApiError(err));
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
      setSalaryToggles(deriveInitialSalaryToggles(parsed));
      setProfileJsonError(null);
      setProfileError(null);
      pushNotification({
        category: "system",
        kind: "info",
        title: "Alterações descartadas",
        body: "O perfil voltou à última versão salva.",
      });
    } catch {
      void loadProfileData({ notifyOnSuccess: true });
    }
  };

  const handleReloadClick = () => {
    if (profileIsDirty) {
      setShowReloadConfirm(true);
      return;
    }
    void loadProfileData({ notifyOnSuccess: true });
  };

  const handleConfirmReload = () => {
    setShowReloadConfirm(false);
    void loadProfileData({ notifyOnSuccess: true });
  };

  const pendingTotal = useMemo(
    () =>
      isReviewGated ? essentialChecks.filter((item) => !item.ok).length : 0,
    [isReviewGated, essentialChecks],
  );

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      {/* Compact Page Action Bar + Sub-tabs (no redundant H1/H2 repeating TopBar) */}
      <div className="shrink-0 border-b border-hairline bg-surface-1/70 px-5 pt-2.5">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3">
          {profile ? (
            <div
              role="tablist"
              aria-label="Seções do perfil"
              className="-mb-px flex items-center gap-4 overflow-x-auto"
            >
              {PROFILE_TABS.map((tab) => {
                const selected = activeTab === tab.id;
                const pendingCount = pendingReviewByTab[tab.id];
                const errCount = errorCountByTab[tab.id];
                const disabled =
                  activeTab === "json" &&
                  tab.id !== "json" &&
                  Boolean(profileJsonError);

                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    id={`profile-tab-${tab.id}`}
                    aria-selected={selected}
                    aria-controls={`profile-tabpanel-${tab.id}`}
                    disabled={disabled}
                    title={
                      disabled
                        ? "Corrija o erro de sintaxe JSON antes de alternar para outra aba"
                        : undefined
                    }
                    onClick={() => handleSelectTab(tab.id)}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
                      selected
                        ? "border-accent text-ink-primary"
                        : "border-transparent text-ink-secondary hover:text-ink-primary"
                    }`}
                  >
                    <span>{tab.label}</span>
                    {errCount > 0 && (
                      <span
                        aria-label={`${errCount} erro(s) de validação`}
                        className="rounded-full bg-status-err/15 px-1.5 py-0.5 font-mono text-[0.625rem] font-semibold leading-none text-status-err"
                      >
                        {errCount}
                      </span>
                    )}
                    {errCount === 0 && pendingCount > 0 && (
                      <span
                        aria-label={`${pendingCount} pendência(s) de revisão`}
                        className="rounded-full bg-status-warn/18 px-1.5 py-0.5 font-mono text-[0.625rem] font-semibold leading-none text-status-warn"
                      >
                        {pendingCount}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="pb-2.5 text-xs text-ink-muted">
              <code className="font-mono text-ink-secondary">
                data/perfil.json
              </code>
            </div>
          )}

          <div className="flex shrink-0 items-center gap-2 pb-2">
            <button
              type="button"
              onClick={() => setShowAiGeneratorModal(true)}
              disabled={profileLoading || profileSaving}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/50 bg-surface-1 px-2.5 py-1.5 text-xs font-medium text-accent transition hover:bg-accent-subtle/60 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>Gerar / atualizar com IA</span>
              {isReviewGated && (
                <span className="rounded-full bg-status-warn/20 px-1.5 py-0.5 font-mono text-[0.625rem] font-semibold leading-none text-status-warn">
                  {pendingTotal > 0 ? `${pendingTotal} pend.` : "rascunho"}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={handleReloadClick}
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
      </div>

      {/* Main Scrollable Content */}
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        <div className="mx-auto max-w-5xl space-y-5 pb-6">
          {profileError && (
            <ProfileErrorAlert
              error={profileError}
              alertRef={errorAlertRef}
              onDismiss={() => setProfileError(null)}
              onNavigateTarget={navigateToTarget}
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
                  ? "Gere um rascunho automático a partir do seu Currículo Master com IA ou crie um perfil inicial para preencher manualmente."
                  : "Corrija o arquivo existente ou inicialize um novo modelo para sobrescrever após validação."}
              </p>
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowAiGeneratorModal(true)}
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
                  onRegenerateClick={() => setShowAiGeneratorModal(true)}
                  onSelectField={handleSelectChecklistField}
                />
              )}

              {profileMissing && !aiDraftMeta && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-card)] border border-status-warn/40 bg-status-warn/10 px-3.5 py-2.5 text-xs text-status-warn">
                  <span>
                    Modo rascunho: o arquivo <code>data/perfil.json</code> será
                    criado ao clicar em <strong>Salvar perfil</strong>.
                  </span>
                  <button
                    type="button"
                    onClick={() => setShowAiGeneratorModal(true)}
                    className="inline-flex items-center gap-1 font-semibold underline underline-offset-2 hover:text-ink-primary"
                  >
                    <Sparkles className="h-3 w-3" />
                    <span>Preencher com IA</span>
                  </button>
                </div>
              )}

              {/* Active Tab Panel */}
              <div
                role="tabpanel"
                id={`profile-tabpanel-${activeTab}`}
                aria-labelledby={`profile-tab-${activeTab}`}
              >
                {activeTab === "identity" && (
                  <ProfileIdentityTab
                    profile={profile}
                    updateProfile={updateProfile}
                    sectionOpen={sectionOpen}
                    onSectionOpenChange={handleSectionOpenChange}
                    errorFields={errorFields}
                  />
                )}

                {activeTab === "career" && (
                  <ProfileCareerTab
                    profile={profile}
                    updateProfile={updateProfile}
                    sectionOpen={sectionOpen}
                    onSectionOpenChange={handleSectionOpenChange}
                    onFocusElement={setPendingFocusId}
                    errorFields={errorFields}
                  />
                )}

                {activeTab === "salary" && (
                  <ProfileSalaryTab
                    profile={profile}
                    updateProfile={updateProfile}
                    salaryToggles={salaryToggles}
                    onSalaryToggleChange={handleSalaryToggleChange}
                    sectionOpen={sectionOpen}
                    onSectionOpenChange={handleSectionOpenChange}
                    errorFields={errorFields}
                  />
                )}

                {activeTab === "diversity" && (
                  <ProfileDiversityTab
                    profile={profile}
                    updateProfile={updateProfile}
                  />
                )}

                {activeTab === "rules" && (
                  <ProfileRulesTab
                    profile={profile}
                    updateProfile={updateProfile}
                    sectionOpen={sectionOpen}
                    onSectionOpenChange={handleSectionOpenChange}
                    errorFields={errorFields}
                  />
                )}

                {activeTab === "json" && (
                  <ProfileJsonTab
                    profile={profile}
                    jsonText={profileJsonText}
                    jsonError={profileJsonError}
                    onJsonChange={handleJsonChange}
                    onFormatJson={handleFormatProfileJson}
                  />
                )}
              </div>

              {/* Sticky Profile Save Bar */}
              <div className="sticky bottom-0 z-20 space-y-2.5 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 px-4 py-3 shadow-lg">
                {isReviewGated && (
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-[var(--radius-control)] border border-accent/35 bg-canvas/85 px-3 py-2 text-xs">
                    <input
                      type="checkbox"
                      checked={reviewConfirmed}
                      onChange={(e) => setReviewConfirmed(e.target.checked)}
                      className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)]"
                    />
                    <span className="font-medium text-ink-primary">
                      Confirmo que revisei os dados essenciais gerados pela IA e
                      estão corretos
                    </span>
                  </label>
                )}

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="text-xs text-ink-secondary">
                    {profileJsonError ? (
                      <span className="text-status-warn">
                        Corrija a sintaxe JSON antes de salvar.
                      </span>
                    ) : isReviewGated && hasMissingEssentials ? (
                      <span className="text-status-warn">
                        Complete os {pendingTotal} campo(s) essencial(is)
                        pendente(s) no checklist antes de salvar.
                      </span>
                    ) : isReviewGated && !reviewConfirmed ? (
                      <span className="text-status-warn">
                        Marque a confirmação de revisão acima para habilitar o
                        salvamento.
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
              </div>
            </>
          )}
        </div>
      </div>

      {/* Dedicated Modal / Drawer for ProfileAiGeneratorPanel */}
      {showAiGeneratorModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Gerar ou atualizar perfil com IA"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowAiGeneratorModal(false);
            }
          }}
        >
          <div className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
            <ProfileAiGeneratorPanel
              inModal
              agentMode={agentMode}
              onOpenAgentPrompt={onOpenAgentPrompt}
              hasExistingProfile={!profileMissing && Boolean(profileBaselineJson)}
              onDraftGenerated={handleDraftGenerated}
              onClose={() => setShowAiGeneratorModal(false)}
            />
          </div>
        </div>
      )}

      {/* Confirmation Dialog for Recarregar when profileIsDirty */}
      {showReloadConfirm && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Confirmar recarregamento do perfil"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowReloadConfirm(false);
            }
          }}
        >
          <div className="w-full max-w-md space-y-4 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-5 shadow-2xl">
            <div className="space-y-1">
              <h3 className="text-sm font-semibold text-ink-primary">
                Descartar alterações não salvas?
              </h3>
              <p className="text-xs leading-relaxed text-ink-secondary">
                {isReviewGated
                  ? "Você possui um rascunho gerado por IA aguardando revisão. Recarregar o arquivo data/perfil.json descartará este rascunho."
                  : "Existem alterações não salvas no formulário. Recarregar o arquivo data/perfil.json descartará as edições atuais."}
              </p>
            </div>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowReloadConfirm(false)}
                className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3"
              >
                Cancelar
              </button>
              <button
                type="button"
                onClick={handleConfirmReload}
                className="rounded-[var(--radius-control)] bg-status-err px-3 py-1.5 text-xs font-semibold text-canvas transition hover:opacity-90"
              >
                Recarregar e descartar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
