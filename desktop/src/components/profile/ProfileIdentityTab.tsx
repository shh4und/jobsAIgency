import type { CandidateProfile } from "@/lib/types";
import {
  ProfileIsoDateInput,
  ProfileKeyValueEditor,
  ProfileSectionCard,
  nullableStr,
  profileFieldClass,
} from "./ProfileFormPrimitives";
import type { ProfileSectionKey } from "./profileNavigation";

export interface ProfileIdentityTabProps {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
  sectionOpen: Record<ProfileSectionKey, boolean>;
  onSectionOpenChange: (key: ProfileSectionKey, open: boolean) => void;
  errorFields: Set<string>;
}

export function ProfileIdentityTab({
  profile,
  updateProfile,
  sectionOpen,
  onSectionOpenChange,
  errorFields,
}: ProfileIdentityTabProps) {
  const hasFieldErr = (id: string) => errorFields.has(id);

  return (
    <div className="space-y-5">
      {/* Dados Pessoais */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
        <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
          Dados Pessoais
        </h3>
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          <div className="sm:col-span-2">
            <label
              htmlFor="profile-field-personal-full_name"
              className="block text-xs font-medium text-ink-secondary"
            >
              Nome completo *
            </label>
            <input
              id="profile-field-personal-full_name"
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
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-full_name"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-preferred_name"
              className="block text-xs font-medium text-ink-secondary"
            >
              Nome preferido
            </label>
            <input
              id="profile-field-personal-preferred_name"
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
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-preferred_name"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-email"
              className="block text-xs font-medium text-ink-secondary"
            >
              E-mail *
            </label>
            <input
              id="profile-field-personal-email"
              type="email"
              value={profile.personal.email}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, email: e.target.value },
                }))
              }
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-email"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-phone"
              className="block text-xs font-medium text-ink-secondary"
            >
              Telefone (com DDI) *
            </label>
            <input
              id="profile-field-personal-phone"
              type="text"
              value={profile.personal.phone}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, phone: e.target.value },
                }))
              }
              placeholder="+5511999999999"
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-personal-phone"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-date_of_birth"
              className="block text-xs font-medium text-ink-secondary"
            >
              Data de nascimento
            </label>
            <ProfileIsoDateInput
              id="profile-field-personal-date_of_birth"
              ariaLabel="Data de nascimento"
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
            <label
              htmlFor="profile-field-personal-city"
              className="block text-xs font-medium text-ink-secondary"
            >
              Cidade *
            </label>
            <input
              id="profile-field-personal-city"
              type="text"
              value={profile.personal.city}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, city: e.target.value },
                }))
              }
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-city"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-state"
              className="block text-xs font-medium text-ink-secondary"
            >
              Estado *
            </label>
            <input
              id="profile-field-personal-state"
              type="text"
              value={profile.personal.state}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, state: e.target.value },
                }))
              }
              placeholder="SP"
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-state"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-country"
              className="block text-xs font-medium text-ink-secondary"
            >
              País *
            </label>
            <input
              id="profile-field-personal-country"
              type="text"
              value={profile.personal.country}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, country: e.target.value },
                }))
              }
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-country"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-zip_code"
              className="block text-xs font-medium text-ink-secondary"
            >
              CEP *
            </label>
            <input
              id="profile-field-personal-zip_code"
              type="text"
              value={profile.personal.zip_code}
              onChange={(e) =>
                updateProfile((p) => ({
                  ...p,
                  personal: { ...p.personal, zip_code: e.target.value },
                }))
              }
              placeholder="00000-000"
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-personal-zip_code"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-nationality"
              className="block text-xs font-medium text-ink-secondary"
            >
              Nacionalidade
            </label>
            <input
              id="profile-field-personal-nationality"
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
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-nationality"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-pronouns"
              className="block text-xs font-medium text-ink-secondary"
            >
              Pronomes
            </label>
            <input
              id="profile-field-personal-pronouns"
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
              placeholder="ele/dele, ela/dela..."
              className={`mt-1 ${profileFieldClass(hasFieldErr("profile-field-personal-pronouns"))}`}
            />
          </div>

          <div>
            <label
              htmlFor="profile-field-personal-cpf"
              className="block text-xs font-medium text-ink-secondary"
            >
              CPF
            </label>
            <input
              id="profile-field-personal-cpf"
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
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-personal-cpf"))}`}
            />
          </div>

          <div className="sm:col-span-2">
            <label
              htmlFor="profile-field-personal-national_id"
              className="block text-xs font-medium text-ink-secondary"
            >
              Documento de identificação adicional (RG / Passaporte)
            </label>
            <input
              id="profile-field-personal-national_id"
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
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-personal-national_id"))}`}
            />
          </div>
        </div>
      </section>

      {/* Links Profissionais */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
        <h3 className="mb-3.5 border-b border-hairline pb-2 text-xs font-semibold uppercase tracking-wider text-ink-primary">
          Links Profissionais
        </h3>
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
          <div>
            <label
              htmlFor="profile-field-links-github"
              className="block text-xs font-medium text-ink-secondary"
            >
              GitHub
            </label>
            <input
              id="profile-field-links-github"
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
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-links-github"))}`}
            />
          </div>
          <div>
            <label
              htmlFor="profile-field-links-linkedin"
              className="block text-xs font-medium text-ink-secondary"
            >
              LinkedIn
            </label>
            <input
              id="profile-field-links-linkedin"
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
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-links-linkedin"))}`}
            />
          </div>
          <div>
            <label
              htmlFor="profile-field-links-portfolio"
              className="block text-xs font-medium text-ink-secondary"
            >
              Portfólio
            </label>
            <input
              id="profile-field-links-portfolio"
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
              className={`mt-1 font-mono ${profileFieldClass(hasFieldErr("profile-field-links-portfolio"))}`}
            />
          </div>
        </div>
      </section>

      {/* Outros Links */}
      <ProfileSectionCard
        id="profile-section-other_links"
        title="Outros Links"
        count={Object.keys(profile.links.other ?? {}).length}
        open={sectionOpen.other_links}
        onOpenChange={(open) => onSectionOpenChange("other_links", open)}
        hasError={hasFieldErr("profile-section-other_links")}
      >
        <ProfileKeyValueEditor
          entries={profile.links.other ?? {}}
          onChange={(next) =>
            updateProfile((p) => ({ ...p, links: { ...p.links, other: next } }))
          }
          keyPlaceholder="Rótulo do link (ex.: blog, artigo, projeto)"
          valuePlaceholder="https://..."
          addLabel="Adicionar link"
        />
      </ProfileSectionCard>
    </div>
  );
}
