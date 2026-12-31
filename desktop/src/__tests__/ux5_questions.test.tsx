import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  categoryLabel,
  humanizeSlug,
  languageLabel,
} from "../components/questions/questionLabels";
import { api } from "../lib/api";
import {
  resetNotificationsStoreForTests,
  useNotifications,
} from "../lib/notifications";
import type { FormQuestionRecord } from "../lib/types";
import { QUESTIONS_LIST_LIMIT, QuestionsPage } from "../pages/QuestionsPage";

function makeQuestion(
  overrides: Partial<FormQuestionRecord> = {},
): FormQuestionRecord {
  return {
    id: "q-1",
    question_text: "Why do you want to join Acme?",
    normalized_question: "why do you want to join acme",
    answer: null,
    category: "motivation",
    language: "en",
    status: "PENDING",
    times_seen: 2,
    last_company: "Acme",
    last_job_id: "job-1",
    first_seen_at: "2026-12-18T12:00:00Z",
    last_seen_at: "2026-12-20T15:30:00Z",
    answered_at: null,
    updated_at: "2026-12-20T15:30:00Z",
    ...overrides,
  };
}

function ToastProbe() {
  const { toasts } = useNotifications();
  return (
    <div data-testid="toast-probe">
      {toasts.map((t) => (
        <div key={t.id} data-kind={t.kind}>
          <span>{t.title}</span>
          {t.body ? <span> — {t.body}</span> : null}
        </div>
      ))}
    </div>
  );
}

