import { useState } from "react";
import { Plus, Trash2, ChevronDown, ChevronRight } from "lucide-react";
import { Select } from "./Select";
import type {
  CandidateProfile,
  EducationItem,
  ExperienceItem,
  LanguageProficiency,
  ProjectItem,
  SkillLevel,
} from "../lib/types";

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

const SKILL_LEVEL_OPTIONS: ReadonlyArray<{ value: SkillLevel; label: string }> = [
  { value: "beginner", label: "Beginner" },
  { value: "basic", label: "Basic" },
  { value: "intermediate", label: "Intermediate" },
  { value: "advanced", label: "Advanced" },
  { value: "expert", label: "Expert" },
];

const LANGUAGE_PROFICIENCY_OPTIONS: ReadonlyArray<{
  value: LanguageProficiency;
  label: string;
}> = [
  { value: "beginner", label: "Beginner" },
  { value: "basic", label: "Basic" },
  { value: "intermediate", label: "Intermediate" },
  { value: "advanced", label: "Advanced" },
  { value: "fluent", label: "Fluent" },
  { value: "native", label: "Native" },
];

function fieldClass(invalid = false): string {
  return `w-full rounded-[var(--radius-control)] border bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none ${
    invalid
      ? "border-status-err focus:border-status-err"
      : "border-hairline focus:border-accent"
  }`;
}

function nullableStr(val: string): string | null {
  const trimmed = val.trim();
  return trimmed ? trimmed : null;
}

function nullableNum(val: string): number | null {
  const trimmed = val.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

export function IsoDateInput({
  value,
  onChange,
  placeholder = "YYYY-MM-DD",
  ariaLabel,
}: {
  value: string | null | undefined;
  onChange: (next: string | null) => void;
  placeholder?: string;
  ariaLabel?: string;
}) {
  const strVal = value ?? "";
  const isInvalid = Boolean(strVal.trim()) && !ISO_DATE_RE.test(strVal.trim());
  return (
    <div>
      <input
        type="text"
        inputMode="numeric"
        maxLength={10}
        aria-label={ariaLabel}
        value={strVal}
        onChange={(e) => onChange(nullableStr(e.target.value))}
        placeholder={placeholder}
        className={`mt-1 font-mono ${fieldClass(isInvalid)}`}
      />
      {isInvalid && (
        <p className="mt-1 text-[10px] text-status-err">
          Use o formato YYYY-MM-DD (ex.: 2026-08-01).
        </p>
      )}
    </div>
  );
}

function SectionCard({
  title,
  count,
  defaultOpen = false,
  action,
  children,
}: {
  title: string;
  count?: number;
  defaultOpen?: boolean;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
      <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="inline-flex items-center gap-1.5 text-left text-xs font-semibold uppercase tracking-wider text-ink-primary hover:text-accent transition-colors"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 text-ink-secondary" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-ink-secondary" />
          )}
          <span>{title}</span>
          {count !== undefined && (
            <span className="ml-1 rounded-[var(--radius-control)] bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] font-normal text-ink-secondary">
              {count}
            </span>
          )}
        </button>
        {action}
      </div>
      {open && <div className="mt-3.5 space-y-3">{children}</div>}
    </section>
  );
}

