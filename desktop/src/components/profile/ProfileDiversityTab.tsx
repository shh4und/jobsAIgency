import { Info } from "lucide-react";
import { Select } from "../Select";
import { normalizeDiversity } from "../ProfileFormSections";
import {
  PCD_TYPES,
  type BiologicalSex,
  type CandidateProfile,
  type DiversityInfo,
  type GenderIdentity,
  type PcdType,
  type RaceEthnicity,
  type SexualOrientation,
} from "@/lib/types";
import { profileFieldClass } from "./ProfileFormPrimitives";

const PCD_TYPE_LABELS: Record<PcdType, string> = {
  fisica: "Física / Motora",
  auditiva: "Auditiva",
  visual: "Visual",
  intelectual: "Intelectual / Cognitiva",
  psicossocial: "Psicossocial / Mental",
  tea: "Transtorno do Espectro Autista (TEA)",
  multipla: "Múltipla",
  reabilitado_inss: "Reabilitado(a) pelo INSS",
};

const BIOLOGICAL_SEX_OPTIONS: ReadonlyArray<{
  value: BiologicalSex | "";
  label: string;
}> = [
  { value: "", label: "Não informar" },
  { value: "feminino", label: "Feminino" },
  { value: "masculino", label: "Masculino" },
  { value: "intersexo", label: "Intersexo" },
  { value: "prefer_not_to_say", label: "Prefiro não informar" },
];

const GENDER_IDENTITY_OPTIONS: ReadonlyArray<{
  value: GenderIdentity | "";
  label: string;
}> = [
  { value: "", label: "Não informar" },
  { value: "mulher_cis", label: "Mulher cisgênero" },
  { value: "mulher_trans", label: "Mulher trans ou Travesti" },
  { value: "homem_cis", label: "Homem cisgênero" },
  { value: "homem_trans", label: "Homem trans" },
  { value: "nao_binario", label: "Pessoa não-binária" },
  { value: "outro", label: "Outro" },
  { value: "prefer_not_to_say", label: "Prefiro não informar" },
];

const SEXUAL_ORIENTATION_OPTIONS: ReadonlyArray<{
  value: SexualOrientation | "";
  label: string;
}> = [
  { value: "", label: "Não informar" },
  { value: "heterossexual", label: "Heterossexual" },
  { value: "homossexual", label: "Homossexual (Gay / Lésbica)" },
  { value: "bissexual", label: "Bissexual" },
  { value: "pansexual", label: "Pansexual" },
  { value: "assexual", label: "Assexual" },
  { value: "outro", label: "Outro" },
  { value: "prefer_not_to_say", label: "Prefiro não informar" },
];

const RACE_ETHNICITY_OPTIONS: ReadonlyArray<{
  value: RaceEthnicity | "";
  label: string;
}> = [
  { value: "", label: "Não informar" },
  { value: "branca", label: "Branca" },
  { value: "preta", label: "Preta" },
  { value: "parda", label: "Parda" },
  { value: "amarela", label: "Amarela" },
  { value: "indigena", label: "Indígena" },
  { value: "prefer_not_to_say", label: "Prefiro não informar" },
];

export interface ProfileDiversityTabProps {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
}