describe("UX-5C: QuestionsPage polish", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetNotificationsStoreForTests();
  });

  afterEach(() => {
    cleanup();
    resetNotificationsStoreForTests();
  });

  it("protects hard delete with editorial confirmation popover (Esc, Cancelar, Excluir)", async () => {
    const q1 = makeQuestion({ id: "q-1" });
    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [q1],
      counts: { PENDING: 1, ANSWERED: 0, IGNORED: 0 },
      total: 1,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });
    const deleteSpy = vi
      .spyOn(api, "deleteQuestion")
      .mockResolvedValue({ deleted: true, id: "q-1" });
    const onSummaryChanged = vi.fn();

    render(
      <>
        <QuestionsPage refreshSignal={0} onSummaryChanged={onSummaryChanged} />
        <ToastProbe />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Excluir pergunta" })).toBeTruthy();
    });

    // First click opens popover; never deletes immediately
    const trashBtn = screen.getByRole("button", { name: "Excluir pergunta" });
    fireEvent.click(trashBtn);
    expect(screen.getByText("Excluir definitivamente?")).toBeTruthy();
    expect(deleteSpy).not.toHaveBeenCalled();

    // Esc closes popover without deleting
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("Excluir definitivamente?")).toBeNull();
    expect(deleteSpy).not.toHaveBeenCalled();

    // Cancelar closes popover without deleting
    fireEvent.click(trashBtn);
    expect(screen.getByText("Excluir definitivamente?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(screen.queryByText("Excluir definitivamente?")).toBeNull();
    expect(deleteSpy).not.toHaveBeenCalled();

    // Confirming Excluir calls API and pushes toast notification
    fireEvent.click(trashBtn);
    fireEvent.click(screen.getByRole("button", { name: /^Excluir$/ }));
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith("q-1");
      expect(onSummaryChanged).toHaveBeenCalled();
      expect(screen.getByTestId("toast-probe").textContent).toContain(
        "Pergunta excluída definitivamente.",
      );
    });
  });

  it("supports Ctrl/Cmd+Enter to save, Descartar when dirty, and emits toasts without leaking banners", async () => {
    const q1 = makeQuestion({
      id: "q-1",
      question_text: "Question one?",
      answer: "Initial answer",
    });
    const q2 = makeQuestion({
      id: "q-2",
      question_text: "Question two?",
      answer: null,
    });
    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [q1, q2],
      counts: { PENDING: 2, ANSWERED: 0, IGNORED: 0 },
      total: 2,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });
    const updateSpy = vi.spyOn(api, "updateQuestion").mockResolvedValue({
      ...q1,
      answer: "Updated via shortcut",
      status: "ANSWERED",
    });

    render(
      <>
        <QuestionsPage refreshSignal={0} onSummaryChanged={vi.fn()} />
        <ToastProbe />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue("Initial answer")).toBeTruthy();
    });

    // Clean state: no Descartar button; Ctrl+Enter does not call updateQuestion
    expect(screen.queryByRole("button", { name: /Descartar/i })).toBeNull();
    const textarea = screen.getByDisplayValue("Initial answer");
    fireEvent.keyDown(textarea, { key: "Enter", ctrlKey: true });
    expect(updateSpy).not.toHaveBeenCalled();

    // Edit -> Descartar appears and reverts changes
    fireEvent.change(textarea, { target: { value: "Temporary edit" } });
    const discardBtn = screen.getByRole("button", { name: /Descartar/i });
    fireEvent.click(discardBtn);
    expect((textarea as HTMLTextAreaElement).value).toBe("Initial answer");
    expect(screen.queryByRole("button", { name: /Descartar/i })).toBeNull();

    // Edit again and save via Cmd+Enter (metaKey)
    fireEvent.change(textarea, { target: { value: "Updated via shortcut" } });
    fireEvent.keyDown(textarea, { key: "Enter", metaKey: true });

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("q-1", {
        answer: "Updated via shortcut",
        category: "motivation",
        language: "en",
      });
      expect(screen.getByTestId("toast-probe").textContent).toContain(
        "Resposta salva e disponível para o agente.",
      );
    });
  });

  it("navigates with j/k calling scrollIntoView({ block: 'nearest' }) and ignores shortcuts inside inputs", async () => {
    const q1 = makeQuestion({ id: "q-1", question_text: "First question?" });
    const q2 = makeQuestion({ id: "q-2", question_text: "Second question?" });
    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [q1, q2],
      counts: { PENDING: 2, ANSWERED: 0, IGNORED: 0 },
      total: 2,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });

    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;

    render(<QuestionsPage refreshSignal={0} onSummaryChanged={vi.fn()} />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "First question?" }),
      ).toBeTruthy();
    });

    // Pressing 'j' inside search input must NOT navigate
    const searchInput = screen.getByLabelText("Buscar pergunta ou resposta");
    fireEvent.keyDown(searchInput, { key: "j" });
    expect(
      screen.getByRole("heading", { name: "First question?" }),
    ).toBeTruthy();
    expect(scrollSpy).not.toHaveBeenCalled();

    // Pressing 'j' on window navigates to q-2 and scrolls into view
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Second question?" }),
      ).toBeTruthy();
    });
    expect(scrollSpy).toHaveBeenCalledWith({ block: "nearest" });

    // Pressing 'k' returns to q-1
    scrollSpy.mockClear();
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "First question?" }),
      ).toBeTruthy();
    });
    expect(scrollSpy).toHaveBeenCalledWith({ block: "nearest" });
  });

  it("avoids phantom dirty state on refetches and when reverting back to saved text", async () => {
    const q1 = makeQuestion({
      id: "q-1",
      answer: "Saved value",
    });
    const listSpy = vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [q1],
      counts: { PENDING: 1, ANSWERED: 0, IGNORED: 0 },
      total: 1,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });

    const { rerender } = render(
      <QuestionsPage refreshSignal={0} onSummaryChanged={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue("Saved value")).toBeTruthy();
    });

    // Server updates answer on refetch while user has no active edit
    listSpy.mockResolvedValue({
      items: [{ ...q1, answer: "Server refreshed value" }],
      counts: { PENDING: 1, ANSWERED: 0, IGNORED: 0 },
      total: 1,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });

    rerender(<QuestionsPage refreshSignal={1} onSummaryChanged={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByDisplayValue("Server refreshed value")).toBeTruthy();
    });
    expect(
      (screen.getByRole("button", { name: /^Salvo$/i }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);

    // Typing and reverting back to exact saved value clears dirty state
    const textarea = screen.getByDisplayValue("Server refreshed value");
    fireEvent.change(textarea, { target: { value: "Server refreshed value!" } });
    expect(screen.getByRole("button", { name: /Salvar resposta/i })).toBeTruthy();
    fireEvent.change(textarea, { target: { value: "Server refreshed value" } });
    expect(screen.getByRole("button", { name: /^Salvo$/i })).toBeTruthy();
  });

  it("switches to ANSWERED tab and selects created question when creating an answered question from PENDING, with single Cancelar button", async () => {
    const pendingQ = makeQuestion({
      id: "q-pending",
      question_text: "Pending question?",
      status: "PENDING",
    });
    const olderAnsweredQ = makeQuestion({
      id: "q-answered-old",
      question_text: "Older answered question?",
      answer: "Old answer",
      status: "ANSWERED",
    });
    const createdQ = makeQuestion({
      id: "q-created",
      question_text: "Do you have EU work permit?",
      answer: "Yes, EU citizen.",
      category: "work_authorization",
      language: "en",
      status: "ANSWERED",
    });

    vi.spyOn(api, "listQuestions").mockImplementation(async (params) => {
      if (params?.status === "ANSWERED") {
        return {
          items: [olderAnsweredQ, createdQ],
          counts: { PENDING: 1, ANSWERED: 2, IGNORED: 0 },
          total: 2,
          limit: QUESTIONS_LIST_LIMIT,
          offset: 0,
        };
      }
      return {
        items: [pendingQ],
        counts: { PENDING: 1, ANSWERED: 1, IGNORED: 0 },
        total: 1,
        limit: QUESTIONS_LIST_LIMIT,
        offset: 0,
      };
    });
    const createSpy = vi
      .spyOn(api, "createQuestion")
      .mockResolvedValue(createdQ);

    render(
      <>
        <QuestionsPage refreshSignal={0} onSummaryChanged={vi.fn()} />
        <ToastProbe />
      </>,
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Pending question?" }),
      ).toBeTruthy();
    });

    // Open create mode: must have only ONE Cancelar button
    fireEvent.click(screen.getByRole("button", { name: /Nova pergunta/i }));
    expect(screen.getAllByRole("button", { name: /^Cancelar$/i })).toHaveLength(
      1,
    );

    const questionInput = screen.getByPlaceholderText(/Why do you want/i);
    const answerTextarea = screen.getByPlaceholderText(/Resposta aprovada/i);
    fireEvent.change(questionInput, {
      target: { value: "Do you have EU work permit?" },
    });
    fireEvent.change(answerTextarea, {
      target: { value: "Yes, EU citizen." },
    });
    fireEvent.click(screen.getByRole("button", { name: /Criar pergunta/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalled();
      const answeredTab = screen.getByRole("tab", { name: /Respondidas/i });
      expect(answeredTab.getAttribute("aria-selected")).toBe("true");
      expect(
        screen.getByRole("heading", { name: "Do you have EU work permit?" }),
      ).toBeTruthy();
      expect(screen.getByTestId("toast-probe").textContent).toContain(
        "Respondidas",
      );
    });
  });

  it("removes (FTS5)/raw slugs, supports category & language filters, and warns when hitting limit 150", async () => {
    const items: FormQuestionRecord[] = [
      makeQuestion({
        id: "q-auth",
        question_text: "Work permit question?",
        category: "work_authorization",
        language: "en",
      }),
      makeQuestion({
        id: "q-exp",
        question_text: "Experiência com Rust?",
        category: "experience",
        language: "pt-BR",
      }),
    ];

    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items,
      counts: { PENDING: 180, ANSWERED: 0, IGNORED: 0 },
      total: 180,
      limit: QUESTIONS_LIST_LIMIT,
      offset: 0,
    });

    render(<QuestionsPage refreshSignal={0} onSummaryChanged={vi.fn()} />);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Work permit question?" }),
      ).toBeTruthy();
    });

    // No "(FTS5)" in search placeholder and no raw slug "work_authorization"
    const searchInput = screen.getByLabelText("Buscar pergunta ou resposta");
    expect(searchInput.getAttribute("placeholder")).not.toContain("FTS5");
    expect(screen.queryByText("work_authorization")).toBeNull();
    expect(screen.getAllByText("Autorização de trabalho").length).toBeGreaterThanOrEqual(1);

    // Truncation warning when total > items.length
    expect(screen.getByRole("note").textContent).toContain("Exibindo as 2 mais recentes de 180");

    // Filter by category "Experiência"
    fireEvent.click(screen.getByLabelText("Filtrar por categoria nesta lista"));
    fireEvent.click(screen.getByRole("option", { name: "Experiência" }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Experiência com Rust?" }),
      ).toBeTruthy();
      expect(screen.getByText(/Filtro nesta lista: 1 de 2/i)).toBeTruthy();
    });

    // Clear filters restores both items
    fireEvent.click(screen.getByRole("button", { name: "Limpar filtros" }));
    await waitFor(() => {
      expect(screen.queryByText(/Filtro nesta lista:/i)).toBeNull();
      expect(screen.getAllByText("Work permit question?").length).toBeGreaterThanOrEqual(1);
      expect(screen.getAllByText("Experiência com Rust?").length).toBeGreaterThanOrEqual(1);
    });

    // Filter by language "Inglês"
    fireEvent.click(screen.getByLabelText("Filtrar por idioma nesta lista"));
    fireEvent.click(screen.getByRole("option", { name: "Inglês" }));
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: "Work permit question?" }),
      ).toBeTruthy();
      expect(screen.getByText(/Filtro nesta lista: 1 de 2/i)).toBeTruthy();
    });
  });

  it("humanizes known and unknown category/language slugs", () => {
    expect(categoryLabel("work_authorization")).toBe("Autorização de trabalho");
    expect(categoryLabel("custom_remote_policy")).toBe("Custom remote policy");
    expect(categoryLabel(null)).toBe("Sem categoria");
    expect(languageLabel("pt-BR")).toBe("Português (Brasil)");
    expect(languageLabel("en")).toBe("Inglês");
    expect(languageLabel("fr_CA")).toBe("Fr ca");
    expect(humanizeSlug("remote-first_team")).toBe("Remote first team");
  });
});
