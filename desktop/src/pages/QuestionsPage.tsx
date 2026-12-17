import {
  AlertCircle,
  CheckCircle2,
  EyeOff,
  Loader2,
  MessageSquareText,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../lib/api";
import type {
  FormQuestionRecord,
  FormQuestionStatus,
} from "../lib/types";

export interface QuestionsPageProps {
  refreshSignal: number;
  onSummaryChanged: () => void;
}

type StatusFilter = FormQuestionStatus | "ALL";

const STATUS_TABS: { id: StatusFilter; label: string }[] = [
  { id: "PENDING", label: "Pendentes" },
  { id: "ANSWERED", label: "Respondidas" },
  { id: "IGNORED", label: "Ignoradas" },
  { id: "ALL", label: "Todas" },
];

const STATUS_BADGE: Record<
  FormQuestionStatus,
  { label: string; className: string }
> = {
  PENDING: {
    label: "Pendente",
    className: "border-status-info/35 bg-status-info/14 text-[#9bb8d4]",
  },
  ANSWERED: {
    label: "Respondida",
    className: "border-status-ok/35 bg-status-ok/14 text-[#86bd99]",
  },
  IGNORED: {
    label: "Ignorada",
    className: "border-hairline bg-surface-2 text-ink-muted",
  },
};

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

interface QuestionDraft {
  answer: string;
  category: string;
  language: string;
}

export function QuestionsPage({
  refreshSignal,
  onSummaryChanged,
}: QuestionsPageProps) {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("PENDING");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  const [items, setItems] = useState<FormQuestionRecord[]>([]);
  const [counts, setCounts] = useState<Record<FormQuestionStatus, number>>({
    PENDING: 0,
    ANSWERED: 0,
    IGNORED: 0,
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{
    kind: "ok" | "err";
    text: string;
  } | null>(null);

  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  // Create form
  const [showCreate, setShowCreate] = useState(false);
  const [newQuestion, setNewQuestion] = useState("");
  const [newAnswer, setNewAnswer] = useState("");
  const [newCategory, setNewCategory] = useState("");
  const [newLanguage, setNewLanguage] = useState("pt-BR");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
    }, 250);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const fetchQuestions = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.listQuestions(
          {
            status: statusFilter,
            q: debouncedQuery || undefined,
            limit: 150,
          },
          signal,
        );
        setItems(res.items);
        setCounts(res.counts);
        setDrafts((prev) => {
          const next: Record<string, QuestionDraft> = { ...prev };
          for (const item of res.items) {
            if (!next[item.id]) {
              next[item.id] = {
                answer: item.answer ?? "",
                category: item.category ?? "",
                language: item.language ?? "",
              };
            }
          }
          return next;
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setError(
          err instanceof ApiError
            ? err.message
            : "Erro ao carregar perguntas salvas.",
        );
      } finally {
        setLoading(false);
      }
    },
    [statusFilter, debouncedQuery],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchQuestions(controller.signal);
    return () => controller.abort();
  }, [fetchQuestions, refreshSignal]);

  function getDraft(item: FormQuestionRecord): QuestionDraft {
    return (
      drafts[item.id] ?? {
        answer: item.answer ?? "",
        category: item.category ?? "",
        language: item.language ?? "",
      }
    );
  }

  function patchDraft(item: FormQuestionRecord, patch: Partial<QuestionDraft>) {
    setDrafts((prev) => ({
      ...prev,
      [item.id]: {
        ...getDraft(item),
        ...patch,
      },
    }));
  }

  async function handleSaveAnswer(item: FormQuestionRecord) {
    const draft = getDraft(item);
    setBusyId(item.id);
    setFeedback(null);
    try {
      const updated = await api.updateQuestion(item.id, {
        answer: draft.answer.trim() || null,
        category: draft.category.trim() || null,
        language: draft.language.trim() || null,
      });
      setDrafts((prev) => ({
        ...prev,
        [item.id]: {
          answer: updated.answer ?? "",
          category: updated.category ?? "",
          language: updated.language ?? "",
        },
      }));
      setFeedback({
        kind: "ok",
        text: updated.answer
          ? "Resposta salva e disponível para o agente."
          : "Pergunta atualizada como pendente.",
      });
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Não foi possível salvar a resposta.",
      });
    } finally {
      setBusyId(null);
    }
  }

  async function handleSetStatus(
    item: FormQuestionRecord,
    nextStatus: FormQuestionStatus,
  ) {
    setBusyId(item.id);
    setFeedback(null);
    try {
      await api.updateQuestion(item.id, { status: nextStatus });
      setFeedback({
        kind: "ok",
        text:
          nextStatus === "IGNORED"
            ? "Pergunta marcada como ignorada."
            : "Pergunta movida para pendentes.",
      });
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Erro ao atualizar status da pergunta.",
      });
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(item: FormQuestionRecord) {
    setBusyId(item.id);
    setFeedback(null);
    try {
      await api.deleteQuestion(item.id);
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      setFeedback({ kind: "ok", text: "Pergunta excluída do banco." });
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Erro ao excluir pergunta.",
      });
    } finally {
      setBusyId(null);
    }
  }

  async function handleCreate() {
    if (!newQuestion.trim()) return;
    setCreating(true);
    setFeedback(null);
    try {
      await api.createQuestion({
        question_text: newQuestion.trim(),
        answer: newAnswer.trim() || null,
        category: newCategory.trim() || null,
        language: newLanguage.trim() || null,
      });
      setNewQuestion("");
      setNewAnswer("");
      setNewCategory("");
      setShowCreate(false);
      setFeedback({
        kind: "ok",
        text: "Pergunta adicionada à memória de Q&A.",
      });
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      setFeedback({
        kind: "err",
        text:
          err instanceof ApiError
            ? err.message
            : "Erro ao adicionar pergunta.",
      });
    } finally {
      setCreating(false);
    }
  }

  const totalAll = counts.PENDING + counts.ANSWERED + counts.IGNORED;

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Header toolbar */}
      <div className="shrink-0 space-y-3 border-b border-hairline bg-surface-1/60 px-5 pt-3 pb-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-4 border-b border-hairline">
            {STATUS_TABS.map((tab) => {
              const active = statusFilter === tab.id;
              const badgeCount =
                tab.id === "ALL" ? totalAll : counts[tab.id];
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setStatusFilter(tab.id)}
                  className={`inline-flex items-center gap-1.5 border-b-2 pb-2 text-xs font-medium transition-colors -mb-px ${
                    active
                      ? "border-accent text-ink-primary"
                      : "border-transparent text-ink-secondary hover:text-ink-primary"
                  }`}
                >
                  <span>{tab.label}</span>
                  <span className="tabular-data text-[11px] text-ink-muted">
                    {badgeCount}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <input
                type="text"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Buscar pergunta ou resposta (FTS5)..."
                className="w-64 rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-3 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <button
              type="button"
              onClick={() => setShowCreate((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-opacity hover:opacity-90"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Nova pergunta</span>
            </button>

            <button
              type="button"
              onClick={() => void fetchQuestions()}
              disabled={loading}
              title="Recarregar"
              className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1.5 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        <p className="editorial-prose text-[11.5px] text-ink-muted">
          Perguntas abertas capturadas automaticamente pelo agente durante candidaturas.
          Respostas salvas aqui complementam <code className="font-mono text-ink-secondary">open_questions</code> do{" "}
          <code className="font-mono text-ink-secondary">perfil.json</code> e são reutilizadas em perguntas iguais ou similares.
        </p>

        {feedback && (
          <div
            className={`flex items-center gap-2 rounded-[var(--radius-control)] border px-3 py-2 text-xs ${
              feedback.kind === "ok"
                ? "border-status-ok/35 bg-status-ok/12 text-[#86bd99]"
                : "border-status-err/35 bg-status-err/12 text-[#e49691]"
            }`}
          >
            {feedback.kind === "ok" ? (
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
            ) : (
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
            )}
            <span>{feedback.text}</span>
          </div>
        )}

        {showCreate && (
          <div className="space-y-2.5 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 p-4">
            <div className="text-xs font-medium text-ink-primary">
              Adicionar pergunta &amp; resposta manualmente
            </div>
            <input
              type="text"
              value={newQuestion}
              onChange={(e) => setNewQuestion(e.target.value)}
              placeholder="Ex.: Why do you want to work remotely with an international team?"
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />
            <textarea
              rows={3}
              value={newAnswer}
              onChange={(e) => setNewAnswer(e.target.value)}
              placeholder="Resposta aprovada (deixe em branco para salvar como Pendente)..."
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={newCategory}
                  onChange={(e) => setNewCategory(e.target.value)}
                  placeholder="Categoria (ex.: motivacao, tecnico)"
                  className="w-48 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
                <input
                  type="text"
                  value={newLanguage}
                  onChange={(e) => setNewLanguage(e.target.value)}
                  placeholder="Idioma (pt-BR / en)"
                  className="w-28 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowCreate(false)}
                  className="rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1 text-xs text-ink-secondary hover:text-ink-primary"
                >
                  Cancelar
                </button>
                <button
                  type="button"
                  disabled={creating || !newQuestion.trim()}
                  onClick={() => void handleCreate()}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-50"
                >
                  {creating ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Save className="h-3.5 w-3.5" />
                  )}
                  <span>Salvar</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Content */}
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
        <div className="mx-auto max-w-4xl">
          {error ? (
            <div className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-4 text-xs text-[#e49691]">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          ) : loading && items.length === 0 ? (
            <div className="flex h-40 items-center justify-center gap-2 text-xs text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Carregando perguntas...</span>
            </div>
          ) : items.length === 0 ? (
            <div className="flex h-52 flex-col items-center justify-center gap-2 rounded-[var(--radius-card)] border border-dashed border-hairline bg-surface-1/40 p-6 text-center">
              <MessageSquareText className="h-6 w-6 text-ink-muted" />
              <div className="text-sm font-medium text-ink-primary">
                Nenhuma pergunta encontrada neste filtro
              </div>
              <p className="editorial-prose text-xs text-ink-muted">
                Quando o agente encontrar perguntas abertas em formulários durante o{" "}
                <code className="font-mono text-ink-secondary">apply</code>, elas aparecerão
                automaticamente aqui ordenadas por recorrência.
              </p>
            </div>
          ) : (
            <div className="divide-y divide-hairline border-y border-hairline">
              {items.map((item) => {
                const draft = getDraft(item);
                const badge = STATUS_BADGE[item.status];
                const isBusy = busyId === item.id;
                return (
                  <div
                    key={item.id}
                    className="py-5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <p className="editorial-prose text-sm font-medium text-ink-primary">
                          {item.question_text}
                        </p>
                        <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                          <span
                            className={`rounded-[var(--radius-control)] border px-2 py-0.5 text-[10px] font-medium ${badge.className}`}
                          >
                            {badge.label}
                          </span>
                          <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[10px] text-ink-secondary">
                            Vista {item.times_seen}x
                          </span>
                          {item.last_company && (
                            <span className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-1.5 py-0.5 text-[10px] text-ink-secondary">
                              Última empresa: {item.last_company}
                            </span>
                          )}
                          <span>Última vez: {formatDateTime(item.last_seen_at)}</span>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {item.status !== "IGNORED" ? (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleSetStatus(item, "IGNORED")}
                            title="Ignorar pergunta"
                            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-[11px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                          >
                            <EyeOff className="h-3 w-3" />
                            <span>Ignorar</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleSetStatus(item, "PENDING")}
                            title="Reabrir como pendente"
                            className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-1 text-[11px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                          >
                            <RotateCcw className="h-3 w-3" />
                            <span>Reabrir</span>
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleDelete(item)}
                          title="Excluir pergunta"
                          className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-status-err/30 bg-status-err/10 p-1.5 text-[#e49691] hover:bg-status-err/20 disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="mt-3 max-w-[65ch] space-y-2.5">
                      <textarea
                        rows={3}
                        value={draft.answer}
                        onChange={(e) =>
                          patchDraft(item, { answer: e.target.value })
                        }
                        placeholder="Escreva sua resposta aprovada (o agente poderá reutilizar ou adaptar veridicamente em perguntas iguais ou similares)..."
                        className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-2 text-[13px] leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                      />
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <input
                            type="text"
                            value={draft.category}
                            onChange={(e) =>
                              patchDraft(item, { category: e.target.value })
                            }
                            placeholder="Categoria"
                            className="w-36 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                          />
                          <input
                            type="text"
                            value={draft.language}
                            onChange={(e) =>
                              patchDraft(item, { language: e.target.value })
                            }
                            placeholder="Idioma"
                            className="w-24 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                          />
                        </div>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleSaveAnswer(item)}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-50"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Save className="h-3.5 w-3.5" />
                          )}
                          <span>Salvar resposta</span>
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
