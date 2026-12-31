import { Plus, Trash2 } from "lucide-react";
import { Select } from "../Select";
import type {
  CandidateProfile,
  EducationItem,
  ExperienceItem,
  LanguageProficiency,
  ProjectItem,
  SeniorityLevel,
  SkillLevel,
} from "@/lib/types";
import {
  ProfileIsoDateInput,
  ProfileLinesListEditor,
  ProfileSectionCard,
  ProfileTagListInput,
  nullableNum,
  nullableStr,
  profileFieldClass,
} from "./ProfileFormPrimitives";
import type { ProfileSectionKey } from "./profileNavigation";

const SENIORITY_OPTIONS: ReadonlyArray<{ value: SeniorityLevel; label: string }> =
  [
    { value: "intern", label: "Estágio" },
    { value: "junior", label: "Júnior" },
    { value: "mid", label: "Pleno" },
    { value: "senior", label: "Sênior" },
    { value: "staff", label: "Staff" },
    { value: "principal", label: "Principal" },
    { value: "lead", label: "Lead" },
  ];

const SKILL_LEVEL_OPTIONS: ReadonlyArray<{ value: SkillLevel; label: string }> = [
  { value: "beginner", label: "Iniciante" },
  { value: "basic", label: "Básico" },
  { value: "intermediate", label: "Intermediário" },
  { value: "advanced", label: "Avançado" },
  { value: "expert", label: "Especialista" },
];

const LANGUAGE_PROFICIENCY_OPTIONS: ReadonlyArray<{
  value: LanguageProficiency;
  label: string;
}> = [
  { value: "beginner", label: "Iniciante" },
  { value: "basic", label: "Básico" },
  { value: "intermediate", label: "Intermediário" },
  { value: "advanced", label: "Avançado" },
  { value: "fluent", label: "Fluente" },
  { value: "native", label: "Nativo" },
];

export interface ProfileCareerTabProps {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
  sectionOpen: Record<ProfileSectionKey, boolean>;
  onSectionOpenChange: (key: ProfileSectionKey, open: boolean) => void;
  onFocusElement: (elementId: string) => void;
  errorFields: Set<string>;
}

