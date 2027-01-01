import { ShieldAlert } from "lucide-react";
import { Select } from "../Select";
import type { CandidateProfile, UnknownAnswerPolicy } from "@/lib/types";
import {
  ProfileKeyValueEditor,
  ProfileLinesListEditor,
  ProfileSectionCard,
  ProfileTagListInput,
  profileFieldClass,
} from "./ProfileFormPrimitives";
import type { ProfileSectionKey } from "./profileNavigation";

export interface ProfileRulesTabProps {
  profile: CandidateProfile;
  updateProfile: (updater: (prev: CandidateProfile) => CandidateProfile) => void;
  sectionOpen: Record<ProfileSectionKey, boolean>;
  onSectionOpenChange: (key: ProfileSectionKey, open: boolean) => void;
  errorFields: Set<string>;
}

export function ProfileRulesTab({
  profile,
  updateProfile,
  sectionOpen,
  onSectionOpenChange,
  errorFields,
}: ProfileRulesTabProps) {
  const hasFieldErr = (id: string) => errorFields.has(id);

  const advancedCount =
    Object.keys(profile.strict_constraints.fixed_answers ?? {}).length +
    profile.strict_constraints.rules.length +
    profile.strict_constraints.require_human_review_for.length +
    profile.strict_constraints.forbidden_actions.length;

  return (
    <div className="space-y-5">
      {/* Restrições Anti-Alucinação (unificado) */}
      <section className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4 space-y-4">
        <div className="flex items-center gap-2 border-b border-hairline pb-2">
          <ShieldAlert className="h-4 w-4 text-status-err" />
          <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
            Restrições Anti-Alucinação
          </h3>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label
              htmlFor="profile-field-strict_constraints-unknown_answer_policy"
              className="block text-xs font-medium text-ink-secondary"
            >
              Política para perguntas desconhecidas *
            </label>
            <Select
              id="profile-field-strict_constraints-unknown_answer_policy"
              aria-label="Política para perguntas desconhecidas"
              value={profile.strict_constraints.unknown_answer_policy}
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
              className={`mt-1.5 ${profileFieldClass(hasFieldErr("profile-field-strict_constraints-unknown_answer_policy"))}`}
            >
              <option value="leave_blank_and_flag_hitl">
                Deixar em branco e sinalizar revisão humana (HITL)
              </option>
              <option value="abort_application">Abortar candidatura</option>
            </Select>
          </div>

          <ProfileTagListInput
            id="profile-field-strict_constraints-never_claim_skills"
            label="Tecnologias proibidas"
            helper="Habilidades que o agente nunca deve afirmar possuir."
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

      {/* Regras Avançadas, Ações Proibidas & Respostas Fixas */}
      <ProfileSectionCard
        id="profile-section-advanced_rules"
        title="Regras, Ações Proibidas & Respostas Fixas"
        count={advancedCount}
        open={sectionOpen.advanced_rules}
        onOpenChange={(open) => onSectionOpenChange("advanced_rules", open)}
        hasError={
          hasFieldErr(
            "profile-field-strict_constraints-require_human_review_for",
          ) ||
          hasFieldErr("profile-field-strict_constraints-forbidden_actions") ||
          hasFieldErr("profile-field-strict_constraints-rules") ||
          hasFieldErr("profile-field-strict_constraints-fixed_answers")
        }
      >
        <ProfileLinesListEditor
          id="profile-field-strict_constraints-require_human_review_for"
          label="Exigir revisão humana para"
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
          placeholder="Pretensão salarial fora do intervalo"
        />
        <ProfileLinesListEditor
          id="profile-field-strict_constraints-forbidden_actions"
          label="Ações proibidas"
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
          placeholder="Criar contas novas sem aprovação humana"
        />
        <ProfileLinesListEditor
          id="profile-field-strict_constraints-rules"
          label="Regras gerais do agente"
          values={profile.strict_constraints.rules}
          onChange={(next) =>
            updateProfile((p) => ({
              ...p,
              strict_constraints: { ...p.strict_constraints, rules: next },
            }))
          }
          placeholder="Use exclusivamente os dados verificados deste perfil..."
        />
        <div id="profile-field-strict_constraints-fixed_answers">
          <label className="mb-1.5 block text-xs font-medium text-ink-secondary">
            Respostas fixas para perguntas recorrentes
          </label>
          <ProfileKeyValueEditor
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
      </ProfileSectionCard>

      {/* Respostas Dissertativas Base */}
      <ProfileSectionCard
        id="profile-section-open_questions"
        title="Respostas Dissertativas Base"
        count={Object.keys(profile.open_questions ?? {}).length}
        open={sectionOpen.open_questions}
        onOpenChange={(open) => onSectionOpenChange("open_questions", open)}
        hasError={hasFieldErr("profile-section-open_questions")}
      >
        <ProfileKeyValueEditor
          entries={profile.open_questions ?? {}}
          onChange={(next) =>
            updateProfile((p) => ({ ...p, open_questions: next }))
          }
          keyPlaceholder="Tópico (ex.: projeto complexo, aprendizado autônomo)"
          valuePlaceholder="Resposta base verídica que o agente pode adaptar..."
          multiline
          addLabel="Adicionar resposta base"
        />
      </ProfileSectionCard>
    </div>
  );
}
