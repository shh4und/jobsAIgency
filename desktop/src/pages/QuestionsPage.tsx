import {
  AlertCircle,
  Bot,
  Check,
  EyeOff,
  Info,
  Loader2,
  MessageSquareText,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Undo2,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { Select } from "../components/Select";
import { DeleteQuestionButton } from "../components/questions/DeleteQuestionButton";
import {
  CATEGORY_OPTIONS,
  LANGUAGE_OPTIONS,
  categoryLabel,
  languageLabel,
} from "../components/questions/questionLabels";
import { ApiError, api } from "../lib/api";
import type { AgentPromptRequest } from "../lib/agentPrompts";
import { formatDateTime as formatStandardDateTime } from "../lib/dateFormat";
import { pushNotification, type NotificationKind } from "../lib/notifications";
import type { FormQuestionRecord, FormQuestionStatus } from "../lib/types";

export interface QuestionsPageProps {
  refreshSignal: number;
  agentMode?: boolean;
  onOpenAgentPrompt?: (request: AgentPromptRequest) => void;
  onSummaryChanged: () => void;
}

type StatusFilter = FormQuestionStatus | "ALL";

/** Server-side page size; the UI warns when the list hits this ceiling. */
export const QUESTIONS_LIST_LIMIT = 150;

/** Sentinel used by the client-side filters for empty category/language. */
const EMPTY_FILTER_VALUE = "__none__";

const STATUS_TABS: { id: StatusFilter; label: string }[] = [
  { id: "PENDING", label: "Pendentes" },
  { id: "ANSWERED", label: "Respondidas" },
  { id: "IGNORED", label: "Ignoradas" },
  { id: "ALL", label: "Todas" },
];

const STATUS_TAB_LABEL: Record<FormQuestionStatus, string> = {
  PENDING: "Pendentes",
  ANSWERED: "Respondidas",
  IGNORED: "Ignoradas",
};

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

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return formatStandardDateTime(iso, { fallback: iso });
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return Boolean(
    target.closest(
      "[contenteditable='true'], [role='combobox'], [role='listbox']",
    ),
  );
}

function isSubmitChord(e: ReactKeyboardEvent): boolean {
  return e.key === "Enter" && (e.ctrlKey || e.metaKey);
}

interface QuestionDraft {
  answer: string;
  category: string;
  language: string;
}

function savedDraftOf(item: FormQuestionRecord): QuestionDraft {
  return {
    answer: item.answer ?? "",
    category: item.category ?? "",
    language: item.language ?? "",
  };
}

function draftEquals(a: QuestionDraft, b: QuestionDraft): boolean {
  return (
    a.answer === b.answer &&
    a.category === b.category &&
    a.language === b.language
  );
}

