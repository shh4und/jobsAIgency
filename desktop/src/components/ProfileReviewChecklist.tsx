import { useMemo } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import type {
  EssentialFieldCheck,
  ExtractProfileResponse,
} from "@/lib/types";

export interface ProfileReviewChecklistProps {
  draftMeta: ExtractProfileResponse;
  checks: EssentialFieldCheck[];
  confirmed?: boolean;
  onConfirmedChange?: (next: boolean) => void;
  onRegenerateClick: () => void;
  onSelectField?: (checkId: string) => void;
  showInlineConfirmation?: boolean;
}

export function ProfileReviewChecklist({
  draftMeta,
  checks,
  confirmed = false,
  onConfirmedChange,
  onRegenerateClick,
  onSelectField,
  showInlineConfirmation = false,
}: ProfileReviewChecklistProps) {
  const passedCount = useMemo(
    () => checks.filter((c) => c.ok).length,
    [checks],
  );
  const missingChecks = useMemo(
    () => checks.filter((c) => !c.ok),
    [checks],
  );

  const groupedChecks = useMemo(() => {
    const groups = new Map<string, EssentialFieldCheck[]>();
    for (const check of checks) {
      const list = groups.get(check.group) ?? [];
      list.push(check);
      groups.set(check.group, list);
    }
    return Array.from(groups.entries());
  }, [checks]);

  const totalCostUsd = useMemo(() => {
    const costs = (draftMeta.llm_usage ?? [])
      .map((u) => u.cost_usd)
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    if (costs.length === 0) return null;
    return costs.reduce((acc, item) => acc + item, 0);
  }, [draftMeta.llm_usage]);

  const allEssentialsOk = missingChecks.length === 0;

  return (
    <section
      aria-label="Checklist de revisão obrigatória do perfil"
      className="space-y-4 rounded-[var(--radius-card)] border border-accent/50 bg-surface-1 p-4"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Sparkles className="h-4 w-4 text-accent" />
            <h3 className="text-sm font-semibold text-ink-primary">
              Revisão &amp; Confirmação Obrigatória (Rascunho gerado por IA)
            </h3>
            <span
              className={`rounded-full px-2 py-0.5 font-mono text-[0.6875rem] font-semibold ${
                allEssentialsOk
                  ? "bg-status-ok/15 text-status-ok"
                  : "bg-status-warn/15 text-status-warn"
              }`}
            >
              {passedCount}/{checks.length} essenciais OK
            </span>
          </div>
          <p className="text-xs text-ink-muted">
            Modelo:{" "}
            <code className="font-mono text-ink-secondary">
              {draftMeta.model}
            </code>
            {totalCostUsd !== null && (
              <>
                {" "}
                · Custo:{" "}
                <code className="font-mono text-ink-secondary">
                  ${totalCostUsd.toFixed(4)}
                </code>
              </>
            )}{" "}
            · Fontes:{" "}
            {draftMeta.sources_used.map((s) => s.label).join(" + ")}
          </p>
        </div>

        <button
          type="button"
          onClick={onRegenerateClick}
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:text-ink-primary"
        >
          <Sparkles className="h-3 w-3 text-accent" />
          <span>Gerar novamente</span>
        </button>
      </div>

      {/* Warnings / Anti-hallucination notices */}
      {draftMeta.warnings.length > 0 && (
        <div className="space-y-1 rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/10 px-3 py-2.5 text-xs">
          <div className="flex items-center gap-1.5 font-semibold text-status-warn">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
            <span>Avisos da extração e política anti-alucinação</span>
          </div>
          <ul className="list-disc space-y-0.5 pl-5 text-ink-secondary">
            {draftMeta.warnings.map((warning, idx) => (
              <li key={idx}>{warning}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Clickable Checklist Grid */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {groupedChecks.map(([groupName, groupItems]) => (
          <div
            key={groupName}
            className="space-y-2 rounded-[var(--radius-control)] border border-hairline bg-canvas p-3"
          >
            <h4 className="text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-secondary">
              {groupName}
            </h4>
            <ul className="space-y-1">
              {groupItems.map((item) => {
                const interactive = typeof onSelectField === "function";
                return (
                  <li key={item.id}>
                    {interactive ? (
                      <button
                        type="button"
                        onClick={() => onSelectField(item.id)}
                        className={`group flex w-full items-start justify-between gap-2 rounded-[var(--radius-control)] px-2 py-1.5 text-left text-xs leading-snug transition ${
                          item.ok
                            ? "hover:bg-surface-1"
                            : "bg-status-warn/8 hover:bg-status-warn/15"
                        }`}
                      >
                        <div className="flex min-w-0 items-start gap-2">
                          {item.ok ? (
                            <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok" />
                          ) : (
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />
                          )}
                          <div className="min-w-0">
                            <span
                              className={
                                item.ok
                                  ? "text-ink-secondary group-hover:text-ink-primary"
                                  : "font-medium text-ink-primary"
                              }
                            >
                              {item.label}
                            </span>
                            {!item.ok && item.message && (
                              <p className="text-[0.6875rem] text-status-warn">
                                {item.message}
                              </p>
                            )}
                          </div>
                        </div>
                        <span
                          className={`mt-0.5 inline-flex shrink-0 items-center gap-0.5 text-[0.6875rem] font-medium transition ${
                            item.ok
                              ? "text-ink-muted opacity-0 group-hover:opacity-100"
                              : "text-accent"
                          }`}
                        >
                          <span>{item.ok ? "Ver" : "Corrigir"}</span>
                          <ArrowUpRight className="h-3 w-3" />
                        </span>
                      </button>
                    ) : (
                      <div className="flex items-start gap-2 px-1 py-0.5 text-xs leading-snug">
                        {item.ok ? (
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-ok" />
                        ) : (
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-status-warn" />
                        )}
                        <div className="min-w-0">
                          <span
                            className={
                              item.ok
                                ? "text-ink-secondary"
                                : "font-medium text-ink-primary"
                            }
                          >
                            {item.label}
                          </span>
                          {!item.ok && item.message && (
                            <p className="text-[0.6875rem] text-status-warn">
                              {item.message}
                            </p>
                          )}
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>

      {/* Guidance or optional legacy inline confirmation */}
      {showInlineConfirmation && onConfirmedChange ? (
        <div className="rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-3.5 py-3">
          <label className="flex cursor-pointer items-start gap-2.5 text-xs">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => onConfirmedChange(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)]"
            />
            <span className="font-medium text-ink-primary">
              Revisei e confirmo que as informações essenciais do meu perfil
              estão corretas
            </span>
          </label>
          {!allEssentialsOk && (
            <p className="mt-1.5 pl-6 text-[0.6875rem] text-status-warn">
              Preencha os {missingChecks.length} campo(s) essencial(is)
              pendente(s) no formulário abaixo para liberar o botão{" "}
              <strong>Confirmar e Salvar Perfil</strong>.
            </p>
          )}
        </div>
      ) : (
        <p className="text-xs text-ink-muted">
          {allEssentialsOk ? (
            <>
              Todos os campos essenciais estão preenchidos. Marque a confirmação
              na <strong>barra inferior</strong> para salvar o perfil.
            </>
          ) : (
            <>
              Clique em qualquer item pendente acima ({missingChecks.length}{" "}
              restante{missingChecks.length === 1 ? "" : "s"}) para saltar direto
              ao campo e depois confirme na barra inferior.
            </>
          )}
        </p>
      )}
    </section>
  );
}
