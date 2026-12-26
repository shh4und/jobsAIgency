import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type {
  AccountsStatus,
  FormQuestionRecord,
  ServicesHealth,
  SessionDetailResponse,
  SessionSummary,
} from "../lib/types";
import { QuestionsPage } from "../pages/QuestionsPage";
import {
  SessionsPage,
  formatSessionHeader,
  isTransportNoiseLogger,
} from "../pages/SessionsPage";
import { SettingsPage } from "../pages/SettingsPage";

const MONTHS_PT = [
  "Jan",
  "Fev",
  "Mar",
  "Abr",
  "Mai",
  "Jun",
  "Jul",
  "Ago",
  "Set",
  "Out",
  "Nov",
  "Dez",
] as const;

describe("Wave 4: QuestionsPage Master-Detail & isDirty CTA", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders master-detail layout, keeps CTA disabled ('Salvo') until edited, and saves changes", async () => {
    const q1: FormQuestionRecord = {
      id: "q-1",
      question_text: "Why do you want to join Canonical?",
      normalized_question: "why do you want to join canonical",
      answer: "Open-source impact.",
      category: "motivation",
      language: "en",
      status: "PENDING",
      times_seen: 3,
      last_company: "Canonical",
      last_job_id: "job-1",
      first_seen_at: "2026-12-18T12:00:00Z",
      last_seen_at: "2026-12-20T12:00:00Z",
      answered_at: null,
      updated_at: "2026-12-20T12:00:00Z",
    };
    const q2: FormQuestionRecord = {
      id: "q-2",
      question_text: "Describe a production incident you debugged.",
      normalized_question: "describe a production incident you debugged",
      answer: null,
      category: "technical",
      language: "en",
      status: "PENDING",
      times_seen: 2,
      last_company: "Acme",
      last_job_id: "job-2",
      first_seen_at: "2026-12-19T12:00:00Z",
      last_seen_at: "2026-12-21T12:00:00Z",
      answered_at: null,
      updated_at: "2026-12-21T12:00:00Z",
    };

    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [q1, q2],
      counts: { PENDING: 2, ANSWERED: 0, IGNORED: 0 },
      total: 2,
      limit: 150,
      offset: 0,
    });
    const updateSpy = vi.spyOn(api, "updateQuestion").mockResolvedValue({
      ...q1,
      answer: "Deep passion for Linux and distributed systems.",
      status: "ANSWERED",
    });

    const onSummaryChanged = vi.fn();
    render(
      <QuestionsPage refreshSignal={0} onSummaryChanged={onSummaryChanged} />,
    );

    await waitFor(() => {
      expect(screen.getAllByText(/Why do you want to join Canonical/i).length).toBeGreaterThanOrEqual(2);
    });

    // Clean state: CTA shows "Salvo" and is disabled
    const cleanBtn = screen.getByRole("button", { name: /^Salvo$/i });
    expect((cleanBtn as HTMLButtonElement).disabled).toBe(true);

    // Edit answer -> becomes dirty and enables "Salvar resposta"
    const textarea = screen.getByDisplayValue("Open-source impact.");
    fireEvent.change(textarea, {
      target: { value: "Deep passion for Linux and distributed systems." },
    });

    const saveBtn = screen.getByRole("button", { name: /Salvar resposta/i });
    expect((saveBtn as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(saveBtn);
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("q-1", {
        answer: "Deep passion for Linux and distributed systems.",
        category: "motivation",
        language: "en",
      });
      expect(onSummaryChanged).toHaveBeenCalled();
    });

    // Clicking second item switches focused editor
    fireEvent.click(screen.getByText(/Describe a production incident/i));
    expect(
      screen.getByRole("heading", {
        name: /Describe a production incident you debugged/i,
      }),
    ).toBeTruthy();
  });
});

