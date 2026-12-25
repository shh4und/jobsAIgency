import {
  AlertCircle,
  Check,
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
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Select } from "../components/Select";
import { ApiError, api } from "../lib/api";
import type { FormQuestionRecord, FormQuestionStatus } from "../lib/types";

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

const STATUS_META: Record<
  FormQuestionStatus,
  { label: string; dotClass: string; badgeClass: string }
> = {
  PENDING: {
    label: "Pendente",
    dotClass: "bg-status-warn",
    badgeClass: "border-hairline-strong bg-surface-2 text-ink-secondary",
  },
  ANSWERED: {
    label: "Respondida",
    dotClass: "bg-status-ok",
    badgeClass: "border-status-ok/35 bg-status-ok/14 text-status-ok-fg",
  },
  IGNORED: {
    label: "Ignorada",
    dotClass: "bg-ink-muted",
    badgeClass: "border-hairline bg-surface-2 text-ink-muted",
  },
};

const CATEGORY_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Sem categoria" },
  { value: "experience", label: "Experiência (experience)" },
  { value: "motivation", label: "Motivação (motivation)" },
  { value: "salary", label: "Salário (salary)" },
  { value: "work_authorization", label: "Autorização de Trabalho (work_authorization)" },
  { value: "technical", label: "Técnica (technical)" },
  { value: "diversity", label: "Diversidade (diversity)" },
  { value: "other", label: "Outra (other)" },
];

