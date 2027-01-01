import { Check, Plus, X } from "lucide-react";
import { Select } from "../Select";
import type {
  CandidateProfile,
  ContractType,
  SalaryPeriod,
  WorkModel,
} from "@/lib/types";
import {
  ProfileIsoDateInput,
  ProfileSectionCard,
  ProfileTagListInput,
  ProfileToggleSwitch,
  nullableNum,
  nullableStr,
  profileFieldClass,
} from "./ProfileFormPrimitives";
import type {
  ProfileSectionKey,
  SalaryConditionalKey,
} from "./profileNavigation";

const CONTRACT_TYPE_OPTIONS: ReadonlyArray<{
  value: ContractType;
  label: string;
}> = [
  { value: "CLT", label: "CLT" },
  { value: "PJ", label: "PJ" },
  { value: "contractor", label: "Contractor (Exterior)" },
  { value: "internship", label: "Estágio" },
  { value: "other", label: "Outro" },
];

const WORK_MODEL_OPTIONS: ReadonlyArray<{ value: WorkModel; label: string }> = [
  { value: "remote", label: "Remoto" },
  { value: "hybrid", label: "Híbrido" },
  { value: "onsite", label: "Presencial" },
];

const SALARY_PERIOD_OPTIONS: ReadonlyArray<{
  value: SalaryPeriod;
  label: string;
}> = [
  { value: "monthly", label: "Mensal" },
  { value: "yearly", label: "Anual" },
  { value: "hourly", label: "Por hora" },
];

export interface ProfileSalaryTabProps {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
  salaryToggles: Record<SalaryConditionalKey, boolean>;
  onSalaryToggleChange: (key: SalaryConditionalKey, next: boolean) => void;
  sectionOpen: Record<ProfileSectionKey, boolean>;
  onSectionOpenChange: (key: ProfileSectionKey, open: boolean) => void;
  errorFields: Set<string>;
}