export function ProfileDiversityTab({
  profile,
  updateProfile,
}: ProfileDiversityTabProps) {
  const diversity = normalizeDiversity(profile.diversity);

  const updateDiversity = (patch: Partial<DiversityInfo>) => {
    updateProfile((p) => ({
      ...p,
      diversity: {
        ...normalizeDiversity(p.diversity),
        ...patch,
      },
    }));
  };

  const togglePcdType = (pcdType: PcdType) => {
    updateProfile((p) => {
      const current = normalizeDiversity(p.diversity);
      const exists = current.pcd_types.includes(pcdType);
      const nextTypes = exists
        ? current.pcd_types.filter((item) => item !== pcdType)
        : [...current.pcd_types, pcdType];
      return {
        ...p,
        diversity: {
          ...current,
          pcd_types: nextTypes,
        },
      };
    });
  };

  return (
    <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-4">
      <h3 className="border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
        Diversidade &amp; Inclusão (PcD / Ações Afirmativas)
      </h3>

      {/* Mandatory PcD field */}
      <div
        id="profile-field-diversity-is_pcd"
        className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-ink-primary">
              <span>Pessoa com Deficiência (PcD)</span>
              <span className="font-mono text-[0.6875rem] font-semibold text-status-warn">
                * obrigatório
              </span>
            </div>
            <p className="mt-0.5 text-xs text-ink-muted">
              Indica elegibilidade para vagas exclusivas PcD (Lei de Cotas).
            </p>
          </div>

          <div
            role="radiogroup"
            aria-label="Pessoa com Deficiência (PcD)"
            className="inline-flex rounded-[var(--radius-control)] border border-hairline bg-surface-1 p-0.5"
          >
            <button
              type="button"
              role="radio"
              aria-checked={!diversity.is_pcd}
              onClick={() =>
                updateDiversity({
                  is_pcd: false,
                  pcd_types: [],
                  pcd_has_medical_report: null,
                })
              }
              className={`rounded-[var(--radius-control)] px-3 py-1 text-xs font-medium transition-colors ${
                !diversity.is_pcd
                  ? "bg-ink-primary text-canvas"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              Não
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={diversity.is_pcd}
              onClick={() => updateDiversity({ is_pcd: true })}
              className={`rounded-[var(--radius-control)] px-3 py-1 text-xs font-medium transition-colors ${
                diversity.is_pcd
                  ? "bg-accent text-canvas"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              Sim
            </button>
          </div>
        </div>

        {diversity.is_pcd && (
          <div className="space-y-3.5 border-t border-hairline pt-3">
            <div id="profile-field-diversity-pcd_types">
              <span className="block text-xs font-medium text-ink-secondary">
                Tipos de deficiência
              </span>
              <p className="mt-0.5 text-xs text-ink-muted">
                Selecione todas as opções que se aplicam.
              </p>
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {PCD_TYPES.map((pcdType) => {
                  const checked = diversity.pcd_types.includes(pcdType);
                  return (
                    <label
                      key={pcdType}
                      className={`inline-flex cursor-pointer items-center gap-2 rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs transition-colors ${
                        checked
                          ? "border-accent/50 bg-accent-subtle text-ink-primary"
                          : "border-hairline bg-surface-1 text-ink-secondary hover:border-hairline-strong"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => togglePcdType(pcdType)}
                        className="h-3.5 w-3.5"
                      />
                      <span>{PCD_TYPE_LABELS[pcdType]}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="max-w-xs">
              <label
                htmlFor="profile-field-diversity-pcd_has_medical_report"
                className="block text-xs font-medium text-ink-secondary"
              >
                Possui laudo médico com CID?
              </label>
              <Select
                id="profile-field-diversity-pcd_has_medical_report"
                aria-label="Possui laudo médico com CID?"
                value={
                  diversity.pcd_has_medical_report === null ||
                  diversity.pcd_has_medical_report === undefined
                    ? ""
                    : diversity.pcd_has_medical_report
                      ? "true"
                      : "false"
                }
                onChange={(e) => {
                  const raw = e.target.value;
                  updateDiversity({
                    pcd_has_medical_report:
                      raw === "" ? null : raw === "true",
                  });
                }}
                className={`mt-1 ${profileFieldClass()}`}
              >
                <option value="">Não informado</option>
                <option value="true">Sim</option>
                <option value="false">Não</option>
              </Select>
            </div>
          </div>
        )}
      </div>

      {/* Optional affirmative action fields */}
      <div className="space-y-3">
        <div className="flex items-start gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 px-3 py-2.5 text-xs leading-relaxed text-ink-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
          <div className="space-y-1">
            <p className="font-medium text-ink-primary">
              Campos opcionais — privacidade e uso local
            </p>
            <p className="text-ink-muted">
              Estes dados ficam armazenados exclusivamente no seu arquivo local{" "}
              <code className="font-mono text-ink-secondary">perfil.json</code>{" "}
              e são usados apenas para filtrar vagas afirmativas exclusivas
              incompatíveis durante a triagem. Cada campo representa um conceito
              distinto: <strong>sexo designado ao nascer</strong> (registro
              biológico), <strong>identidade de gênero</strong> (como você se
              identifica), <strong>orientação sexual</strong> (atração
              afetiva/sexual) e <strong>cor / raça / etnia</strong>{" "}
              (autodeclaração IBGE).
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div>
            <label
              htmlFor="profile-field-diversity-biological_sex"
              className="block text-xs font-medium text-ink-secondary"
            >
              Sexo designado ao nascer
            </label>
            <Select
              id="profile-field-diversity-biological_sex"
              aria-label="Sexo designado ao nascer"
              value={diversity.biological_sex ?? ""}
              onChange={(e) =>
                updateDiversity({
                  biological_sex: (e.target.value ||
                    null) as BiologicalSex | null,
                })
              }
              className={`mt-1 ${profileFieldClass()}`}
            >
              {BIOLOGICAL_SEX_OPTIONS.map((opt) => (
                <option key={opt.value || "empty"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>

          <div>
            <label
              htmlFor="profile-field-diversity-gender_identity"
              className="block text-xs font-medium text-ink-secondary"
            >
              Identidade de gênero
            </label>
            <Select
              id="profile-field-diversity-gender_identity"
              aria-label="Identidade de gênero"
              value={diversity.gender_identity ?? ""}
              onChange={(e) =>
                updateDiversity({
                  gender_identity: (e.target.value ||
                    null) as GenderIdentity | null,
                })
              }
              className={`mt-1 ${profileFieldClass()}`}
            >
              {GENDER_IDENTITY_OPTIONS.map((opt) => (
                <option key={opt.value || "empty"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>

          <div>
            <label
              htmlFor="profile-field-diversity-sexual_orientation"
              className="block text-xs font-medium text-ink-secondary"
            >
              Orientação sexual
            </label>
            <Select
              id="profile-field-diversity-sexual_orientation"
              aria-label="Orientação sexual"
              value={diversity.sexual_orientation ?? ""}
              onChange={(e) =>
                updateDiversity({
                  sexual_orientation: (e.target.value ||
                    null) as SexualOrientation | null,
                })
              }
              className={`mt-1 ${profileFieldClass()}`}
            >
              {SEXUAL_ORIENTATION_OPTIONS.map((opt) => (
                <option key={opt.value || "empty"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>

          <div>
            <label
              htmlFor="profile-field-diversity-race_ethnicity"
              className="block text-xs font-medium text-ink-secondary"
            >
              Cor / Raça / Etnia (IBGE)
            </label>
            <Select
              id="profile-field-diversity-race_ethnicity"
              aria-label="Cor / Raça / Etnia (IBGE)"
              value={diversity.race_ethnicity ?? ""}
              onChange={(e) =>
                updateDiversity({
                  race_ethnicity: (e.target.value ||
                    null) as RaceEthnicity | null,
                })
              }
              className={`mt-1 ${profileFieldClass()}`}
            >
              {RACE_ETHNICITY_OPTIONS.map((opt) => (
                <option key={opt.value || "empty"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>
        </div>
      </div>
    </section>
  );
}