export function ProfileCareerTab({
  profile,
  updateProfile,
  sectionOpen,
  onSectionOpenChange,
  onFocusElement,
  errorFields,
}: ProfileCareerTabProps) {
  const hasFieldErr = (id: string) => errorFields.has(id);

  const updateExp = (idx: number, patch: Partial<ExperienceItem>) => {
    updateProfile((p) => ({
      ...p,
      experience: p.experience.map((item, i) =>
        i === idx ? { ...item, ...patch } : item,
      ),
    }));
  };

  const updateEdu = (idx: number, patch: Partial<EducationItem>) => {
    updateProfile((p) => ({
      ...p,
      education: p.education.map((item, i) =>
        i === idx ? { ...item, ...patch } : item,
      ),
    }));
  };

  const updateProj = (idx: number, patch: Partial<ProjectItem>) => {
    updateProfile((p) => ({
      ...p,
      projects: p.projects.map((item, i) =>
        i === idx ? { ...item, ...patch } : item,
      ),
    }));
  };

  const handleAddSkill = () => {
    const nextIdx = profile.tech_stack.skills.length;
    onSectionOpenChange("skills", true);
    updateProfile((p) => ({
      ...p,
      tech_stack: {
        ...p.tech_stack,
        skills: [
          ...p.tech_stack.skills,
          {
            name: "",
            years_of_experience: 1,
            level: "intermediate",
            last_used_year: new Date().getFullYear(),
            professional: false,
          },
        ],
      },
    }));
    onFocusElement(`profile-skill-${nextIdx}-name`);
  };

  const handleAddExperience = () => {
    const nextIdx = profile.experience.length;
    onSectionOpenChange("experience", true);
    updateProfile((p) => ({
      ...p,
      experience: [
        ...p.experience,
        {
          role: "",
          company: "",
          employment_type: null,
          location: null,
          start_date: "",
          end_date: null,
          current: false,
          highlights: [],
        },
      ],
    }));
    onFocusElement(`profile-exp-${nextIdx}-role`);
  };

  const handleAddProject = () => {
    const nextIdx = profile.projects.length;
    onSectionOpenChange("projects", true);
    updateProfile((p) => ({
      ...p,
      projects: [
        ...p.projects,
        {
          name: "",
          role: null,
          url: null,
          start_date: null,
          end_date: null,
          current: false,
          highlights: [],
        },
      ],
    }));
    onFocusElement(`profile-proj-${nextIdx}-name`);
  };

  const handleAddEducation = () => {
    const nextIdx = profile.education.length;
    onSectionOpenChange("education", true);
    updateProfile((p) => ({
      ...p,
      education: [
        ...p.education,
        {
          institution: "",
          degree: "Bacharelado",
          field_of_study: "",
          start_date: "",
          end_date: null,
          status: "completed",
          focus_areas: [],
          gpa_local: null,
          gpa_local_scale: 10.0,
          gpa_us: null,
        },
      ],
    }));
    onFocusElement(`profile-edu-${nextIdx}-institution`);
  };

  const handleAddLanguage = () => {
    const nextIdx = profile.languages.length;
    onSectionOpenChange("languages", true);
    updateProfile((p) => ({
      ...p,
      languages: [
        ...p.languages,
        { language: "", proficiency: "intermediate" },
      ],
    }));
    onFocusElement(`profile-lang-${nextIdx}-language`);
  };

  return (
    <div className="space-y-5">
      {/* Carreira & Stack Principal */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
        <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
          Carreira &amp; Stack Principal
        </h3>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label
              htmlFor="profile-field-tech_stack-primary_role"
              className="block text-xs font-medium text-ink-secondary"
            >
              Cargo principal *
            </label>
            <input
              id="profile-field-tech_stack-primary_role"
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
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-tech_stack-primary_role"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-tech_stack-seniority"
              className="block text-xs font-medium text-ink-secondary"
            >
              Senioridade atual
            </label>
            <Select
              id="profile-field-tech_stack-seniority"
              aria-label="Senioridade atual"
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
              className={`mt-1 ${profileFieldClass()}`}
            >
              {SENIORITY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>

          <div>
            <label
              htmlFor="profile-field-tech_stack-total_years_of_experience"
              className="block text-xs font-medium text-ink-secondary"
            >
              Anos totais de experiência
            </label>
            <input
              id="profile-field-tech_stack-total_years_of_experience"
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
                    total_years_of_experience: Number(e.target.value) || 0,
                  },
                }))
              }
              className={`mt-1 tabular-nums-mono ${profileFieldClass(hasFieldErr("profile-field-tech_stack-total_years_of_experience"))}`}
            />
          </div>

          <div className="md:col-span-3">
            <ProfileTagListInput
              id="profile-field-target_seniority"
              label="Senioridades alvo"
              helper="Níveis aceitos na triagem (ex.: Júnior, Pleno, Mid-Level)."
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

          <div className="md:col-span-3">
            <ProfileTagListInput
              id="profile-field-tech_stack-familiar_concepts"
              label="Conceitos e tecnologias familiares"
              helper="Conhecimento conceitual adjacente (nunca atribuído como experiência prática em projetos passados)."
              values={profile.tech_stack.familiar_concepts ?? []}
              placeholder="Ex.: Event Sourcing, GraphQL, Observabilidade"
              onChange={(next) =>
                updateProfile((p) => ({
                  ...p,
                  tech_stack: {
                    ...p.tech_stack,
                    familiar_concepts: next,
                  },
                }))
              }
            />
          </div>
        </div>
      </section>

      {/* Resumo Profissional */}
      <ProfileSectionCard
        id="profile-section-summary"
        title="Resumo Profissional"
        open={sectionOpen.summary}
        onOpenChange={(open) => onSectionOpenChange("summary", open)}
        hasError={hasFieldErr("profile-field-summary")}
      >
        <textarea
          id="profile-field-summary"
          rows={4}
          value={profile.summary ?? ""}
          onChange={(e) =>
            updateProfile((p) => ({ ...p, summary: nullableStr(e.target.value) }))
          }
          placeholder="Resumo objetivo da sua experiência e especialidades..."
          className={profileFieldClass(hasFieldErr("profile-field-summary"))}
        />
      </ProfileSectionCard>

      {/* Habilidades Técnicas & Certificações */}
      <ProfileSectionCard
        id="profile-section-skills"
        title="Habilidades Técnicas & Certificações"
        count={profile.tech_stack.skills.length}
        open={sectionOpen.skills}
        onOpenChange={(open) => onSectionOpenChange("skills", open)}
        hasError={Array.from(errorFields).some((id) =>
          id.startsWith("profile-skill-"),
        )}
        action={
          <button
            id="profile-action-add-skill"
            type="button"
            onClick={handleAddSkill}
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Skill</span>
          </button>
        }
      >
        <ProfileLinesListEditor
          id="profile-field-tech_stack-certifications"
          label="Certificações"
          values={profile.tech_stack.certifications}
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              tech_stack: { ...p.tech_stack, certifications: next },
            }))
          }
          placeholder="AWS Certified Cloud Practitioner"
        />
        <div className="space-y-2">
          {profile.tech_stack.skills.map((skill, idx) => (
            <div
              key={idx}
              className="grid grid-cols-1 gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5 sm:grid-cols-12 sm:items-center"
            >
              <input
                id={`profile-skill-${idx}-name`}
                type="text"
                value={skill.name}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    tech_stack: {
                      ...p.tech_stack,
                      skills: p.tech_stack.skills.map((s, i) =>
                        i === idx ? { ...s, name: e.target.value } : s,
                      ),
                    },
                  }))
                }
                placeholder="Tecnologia"
                className={`sm:col-span-3 ${profileFieldClass(hasFieldErr(`profile-skill-${idx}-name`))}`}
              />
              <input
                id={`profile-skill-${idx}-years_of_experience`}
                type="number"
                min={0}
                max={50}
                step="0.5"
                value={skill.years_of_experience}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    tech_stack: {
                      ...p.tech_stack,
                      skills: p.tech_stack.skills.map((s, i) =>
                        i === idx
                          ? {
                              ...s,
                              years_of_experience: Number(e.target.value) || 0,
                            }
                          : s,
                      ),
                    },
                  }))
                }
                title="Anos de experiência"
                className={`sm:col-span-2 font-mono ${profileFieldClass()}`}
              />
              <div className="sm:col-span-2">
                <Select
                  id={`profile-skill-${idx}-level`}
                  aria-label="Nível da habilidade"
                  value={skill.level}
                  onChange={(e) =>
                    updateProfile((p) => ({
                      ...p,
                      tech_stack: {
                        ...p.tech_stack,
                        skills: p.tech_stack.skills.map((s, i) =>
                          i === idx
                            ? { ...s, level: e.target.value as SkillLevel }
                            : s,
                        ),
                      },
                    }))
                  }
                  className={profileFieldClass()}
                >
                  {SKILL_LEVEL_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </Select>
              </div>
              <input
                id={`profile-skill-${idx}-last_used_year`}
                type="number"
                min={1990}
                max={2100}
                value={skill.last_used_year ?? ""}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    tech_stack: {
                      ...p.tech_stack,
                      skills: p.tech_stack.skills.map((s, i) =>
                        i === idx
                          ? { ...s, last_used_year: nullableNum(e.target.value) }
                          : s,
                      ),
                    },
                  }))
                }
                placeholder="Ano"
                title="Último ano de uso"
                className={`sm:col-span-2 font-mono ${profileFieldClass()}`}
              />
              <label className="sm:col-span-2 inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={skill.professional}
                  onChange={(e) =>
                    updateProfile((p) => ({
                      ...p,
                      tech_stack: {
                        ...p.tech_stack,
                        skills: p.tech_stack.skills.map((s, i) =>
                          i === idx
                            ? { ...s, professional: e.target.checked }
                            : s,
                        ),
                      },
                    }))
                  }
                />
                <span>Profissional</span>
              </label>
              <button
                type="button"
                onClick={() =>
                  updateProfile((p) => ({
                    ...p,
                    tech_stack: {
                      ...p.tech_stack,
                      skills: p.tech_stack.skills.filter((_, i) => i !== idx),
                    },
                  }))
                }
                className="inline-flex justify-end text-status-err hover:text-ink-primary sm:col-span-1"
                aria-label={`Remover skill ${skill.name}`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </ProfileSectionCard>

      {/* Experiência Profissional */}
      <ProfileSectionCard
        id="profile-section-experience"
        title="Experiência Profissional"
        count={profile.experience.length}
        open={sectionOpen.experience}
        onOpenChange={(open) => onSectionOpenChange("experience", open)}
        hasError={Array.from(errorFields).some((id) =>
          id.startsWith("profile-exp-"),
        )}
        action={
          <button
            id="profile-action-add-experience"
            type="button"
            onClick={handleAddExperience}
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Experiência</span>
          </button>
        }
      >
        {profile.experience.map((exp, idx) => (
          <div
            key={idx}
            className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-ink-primary">
                {exp.role || `Experiência #${idx + 1}`}
              </span>
              <button
                type="button"
                onClick={() =>
                  updateProfile((p) => ({
                    ...p,
                    experience: p.experience.filter((_, i) => i !== idx),
                  }))
                }
                className="text-status-err hover:text-ink-primary"
                aria-label="Remover experiência"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-role`}
                  className="block text-xs text-ink-secondary"
                >
                  Cargo *
                </label>
                <input
                  id={`profile-exp-${idx}-role`}
                  type="text"
                  value={exp.role}
                  onChange={(e) => updateExp(idx, { role: e.target.value })}
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-exp-${idx}-role`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-company`}
                  className="block text-xs text-ink-secondary"
                >
                  Empresa *
                </label>
                <input
                  id={`profile-exp-${idx}-company`}
                  type="text"
                  value={exp.company}
                  onChange={(e) => updateExp(idx, { company: e.target.value })}
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-exp-${idx}-company`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-employment_type`}
                  className="block text-xs text-ink-secondary"
                >
                  Tipo de vínculo
                </label>
                <input
                  id={`profile-exp-${idx}-employment_type`}
                  type="text"
                  value={exp.employment_type ?? ""}
                  onChange={(e) =>
                    updateExp(idx, {
                      employment_type: nullableStr(e.target.value),
                    })
                  }
                  placeholder="CLT, PJ, estágio, pesquisa..."
                  className={`mt-1 ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-location`}
                  className="block text-xs text-ink-secondary"
                >
                  Local
                </label>
                <input
                  id={`profile-exp-${idx}-location`}
                  type="text"
                  value={exp.location ?? ""}
                  onChange={(e) =>
                    updateExp(idx, { location: nullableStr(e.target.value) })
                  }
                  className={`mt-1 ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-start_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Início
                </label>
                <ProfileIsoDateInput
                  id={`profile-exp-${idx}-start_date`}
                  value={exp.start_date}
                  onChange={(val) => updateExp(idx, { start_date: val ?? "" })}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-exp-${idx}-end_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Fim
                </label>
                <ProfileIsoDateInput
                  id={`profile-exp-${idx}-end_date`}
                  value={exp.end_date ?? ""}
                  onChange={(val) => updateExp(idx, { end_date: val })}
                />
              </div>
            </div>
            <label className="inline-flex items-center gap-1.5 text-xs text-ink-secondary">
              <input
                type="checkbox"
                checked={exp.current}
                onChange={(e) => updateExp(idx, { current: e.target.checked })}
              />
              <span>Emprego atual</span>
            </label>
            <ProfileLinesListEditor
              id={`profile-exp-${idx}-highlights`}
              label="Principais entregas e resultados"
              values={exp.highlights}
              onChange={(next) => updateExp(idx, { highlights: next })}
              placeholder="Desenvolvimento e sustentação de sistemas..."
            />
          </div>
        ))}
      </ProfileSectionCard>

      {/* Projetos */}
      <ProfileSectionCard
        id="profile-section-projects"
        title="Projetos"
        count={profile.projects.length}
        open={sectionOpen.projects}
        onOpenChange={(open) => onSectionOpenChange("projects", open)}
        hasError={Array.from(errorFields).some((id) =>
          id.startsWith("profile-proj-"),
        )}
        action={
          <button
            id="profile-action-add-project"
            type="button"
            onClick={handleAddProject}
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Projeto</span>
          </button>
        }
      >
        {profile.projects.map((proj, idx) => (
          <div
            key={idx}
            className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-ink-primary">
                {proj.name || `Projeto #${idx + 1}`}
              </span>
              <button
                type="button"
                onClick={() =>
                  updateProfile((p) => ({
                    ...p,
                    projects: p.projects.filter((_, i) => i !== idx),
                  }))
                }
                className="text-status-err hover:text-ink-primary"
                aria-label="Remover projeto"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label
                  htmlFor={`profile-proj-${idx}-name`}
                  className="block text-xs text-ink-secondary"
                >
                  Nome *
                </label>
                <input
                  id={`profile-proj-${idx}-name`}
                  type="text"
                  value={proj.name}
                  onChange={(e) => updateProj(idx, { name: e.target.value })}
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-proj-${idx}-name`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-proj-${idx}-role`}
                  className="block text-xs text-ink-secondary"
                >
                  Papel no projeto
                </label>
                <input
                  id={`profile-proj-${idx}-role`}
                  type="text"
                  value={proj.role ?? ""}
                  onChange={(e) =>
                    updateProj(idx, { role: nullableStr(e.target.value) })
                  }
                  className={`mt-1 ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-proj-${idx}-url`}
                  className="block text-xs text-ink-secondary"
                >
                  URL
                </label>
                <input
                  id={`profile-proj-${idx}-url`}
                  type="url"
                  value={proj.url ?? ""}
                  onChange={(e) =>
                    updateProj(idx, { url: nullableStr(e.target.value) })
                  }
                  className={`mt-1 font-mono ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-proj-${idx}-start_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Início
                </label>
                <ProfileIsoDateInput
                  id={`profile-proj-${idx}-start_date`}
                  value={proj.start_date ?? ""}
                  onChange={(val) => updateProj(idx, { start_date: val })}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-proj-${idx}-end_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Fim
                </label>
                <ProfileIsoDateInput
                  id={`profile-proj-${idx}-end_date`}
                  value={proj.end_date ?? ""}
                  onChange={(val) => updateProj(idx, { end_date: val })}
                />
              </div>
              <div className="flex items-end pb-1.5">
                <label className="inline-flex items-center gap-1.5 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={proj.current}
                    onChange={(e) =>
                      updateProj(idx, { current: e.target.checked })
                    }
                  />
                  <span>Em andamento</span>
                </label>
              </div>
            </div>
            <ProfileLinesListEditor
              id={`profile-proj-${idx}-highlights`}
              label="Principais entregas"
              values={proj.highlights}
              onChange={(next) => updateProj(idx, { highlights: next })}
              placeholder="Backend Go em Arquitetura Hexagonal..."
            />
          </div>
        ))}
      </ProfileSectionCard>

      {/* Formação Acadêmica & GPA */}
      <ProfileSectionCard
        id="profile-section-education"
        title="Formação Acadêmica & GPA"
        count={profile.education.length}
        open={sectionOpen.education}
        onOpenChange={(open) => onSectionOpenChange("education", open)}
        hasError={Array.from(errorFields).some((id) =>
          id.startsWith("profile-edu-"),
        )}
        action={
          <button
            id="profile-action-add-education"
            type="button"
            onClick={handleAddEducation}
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Formação</span>
          </button>
        }
      >
        {profile.education.map((edu, idx) => (
          <div
            key={idx}
            className="space-y-3 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-ink-primary">
                {edu.institution || `Formação #${idx + 1}`}
              </span>
              <button
                type="button"
                onClick={() =>
                  updateProfile((p) => ({
                    ...p,
                    education: p.education.filter((_, i) => i !== idx),
                  }))
                }
                className="text-status-err hover:text-ink-primary"
                aria-label="Remover formação"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-institution`}
                  className="block text-xs text-ink-secondary"
                >
                  Instituição *
                </label>
                <input
                  id={`profile-edu-${idx}-institution`}
                  type="text"
                  value={edu.institution}
                  onChange={(e) =>
                    updateEdu(idx, { institution: e.target.value })
                  }
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-edu-${idx}-institution`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-degree`}
                  className="block text-xs text-ink-secondary"
                >
                  Grau *
                </label>
                <input
                  id={`profile-edu-${idx}-degree`}
                  type="text"
                  value={edu.degree}
                  onChange={(e) => updateEdu(idx, { degree: e.target.value })}
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-edu-${idx}-degree`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-field_of_study`}
                  className="block text-xs text-ink-secondary"
                >
                  Curso *
                </label>
                <input
                  id={`profile-edu-${idx}-field_of_study`}
                  type="text"
                  value={edu.field_of_study}
                  onChange={(e) =>
                    updateEdu(idx, { field_of_study: e.target.value })
                  }
                  className={`mt-1 ${profileFieldClass(hasFieldErr(`profile-edu-${idx}-field_of_study`))}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-start_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Início
                </label>
                <ProfileIsoDateInput
                  id={`profile-edu-${idx}-start_date`}
                  value={edu.start_date}
                  onChange={(val) => updateEdu(idx, { start_date: val ?? "" })}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-end_date`}
                  className="block text-xs text-ink-secondary"
                >
                  Fim
                </label>
                <ProfileIsoDateInput
                  id={`profile-edu-${idx}-end_date`}
                  value={edu.end_date ?? ""}
                  onChange={(val) => updateEdu(idx, { end_date: val })}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-status`}
                  className="block text-xs text-ink-secondary"
                >
                  Situação
                </label>
                <input
                  id={`profile-edu-${idx}-status`}
                  type="text"
                  value={edu.status ?? ""}
                  onChange={(e) =>
                    updateEdu(idx, { status: nullableStr(e.target.value) })
                  }
                  placeholder="Concluído / Em andamento"
                  className={`mt-1 ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-gpa_local`}
                  className="block text-xs text-ink-secondary"
                >
                  Média / CR (Local)
                </label>
                <input
                  id={`profile-edu-${idx}-gpa_local`}
                  type="number"
                  min={0}
                  step="0.01"
                  value={edu.gpa_local ?? ""}
                  onChange={(e) =>
                    updateEdu(idx, { gpa_local: nullableNum(e.target.value) })
                  }
                  placeholder="8.5"
                  className={`mt-1 font-mono ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-gpa_local_scale`}
                  className="block text-xs text-ink-secondary"
                >
                  Escala Local
                </label>
                <input
                  id={`profile-edu-${idx}-gpa_local_scale`}
                  type="number"
                  min={1}
                  step="0.5"
                  value={edu.gpa_local_scale ?? 10}
                  onChange={(e) =>
                    updateEdu(idx, {
                      gpa_local_scale: nullableNum(e.target.value),
                    })
                  }
                  className={`mt-1 font-mono ${profileFieldClass()}`}
                />
              </div>
              <div>
                <label
                  htmlFor={`profile-edu-${idx}-gpa_us`}
                  className="block text-xs text-ink-secondary"
                >
                  GPA (EUA 0–4.0)
                </label>
                <input
                  id={`profile-edu-${idx}-gpa_us`}
                  type="number"
                  min={0}
                  max={4}
                  step="0.01"
                  value={edu.gpa_us ?? ""}
                  onChange={(e) =>
                    updateEdu(idx, { gpa_us: nullableNum(e.target.value) })
                  }
                  placeholder="3.4"
                  className={`mt-1 font-mono ${profileFieldClass()}`}
                />
              </div>
            </div>
            <ProfileLinesListEditor
              id={`profile-edu-${idx}-focus_areas`}
              label="Áreas de foco"
              values={edu.focus_areas}
              onChange={(next) => updateEdu(idx, { focus_areas: next })}
              placeholder="Engenharia de Software"
            />
          </div>
        ))}
      </ProfileSectionCard>

      {/* Idiomas */}
      <ProfileSectionCard
        id="profile-section-languages"
        title="Idiomas"
        count={profile.languages.length}
        open={sectionOpen.languages}
        onOpenChange={(open) => onSectionOpenChange("languages", open)}
        hasError={Array.from(errorFields).some((id) =>
          id.startsWith("profile-lang-"),
        )}
        action={
          <button
            id="profile-action-add-language"
            type="button"
            onClick={handleAddLanguage}
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Idioma</span>
          </button>
        }
      >
        <div className="space-y-2">
          {profile.languages.map((lang, idx) => (
            <div
              key={idx}
              className="grid grid-cols-1 gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5 sm:grid-cols-12 sm:items-center"
            >
              <input
                id={`profile-lang-${idx}-language`}
                type="text"
                value={lang.language}
                onChange={(e) =>
                  updateProfile((p) => ({
                    ...p,
                    languages: p.languages.map((l, i) =>
                      i === idx ? { ...l, language: e.target.value } : l,
                    ),
                  }))
                }
                placeholder="Ex.: Inglês"
                className={`sm:col-span-6 ${profileFieldClass(hasFieldErr(`profile-lang-${idx}-language`))}`}
              />
              <div className="sm:col-span-5">
                <Select
                  id={`profile-lang-${idx}-proficiency`}
                  aria-label="Proficiência no idioma"
                  value={lang.proficiency}
                  onChange={(e) =>
                    updateProfile((p) => ({
                      ...p,
                      languages: p.languages.map((l, i) =>
                        i === idx
                          ? {
                              ...l,
                              proficiency: e.target
                                .value as LanguageProficiency,
                            }
                          : l,
                      ),
                    }))
                  }
                  className={profileFieldClass()}
                >
                  {LANGUAGE_PROFICIENCY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </Select>
              </div>
              <button
                type="button"
                onClick={() =>
                  updateProfile((p) => ({
                    ...p,
                    languages: p.languages.filter((_, i) => i !== idx),
                  }))
                }
                className="inline-flex justify-end text-status-err hover:text-ink-primary sm:col-span-1"
                aria-label={`Remover idioma ${lang.language}`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </ProfileSectionCard>
    </div>
  );
}
