import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import type {
  AccountsStatus,
  CandidateProfile,
  JobDetail,
  JobRecord,
  PipelineStatusResponse,
  PublicSettings,
  ServicesHealth,
  SessionDetailResponse,
  SessionSummary,
  SummaryResponse,
  WsIncomingMessage,
} from "../lib/types";
import type { WsConnectionState } from "../lib/ws";

const mockSummary: SummaryResponse = {
  counts: {
    NEW: 4,
    EXPIRED: 1,
    JD_FETCHED: 3,
    TRIAGED_IN: 2,
    TRIAGED_OUT: 5,
    CV_READY: 2,
    HITL_PENDING: 1,
    APPLIED: 6,
    ERROR: 0,
  },
  total_jobs: 24,
  applied_today: 3,
  avg_match_score: 84.5,
  avg_ats_score: 91.2,
  max_daily_applications: 10,
};

const mockPipeline: PipelineStatusResponse = {
  running: false,
  active: null,
  recent: [
    {
      task_id: "task-1",
      step: "triage",
      status: "completed",
      started_at: "2026-12-12T01:00:00Z",
      finished_at: "2026-12-12T01:02:00Z",
      session_id: "sess-20261212-010000",
      params: { max_jobs: 10 },
      report: { triaged_in: 2, triaged_out: 1 },
      error: null,
    },
  ],
};

const mockHitlJob: JobRecord = {
  id: "job-hitl-1",
  canonical_url: "https://www.linkedin.com/jobs/view/123456/",
  source_platform: "linkedin",
  title: "Senior Python Engineer",
  company: "Acme Corp",
  status: "HITL_PENDING",
  match_score: 88,
  ats_score: 92,
  ats_details: { keyword_match: 95 },
  missing_requirements: ["Kubernetes"],
  triage_reasoning: "Strong Python & FastAPI match.",
  pdf_path: "data/cvs/curriculo_job-hitl-1.pdf",
  has_pdf: true,
  hitl_reason: "Pergunta aberta sobre pretensão salarial.",
  hitl_url: "https://www.linkedin.com/jobs/view/123456/",
  applied_at: null,
  last_error: null,
  created_at: "2026-12-12T00:10:00Z",
  updated_at: "2026-12-12T00:30:00Z",
  raw_jd_length: 120,
};

const mockHitlJobDetail: JobDetail = {
  ...mockHitlJob,
  raw_jd: "We are looking for a Senior Python Engineer experienced with FastAPI and PostgreSQL.",
};

const mockSessionSummary: SessionSummary = {
  session_id: "sess-20261212-010000",
  has_jsonl: true,
  line_count: 2,
  size_bytes: 2048,
  artifacts_count: 1,
  modified_at: 1765501200,
};

const mockSessionDetail: SessionDetailResponse = {
  session_id: "sess-20261212-010000",
  total_lines: 2,
  offset: 0,
  limit: 200,
  entries: [
    {
      ts: "2026-12-12T01:00:01Z",
      level: "INFO",
      logger: "triage",
      message: "Triagem iniciada com 2 vagas",
    },
    {
      ts: "2026-12-12T01:00:05Z",
      level: "WARNING",
      logger: "browser",
      message: "CAPTCHA detectado na página",
    },
  ],
  artifacts: ["step_01_form.json"],
};