describe("Wave 4: SessionsPage UTC -> Local conversion & signal-focused log filters", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("converts UTC session_id timestamps to local time", () => {
    const res = formatSessionHeader("20261216_225906_ui_apply_17538");
    const expectedLocal = new Date(Date.UTC(2026, 11, 16, 22, 59, 6));
    const expectedDay = String(expectedLocal.getDate()).padStart(2, "0");
    const expectedMonth = MONTHS_PT[expectedLocal.getMonth()];
    const expectedHour = String(expectedLocal.getHours()).padStart(2, "0");
    const expectedMin = String(expectedLocal.getMinutes()).padStart(2, "0");

    expect(res.isParsed).toBe(true);
    expect(res.title).toBe(
      `Apply · ${expectedDay} ${expectedMonth}, ${expectedHour}:${expectedMin}`,
    );
  });

  it("identifies noisy transport loggers accurately", () => {
    expect(isTransportNoiseLogger("websockets.client")).toBe(true);
    expect(isTransportNoiseLogger("cdp_use.cdp.client")).toBe(true);
    expect(isTransportNoiseLogger("httpx")).toBe(true);
    expect(isTransportNoiseLogger("httpcore.http11")).toBe(true);
    expect(isTransportNoiseLogger("urllib3.connectionpool")).toBe(true);
    expect(isTransportNoiseLogger("apply")).toBe(false);
    expect(isTransportNoiseLogger("browser_use.agent")).toBe(false);
  });

  it("defaults to INFO+ and hides WebSocket/CDP noise until toggled off, with no duplicate H1", async () => {
    const session: SessionSummary = {
      session_id: "20261219_150000_apply_99",
      has_jsonl: true,
      line_count: 4,
      size_bytes: 1024,
      artifacts_count: 0,
      modified_at: 1766156400,
    };
    const detail: SessionDetailResponse = {
      session_id: session.session_id,
      total_lines: 4,
      offset: 0,
      limit: 200,
      entries: [
        {
          ts: "2026-12-19T15:00:01Z",
          level: "INFO",
          logger: "apply",
          message: "Candidatura iniciada",
        },
        {
          ts: "2026-12-19T15:00:02Z",
          level: "DEBUG",
          logger: "apply",
          message: "Detalhe debug interno",
        },
        {
          ts: "2026-12-19T15:00:03Z",
          level: "INFO",
          logger: "websockets.client",
          message: "CDP ping frame",
        },
        {
          ts: "2026-12-19T15:00:04Z",
          level: "WARNING",
          logger: "apply",
          message: "Campo opcional ignorado",
        },
      ],
      artifacts: [],
    };

    vi.spyOn(api, "listSessions").mockResolvedValue({ items: [session] });
    vi.spyOn(api, "getSessionDetail").mockResolvedValue(detail);

    render(<SessionsPage />);

    await waitFor(() => {
      expect(screen.getByText("Candidatura iniciada")).toBeTruthy();
      expect(screen.getByText("Campo opcional ignorado")).toBeTruthy();
    });

    // No duplicate H1 inside SessionsPage (TopBar owns the page H1)
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();

    // DEBUG and websockets.client are hidden by default
    expect(screen.queryByText("Detalhe debug interno")).toBeNull();
    expect(screen.queryByText("CDP ping frame")).toBeNull();

    // Unchecking "Ocultar WebSocket/CDP" reveals CDP line
    fireEvent.click(screen.getByLabelText(/Ocultar WebSocket\/CDP/i));
    expect(screen.getByText("CDP ping frame")).toBeTruthy();

    // Switching level filter to ALL reveals DEBUG line
    fireEvent.click(screen.getByRole("button", { name: /^ALL\b/i }));
    expect(screen.getByText("Detalhe debug interno")).toBeTruthy();

    // Log timestamp & level pills use scale-safe ch/rem widths (never fixed px widths that overlap on larger font scale)
    const infoBadges = screen.getAllByText("INFO");
    const rowBadge = infoBadges.find((el) => el.className.includes("min-w-[5rem]"));
    expect(rowBadge).toBeTruthy();
    expect(rowBadge?.className).toContain("whitespace-nowrap");
  });

  it("formats multi-step sequence session headers cleanly", () => {
    const parsed = formatSessionHeader("20261225_200000_ui_seq_ingest_fetch-jd_1234");
    expect(parsed.isParsed).toBe(true);
    expect(parsed.title).toContain("Sequência (ingest → fetch-jd)");
  });
});

describe("Wave 4: SettingsPage immediate Copiar cmd when Offline", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("shows Copiar cmd button immediately on Offline ServiceHealthCard and copies command", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    const mockAccounts: AccountsStatus = {
      openrouter: {
        configured: true,
        base_url: "https://openrouter.ai/api/v1",
        triage_model: "deepseek/deepseek-chat",
        browser_model: "google/gemma-4-31b-it",
        jev_enabled: true,
      },
      gmail: {
        credentials_present: true,
        token_present: true,
        credentials_path: "credentials.json",
        token_path: "token.json",
        query: "is:unread",
      },
      profile: {
        exists: true,
        valid: true,
        error: null,
        path: "data/perfil.json",
      },
      browser: {
        user_data_dir: "data/chromium-profile",
        user_data_exists: true,
        executable_path: "/usr/bin/chromium",
        executable_exists: true,
        cdp_url: null,
        headless: false,
      },
    };

    const mockServices: ServicesHealth = {
      openrouter_proxy: {
        url: "http://127.0.0.1:8787/health",
        healthy: true,
        status_code: 200,
      },
      resumematcher_backend: {
        url: "http://127.0.0.1:8000/api/v1/health",
        healthy: false,
        error: "Connection refused",
      },
      resumematcher_frontend: {
        url: "http://127.0.0.1:3000",
        healthy: true,
        status_code: 200,
      },
    };

    vi.spyOn(api, "getAccountsStatus").mockResolvedValue(mockAccounts);
    vi.spyOn(api, "getServicesStatus").mockResolvedValue(mockServices);
    vi.spyOn(api, "getSettings").mockResolvedValue({} as never);
    vi.spyOn(api, "getProfile").mockResolvedValue({} as never);

    render(<SettingsPage />);

    await waitFor(() => {
      expect(screen.getByText("Resume-Matcher Backend")).toBeTruthy();
    });

    const copyButtons = screen.getAllByRole("button", { name: /Copiar cmd/i });
    expect(copyButtons).toHaveLength(1);

    fireEvent.click(copyButtons[0]);
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        "cd ../Resume-Matcher/apps/backend && uv run app",
      );
    });
  });
});