export function KeyValueEditor({
  entries,
  onChange,
  keyPlaceholder,
  valuePlaceholder,
  multiline = false,
  addLabel = "Adicionar",
}: {
  entries: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  keyPlaceholder: string;
  valuePlaceholder: string;
  multiline?: boolean;
  addLabel?: string;
}) {
  const [newKey, setNewKey] = useState("");
  const [newVal, setNewVal] = useState("");
  const pairs = Object.entries(entries);

  const handleAdd = () => {
    const k = newKey.trim();
    if (!k) return;
    onChange({ ...entries, [k]: newVal.trim() });
    setNewKey("");
    setNewVal("");
  };

  const handleUpdate = (oldKey: string, nextVal: string) => {
    onChange({ ...entries, [oldKey]: nextVal });
  };

  const handleRemove = (keyToRemove: string) => {
    const copy = { ...entries };
    delete copy[keyToRemove];
    onChange(copy);
  };

  return (
    <div className="space-y-2.5">
      {pairs.map(([k, v]) => (
        <div
          key={k}
          className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5 space-y-1.5"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[11px] font-medium text-accent">
              {k}
            </span>
            <button
              type="button"
              onClick={() => handleRemove(k)}
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-0.5 text-[11px] text-status-err hover:bg-status-err/15"
              aria-label={`Remover ${k}`}
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </div>
          {multiline ? (
            <textarea
              rows={3}
              value={v}
              onChange={(e) => handleUpdate(k, e.target.value)}
              className={fieldClass()}
            />
          ) : (
            <input
              type="text"
              value={v}
              onChange={(e) => handleUpdate(k, e.target.value)}
              className={fieldClass()}
            />
          )}
        </div>
      ))}

      <div className="rounded-[var(--radius-control)] border border-dashed border-hairline-strong bg-canvas/60 p-2.5 space-y-2">
        <input
          type="text"
          value={newKey}
          onChange={(e) => setNewKey(e.target.value)}
          placeholder={keyPlaceholder}
          className={`font-mono ${fieldClass()}`}
        />
        {multiline ? (
          <textarea
            rows={2}
            value={newVal}
            onChange={(e) => setNewVal(e.target.value)}
            placeholder={valuePlaceholder}
            className={fieldClass()}
          />
        ) : (
          <input
            type="text"
            value={newVal}
            onChange={(e) => setNewVal(e.target.value)}
            placeholder={valuePlaceholder}
            className={fieldClass()}
          />
        )}
        <button
          type="button"
          onClick={handleAdd}
          disabled={!newKey.trim()}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3 disabled:opacity-45"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>{addLabel}</span>
        </button>
      </div>
    </div>
  );
}

function LinesListEditor({
  label,
  values,
  onChange,
  placeholder,
}: {
  label: string;
  values: string[];
  onChange: (next: string[]) => void;
  placeholder: string;
}) {
  return (
    <div>
      <label className="block text-xs font-medium text-ink-secondary">{label}</label>
      <textarea
        rows={Math.min(8, Math.max(3, values.length + 1))}
        value={values.join("\n")}
        onChange={(e) =>
          onChange(
            e.target.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean),
          )
        }
        placeholder={placeholder}
        className={`mt-1 ${fieldClass()}`}
      />
      <p className="mt-1 text-[11px] text-ink-muted">Um item por linha.</p>
    </div>
  );
}