const mockAccountsStatus: AccountsStatus = {
  openrouter: {
    configured: true,
    base_url: "https://openrouter.ai/api/v1",
    triage_model: "deepseek/deepseek-chat",
    browser_model: "openai/gpt-4o-mini",
    jev_enabled: true,
  },
  gmail: {
    credentials_present: true,
    token_present: true,
    credentials_path: "credentials.json",
    token_path: "token.json",
    query: "is:unread job",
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

const mockServicesHealth: ServicesHealth = {
  native_resume_engine: {
    url: "in-process://src.resume.engine",
    healthy: true,
    mode: "native",
    renderer: "playwright_swiss_single",
    master_slots: ["pt", "en"],
    tailored_count: 12,
  },
};

const mockPublicSettings: PublicSettings = {
  has_openrouter_key: true,
  openrouter_api_key_masked: "sk-or-***9999",
  OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
  TRIAGE_MODEL: "deepseek/deepseek-chat",
  BROWSER_AGENT_MODEL: "openai/gpt-4o-mini",
  BROWSER_AGENT_MODE: "browser_use",
  TRIAGE_CONCURRENCY: 4,
  TRIAGE_MIN_SCORE: 70,
  TRIAGE_MAX_REQUIRED_YEARS: 5,
  MAX_DAILY_APPLICATIONS: 10,
  JEV_ENABLED: true,
  JEV_MODEL: "google/gemini-2.5-flash",
  JEV_TRIAGE_MODE: "pre_filter",
  JEV_PREFILTER_MIN_SCORE: 60,
  JEV_CONCURRENCY: 3,
  JEV_BROWSER_GUARD_ENABLED: true,
  CHROMIUM_USER_DATA_DIR: "data/chromium-profile",
  CHROMIUM_EXECUTABLE_PATH: "/usr/bin/chromium",
  BROWSER_CDP_URL: "",
  HEADLESS: false,
  SCRAPER_MIN_DELAY_SECONDS: 2,
  SCRAPER_MAX_DELAY_SECONDS: 5,
  SCRAPER_NAV_TIMEOUT_MS: 30000,
  TAILORING_MODEL: "anthropic/claude-haiku-5.5",
  TAILORING_PROMPT_ID: "full",
  TAILORING_REASONING_MODE: "effort_none",
  PDF_ENGINE: "auto",
  GMAIL_QUERY: "is:unread job",
  SESSION_LOGS_ENABLED: true,
};

const mockProfile: CandidateProfile = {
  schema_version: 2,
  target_seniority: ["Senior", "Mid-Level"],
  personal: {
    full_name: "Ana Silva",
    preferred_name: "Ana",
    email: "ana@example.com",
    phone: "+5511999999999",
    date_of_birth: null,
    nationality: "Brasileira",
    pronouns: null,
    city: "São Paulo",
    state: "SP",
    country: "Brasil",
    zip_code: "01000-000",
  },
  links: {
    github: "https://github.com/anasilva",
    linkedin: "https://linkedin.com/in/anasilva",
    portfolio: null,
    other: {},
  },
  tech_stack: {
    primary_role: "Backend Engineer",
    seniority: "senior",
    total_years_of_experience: 6,
    skills: [
      {
        name: "Python",
        years_of_experience: 6,
        level: "expert",
        last_used_year: 2026,
        professional: true,
      },
    ],
    certifications: [],
  },
  experience: [],
  education: [],
  projects: [],
  languages: [{ language: "Português", proficiency: "native" }],
  salary: {
    currency: "BRL",
    period: "monthly",
    contract_types: ["CLT"],
    minimum: 12000,
    target: 15000,
    negotiable: true,
  },
  location: {
    current_location: "São Paulo, SP",
    work_models: ["remote"],
    willing_to_relocate: false,
    relocation_targets: [],
    accepted_timezones: ["America/Sao_Paulo"],
    work_authorization: [
      { country: "Brasil", authorized: true, requires_sponsorship: false },
    ],
    notice_period_days: 30,
    available_from: null,
  },
  summary: "Backend Python engineer.",
  strict_constraints: {
    unknown_answer_policy: "leave_blank_and_flag_hitl",
    never_claim_skills: ["COBOL"],
    require_human_review_for: ["salary"],
    forbidden_actions: [],
    fixed_answers: {},
    rules: [],
  },
};

const apiMock = vi.hoisted(() => ({
  baseUrl: "http://127.0.0.1:8788",
  getHealth: vi.fn(),
  getSummary: vi.fn(),
  listJobs: vi.fn(),
  getJobDetail: vi.fn(),
  updateJobStatus: vi.fn(),
  getJobPdfUrl: vi.fn(
    (
      jobId: string,
      baseUrlOrOptions?: string | { baseUrl?: string; cacheKey?: string | number | null },
      cacheKey?: string | number | null,
    ) => {
      const baseUrl =
        typeof baseUrlOrOptions === "string"
          ? baseUrlOrOptions.replace(/\/+$/, "")
          : (baseUrlOrOptions?.baseUrl ?? "http://127.0.0.1:8788").replace(/\/+$/, "");
      const version =
        typeof baseUrlOrOptions === "string"
          ? cacheKey
          : (baseUrlOrOptions?.cacheKey ?? cacheKey);
      const url = new URL(`${baseUrl}/api/jobs/${encodeURIComponent(jobId)}/pdf`);
      if (version !== undefined && version !== null && version !== "") {
        url.searchParams.set("v", String(version));
      }
      return url.toString();
    },
  ),
  fetchJobPdfBlob: vi.fn(),
  reexportJobPdf: vi.fn(),
  getPipelineStatus: vi.fn(),
  runPipelineStep: vi.fn(),
  cancelPipeline: vi.fn(),
  listSessions: vi.fn(),
  getSessionDetail: vi.fn(),
  getSessionArtifact: vi.fn(),
  getProfile: vi.fn(),
  saveProfile: vi.fn(),
  getSettings: vi.fn(),
  patchSettings: vi.fn(),
  getAccountsStatus: vi.fn(),
  getServicesStatus: vi.fn(),
  startService: vi.fn(),
  stopService: vi.fn(),
  restartService: vi.fn(),
  launchBrowser: vi.fn(),
}));

const wsControl = vi.hoisted(() => {
  const messageListeners = new Set<(msg: WsIncomingMessage) => void>();
  const stateListeners = new Set<(state: WsConnectionState) => void>();
  return {
    messageListeners,
    stateListeners,
    emitMessage(msg: WsIncomingMessage) {
      for (const fn of messageListeners) fn(msg);
    },
    emitState(state: WsConnectionState) {
      for (const fn of stateListeners) fn(state);
    },
    reset() {
      messageListeners.clear();
      stateListeners.clear();
    },
  };
});

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: apiMock,
    getJobPdfUrl: apiMock.getJobPdfUrl,
  };
});