const LANGUAGE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Não definido" },
  { value: "pt-BR", label: "Português (pt-BR)" },
  { value: "en", label: "Inglês (en)" },
  { value: "es", label: "Espanhol (es)" },
  { value: "Outro", label: "Outro" },
];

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

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest("[contenteditable='true']"));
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

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  // Create panel state (rendered in right detail pane without pushing list)
  const [createMode, setCreateMode] = useState(false);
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
        setSelectedId((prev) => {
          if (prev && res.items.some((it) => it.id === prev)) return prev;
          return res.items[0]?.id ?? null;
        });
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

  // Keyboard shortcuts j/k & ArrowDown/ArrowUp for list navigation
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isEditableTarget(e.target)) return;
      if (items.length === 0) return;

      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        setCreateMode(false);
        setSelectedId((prev) => {
          const idx = items.findIndex((it) => it.id === prev);
          const nextIdx = idx < 0 ? 0 : Math.min(items.length - 1, idx + 1);
          return items[nextIdx]?.id ?? null;
        });
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        setCreateMode(false);
        setSelectedId((prev) => {
          const idx = items.findIndex((it) => it.id === prev);
          const nextIdx = idx <= 0 ? 0 : idx - 1;
          return items[nextIdx]?.id ?? null;
        });
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [items]);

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

  const selectedItem = useMemo(
    () => items.find((it) => it.id === selectedId) ?? null,
    [items, selectedId],
  );

  const selectedDraft = selectedItem ? getDraft(selectedItem) : null;

  const isSelectedDirty = useMemo(() => {
    if (!selectedItem || !selectedDraft) return false;
    return (
      selectedDraft.answer !== (selectedItem.answer ?? "") ||
      selectedDraft.category !== (selectedItem.category ?? "") ||
      selectedDraft.language !== (selectedItem.language ?? "")
    );
  }, [selectedItem, selectedDraft]);

  const categoryChoices = useMemo(() => {
    const current = selectedDraft?.category?.trim() ?? "";
    if (!current || CATEGORY_OPTIONS.some((o) => o.value === current)) {
      return CATEGORY_OPTIONS;
    }
    return [...CATEGORY_OPTIONS, { value: current, label: `${current} (custom)` }];
  }, [selectedDraft?.category]);

  const languageChoices = useMemo(() => {
    const current = selectedDraft?.language?.trim() ?? "";
    if (!current || LANGUAGE_OPTIONS.some((o) => o.value === current)) {
      return LANGUAGE_OPTIONS;
    }
    return [...LANGUAGE_OPTIONS, { value: current, label: current }];
  }, [selectedDraft?.language]);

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
      const created = await api.createQuestion({
        question_text: newQuestion.trim(),
        answer: newAnswer.trim() || null,
        category: newCategory.trim() || null,
        language: newLanguage.trim() || null,
      });
      setNewQuestion("");
      setNewAnswer("");
      setNewCategory("");
      setCreateMode(false);
      setSelectedId(created.id);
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
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-canvas">
      {/* Compact filter bar + typographic status tabs */}
      <div className="shrink-0 border-b border-hairline bg-surface-1 px-5 pt-3">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-2.5">
          <div className="relative min-w-[220px] max-w-md flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Buscar pergunta ou resposta (FTS5)..."
              className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pl-8 pr-7 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput("")}
                aria-label="Limpar busca"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setCreateMode((v) => !v);
                setFeedback(null);
              }}
              className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3 py-1.5 text-xs font-medium transition-opacity ${
                createMode
                  ? "border border-accent/50 bg-accent-subtle text-accent"
                  : "bg-ink-primary text-canvas hover:opacity-90"
              }`}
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
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              />
            </button>
          </div>
        </div>

        <div className="-mb-px flex items-center justify-between gap-4">
          <div
            role="tablist"
            aria-label="Filtrar perguntas por status"
            className="flex items-center gap-4 overflow-x-auto"
          >
            {STATUS_TABS.map((tab) => {
              const active = statusFilter === tab.id;
              const badgeCount = tab.id === "ALL" ? totalAll : counts[tab.id];
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setStatusFilter(tab.id)}
                  className={`inline-flex shrink-0 items-baseline gap-1.5 border-b-2 pb-2.5 pt-1 text-xs font-medium transition-colors ${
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

          <span className="hidden pb-2 font-mono text-[10.5px] text-ink-muted xl:inline">
            j/k navegar
          </span>
        </div>
      </div>

      {/* Master-Detail Split */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left column: Scannable question list (340-380px) */}
        <aside className="flex w-[340px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[380px]">
          <div className="min-h-0 flex-1 overflow-y-auto">
            {error ? (
              <div className="m-3 flex items-center gap-2 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/12 p-3 text-xs text-status-err-fg">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            ) : loading && items.length === 0 ? (
              <div className="flex h-40 items-center justify-center gap-2 text-xs text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin text-accent" />
                <span>Carregando perguntas...</span>
              </div>
            ) : items.length === 0 ? (
              <div className="flex h-52 flex-col items-center justify-center gap-2 px-5 text-center">
                <MessageSquareText className="h-6 w-6 text-ink-muted" />
                <div className="text-xs font-medium text-ink-primary">
                  Nenhuma pergunta neste filtro
                </div>
                <p className="text-[11px] text-ink-muted">
                  Perguntas abertas encontradas durante o{" "}
                  <code className="font-mono text-ink-secondary">apply</code>{" "}
                  aparecem aqui por recorrência.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-hairline">
                {items.map((item) => {
                  const selected = !createMode && item.id === selectedId;
                  const meta = STATUS_META[item.status];
                  const draft = drafts[item.id];
                  const rowDirty = Boolean(
                    draft &&
                      (draft.answer !== (item.answer ?? "") ||
                        draft.category !== (item.category ?? "") ||
                        draft.language !== (item.language ?? "")),
                  );

                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setCreateMode(false);
                        setSelectedId(item.id);
                      }}
                      className={`w-full border-l-2 px-4 py-3 text-left transition-colors ${
                        selected
                          ? "border-l-accent bg-surface-2"
                          : "border-l-transparent hover:bg-surface-2/50"
                      }`}
                    >
                      <p className="line-clamp-2 text-[13px] font-medium leading-snug text-ink-primary">
                        {item.question_text}
                      </p>

                      <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px]">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 text-ink-secondary">
                            <span
                              className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                              aria-hidden="true"
                            />
                            <span className="tabular-nums-mono text-[10.5px] text-ink-secondary">
                              Vista {item.times_seen}x
                            </span>
                          </span>

                          {item.last_company && (
                            <>
                              <span className="text-ink-muted" aria-hidden="true">
                                ·
                              </span>
                              <span className="editorial-byline truncate text-[12px]">
                                {item.last_company}
                              </span>
                            </>
                          )}
                        </div>

                        {rowDirty && (
                          <span
                            title="Alterações não salvas"
                            className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                          />
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </aside>

        {/* Right panel: Focused editor OR Dedicated New Question form */}
        <section className="min-w-0 flex-1 overflow-y-auto bg-canvas px-6 py-6 lg:px-8">
          <div className="mx-auto max-w-3xl space-y-5">
            {feedback && (
              <div
                role="status"
                className={`flex items-center gap-2 rounded-[var(--radius-control)] border px-3.5 py-2 text-xs ${
                  feedback.kind === "ok"
                    ? "border-status-ok/35 bg-status-ok/12 text-status-ok-fg"
                    : "border-status-err/35 bg-status-err/12 text-status-err-fg"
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

            {createMode ? (
              <div className="editorial-rule-accent space-y-4">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <h2 className="editorial-headline text-2xl text-ink-primary">
                      Nova pergunta na memória de Q&amp;A
                    </h2>
                    <p className="editorial-byline mt-0.5 text-xs">
                      Adicione uma pergunta recorrente e sua resposta aprovada para reutilização automática.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setCreateMode(false)}
                    className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary hover:text-ink-primary"
                  >
                    Cancelar
                  </button>
                </div>

                <div className="space-y-3 border-t border-hairline pt-4">
                  <label className="block space-y-1">
                    <span className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                      Pergunta
                    </span>
                    <input
                      type="text"
                      value={newQuestion}
                      onChange={(e) => setNewQuestion(e.target.value)}
                      placeholder="Ex.: Why do you want to work remotely with an international team?"
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-2 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                      Resposta aprovada (opcional)
                    </span>
                    <textarea
                      rows={6}
                      value={newAnswer}
                      onChange={(e) => setNewAnswer(e.target.value)}
                      placeholder="Resposta aprovada (deixe em branco para salvar como Pendente)..."
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-2 text-[13px] leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <span className="block text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                        Categoria
                      </span>
                      <Select
                        aria-label="Categoria da nova pergunta"
                        value={newCategory}
                        onChange={(e) => setNewCategory(e.target.value)}
                        className="w-full border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary"
                      >
                        {CATEGORY_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <span className="block text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                        Idioma
                      </span>
                      <Select
                        aria-label="Idioma da nova pergunta"
                        value={newLanguage}
                        onChange={(e) => setNewLanguage(e.target.value)}
                        className="w-full border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary"
                      >
                        {LANGUAGE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    </div>
                  </div>

                  <div className="flex justify-end gap-2 border-t border-hairline pt-4">
                    <button
                      type="button"
                      onClick={() => setCreateMode(false)}
                      className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-secondary hover:text-ink-primary"
                    >
                      Cancelar
                    </button>
                    <button
                      type="button"
                      disabled={creating || !newQuestion.trim()}
                      onClick={() => void handleCreate()}
                      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-medium text-canvas hover:opacity-90 disabled:opacity-45"
                    >
                      {creating ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Save className="h-3.5 w-3.5" />
                      )}
                      <span>Criar pergunta</span>
                    </button>
                  </div>
                </div>
              </div>
            ) : !selectedItem || !selectedDraft ? (
              <div className="flex h-64 flex-col items-center justify-center text-center">
                <MessageSquareText className="h-7 w-7 text-ink-muted" />
                <p className="mt-2 text-xs font-medium text-ink-secondary">
                  Selecione uma pergunta na coluna à esquerda
                </p>
                <p className="editorial-prose mt-1 text-[11.5px] text-ink-muted">
                  Respostas salvas aqui complementam{" "}
                  <code className="font-mono text-ink-secondary">
                    open_questions
                  </code>{" "}
                  do <code className="font-mono text-ink-secondary">perfil.json</code>.
                </p>
              </div>
            ) : (
              <div className="editorial-rule space-y-5">
                {/* Question heading & metadata */}
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                      <span
                        className={`rounded-[var(--radius-control)] border px-2 py-0.5 text-[10px] font-medium ${STATUS_META[selectedItem.status].badgeClass}`}
                      >
                        {STATUS_META[selectedItem.status].label}
                      </span>
                      <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[10.5px] text-ink-secondary">
                        Vista {selectedItem.times_seen}x
                      </span>
                      {selectedItem.last_company && (
                        <span className="editorial-byline text-xs">
                          Última empresa: {selectedItem.last_company}
                        </span>
                      )}
                      <span className="tabular-nums-mono text-[10.5px] text-ink-muted">
                        · {formatDateTime(selectedItem.last_seen_at)}
                      </span>
                    </div>

                    <h2 className="font-sans text-xl font-semibold leading-snug tracking-tight text-ink-primary">
                      {selectedItem.question_text}
                    </h2>
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {selectedItem.status !== "IGNORED" ? (
                      <button
                        type="button"
                        disabled={busyId === selectedItem.id}
                        onClick={() =>
                          void handleSetStatus(selectedItem, "IGNORED")
                        }
                        title="Ignorar pergunta"
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                      >
                        <EyeOff className="h-3 w-3" />
                        <span>Ignorar</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={busyId === selectedItem.id}
                        onClick={() =>
                          void handleSetStatus(selectedItem, "PENDING")
                        }
                        title="Reabrir como pendente"
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-[11px] text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Reabrir</span>
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={busyId === selectedItem.id}
                      onClick={() => void handleDelete(selectedItem)}
                      title="Excluir pergunta"
                      aria-label="Excluir pergunta"
                      className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-status-err/30 bg-status-err/10 p-1.5 text-status-err-fg hover:bg-status-err/20 disabled:opacity-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                {/* Focused Answer Editor */}
                <div className="space-y-4 border-t border-hairline pt-4">
                  <label className="block space-y-1.5">
                    <span className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                      Resposta Aprovada
                    </span>
                    <textarea
                      rows={6}
                      value={selectedDraft.answer}
                      onChange={(e) =>
                        patchDraft(selectedItem, { answer: e.target.value })
                      }
                      placeholder="Escreva sua resposta aprovada (o agente poderá reutilizar ou adaptar veridicamente em perguntas iguais ou similares)..."
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3.5 py-2.5 text-[13px] leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <span className="block text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                        Categoria
                      </span>
                      <Select
                        aria-label="Categoria"
                        value={selectedDraft.category}
                        onChange={(e) =>
                          patchDraft(selectedItem, { category: e.target.value })
                        }
                        className="w-full border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary"
                      >
                        {categoryChoices.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <span className="block text-[10.5px] font-medium uppercase tracking-[0.08em] text-ink-muted">
                        Idioma
                      </span>
                      <Select
                        aria-label="Idioma"
                        value={selectedDraft.language}
                        onChange={(e) =>
                          patchDraft(selectedItem, { language: e.target.value })
                        }
                        className="w-full border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs text-ink-primary"
                      >
                        {languageChoices.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    </div>
                  </div>

                  {/* Action bar with isDirty-conditioned CTA */}
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-hairline pt-4">
                    <p className="text-[11px] text-ink-muted">
                      Complementa <code className="font-mono text-ink-secondary">open_questions</code> do{" "}
                      <code className="font-mono text-ink-secondary">perfil.json</code>.
                    </p>
                    <button
                      type="button"
                      disabled={busyId === selectedItem.id || !isSelectedDirty}
                      onClick={() => void handleSaveAnswer(selectedItem)}
                      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3.5 py-1.5 text-xs font-medium transition-all ${
                        isSelectedDirty
                          ? "bg-ink-primary text-canvas hover:opacity-90"
                          : "cursor-not-allowed border border-hairline bg-surface-2 text-ink-muted"
                      }`}
                    >
                      {busyId === selectedItem.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : isSelectedDirty ? (
                        <Save className="h-3.5 w-3.5" />
                      ) : (
                        <Check className="h-3.5 w-3.5 text-status-ok" />
                      )}
                      <span>{isSelectedDirty ? "Salvar resposta" : "Salvo"}</span>
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