export function ProfileFormSections({
  profile,
  updateProfile,
}: {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
}) {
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

  return (
    <div className="space-y-5">
      {/* Resumo Profissional */}
      <SectionCard title="Resumo Profissional (summary)" defaultOpen>
        <textarea
          rows={4}
          value={profile.summary ?? ""}
          onChange={(e) =>
            updateProfile((p) => ({ ...p, summary: nullableStr(e.target.value) }))
          }
          placeholder="Resumo objetivo da sua experiência e especialidades..."
          className={fieldClass()}
        />
      </SectionCard>

      {/* Outros Links */}
      <SectionCard
        title="Outros Links (links.other)"
        count={Object.keys(profile.links.other ?? {}).length}
      >
        <KeyValueEditor
          entries={profile.links.other ?? {}}
          onChange={(next) =>
            updateProfile((p) => ({ ...p, links: { ...p.links, other: next } }))
          }
          keyPlaceholder="Chave (ex.: mindtrace_repo)"
          valuePlaceholder="https://github.com/..."
          addLabel="Adicionar link"
        />
      </SectionCard>

      {/* Skills & Certificações */}
      <SectionCard
        title="Habilidades Técnicas & Certificações (tech_stack.skills / certifications)"
        count={profile.tech_stack.skills.length}
        action={
          <button
            type="button"
            onClick={() =>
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
              }))
            }
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Skill</span>
          </button>
        }
      >
        <LinesListEditor
          label="Certificações (certifications)"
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
                className={`sm:col-span-4 ${fieldClass()}`}
              />
              <input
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
                          ? { ...s, years_of_experience: Number(e.target.value) || 0 }
                          : s,
                      ),
                    },
                  }))
                }
                title="Anos de experiência"
                className={`sm:col-span-2 font-mono ${fieldClass()}`}
              />
              <div className="sm:col-span-2">
                <Select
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
                  className={fieldClass()}
                >
                  {SKILL_LEVEL_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </Select>
              </div>
              <input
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
                className={`sm:col-span-2 font-mono ${fieldClass()}`}
              />
              <label className="sm:col-span-1 inline-flex items-center gap-1 text-[11px] text-ink-secondary">
                <input
                  type="checkbox"
                  checked={skill.professional}
                  onChange={(e) =>
                    updateProfile((p) => ({
                      ...p,
                      tech_stack: {
                        ...p.tech_stack,
                        skills: p.tech_stack.skills.map((s, i) =>
                          i === idx ? { ...s, professional: e.target.checked } : s,
                        ),
                      },
                    }))
                  }
                />
                <span>Prof.</span>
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
                className="sm:col-span-1 inline-flex justify-end text-status-err hover:text-ink-primary"
                aria-label={`Remover skill ${skill.name}`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </SectionCard>

      {/* Formação Acadêmica (com GPA) */}
      <SectionCard
        title="Formação Acadêmica & GPA (education)"
        count={profile.education.length}
        defaultOpen
        action={
          <button
            type="button"
            onClick={() =>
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
              }))
            }
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Formação</span>
          </button>
        }
      >
        {profile.education.map((edu, idx) => (
          <div
            key={idx}
            className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 space-y-3"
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
                <label className="block text-[11px] text-ink-secondary">Instituição *</label>
                <input
                  type="text"
                  value={edu.institution}
                  onChange={(e) => updateEdu(idx, { institution: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Grau (degree) *</label>
                <input
                  type="text"
                  value={edu.degree}
                  onChange={(e) => updateEdu(idx, { degree: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Curso *</label>
                <input
                  type="text"
                  value={edu.field_of_study}
                  onChange={(e) => updateEdu(idx, { field_of_study: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Início (YYYY-MM-DD)</label>
                <IsoDateInput
                  value={edu.start_date}
                  onChange={(val) => updateEdu(idx, { start_date: val ?? "" })}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Fim (YYYY-MM-DD)</label>
                <IsoDateInput
                  value={edu.end_date ?? ""}
                  onChange={(val) => updateEdu(idx, { end_date: val })}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Status</label>
                <input
                  type="text"
                  value={edu.status ?? ""}
                  onChange={(e) => updateEdu(idx, { status: nullableStr(e.target.value) })}
                  placeholder="completed / in_progress"
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Média / MC (Local)</label>
                <input
                  type="number"
                  min={0}
                  step="0.01"
                  value={edu.gpa_local ?? ""}
                  onChange={(e) => updateEdu(idx, { gpa_local: nullableNum(e.target.value) })}
                  placeholder="6.21"
                  className={`mt-1 font-mono ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Escala Local</label>
                <input
                  type="number"
                  min={1}
                  step="0.5"
                  value={edu.gpa_local_scale ?? 10}
                  onChange={(e) =>
                    updateEdu(idx, { gpa_local_scale: nullableNum(e.target.value) })
                  }
                  className={`mt-1 font-mono ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">GPA (US 0–4.0)</label>
                <input
                  type="number"
                  min={0}
                  max={4}
                  step="0.01"
                  value={edu.gpa_us ?? ""}
                  onChange={(e) => updateEdu(idx, { gpa_us: nullableNum(e.target.value) })}
                  placeholder="2.48"
                  className={`mt-1 font-mono ${fieldClass()}`}
                />
              </div>
            </div>
            <LinesListEditor
              label="Áreas de foco (focus_areas)"
              values={edu.focus_areas}
              onChange={(next) => updateEdu(idx, { focus_areas: next })}
              placeholder="Engenharia de Software"
            />
          </div>
        ))}
      </SectionCard>

      {/* Experiência */}
      <SectionCard
        title="Experiência Profissional (experience)"
        count={profile.experience.length}
        action={
          <button
            type="button"
            onClick={() =>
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
              }))
            }
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Experiência</span>
          </button>
        }
      >
        {profile.experience.map((exp, idx) => (
          <div
            key={idx}
            className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 space-y-3"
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
                <label className="block text-[11px] text-ink-secondary">Cargo *</label>
                <input
                  type="text"
                  value={exp.role}
                  onChange={(e) => updateExp(idx, { role: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Empresa *</label>
                <input
                  type="text"
                  value={exp.company}
                  onChange={(e) => updateExp(idx, { company: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Tipo / Vínculo</label>
                <input
                  type="text"
                  value={exp.employment_type ?? ""}
                  onChange={(e) =>
                    updateExp(idx, { employment_type: nullableStr(e.target.value) })
                  }
                  placeholder="full-time / internship / research"
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Local</label>
                <input
                  type="text"
                  value={exp.location ?? ""}
                  onChange={(e) =>
                    updateExp(idx, { location: nullableStr(e.target.value) })
                  }
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Início (YYYY-MM-DD)</label>
                <IsoDateInput
                  value={exp.start_date}
                  onChange={(val) => updateExp(idx, { start_date: val ?? "" })}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Fim (YYYY-MM-DD)</label>
                <IsoDateInput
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
            <LinesListEditor
              label="Destaques (highlights)"
              values={exp.highlights}
              onChange={(next) => updateExp(idx, { highlights: next })}
              placeholder="Desenvolvimento e sustentação de sistemas..."
            />
          </div>
        ))}
      </SectionCard>

      {/* Projetos */}
      <SectionCard
        title="Projetos (projects)"
        count={profile.projects.length}
        action={
          <button
            type="button"
            onClick={() =>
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
              }))
            }
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-3"
          >
            <Plus className="h-3 w-3" />
            <span>Projeto</span>
          </button>
        }
      >
        {profile.projects.map((proj, idx) => (
          <div
            key={idx}
            className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3 space-y-3"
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
                <label className="block text-[11px] text-ink-secondary">Nome *</label>
                <input
                  type="text"
                  value={proj.name}
                  onChange={(e) => updateProj(idx, { name: e.target.value })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Papel (role)</label>
                <input
                  type="text"
                  value={proj.role ?? ""}
                  onChange={(e) => updateProj(idx, { role: nullableStr(e.target.value) })}
                  className={`mt-1 ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">URL</label>
                <input
                  type="url"
                  value={proj.url ?? ""}
                  onChange={(e) => updateProj(idx, { url: nullableStr(e.target.value) })}
                  className={`mt-1 font-mono ${fieldClass()}`}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Início (YYYY-MM-DD)</label>
                <IsoDateInput
                  value={proj.start_date ?? ""}
                  onChange={(val) => updateProj(idx, { start_date: val })}
                />
              </div>
              <div>
                <label className="block text-[11px] text-ink-secondary">Fim (YYYY-MM-DD)</label>
                <IsoDateInput
                  value={proj.end_date ?? ""}
                  onChange={(val) => updateProj(idx, { end_date: val })}
                />
              </div>
              <div className="flex items-end pb-1.5">
                <label className="inline-flex items-center gap-1.5 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={proj.current}
                    onChange={(e) => updateProj(idx, { current: e.target.checked })}
                  />
                  <span>Em andamento</span>
                </label>
              </div>
            </div>
            <LinesListEditor
              label="Destaques (highlights)"
              values={proj.highlights}
              onChange={(next) => updateProj(idx, { highlights: next })}
              placeholder="Backend Go em Arquitetura Hexagonal..."
            />
          </div>
        ))}
      </SectionCard>

      {/* Idiomas */}
      <SectionCard
        title="Idiomas (languages)"
        count={profile.languages.length}
        action={
          <button
            type="button"
            onClick={() =>
              updateProfile((p) => ({
                ...p,
                languages: [
                  ...p.languages,
                  { language: "", proficiency: "intermediate" },
                ],
              }))
            }
            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-3"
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
                className={`sm:col-span-6 ${fieldClass()}`}
              />
              <div className="sm:col-span-5">
                <Select
                  value={lang.proficiency}
                  onChange={(e) =>
                    updateProfile((p) => ({
                      ...p,
                      languages: p.languages.map((l, i) =>
                        i === idx
                          ? { ...l, proficiency: e.target.value as LanguageProficiency }
                          : l,
                      ),
                    }))
                  }
                  className={fieldClass()}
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
                className="sm:col-span-1 inline-flex justify-end text-status-err hover:text-ink-primary"
                aria-label={`Remover idioma ${lang.language}`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </SectionCard>

      {/* Respostas Dissertativas Base */}
      <SectionCard
        title="Respostas Dissertativas Base (open_questions)"
        count={Object.keys(profile.open_questions ?? {}).length}
        defaultOpen
      >
        <KeyValueEditor
          entries={profile.open_questions ?? {}}
          onChange={(next) =>
            updateProfile((p) => ({ ...p, open_questions: next }))
          }
          keyPlaceholder="Tópico (ex.: complex_project, self_learning)"
          valuePlaceholder="Resposta base verídica que o agente pode adaptar..."
          multiline
          addLabel="Adicionar resposta base"
        />
      </SectionCard>

      {/* Regras e Respostas Fixas de strict_constraints */}
      <SectionCard
        title="Regras, Ações Proibidas & Respostas Fixas (strict_constraints)"
        count={
          Object.keys(profile.strict_constraints.fixed_answers ?? {}).length +
          profile.strict_constraints.rules.length
        }
      >
        <LinesListEditor
          label="Exigir revisão humana para (require_human_review_for)"
          values={profile.strict_constraints.require_human_review_for}
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              strict_constraints: {
                ...p.strict_constraints,
                require_human_review_for: next,
              },
            }))
          }
          placeholder="pretensão salarial fora do intervalo"
        />
        <LinesListEditor
          label="Ações proibidas (forbidden_actions)"
          values={profile.strict_constraints.forbidden_actions}
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              strict_constraints: {
                ...p.strict_constraints,
                forbidden_actions: next,
              },
            }))
          }
          placeholder="criar contas novas sem aprovação humana"
        />
        <LinesListEditor
          label="Regras gerais (rules)"
          values={profile.strict_constraints.rules}
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              strict_constraints: { ...p.strict_constraints, rules: next },
            }))
          }
          placeholder="Use EXCLUSIVAMENTE os dados deste arquivo..."
        />
        <div>
          <label className="mb-1.5 block text-xs font-medium text-ink-secondary">
            Respostas fixas (fixed_answers)
          </label>
          <KeyValueEditor
            entries={profile.strict_constraints.fixed_answers ?? {}}
            onChange={(next) =>
              updateProfile((p) => ({
                ...p,
                strict_constraints: {
                  ...p.strict_constraints,
                  fixed_answers: next,
                },
              }))
            }
            keyPlaceholder="Pergunta normalizada (ex.: necessita de patrocínio de visto)"
            valuePlaceholder="Resposta literal (ex.: Não)"
            addLabel="Adicionar resposta fixa"
          />
        </div>
      </SectionCard>
    </div>
  );
}