vi.mock("../lib/ws", () => ({
  WS_EVENTS_URL: "ws://127.0.0.1:8788/ws/events",
  createEventStream: () => ({
    getState: () => "connected" as WsConnectionState,
    connect: vi.fn(() => {
      wsControl.emitState("connected");
    }),
    disconnect: vi.fn(() => {
      wsControl.emitState("disconnected");
    }),
    sendPing: vi.fn(() => true),
    onMessage: (listener: (msg: WsIncomingMessage) => void) => {
      wsControl.messageListeners.add(listener);
      return () => wsControl.messageListeners.delete(listener);
    },
    onEvent: vi.fn(() => () => {}),
    onStateChange: (listener: (state: WsConnectionState) => void) => {
      wsControl.stateListeners.add(listener);
      return () => wsControl.stateListeners.delete(listener);
    },
  }),
}));

const pdfjsMock = vi.hoisted(() => ({
  getDocument: vi.fn((_src?: unknown) => ({
    promise: Promise.resolve({
      numPages: 1,
      getPage: vi.fn(async () => ({
        getViewport: () => ({ width: 595, height: 842 }),
        render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
      })),
    }),
    destroy: vi.fn(async () => undefined),
  })),
}));

vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: pdfjsMock.getDocument,
}));

const tauriMock = vi.hoisted(() => ({
  revealInFileManager: vi.fn(async () => undefined),
}));

vi.mock("../lib/tauri", () => ({
  isTauri: () => false,
  getBackendStatus: vi.fn(async () => null),
  restartBackend: vi.fn(async () => undefined),
  notifyDesktop: vi.fn(async () => undefined),
  openExternalUrl: vi.fn(async () => undefined),
  revealInFileManager: tauriMock.revealInFileManager,
}));

import App from "../App";
import { DashboardPage } from "../pages/DashboardPage";
import { HitlReviewPage } from "../pages/HitlReviewPage";
import { JobsPage } from "../pages/JobsPage";
import { SessionsPage } from "../pages/SessionsPage";
import { SettingsPage } from "../pages/SettingsPage";