function notify(kind: NotificationKind, title: string, body?: string) {
  pushNotification(
    { category: "system", kind, title, body },
    {
      durationMs: kind === "error" ? 6500 : 3200,
      recordInHistory: kind === "error",
    },
  );
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

function filterKey(value: string | null | undefined): string {
  const v = (value ?? "").trim();
  return v || EMPTY_FILTER_VALUE;
}

export function QuestionsPage({
  refreshSignal,
  agentMode = false,
  onOpenAgentPrompt,
  onSummaryChanged,
}: QuestionsPageProps) {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("PENDING");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");

  const [items, setItems] = useState<FormQuestionRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Record<FormQuestionStatus, number>>({
    PENDING: 0,
    ANSWERED: 0,
    IGNORED: 0,
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  /** Only *active* edits live here (value diverges from the saved record). */
  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  // Create panel state (rendered in right detail pane without pushing list)
  const [createMode, setCreateMode] = useState(false);
  const [newQuestion, setNewQuestion] = useState("");
  const [newAnswer, setNewAnswer] = useState("");
  const [newCategory, setNewCategory] = useState("");
  const [newLanguage, setNewLanguage] = useState("pt-BR");
  const [creating, setCreating] = useState(false);

  const rowRefs = useRef(new Map<string, HTMLButtonElement>());
  const scrollPendingRef = useRef(false);
  const pendingSelectIdRef = useRef<string | null>(null);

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
            limit: QUESTIONS_LIST_LIMIT,
          },
          signal,
        );
        setItems(res.items);
        setTotal(typeof res.total === "number" ? res.total : res.items.length);
        setCounts(res.counts);
        const preferredId = pendingSelectIdRef.current;
        pendingSelectIdRef.current = null;
        setSelectedId((prev) => {
          if (preferredId && res.items.some((it) => it.id === preferredId)) {
            return preferredId;
          }
          if (prev && res.items.some((it) => it.id === prev)) return prev;
          return res.items[0]?.id ?? null;
        });
        // Prune drafts that now match the persisted value (no phantom dirty).
        setDrafts((prev) => {
          let changed = false;
          const next: Record<string, QuestionDraft> = { ...prev };
          for (const item of res.items) {
            const draft = next[item.id];
            if (draft && draftEquals(draft, savedDraftOf(item))) {
              delete next[item.id];
              changed = true;
            }
          }
          return changed ? next : prev;
        });
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setError(errorMessage(err, "Erro ao carregar perguntas salvas."));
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

  // Client-side filters (category / language) over the loaded page.
  const categoryFilterOptions = useMemo(() => {
    const keys = new Set<string>();
    for (const it of items) keys.add(filterKey(it.category));
    if (categoryFilter) keys.add(categoryFilter);
    return Array.from(keys)
      .map((key) => ({
        value: key,
        label:
          key === EMPTY_FILTER_VALUE ? "Sem categoria" : categoryLabel(key),
      }))
      .sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
  }, [items, categoryFilter]);

  const languageFilterOptions = useMemo(() => {
    const keys = new Set<string>();
    for (const it of items) keys.add(filterKey(it.language));
    if (languageFilter) keys.add(languageFilter);
    return Array.from(keys)
      .map((key) => ({
        value: key,
        label:
          key === EMPTY_FILTER_VALUE ? "Idioma não definido" : languageLabel(key),
      }))
      .sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
  }, [items, languageFilter]);

  const visibleItems = useMemo(
    () =>
      items.filter(
        (it) =>
          (!categoryFilter || filterKey(it.category) === categoryFilter) &&
          (!languageFilter || filterKey(it.language) === languageFilter),
      ),
    [items, categoryFilter, languageFilter],
  );

  const clientFiltersActive = Boolean(categoryFilter || languageFilter);
  const listTruncated =
    items.length >= QUESTIONS_LIST_LIMIT || total > items.length;

  // Keep the selection inside the visible (filtered) list.
  useEffect(() => {
    if (pendingSelectIdRef.current) return;
    if (visibleItems.length === 0) return;
    if (selectedId && visibleItems.some((it) => it.id === selectedId)) return;
    setSelectedId(visibleItems[0].id);
  }, [visibleItems, selectedId]);

  // Scroll the keyboard-selected row into view (j/k / arrows only).
  useEffect(() => {
    if (!scrollPendingRef.current || !selectedId) return;
    scrollPendingRef.current = false;
    const el = rowRefs.current.get(selectedId);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "nearest" });
    }
  }, [selectedId]);

  // Keyboard shortcuts j/k & ArrowDown/ArrowUp for list navigation
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isEditableTarget(e.target)) return;
      if (visibleItems.length === 0) return;

      let delta = 0;
      if (e.key === "j" || e.key === "ArrowDown") delta = 1;
      else if (e.key === "k" || e.key === "ArrowUp") delta = -1;
      if (delta === 0) return;

      e.preventDefault();
      setCreateMode(false);
      setSelectedId((prev) => {
        const idx = visibleItems.findIndex((it) => it.id === prev);
        const nextIdx =
          idx < 0
            ? 0
            : Math.max(0, Math.min(visibleItems.length - 1, idx + delta));
        const nextId = visibleItems[nextIdx]?.id ?? null;
        if (nextId && nextId !== prev) {
          scrollPendingRef.current = true;
        }
        return nextId;
      });
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [visibleItems]);

  function getDraft(item: FormQuestionRecord): QuestionDraft {
    return drafts[item.id] ?? savedDraftOf(item);
  }

  function patchDraft(item: FormQuestionRecord, patch: Partial<QuestionDraft>) {
    setDrafts((prev) => {
      const saved = savedDraftOf(item);
      const merged: QuestionDraft = { ...(prev[item.id] ?? saved), ...patch };
      const next = { ...prev };
      if (draftEquals(merged, saved)) {
        delete next[item.id];
      } else {
        next[item.id] = merged;
      }
      return next;
    });
  }

  function discardDraft(itemId: string) {
    setDrafts((prev) => {
      if (!(itemId in prev)) return prev;
      const next = { ...prev };
      delete next[itemId];
      return next;
    });
  }

  const selectedItem = useMemo(
    () => visibleItems.find((it) => it.id === selectedId) ?? null,
    [visibleItems, selectedId],
  );

  const selectedDraft = selectedItem ? getDraft(selectedItem) : null;
  const isSelectedDirty = Boolean(selectedItem && drafts[selectedItem.id]);

  const categoryChoices = useMemo(() => {
    const current = selectedDraft?.category?.trim() ?? "";
    if (!current || CATEGORY_OPTIONS.some((o) => o.value === current)) {
      return CATEGORY_OPTIONS;
    }
    return [...CATEGORY_OPTIONS, { value: current, label: categoryLabel(current) }];
  }, [selectedDraft?.category]);

  const languageChoices = useMemo(() => {
    const current = selectedDraft?.language?.trim() ?? "";
    if (!current || LANGUAGE_OPTIONS.some((o) => o.value === current)) {
      return LANGUAGE_OPTIONS;
    }
    return [...LANGUAGE_OPTIONS, { value: current, label: languageLabel(current) }];
  }, [selectedDraft?.language]);

  async function handleSaveAnswer(item: FormQuestionRecord) {
    const draft = getDraft(item);
    setBusyId(item.id);
    try {
      const updated = await api.updateQuestion(item.id, {
        answer: draft.answer.trim() || null,
        category: draft.category.trim() || null,
        language: draft.language.trim() || null,
      });
      discardDraft(item.id);
      notify(
        "success",
        updated.answer
          ? "Resposta salva e disponível para o agente."
          : "Pergunta atualizada como pendente.",
      );
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      notify(
        "error",
        "Não foi possível salvar a resposta.",
        errorMessage(err, "Tente novamente em instantes."),
      );
    } finally {
      setBusyId(null);
    }
  }

  async function handleSetStatus(
    item: FormQuestionRecord,
    nextStatus: FormQuestionStatus,
  ) {
    setBusyId(item.id);
    try {
      await api.updateQuestion(item.id, { status: nextStatus });
      notify(
        "success",
        nextStatus === "IGNORED"
          ? "Pergunta marcada como ignorada."
          : "Pergunta movida para pendentes.",
      );
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      notify(
        "error",
        "Erro ao atualizar status da pergunta.",
        errorMessage(err, "Tente novamente em instantes."),
      );
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(item: FormQuestionRecord) {
    setBusyId(item.id);
    try {
      await api.deleteQuestion(item.id);
      discardDraft(item.id);
      notify("success", "Pergunta excluída definitivamente.");
      onSummaryChanged();
      await fetchQuestions();
    } catch (err) {
      notify(
        "error",
        "Erro ao excluir pergunta.",
        errorMessage(err, "Tente novamente em instantes."),
      );
    } finally {
      setBusyId(null);
    }
  }

  async function handleCreate() {
    if (!newQuestion.trim() || creating) return;
    setCreating(true);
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
      pendingSelectIdRef.current = created.id;
      setSelectedId(created.id);

      // Make sure the new question is actually visible: switch to the tab
      // that holds its status and drop filters that would hide it.
      let viewChanged = false;
      const movedTab =
        statusFilter !== "ALL" && created.status !== statusFilter;
      if (movedTab) {
        setStatusFilter(created.status);
        viewChanged = true;
      }
      if (searchInput || debouncedQuery) {
        setSearchInput("");
        setDebouncedQuery("");
        viewChanged = viewChanged || Boolean(debouncedQuery);
      }
      if (categoryFilter && filterKey(created.category) !== categoryFilter) {
        setCategoryFilter("");
      }
      if (languageFilter && filterKey(created.language) !== languageFilter) {
        setLanguageFilter("");
      }

      notify(
        "success",
        "Pergunta adicionada à memória de Q&A.",
        movedTab
          ? `Exibindo a aba ${STATUS_TAB_LABEL[created.status]}, onde ela foi salva.`
          : undefined,
      );
      onSummaryChanged();
      // When the tab/query changed, the fetch effect reloads the right list.
      if (!viewChanged) await fetchQuestions();
    } catch (err) {
      notify(
        "error",
        "Erro ao adicionar pergunta.",
        errorMessage(err, "Tente novamente em instantes."),
      );
    } finally {
      setCreating(false);
    }
  }

  const totalAll = counts.PENDING + counts.ANSWERED + counts.IGNORED;
  const selectedBusy = Boolean(selectedItem && busyId === selectedItem.id);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-canvas">
      {/* Compact filter bar + typographic status tabs */}
      <div className="shrink-0 border-b border-hairline bg-surface-1 px-5 pt-3">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-2.5">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <div className="relative min-w-[220px] max-w-md flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <input
                type="text"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Buscar pergunta ou resposta..."
                aria-label="Buscar pergunta ou resposta"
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

            <Select
              aria-label="Filtrar por categoria nesta lista"
              title="Filtra apenas as perguntas carregadas nesta lista"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="w-44 border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary"
            >
              <option value="">Todas as categorias</option>
              {categoryFilterOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>

            <Select
              aria-label="Filtrar por idioma nesta lista"
              title="Filtra apenas as perguntas carregadas nesta lista"
              value={languageFilter}
              onChange={(e) => setLanguageFilter(e.target.value)}
              className="w-40 border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary"
            >
              <option value="">Todos os idiomas</option>
              {languageFilterOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>

            {clientFiltersActive && (
              <button
                type="button"
                onClick={() => {
                  setCategoryFilter("");
                  setLanguageFilter("");
                }}
                className="text-[0.6875rem] text-ink-muted underline-offset-2 hover:text-ink-primary hover:underline"
              >
                Limpar filtros
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {agentMode && onOpenAgentPrompt && (
              <button
                type="button"
                onClick={() =>
                  onOpenAgentPrompt({
                    task: "answer_questions",
                    questionId: selectedItem?.id ?? null,
                    questionText: selectedItem?.question_text ?? null,
                    pendingCount: counts.PENDING,
                  })
                }
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/45 bg-accent-subtle px-3 py-1.5 text-xs font-medium text-accent transition hover:border-accent/70"
              >
                <Bot className="h-3.5 w-3.5" />
                <span>Prompt p/ Agente</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => setCreateMode((v) => !v)}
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
              aria-label="Recarregar perguntas"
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
                  <span className="tabular-data text-xs text-ink-muted">
                    {badgeCount}
                  </span>
                </button>
              );
            })}
          </div>

          <span className="hidden pb-2 font-mono text-[0.6875rem] text-ink-muted xl:inline">
            j/k navegar · Ctrl+Enter salvar
          </span>
        </div>
      </div>

      {/* Master-Detail Split */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left column: Scannable question list (340-380px) */}
        <aside className="flex w-[340px] shrink-0 flex-col border-r border-hairline bg-surface-1/60 xl:w-[380px]">
          {(listTruncated || clientFiltersActive) && !error && (
            <div className="shrink-0 space-y-1 border-b border-hairline px-4 py-2 text-[0.6875rem] text-ink-muted">
              {listTruncated && (
                <p role="note" className="flex items-center gap-1.5">
                  <Info className="h-3 w-3 shrink-0" />
                  <span>
                    Exibindo as {items.length} mais recentes
                    {total > items.length ? ` de ${total}` : ""} — refine a
                    busca.
                  </span>
                </p>
              )}
              {clientFiltersActive && (
                <p className="tabular-nums-mono">
                  Filtro nesta lista: {visibleItems.length} de {items.length}
                </p>
              )}
            </div>
          )}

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
            ) : visibleItems.length === 0 ? (
              <div className="flex h-52 flex-col items-center justify-center gap-2 px-5 text-center">
                <MessageSquareText className="h-6 w-6 text-ink-muted" />
                <div className="text-xs font-medium text-ink-primary">
                  Nenhuma pergunta neste filtro
                </div>
                {clientFiltersActive && items.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => {
                      setCategoryFilter("");
                      setLanguageFilter("");
                    }}
                    className="text-xs text-ink-secondary underline underline-offset-2 hover:text-ink-primary"
                  >
                    Limpar filtros de categoria e idioma
                  </button>
                ) : (
                  <p className="text-xs text-ink-muted">
                    Perguntas abertas encontradas durante o{" "}
                    <code className="font-mono text-ink-secondary">apply</code>{" "}
                    aparecem aqui por recorrência.
                  </p>
                )}
              </div>
            ) : (
              <div className="divide-y divide-hairline">
                {visibleItems.map((item) => {
                  const selected = !createMode && item.id === selectedId;
                  const meta = STATUS_META[item.status];
                  const rowDirty = Boolean(drafts[item.id]);

                  return (
                    <button
                      key={item.id}
                      ref={(el) => {
                        if (el) rowRefs.current.set(item.id, el);
                        else rowRefs.current.delete(item.id);
                      }}
                      type="button"
                      aria-current={selected ? "true" : undefined}
                      onClick={() => {
                        scrollPendingRef.current = false;
                        setCreateMode(false);
                        setSelectedId(item.id);
                      }}
                      className={`w-full border-l-2 px-4 py-3 text-left transition-colors ${
                        selected
                          ? "border-l-accent bg-surface-2"
                          : "border-l-transparent hover:bg-surface-2/50"
                      }`}
                    >
                      <p className="line-clamp-2 text-sm font-medium leading-snug text-ink-primary">
                        {item.question_text}
                      </p>

                      <div className="mt-1.5 flex items-center justify-between gap-2 text-xs">
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 text-ink-secondary">
                            <span
                              className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
                              aria-hidden="true"
                            />
                            <span className="tabular-nums-mono text-[0.6875rem] text-ink-secondary">
                              Vista {item.times_seen}x
                            </span>
                          </span>

                          {item.last_company && (
                            <>
                              <span className="text-ink-muted" aria-hidden="true">
                                ·
                              </span>
                              <span className="editorial-byline truncate text-xs">
                                {item.last_company}
                              </span>
                            </>
                          )}
                        </div>

                        {rowDirty && (
                          <span
                            title="Alterações não salvas"
                            aria-label="Alterações não salvas"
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
            {createMode ? (
              <div className="editorial-rule-accent space-y-4">
                <div>
                  <h2 className="editorial-headline text-2xl text-ink-primary">
                    Nova pergunta na memória de Q&amp;A
                  </h2>
                  <p className="editorial-byline mt-0.5 text-xs">
                    Adicione uma pergunta recorrente e sua resposta aprovada para reutilização automática.
                  </p>
                </div>

                <div className="space-y-3 border-t border-hairline pt-4">
                  <label className="block space-y-1">
                    <span className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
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
                    <span className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                      Resposta aprovada (opcional)
                    </span>
                    <textarea
                      rows={6}
                      value={newAnswer}
                      onChange={(e) => setNewAnswer(e.target.value)}
                      onKeyDown={(e) => {
                        if (isSubmitChord(e)) {
                          e.preventDefault();
                          void handleCreate();
                        }
                      }}
                      placeholder="Resposta aprovada (deixe em branco para salvar como Pendente)..."
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-2 text-sm leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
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
                      <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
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

                  <div className="flex items-center justify-between gap-2 border-t border-hairline pt-4">
                    <span className="font-mono text-[0.6875rem] text-ink-muted">
                      Ctrl+Enter cria
                    </span>
                    <div className="flex gap-2">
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
              </div>
            ) : !selectedItem || !selectedDraft ? (
              <div className="flex h-64 flex-col items-center justify-center text-center">
                <MessageSquareText className="h-7 w-7 text-ink-muted" />
                <p className="mt-2 text-xs font-medium text-ink-secondary">
                  Selecione uma pergunta na coluna à esquerda
                </p>
                <p className="editorial-prose mt-1 text-xs text-ink-muted">
                  Respostas salvas aqui complementam as perguntas abertas do
                  seu perfil.
                </p>
              </div>
            ) : (
              <div className="editorial-rule space-y-5">
                {/* Question heading & metadata */}
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                      <span
                        className={`rounded-[var(--radius-control)] border px-2 py-0.5 text-[0.6875rem] font-medium ${STATUS_META[selectedItem.status].badgeClass}`}
                      >
                        {STATUS_META[selectedItem.status].label}
                      </span>
                      <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] text-ink-secondary">
                        Vista {selectedItem.times_seen}x
                      </span>
                      {selectedItem.category && (
                        <span className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] text-ink-secondary">
                          {categoryLabel(selectedItem.category)}
                        </span>
                      )}
                      {selectedItem.last_company && (
                        <span className="editorial-byline text-xs">
                          Última empresa: {selectedItem.last_company}
                        </span>
                      )}
                      <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                        · {formatDateTime(selectedItem.last_seen_at)}
                      </span>
                    </div>

                    <h2 className="font-sans text-xl font-semibold leading-snug tracking-tight text-ink-primary">
                      {selectedItem.question_text}
                    </h2>
                  </div>

                  <div className="flex shrink-0 items-center">
                    {selectedItem.status !== "IGNORED" ? (
                      <button
                        type="button"
                        disabled={selectedBusy}
                        onClick={() =>
                          void handleSetStatus(selectedItem, "IGNORED")
                        }
                        title="Ignorar pergunta"
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                      >
                        <EyeOff className="h-3 w-3" />
                        <span>Ignorar</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={selectedBusy}
                        onClick={() =>
                          void handleSetStatus(selectedItem, "PENDING")
                        }
                        title="Reabrir como pendente"
                        className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1 text-xs text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Reabrir</span>
                      </button>
                    )}

                    {/* Destructive action kept apart from triage actions */}
                    <span
                      className="mx-3 h-4 w-px bg-hairline-strong"
                      aria-hidden="true"
                    />
                    <DeleteQuestionButton
                      key={selectedItem.id}
                      disabled={selectedBusy}
                      onConfirm={() => void handleDelete(selectedItem)}
                    />
                  </div>
                </div>

                {/* Focused Answer Editor */}
                <div className="space-y-4 border-t border-hairline pt-4">
                  <label className="block space-y-1.5">
                    <span className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                      Resposta Aprovada
                    </span>
                    <textarea
                      rows={6}
                      value={selectedDraft.answer}
                      onChange={(e) =>
                        patchDraft(selectedItem, { answer: e.target.value })
                      }
                      onKeyDown={(e) => {
                        if (isSubmitChord(e)) {
                          e.preventDefault();
                          if (isSelectedDirty && !selectedBusy) {
                            void handleSaveAnswer(selectedItem);
                          }
                        }
                      }}
                      placeholder="Escreva sua resposta aprovada (o agente poderá reutilizar ou adaptar veridicamente em perguntas iguais ou similares)..."
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3.5 py-2.5 text-sm leading-[1.65] text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                    />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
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
                      <span className="block text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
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
                    <p className="text-xs text-ink-muted">
                      Complementa as perguntas abertas do seu perfil.
                      <span className="ml-2 font-mono text-[0.6875rem]">
                        Ctrl+Enter salva
                      </span>
                    </p>
                    <div className="flex items-center gap-2">
                      {isSelectedDirty && (
                        <button
                          type="button"
                          disabled={selectedBusy}
                          onClick={() => discardDraft(selectedItem.id)}
                          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-3 py-1.5 text-xs text-ink-secondary hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
                        >
                          <Undo2 className="h-3.5 w-3.5" />
                          <span>Descartar</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={selectedBusy || !isSelectedDirty}
                        onClick={() => void handleSaveAnswer(selectedItem)}
                        className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-3.5 py-1.5 text-xs font-medium transition-all ${
                          isSelectedDirty
                            ? "bg-ink-primary text-canvas hover:opacity-90"
                            : "cursor-not-allowed border border-hairline bg-surface-2 text-ink-muted"
                        }`}
                      >
                        {selectedBusy ? (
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
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