export function ProfileSalaryTab({
  profile,
  updateProfile,
  salaryToggles,
  onSalaryToggleChange,
  sectionOpen,
  onSectionOpenChange,
  errorFields,
}: ProfileSalaryTabProps) {
  const hasFieldErr = (id: string) => errorFields.has(id);

  const toggleContractType = (ct: ContractType) => {
    const currentlySelected = (profile.salary.contract_types ?? []).includes(
      ct,
    );
    if (ct === "PJ" && !currentlySelected) {
      onSalaryToggleChange("pj", true);
    }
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

  const hasPjValues =
    profile.salary.pj_minimum !== null &&
      profile.salary.pj_minimum !== undefined ||
    profile.salary.pj_target !== null &&
      profile.salary.pj_target !== undefined ||
    Boolean(profile.salary.has_active_cnpj) ||
    Boolean(profile.salary.has_pj_experience);

  const hasUsdValues =
    (profile.salary.usd_minimum !== null &&
      profile.salary.usd_minimum !== undefined) ||
    (profile.salary.usd_target !== null &&
      profile.salary.usd_target !== undefined);

  const hasEurValues =
    (profile.salary.eur_minimum !== null &&
      profile.salary.eur_minimum !== undefined) ||
    (profile.salary.eur_target !== null &&
      profile.salary.eur_target !== undefined);

  const travelValue =
    profile.location.willing_to_travel === "occasional"
      ? "occasional"
      : profile.location.willing_to_travel
        ? "true"
        : "false";

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
      {/* Pretensão Salarial */}
      <div className="space-y-5">
        <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-4">
          <h3 className="border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
            Pretensão Salarial
          </h3>

          <div className="grid grid-cols-2 gap-3.5">
            <div>
              <label
                htmlFor="profile-field-salary-currency"
                className="block text-xs font-medium text-ink-secondary"
              >
                Moeda padrão (ISO 3 letras)
              </label>
              <input
                id="profile-field-salary-currency"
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
                placeholder="BRL"
                className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-salary-currency"))}`}
              />
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-period"
                className="block text-xs font-medium text-ink-secondary"
              >
                Período
              </label>
              <Select
                id="profile-field-salary-period"
                aria-label="Período salarial"
                value={profile.salary.period}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      period: e.target.value as SalaryPeriod,
                    },
                  }))
                }
                className={`mt-1 ${profileFieldClass()}`}
              >
                {SALARY_PERIOD_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-minimum"
                className="block text-xs font-medium text-ink-secondary"
              >
                Mínimo (CLT)
              </label>
              <input
                id="profile-field-salary-minimum"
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
                className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-minimum"))}`}
              />
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-target"
                className="block text-xs font-medium text-ink-secondary"
              >
                Alvo (CLT)
              </label>
              <input
                id="profile-field-salary-target"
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
                className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-target"))}`}
              />
            </div>

            <div
              id="profile-field-salary-contract_types"
              className="col-span-2"
            >
              <span className="block text-xs font-medium text-ink-secondary">
                Tipos de contrato aceitos *
              </span>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {CONTRACT_TYPE_OPTIONS.map((ct) => {
                  const selected = profile.salary.contract_types.includes(
                    ct.value,
                  );
                  return (
                    <button
                      key={ct.value}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleContractType(ct.value)}
                      className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2.5 py-1 text-xs font-medium transition ${
                        selected
                          ? "border-accent/60 bg-accent-subtle text-accent"
                          : "border-hairline bg-canvas text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
                      }`}
                    >
                      {selected && <Check className="h-3 w-3" />}
                      <span>{ct.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="col-span-2">
              <ProfileToggleSwitch
                id="profile-field-salary-negotiable"
                checked={profile.salary.negotiable}
                onChange={(v) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: { ...p.salary, negotiable: v },
                  }))
                }
                label="Pretensão negociável"
                description="Permite flexibilizar a faixa informada conforme pacote de benefícios."
              />
            </div>
          </div>

          {/* Conditional Toggle: PJ / CNPJ */}
          <div className="space-y-3 border-t border-hairline pt-3">
            <ProfileToggleSwitch
              id="profile-toggle-salary-pj"
              checked={salaryToggles.pj}
              onChange={(next) => onSalaryToggleChange("pj", next)}
              label="Aceita PJ / CNPJ"
              description="Exibe faixas de faturamento PJ, status de CNPJ ativo e experiência prévia."
              badge={!salaryToggles.pj && hasPjValues ? "preenchido" : undefined}
            />
            {salaryToggles.pj && (
              <div className="grid grid-cols-2 gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 p-3">
                <div>
                  <label
                    htmlFor="profile-field-salary-pj_minimum"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Mínimo PJ
                  </label>
                  <input
                    id="profile-field-salary-pj_minimum"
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
                    placeholder="8000"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-pj_minimum"))}`}
                  />
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-pj_target"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Alvo PJ
                  </label>
                  <input
                    id="profile-field-salary-pj_target"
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
                    placeholder="12000"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-pj_target"))}`}
                  />
                </div>
                <div className="col-span-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <ProfileToggleSwitch
                    id="profile-field-salary-has_active_cnpj"
                    checked={Boolean(profile.salary.has_active_cnpj)}
                    onChange={(v) =>
                      updateProfile((p) => ({
                        ...p,
                        salary: { ...p.salary, has_active_cnpj: v },
                      }))
                    }
                    label="Possui CNPJ ativo"
                  />
                  <ProfileToggleSwitch
                    id="profile-field-salary-has_pj_experience"
                    checked={Boolean(profile.salary.has_pj_experience)}
                    onChange={(v) =>
                      updateProfile((p) => ({
                        ...p,
                        salary: { ...p.salary, has_pj_experience: v },
                      }))
                    }
                    label="Experiência como PJ"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Conditional Toggle: USD */}
          <div className="space-y-3 border-t border-hairline pt-3">
            <ProfileToggleSwitch
              id="profile-toggle-salary-usd"
              checked={salaryToggles.usd}
              onChange={(next) => onSalaryToggleChange("usd", next)}
              label="Pretensão em USD"
              description="Define faixa para vagas internacionais remuneradas em dólar."
              badge={
                !salaryToggles.usd && hasUsdValues ? "preenchido" : undefined
              }
            />
            {salaryToggles.usd && (
              <div className="grid grid-cols-2 gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 p-3">
                <div>
                  <label
                    htmlFor="profile-field-salary-usd_minimum"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Mínimo em USD
                  </label>
                  <input
                    id="profile-field-salary-usd_minimum"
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
                    placeholder="2500"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-usd_minimum"))}`}
                  />
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-usd_target"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Alvo em USD
                  </label>
                  <input
                    id="profile-field-salary-usd_target"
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
                    placeholder="3500"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-usd_target"))}`}
                  />
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-usd_period"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Período em USD
                  </label>
                  <Select
                    id="profile-field-salary-usd_period"
                    aria-label="Período em USD"
                    value={profile.salary.usd_period ?? "monthly"}
                    onChange={(e) =>
                      updateProfile((p) => ({
                        ...p,
                        salary: {
                          ...p.salary,
                          usd_period: e.target.value as SalaryPeriod,
                        },
                      }))
                    }
                    className={`mt-1 ${profileFieldClass()}`}
                  >
                    {SALARY_PERIOD_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </Select>
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-usd_brl_rate"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Câmbio USD/BRL de referência
                  </label>
                  <input
                    id="profile-field-salary-usd_brl_rate"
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
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-usd_brl_rate"))}`}
                  />
                </div>
              </div>
            )}
          </div>

          {/* Conditional Toggle: EUR */}
          <div className="space-y-3 border-t border-hairline pt-3">
            <ProfileToggleSwitch
              id="profile-toggle-salary-eur"
              checked={salaryToggles.eur}
              onChange={(next) => onSalaryToggleChange("eur", next)}
              label="Pretensão em EUR"
              description="Define faixa para vagas internacionais remuneradas em euro."
              badge={
                !salaryToggles.eur && hasEurValues ? "preenchido" : undefined
              }
            />
            {salaryToggles.eur && (
              <div className="grid grid-cols-2 gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 p-3">
                <div>
                  <label
                    htmlFor="profile-field-salary-eur_minimum"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Mínimo em EUR
                  </label>
                  <input
                    id="profile-field-salary-eur_minimum"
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
                    placeholder="2500"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-eur_minimum"))}`}
                  />
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-eur_target"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Alvo em EUR
                  </label>
                  <input
                    id="profile-field-salary-eur_target"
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
                    placeholder="3500"
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-eur_target"))}`}
                  />
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-eur_period"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Período em EUR
                  </label>
                  <Select
                    id="profile-field-salary-eur_period"
                    aria-label="Período em EUR"
                    value={profile.salary.eur_period ?? "monthly"}
                    onChange={(e) =>
                      updateProfile((p) => ({
                        ...p,
                        salary: {
                          ...p.salary,
                          eur_period: e.target.value as SalaryPeriod,
                        },
                      }))
                    }
                    className={`mt-1 ${profileFieldClass()}`}
                  >
                    {SALARY_PERIOD_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </Select>
                </div>
                <div>
                  <label
                    htmlFor="profile-field-salary-eur_brl_rate"
                    className="block text-xs font-medium text-ink-secondary"
                  >
                    Câmbio EUR/BRL de referência
                  </label>
                  <input
                    id="profile-field-salary-eur_brl_rate"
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
                    className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-eur_brl_rate"))}`}
                  />
                </div>
              </div>
            )}
          </div>
        </section>

        {/* Remuneração Anterior & Guardrails de Faixa */}
        <ProfileSectionCard
          id="profile-section-salary_advanced"
          title="Remuneração Anterior & Guardrails de Faixa"
          open={sectionOpen.salary_advanced}
          onOpenChange={(open) => onSectionOpenChange("salary_advanced", open)}
          hasError={
            hasFieldErr("profile-field-salary-accept_min_offer_above") ||
            hasFieldErr("profile-field-salary-max_salary_multiplier_hitl") ||
            hasFieldErr("profile-field-salary-last_remuneration") ||
            hasFieldErr("profile-field-salary-last_benefits")
          }
        >
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
            <div>
              <label
                htmlFor="profile-field-salary-accept_min_offer_above"
                className="block text-xs font-medium text-ink-secondary"
              >
                Aceitar menor faixa acima de (BRL/mês)
              </label>
              <input
                id="profile-field-salary-accept_min_offer_above"
                type="number"
                min={0}
                step="100"
                value={profile.salary.accept_min_offer_above ?? ""}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      accept_min_offer_above: nullableNum(e.target.value),
                    },
                  }))
                }
                placeholder="Ex.: 9000"
                className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-accept_min_offer_above"))}`}
              />
              <p className="mt-1 text-[0.6875rem] text-ink-muted">
                Se todas as opções obrigatórias do formulário começarem acima
                deste valor, seleciona a menor faixa sem pausar em HITL.
              </p>
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-max_salary_multiplier_hitl"
                className="block text-xs font-medium text-ink-secondary"
              >
                Multiplicador máximo sobre alvo (HITL)
              </label>
              <input
                id="profile-field-salary-max_salary_multiplier_hitl"
                type="number"
                min={1.1}
                step="0.1"
                value={profile.salary.max_salary_multiplier_hitl ?? ""}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      max_salary_multiplier_hitl: nullableNum(e.target.value),
                    },
                  }))
                }
                placeholder="Ex.: 2.5"
                className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-max_salary_multiplier_hitl"))}`}
              />
              <p className="mt-1 text-[0.6875rem] text-ink-muted">
                Aciona revisão humana se a vaga anunciar salário acima deste
                múltiplo do seu alvo.
              </p>
            </div>

            <div className="sm:col-span-2">
              <ProfileToggleSwitch
                id="profile-field-salary-prefer_not_disclose_last_salary"
                checked={
                  profile.salary.prefer_not_disclose_last_salary ?? true
                }
                onChange={(v) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      prefer_not_disclose_last_salary: v,
                    },
                  }))
                }
                label="Preferir não divulgar última remuneração"
                description="Quando ativo, evita preencher salário anterior em campos opcionais."
              />
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-last_remuneration"
                className="block text-xs font-medium text-ink-secondary"
              >
                Última remuneração
              </label>
              <input
                id="profile-field-salary-last_remuneration"
                type="number"
                min={0}
                step="100"
                value={profile.salary.last_remuneration ?? ""}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      last_remuneration: nullableNum(e.target.value),
                    },
                  }))
                }
                placeholder="Opcional"
                className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-salary-last_remuneration"))}`}
              />
            </div>

            <div>
              <label
                htmlFor="profile-field-salary-last_benefits"
                className="block text-xs font-medium text-ink-secondary"
              >
                Benefícios anteriores
              </label>
              <input
                id="profile-field-salary-last_benefits"
                type="text"
                value={profile.salary.last_benefits ?? ""}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    salary: {
                      ...p.salary,
                      last_benefits: nullableStr(e.target.value),
                    },
                  }))
                }
                placeholder="Ex.: VR/VA, plano de saúde, PLR"
                className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-salary-last_benefits"))}`}
              />
            </div>
          </div>
        </ProfileSectionCard>
      </div>

      {/* Localização & Disponibilidade */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-3.5">
        <h3 className="border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
          Localização &amp; Disponibilidade
        </h3>

        <div>
          <label
            htmlFor="profile-field-location-current_location"
            className="block text-xs font-medium text-ink-secondary"
          >
            Localização atual *
          </label>
          <input
            id="profile-field-location-current_location"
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
            className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-location-current_location"))}`}
          />
        </div>

        <div id="profile-field-location-work_models">
          <span className="block text-xs font-medium text-ink-secondary">
            Modelos de trabalho aceitos *
          </span>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {WORK_MODEL_OPTIONS.map((wm) => {
              const selected = profile.location.work_models.includes(wm.value);
              return (
                <button
                  key={wm.value}
                  type="button"
                  aria-pressed={selected}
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

        <ProfileToggleSwitch
          id="profile-field-location-require_explicit_work_model_for_remote"
          checked={Boolean(
            profile.location.require_explicit_work_model_for_remote,
          )}
          onChange={(v) =>
            updateProfile((p) => ({
              ...p,
              location: {
                ...p.location,
                require_explicit_work_model_for_remote: v,
              },
            }))
          }
          label="Exigir modelo remoto explícito na vaga"
          description="Rejeita ou sinaliza vagas que não declaram claramente se são remotas."
        />

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label
              htmlFor="profile-field-location-notice_period_days"
              className="block text-xs font-medium text-ink-secondary"
            >
              Aviso prévio (dias)
            </label>
            <input
              id="profile-field-location-notice_period_days"
              type="number"
              min={0}
              max={365}
              value={profile.location.notice_period_days ?? ""}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  location: {
                    ...p.location,
                    notice_period_days: nullableNum(e.target.value),
                  },
                }))
              }
              className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-location-notice_period_days"))}`}
            />
          </div>
          <div>
            <label
              htmlFor="profile-field-location-available_from"
              className="block text-xs font-medium text-ink-secondary"
            >
              Disponível a partir de
            </label>
            <ProfileIsoDateInput
              id="profile-field-location-available_from"
              ariaLabel="Disponível a partir de"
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

        <ProfileTagListInput
          id="profile-field-location-hybrid_cities"
          label="Cidades aceitas — Híbrido"
          helper="Apenas vagas híbridas nestas cidades passam na triagem."
          values={profile.location.hybrid_cities ?? []}
          placeholder="Ex.: São Paulo, SP"
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              location: { ...p.location, hybrid_cities: next },
            }))
          }
        />

        <ProfileTagListInput
          id="profile-field-location-onsite_cities"
          label="Cidades aceitas — Presencial"
          helper="Apenas vagas presenciais nestas cidades passam na triagem."
          values={profile.location.onsite_cities ?? []}
          placeholder="Ex.: Campinas, SP"
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              location: { ...p.location, onsite_cities: next },
            }))
          }
        />

        <ProfileToggleSwitch
          id="profile-field-location-willing_to_relocate"
          checked={profile.location.willing_to_relocate}
          onChange={(v) =>
            updateProfile((p) => ({
              ...p,
              location: { ...p.location, willing_to_relocate: v },
            }))
          }
          label="Disponível para mudança de cidade"
        />

        <ProfileTagListInput
          id="profile-field-location-relocation_targets"
          label="Destinos de mudança"
          values={profile.location.relocation_targets ?? []}
          placeholder="Ex.: São Paulo, SP"
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              location: { ...p.location, relocation_targets: next },
            }))
          }
        />

        <div>
          <label
            htmlFor="profile-field-location-willing_to_travel"
            className="block text-xs font-medium text-ink-secondary"
          >
            Disponibilidade para viagens a trabalho
          </label>
          <Select
            id="profile-field-location-willing_to_travel"
            aria-label="Disponibilidade para viagens a trabalho"
            value={travelValue}
            onChange={(e) => {
              const raw = e.target.value;
              const next: boolean | "occasional" =
                raw === "occasional" ? "occasional" : raw === "true";
              updateProfile((p) => ({
                ...p,
                location: { ...p.location, willing_to_travel: next },
              }));
            }}
            className={`mt-1 ${profileFieldClass()}`}
          >
            <option value="false">Não disponível</option>
            <option value="occasional">Ocasionalmente</option>
            <option value="true">Sim, disponível</option>
          </Select>
        </div>

        <ProfileTagListInput
          id="profile-field-location-accepted_timezones"
          label="Fusos horários aceitos"
          values={profile.location.accepted_timezones ?? []}
          placeholder="Ex.: America/Sao_Paulo"
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              location: { ...p.location, accepted_timezones: next },
            }))
          }
        />

        <div className="space-y-2 border-t border-hairline pt-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-ink-secondary">
              Autorização de trabalho por país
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
          {(profile.location.work_authorization ?? []).map((wa, idx) => (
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
                      work_authorization: p.location.work_authorization.map(
                        (item, i) =>
                          i === idx
                            ? { ...item, country: e.target.value }
                            : item,
                      ),
                    },
                  }))
                }
                className={`w-28 ${profileFieldClass()}`}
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
                        work_authorization: p.location.work_authorization.map(
                          (item, i) =>
                            i === idx
                              ? { ...item, authorized: e.target.checked }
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
                        work_authorization: p.location.work_authorization.map(
                          (item, i) =>
                            i === idx
                              ? {
                                  ...item,
                                  requires_sponsorship: e.target.checked,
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
                      work_authorization: p.location.work_authorization.filter(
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
          ))}
        </div>
      </section>
    </div>
  );
}