describe("Desktop UI rendering smoke tests", () => {
  let fetchSpy: MockInstance<typeof globalThis.fetch>;

  beforeEach(() => {
    vi.clearAllMocks();
    wsControl.reset();

    fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
      return new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      });
    });

    apiMock.getSummary.mockResolvedValue(mockSummary);
    apiMock.getPipelineStatus.mockResolvedValue(mockPipeline);
    apiMock.listJobs.mockResolvedValue({
      items: [mockHitlJob],
      total: 1,
      limit: 100,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValue(mockHitlJobDetail);
    apiMock.updateJobStatus.mockResolvedValue({
      updated: true,
      job: { ...mockHitlJobDetail, status: "APPLIED" },
    });
    apiMock.runPipelineStep.mockResolvedValue({
      task_id: "task-2",
      step: "pipeline",
      status: "running",
      started_at: "2026-12-12T02:00:00Z",
      finished_at: null,
      session_id: "sess-20261212-020000",
      params: {},
      report: null,
      error: null,
    });
    apiMock.cancelPipeline.mockResolvedValue({ cancelled: true });
    apiMock.listSessions.mockResolvedValue({ items: [mockSessionSummary] });
    apiMock.getSessionDetail.mockResolvedValue(mockSessionDetail);
    apiMock.getSessionArtifact.mockResolvedValue({
      url: "https://example.com/form",
      fields: 4,
    });
    apiMock.getAccountsStatus.mockResolvedValue(mockAccountsStatus);
    apiMock.getServicesStatus.mockResolvedValue(mockServicesHealth);
    apiMock.startService.mockResolvedValue({
      ok: true,
      service: "ollama",
      started: true,
      pid: 9999,
      message: "Serviço iniciado.",
      command: "ollama serve",
    });
    apiMock.getSettings.mockResolvedValue(mockPublicSettings);
    apiMock.patchSettings.mockResolvedValue({
      ...mockPublicSettings,
      TRIAGE_MIN_SCORE: 75,
    });
    apiMock.getProfile.mockResolvedValue(mockProfile);
    apiMock.saveProfile.mockResolvedValue(mockProfile);
    apiMock.launchBrowser.mockResolvedValue({
      launched: true,
      pid: 4242,
      url: "https://www.linkedin.com/jobs/",
    });
  });

  afterEach(() => {
    fetchSpy.mockRestore();
    cleanup();
  });

  it("renders DashboardPage KPIs, funnel, and triggers pipeline step", async () => {
    const onRunStep = vi.fn(async () => undefined);
    const onNavigateToJobs = vi.fn();
    const onNavigateToHitl = vi.fn();

    render(
      <DashboardPage
        summary={mockSummary}
        pipeline={mockPipeline}
        loading={false}
        onNavigateToJobs={onNavigateToJobs}
        onNavigateToHitl={onNavigateToHitl}
        onNavigateToSession={vi.fn()}
        onRunStep={onRunStep}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    expect(screen.getByText("Total de Vagas")).toBeTruthy();
    expect(screen.getByText("24")).toBeTruthy();
    expect(screen.getByText("84.5")).toBeTruthy();
    expect(screen.getByText("91.2")).toBeTruthy();
    expect(screen.getByText("Funil do Pipeline")).toBeTruthy();

    fireEvent.click(screen.getByText("Pendentes HITL"));
    expect(onNavigateToHitl).toHaveBeenCalledTimes(1);

    // Default selected step ("Pipeline Completo") renders its parameter panel directly
    const concurrencyInput = screen.getByLabelText(/concurrency/i);
    fireEvent.change(concurrencyInput, { target: { value: "99" } });
    expect(screen.getByText("Valor deve estar entre 1 e 32.")).toBeTruthy();

    onRunStep.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Executar Pipeline Completo/i }));
    expect(onRunStep).not.toHaveBeenCalled();

    fireEvent.change(concurrencyInput, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Executar Pipeline Completo/i }));
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith(
        expect.objectContaining({ step: "pipeline" }),
      );
    });
  });

  it("renders HitlReviewPage queue, JD/triage panel, PdfViewer, and status actions", async () => {
    const onSummaryChanged = vi.fn();
    const onRunApplyRetryHitl = vi.fn(async () => undefined);

    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={onRunApplyRetryHitl}
        onSummaryChanged={onSummaryChanged}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText(/We are looking for a Senior Python Engineer/i),
      ).toBeTruthy();
    });

    expect(
      screen.getAllByText(/Pergunta aberta sobre pretensão salarial/i).length,
    ).toBeGreaterThan(0);

    // Switch to Triagem & Gaps sub-tab to inspect reasoning and missing requirements
    fireEvent.click(screen.getByRole("tab", { name: /Triagem & Gaps/i }));
    expect(screen.getByText("Strong Python & FastAPI match.")).toBeTruthy();
    expect(screen.getByText("Kubernetes")).toBeTruthy();

    const viewer = screen.getByTestId("pdf-viewer");
    expect(viewer.getAttribute("data-pdf-url")).toBe(
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T00%3A30%3A00Z",
    );
    await waitFor(() => {
      expect(screen.getByText("1 página")).toBeTruthy();
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T00%3A30%3A00Z",
      expect.objectContaining({
        cache: "no-store",
        headers: expect.objectContaining({
          "Cache-Control": "no-cache",
        }),
      }),
    );

    // Open mini-popover and confirm submission without notes
    fireEvent.click(screen.getByText("Confirmar envio"));
    fireEvent.click(screen.getByRole("button", { name: /^Confirmar$/ }));
    await waitFor(() => {
      expect(apiMock.updateJobStatus).toHaveBeenCalledWith("job-hitl-1", {
        status: "APPLIED",
        notes: undefined,
      });
      expect(onSummaryChanged).toHaveBeenCalled();
    });

    fireEvent.click(screen.getByText("Retentar agente"));
    await waitFor(() => {
      expect(onRunApplyRetryHitl).toHaveBeenCalledWith("job-hitl-1");
    });
  });

  it("renders SessionsPage logs and artifacts viewer", async () => {
    render(<SessionsPage activeSessionId="sess-20261212-010000" />);

    await waitFor(() => {
      expect(screen.getByText("Triagem iniciada com 2 vagas")).toBeTruthy();
    });

    expect(screen.getByText("CAPTCHA detectado na página")).toBeTruthy();

    // Switch to Artifacts tab
    fireEvent.click(screen.getByText("Artefatos"));
    await waitFor(() => {
      expect(apiMock.getSessionArtifact).toHaveBeenCalledWith(
        "sess-20261212-010000",
        "step_01_form.json",
        expect.any(AbortSignal),
      );
      expect(screen.getByText('"fields"')).toBeTruthy();
      expect(screen.getByText("4")).toBeTruthy();
    });
  });

  it("renders SettingsPage tabs (Contas & Serviços, Aparência, .env) and delegates Perfil link", async () => {
    const onNavigateToProfile = vi.fn();
    render(
      <SettingsPage
        onLaunchBrowser={vi.fn(async () => undefined)}
        onNavigateToProfile={onNavigateToProfile}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("OpenRouter & Modelos")).toBeTruthy();
      expect(screen.getByText("Motor Nativo de Currículos")).toBeTruthy();
      expect(screen.getByText("PT, EN")).toBeTruthy();
    });

    // Profile is no longer a tab inside SettingsPage (moved to Sidebar)
    expect(screen.queryByRole("button", { name: /^Perfil$/ })).toBeNull();

    // Link in Accounts card delegates to Sidebar Profile view
    fireEvent.click(screen.getByRole("button", { name: /Abrir editor de perfil/i }));
    expect(onNavigateToProfile).toHaveBeenCalledTimes(1);

    // Switch to .env settings tab
    fireEvent.click(screen.getByText("Configurações (.env)"));
    await waitFor(() => {
      expect(screen.getByDisplayValue("deepseek/deepseek-chat")).toBeTruthy();
    });
  });

  it("renders App shell, handles WS hitl_pending toast, and navigates views including Sidebar Perfil", async () => {
    render(<App />);

    await waitFor(() => {
      expect(apiMock.getSummary).toHaveBeenCalled();
      expect(screen.getByText("Funil do Pipeline")).toBeTruthy();
    });

    act(() => {
      wsControl.emitMessage({
        type: "hitl_pending",
        ts: "2026-12-12T02:30:00Z",
        payload: {
          job_id: "job-hitl-1",
          title: "Senior Python Engineer",
          company: "Acme Corp",
          hitl_reason: "Confirmar candidatura",
          hitl_url: "https://example.com/job-1",
        },
      });
    });

    await waitFor(() => {
      expect(screen.getByText(/Revisão HITL: Senior Python Engineer/)).toBeTruthy();
    });

    // Launch Chromium in normal window mode (no screen bounds)
    fireEvent.click(screen.getByText("Abrir Chromium"));
    await waitFor(() => {
      expect(apiMock.launchBrowser).toHaveBeenCalledWith({
        url: "https://www.linkedin.com/jobs/",
      });
    });

    // Navigate to Perfil directly via Sidebar
    fireEvent.click(screen.getByRole("button", { name: /Perfil/i }));
    await waitFor(() => {
      expect(apiMock.getProfile).toHaveBeenCalled();
      expect(screen.getByDisplayValue("Ana Silva")).toBeTruthy();
    });

    // Navigate to Settings via Sidebar
    fireEvent.click(screen.getByText("Configurações"));
    await waitFor(() => {
      expect(apiMock.getAccountsStatus).toHaveBeenCalled();
      expect(screen.getByText("OpenRouter & Modelos")).toBeTruthy();
    });

    // Ctrl+B toggles collapsible Sidebar rail
    const aside = document.querySelector("aside");
    expect(aside?.getAttribute("data-collapsed")).toBe("false");
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(aside?.getAttribute("data-collapsed")).toBe("true");
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(aside?.getAttribute("data-collapsed")).toBe("false");
  });

  it("renders JobsPage with copyable URL/ID, Chromium PDF routing, PdfViewer, and custom Select", async () => {
    const onLaunchBrowser = vi.fn(async () => undefined);
    const onSummaryChanged = vi.fn();
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    render(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={0}
        onLaunchBrowser={onLaunchBrowser}
        onSummaryChanged={onSummaryChanged}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Strong Python & FastAPI match.")).toBeTruthy();
    });

    // "Abrir URL" removed; only Chromium actions remain
    expect(screen.queryByText("Abrir URL")).toBeNull();

    fireEvent.click(screen.getByText("Abrir Link da Vaga"));
    expect(onLaunchBrowser).toHaveBeenCalledWith(mockHitlJobDetail.hitl_url);

    // Secondary PDF actions live inside the PdfSplitButton dropdown menu
    fireEvent.click(screen.getByLabelText("Mais ações do PDF"));
    fireEvent.click(screen.getByText("PDF no Gerenciador de Arquivos"));
    expect(tauriMock.revealInFileManager).toHaveBeenCalledWith(
      mockHitlJobDetail.pdf_path,
    );

    // Clicking canonical URL copies it to clipboard
    fireEvent.click(screen.getByText(mockHitlJobDetail.canonical_url));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(mockHitlJobDetail.canonical_url);
      expect(screen.getByText("Copiado")).toBeTruthy();
    });

    // Preview PDF switches to Currículo PDF sub-tab with full-height PdfViewer
    fireEvent.click(screen.getByText("Preview PDF"));
    const viewer = screen.getByTestId("pdf-viewer");
    expect(viewer.getAttribute("data-pdf-url")).toBe(
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T00%3A30%3A00Z",
    );
    await waitFor(() => {
      expect(screen.getByText("1 página")).toBeTruthy();
    });

    // Switch back to Visão Geral & JD sub-tab to inspect Visual ATS Details + JSON toggle
    fireEvent.click(screen.getByRole("tab", { name: /Visão Geral & JD/i }));
    expect(screen.getByText("Correspondência de Keywords")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /JSON/i }));
    expect(screen.getByText('"keyword_match"')).toBeTruthy();

    // Status Popover opens custom dark Select listbox and saves new status
    fireEvent.click(screen.getByRole("button", { name: "Alterar status" }));
    fireEvent.click(screen.getByLabelText("Selecionar novo status"));
    expect(screen.getByRole("listbox")).toBeTruthy();
    fireEvent.click(screen.getByRole("option", { name: /Aplicada \(APPLIED\)/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Salvar$/ }));
    await waitFor(() => {
      expect(apiMock.updateJobStatus).toHaveBeenCalledWith("job-hitl-1", {
        status: "APPLIED",
        notes: undefined,
      });
    });
  });

  it("reloads PdfViewer with fresh bytes and cache-busted URL when updated_at changes after build-cv", async () => {
    const regeneratedDetail: JobDetail = {
      ...mockHitlJobDetail,
      status: "CV_READY",
      updated_at: "2026-12-12T01:45:00Z",
    };

    const { rerender } = render(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Strong Python & FastAPI match.")).toBeTruthy();
    });

    fireEvent.click(screen.getByText("Preview PDF"));
    await waitFor(() => {
      expect(screen.getByText("1 página")).toBeTruthy();
    });

    const initialUrl =
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T00%3A30%3A00Z";
    expect(screen.getByTestId("pdf-viewer").getAttribute("data-pdf-url")).toBe(
      initialUrl,
    );
    expect(pdfjsMock.getDocument).toHaveBeenCalledTimes(1);

    // Simulate build-cv finishing: backend updates job updated_at and App increments refreshSignal
    apiMock.getJobDetail.mockResolvedValueOnce(regeneratedDetail);
    fetchSpy.mockResolvedValueOnce(
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x32]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      }),
    );

    rerender(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={1}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    const updatedUrl =
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T01%3A45%3A00Z";
    await waitFor(() => {
      expect(screen.getByTestId("pdf-viewer").getAttribute("data-pdf-url")).toBe(
        updatedUrl,
      );
      expect(fetchSpy).toHaveBeenCalledWith(
        updatedUrl,
        expect.objectContaining({ cache: "no-store" }),
      );
      expect(pdfjsMock.getDocument).toHaveBeenCalledTimes(2);
    });

    const lastDocArg = pdfjsMock.getDocument.mock.calls.at(-1)?.[0] as
      | { data?: Uint8Array }
      | undefined;
    expect(lastDocArg?.data).toBeInstanceOf(Uint8Array);
    expect(Array.from(lastDocArg?.data ?? [])).toEqual([
      0x25, 0x50, 0x44, 0x46, 0x2d, 0x32,
    ]);

    // Manual "Atualizar" also refetches detail and busts the PDF URL even when updated_at is unchanged
    apiMock.getJobDetail.mockResolvedValueOnce(regeneratedDetail);
    fireEvent.click(screen.getByRole("button", { name: /Atualizar/i }));

    await waitFor(() => {
      expect(screen.getByTestId("pdf-viewer").getAttribute("data-pdf-url")).toBe(
        "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T01%3A45%3A00Z-1",
      );
    });
  });

  it("reloads PdfViewer in HitlReviewPage when refreshSignal updates job detail", async () => {
    const regeneratedDetail: JobDetail = {
      ...mockHitlJobDetail,
      updated_at: "2026-12-12T02:15:00Z",
    };

    const { rerender } = render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("1 página")).toBeTruthy();
    });
    expect(screen.getByTestId("pdf-viewer").getAttribute("data-pdf-url")).toBe(
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T00%3A30%3A00Z",
    );

    apiMock.getJobDetail.mockResolvedValueOnce(regeneratedDetail);
    rerender(
      <HitlReviewPage
        refreshSignal={1}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    const expectedUrl =
      "http://127.0.0.1:8788/api/jobs/job-hitl-1/pdf?v=2026-12-12T02%3A15%3A00Z";
    await waitFor(() => {
      expect(screen.getByTestId("pdf-viewer").getAttribute("data-pdf-url")).toBe(
        expectedUrl,
      );
      expect(fetchSpy).toHaveBeenCalledWith(
        expectedUrl,
        expect.objectContaining({ cache: "no-store" }),
      );
    });
  });
});
