import { AlertCircle, Code2, FileCode2 } from "lucide-react";
import type { CandidateProfile } from "@/lib/types";

export interface ProfileJsonTabProps {
  profile: CandidateProfile;
  jsonText: string;
  jsonError: string | null;
  onJsonChange: (text: string) => void;
  onFormatJson: () => void;
}

export function ProfileJsonTab({
  profile,
  jsonText,
  jsonError,
  onJsonChange,
  onFormatJson,
}: ProfileJsonTabProps) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-card)] border border-hairline bg-surface-1 px-4 py-2.5 text-xs text-ink-secondary">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span className="inline-flex items-center gap-1.5 font-medium text-ink-primary">
            <FileCode2 className="h-3.5 w-3.5 text-accent" />
            <span>Sincronizado com o formulário</span>
          </span>
          <span className="tabular-nums-mono">
            habilidades: {profile.tech_stack.skills.length}
          </span>
          <span className="tabular-nums-mono">
            experiências: {profile.experience.length}
          </span>
          <span className="tabular-nums-mono">
            formações: {profile.education.length}
          </span>
          <span className="tabular-nums-mono">
            projetos: {profile.projects.length}
          </span>
          <span className="tabular-nums-mono">
            respostas fixas:{" "}
            {Object.keys(profile.strict_constraints.fixed_answers ?? {}).length}
          </span>
        </div>

        <button
          type="button"
          onClick={onFormatJson}
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary transition hover:border-hairline-strong hover:bg-surface-3"
        >
          <Code2 className="h-3.5 w-3.5 text-accent" />
          <span>Formatar JSON</span>
        </button>
      </div>

      {jsonError && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/12 px-3 py-2 font-mono text-xs text-status-warn"
        >
          <AlertCircle className="h-4 w-4 shrink-0 text-status-warn" />
          <span className="break-words">
            Erro de sintaxe JSON: {jsonError}
          </span>
        </div>
      )}

      <textarea
        aria-label="Editor JSON do perfil"
        value={jsonText}
        onChange={(e) => onJsonChange(e.target.value)}
        spellCheck={false}
        rows={26}
        className={`w-full rounded-[var(--radius-card)] border bg-canvas p-4 font-mono text-xs leading-relaxed text-ink-primary focus:outline-none ${
          jsonError
            ? "border-status-warn"
            : "border-hairline focus:border-accent"
        }`}
      />
    </div>
  );
}
