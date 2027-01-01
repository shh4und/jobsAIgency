import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastStack } from "../components/ToastStack";
import { TopBar } from "../components/TopBar";
import {
  resetNotificationsStoreForTests,
  useNotifications,
} from "../lib/notifications";
import type {
  JobRecord,
  PipelineStatusResponse,
  PublicSettings,
  SummaryResponse,
} from "../lib/types";

const apiMock = vi.hoisted(() => ({
  baseUrl: "http://127.0.0.1:8788",
  listJobs: vi.fn(),
  listSessions: vi.fn(),
  getSettings: vi.fn(),
}));

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, ...apiMock },
  };
});

import { DashboardPage } from "../pages/DashboardPage";

const summaryFixture: SummaryResponse = {
  counts: {
    NEW: 2,
    JD_FETCHED: 2,
    TRIAGED_IN: 3,
    CV_READY: 1,
    APPLIED: 4,
    HITL_PENDING: 2,
    TRIAGED_OUT: 4,
    EXPIRED: 1,
    ERROR: 1,
  },
  total_jobs: 20,
  applied_today: 4,
  avg_match_score: 86.4,
  avg_ats_score: 91.5,
  max_daily_applications: 10,
};

const idlePipeline: PipelineStatusResponse = {
  running: false,
  active: null,
  recent: [
    {
      task_id: "task-99",
      step: "triage",
      steps: ["triage"],
      status: "completed",
      started_at: "2026-12-31T14:00:00Z",
      finished_at: "2026-12-31T14:01:30Z",
      session_id: "sess-20261231-140000",
      params: { max_jobs: 15, concurrency: 4 },
      report: {
        jobs_evaluated: 12,
        jobs_approved: 7,
        jobs_rejected: 5,
      },
      error: null,
    },
  ],
};

const sampleSettings: PublicSettings = {
  has_openrouter_key: true,
  openrouter_api_key_masked: "sk-or-***",
  OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
  TRIAGE_MODEL: "deepseek/deepseek-chat",
  BROWSER_AGENT_MODEL: "openai/gpt-4o-mini",
  BROWSER_AGENT_MODE: "browser_use",
  TRIAGE_CONCURRENCY: 4,
  TRIAGE_MIN_SCORE: 70,
  TRIAGE_MAX_REQUIRED_YEARS: 4,
  MAX_DAILY_APPLICATIONS: 10,
  JEV_ENABLED: false,
  JEV_MODEL: "google/gemini-2.5-flash",
  JEV_TRIAGE_MODE: "pre_filter",
  JEV_PREFILTER_MIN_SCORE: 60,
  JEV_CONCURRENCY: 3,
  JEV_BROWSER_GUARD_ENABLED: false,
  CHROMIUM_USER_DATA_DIR: "data/chromium-profile",
  CHROMIUM_EXECUTABLE_PATH: "/usr/bin/chromium",
  BROWSER_CDP_URL: "",
  HEADLESS: false,
  SCRAPER_MIN_DELAY_SECONDS: 2,
  SCRAPER_MAX_DELAY_SECONDS: 5,
  SCRAPER_NAV_TIMEOUT_MS: 30000,
  TAILORING_MODEL: "anthropic/claude-haiku-5.5",
  TAILORING_PROMPT_ID: "nudge",
  TAILORING_REASONING_MODE: "effort_none",
  PDF_ENGINE: "auto",
  GMAIL_QUERY: "label:vagas is:unread",
  SESSION_LOGS_ENABLED: true,
};

const sampleJobs: JobRecord[] = [
  {
    id: "job-hitl-101",
    canonical_url: "https://example.com/jobs/101",
    source_platform: "linkedin",
    title: "Staff Python Engineer",
    company: "Aurora AI",
    status: "HITL_PENDING",
    match_score: 94,
    ats_score: 91,
    ats_details: null,
    missing_requirements: [],
    triage_reasoning: "Excelente aderência",
    pdf_path: "data/resumes/job-hitl-101.pdf",
    has_pdf: true,
    hitl_reason: "Pergunta aberta",
    hitl_url: "https://example.com/jobs/101",
    applied_at: null,
    last_error: null,
    created_at: "2026-12-30T10:00:00Z",
    updated_at: "2026-12-30T10:15:00Z",
    raw_jd_length: 200,
  },
  {
    id: "job-cv-202",
    canonical_url: "https://example.com/jobs/202",
    source_platform: "gupy",
    title: "Backend Developer",
    company: "Nebula Tech",
    status: "CV_READY",
    match_score: 88,
    ats_score: 89,
    ats_details: null,
    missing_requirements: [],
    triage_reasoning: "Bom match",
    pdf_path: "data/resumes/job-cv-202.pdf",
    has_pdf: true,
    hitl_reason: null,
    hitl_url: null,
    applied_at: null,
    last_error: null,
    created_at: "2026-12-30T11:00:00Z",
    updated_at: "2026-12-30T11:15:00Z",
    raw_jd_length: 180,
  },
];

function DashboardWithToasts(
  props: React.ComponentProps<typeof DashboardPage>,
) {
  const { toasts } = useNotifications();
  return (
    <>
      <DashboardPage {...props} />
      <ToastStack toasts={toasts} onNavigateAction={vi.fn()} />
    </>
  );
}

describe("UX-4C — TopBar deduplication & DashboardPage redesign", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetNotificationsStoreForTests();
    apiMock.listSessions.mockResolvedValue({ items: [] });
    apiMock.getSettings.mockResolvedValue(sampleSettings);
    apiMock.listJobs.mockResolvedValue({
      items: sampleJobs,
      total: sampleJobs.length,
      limit: 40,
      offset: 0,
    });
  });

  afterEach(() => {
    cleanup();
    resetNotificationsStoreForTests();
  });

  it("removes duplicated 'Rodar Pipeline' from TopBar while preserving global active run indicator and Cancel button", () => {
    const onCancel = vi.fn();
    const onOpenSession = vi.fn();

    const { rerender } = render(
      <TopBar
        activeView="dashboard"
        pipeline={idlePipeline}
        cancellingPipeline={false}
        onCancelPipeline={onCancel}
        onOpenSession={onOpenSession}
      />,
    );

    expect(screen.getByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Rodar Pipeline/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Cancelar/i })).toBeNull();

    // When a pipeline task is actively running, TopBar shows global status + Cancel across any view
    rerender(
      <TopBar
        activeView="jobs"
        pipeline={{
          running: true,
          active: {
            task_id: "task-live",
            step: "build-cv",
            steps: ["build-cv"],
            status: "running",
            started_at: "2026-12-31T15:00:00Z",
            finished_at: null,
            session_id: "sess-live-0001",
            params: {},
            report: null,
            error: null,
          },
          recent: [],
        }}
        cancellingPipeline={false}
        onCancelPipeline={onCancel}
        onOpenSession={onOpenSession}
      />,
    );

    expect(screen.getByText("Rodando")).toBeTruthy();
    expect(screen.getByText("Build CV")).toBeTruthy();

    fireEvent.click(screen.getByTitle(/Abrir sessão sess-live-0001/i));
    expect(onOpenSession).toHaveBeenCalledWith("sess-live-0001");

    fireEvent.click(screen.getByRole("button", { name: /Cancelar/i }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("reuses SessionReportView compact in 'Última Execução' instead of raw JSON dump", () => {
    const onNavigateToSession = vi.fn();

    render(
      <DashboardPage
        summary={summaryFixture}
        pipeline={idlePipeline}
        loading={false}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={onNavigateToSession}
        onRunStep={vi.fn(async () => undefined)}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Structured metrics from SessionReportView
    expect(screen.getByText("Concluída")).toBeTruthy();
    expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    expect(screen.getByText("12")).toBeTruthy();
    expect(screen.getByText("Aprovadas")).toBeTruthy();
    expect(screen.getByText("7")).toBeTruthy();
    expect(screen.getByText("Rejeitadas")).toBeTruthy();
    expect(screen.getByText("5")).toBeTruthy();

    // Raw JSON is tucked inside discreet accordion, collapsed by default
    const rawJsonBtn = screen.getByRole("button", { name: /Ver JSON bruto/i });
    expect(rawJsonBtn.getAttribute("aria-expanded")).toBe("false");

    // Clicking "Ver sessão" opens the session in SessionsPage
    fireEvent.click(screen.getByRole("button", { name: /Ver sessão/i }));
    expect(onNavigateToSession).toHaveBeenCalledWith("sess-20261231-140000");
  });

  it("consolidates Pipeline Funnel into 2 layers with consistent % of total denominator", () => {
    const onNavigateToJobs = vi.fn();

    render(
      <DashboardPage
        summary={summaryFixture}
        pipeline={idlePipeline}
        loading={false}
        onNavigateToJobs={onNavigateToJobs}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={vi.fn(async () => undefined)}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Explicit denominator badge and removal of old 3rd "Passagem" layer
    expect(screen.getByText("% do total (20 vagas)")).toBeTruthy();
    expect(screen.queryByLabelText("Taxas de passagem do funil")).toBeNull();
    expect(screen.queryByLabelText("Distribuição do fluxo ativo")).toBeNull();

    // Layer 1: Primary linear conversion stages
    const primaryLayer = screen.getByLabelText("Fluxo principal do funil");
    expect(within(primaryLayer).getByText("Nova")).toBeTruthy();
    expect(within(primaryLayer).getByText("JD Coletada")).toBeTruthy();
    expect(within(primaryLayer).getByText("Aprovada")).toBeTruthy();
    expect(within(primaryLayer).getByText("CV Pronto")).toBeTruthy();
    expect(within(primaryLayer).getByText("Aplicada")).toBeTruthy();
    // APPLIED = 4 / 20 = 20%
    expect(
      within(primaryLayer).getByRole("button", { name: /Aplicada.*4.*20%/i }),
    ).toBeTruthy();

    // Layer 2: Deviations & Terminal states with same total denominator
    const exceptionsLayer = screen.getByLabelText(
      "Desvios e estados terminais",
    );
    // HITL = 2/20 (10%), TRIAGED_OUT = 4/20 (20%), EXPIRED = 1/20 (5%), ERROR = 1/20 (5%)
    const hitlBtn = within(exceptionsLayer).getByRole("button", {
      name: /HITL.*2.*\(10%\)/i,
    });
    expect(hitlBtn).toBeTruthy();
    expect(
      within(exceptionsLayer).getByRole("button", {
        name: /Descartada.*4.*\(20%\)/i,
      }),
    ).toBeTruthy();
    expect(
      within(exceptionsLayer).getByRole("button", {
        name: /Expirada.*1.*\(5%\)/i,
      }),
    ).toBeTruthy();
    expect(
      within(exceptionsLayer).getByRole("button", {
        name: /Erro.*1.*\(5%\)/i,
      }),
    ).toBeTruthy();

    fireEvent.click(hitlBtn);
    expect(onNavigateToJobs).toHaveBeenCalledWith("HITL_PENDING");
  });

  it("separates 'Pipeline Completo' vs 'Etapas Personalizadas', collapses advanced params with override chips, and eliminates snake_case", async () => {
    const onRunStep = vi.fn(async () => undefined);

    const { container } = render(
      <DashboardPage
        summary={summaryFixture}
        pipeline={idlePipeline}
        loading={false}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={onRunStep}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Progressive disclosure: advanced parameters collapsed by default
    const advancedBtn = screen.getByRole("button", {
      name: /Parâmetros avançados/i,
    });
    expect(advancedBtn.getAttribute("aria-expanded")).toBe("false");
    const advancedPanel = document.getElementById("dashboard-advanced-params");
    expect(advancedPanel?.className).toContain("hidden");

    // Expand advanced params, configure overrides, then collapse and check summary chips
    fireEvent.click(advancedBtn);
    expect(advancedBtn.getAttribute("aria-expanded")).toBe("true");
    expect(advancedPanel?.className).not.toContain("hidden");

    fireEvent.change(screen.getByLabelText(/Máximo de e-mails/i), {
      target: { value: "20" },
    });
    fireEvent.change(screen.getByLabelText(/Limite de vagas/i), {
      target: { value: "12" },
    });
    fireEvent.click(advancedBtn);
    expect(advancedBtn.getAttribute("aria-expanded")).toBe("false");

    // Compact summary badge + human-readable chips remain visible while collapsed
    expect(screen.getByText("2 ajustes ativos")).toBeTruthy();
    expect(screen.getByText("Máx. 20 e-mails")).toBeTruthy();
    expect(screen.getByText("Máx. 12 vagas")).toBeTruthy();

    // 1-click CTA in Pipeline Completo mode
    fireEvent.click(
      screen.getByRole("button", { name: /Rodar Pipeline Completo/i }),
    );
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith(
        expect.objectContaining({
          step: "pipeline",
          max_emails: 20,
          max_jobs: 12,
        }),
      );
    });

    // Switch to Etapas Personalizadas mode
    onRunStep.mockClear();
    fireEvent.click(
      screen.getByRole("button", { name: /Etapas Personalizadas/i }),
    );
    const stepGroup = screen.getByRole("group", {
      name: /Selecionar etapas personalizadas/i,
    });
    // All 5 Portuguese labels exist
    expect(within(stepGroup).getByRole("button", { name: /Ingestão/i })).toBeTruthy();
    expect(within(stepGroup).getByRole("button", { name: /Coleta de JD/i })).toBeTruthy();
    expect(within(stepGroup).getByRole("button", { name: /Triagem/i })).toBeTruthy();
    expect(within(stepGroup).getByRole("button", { name: /Build CV/i })).toBeTruthy();
    const applyBtn = within(stepGroup).getByRole("button", { name: /Aplicação/i });
    expect(applyBtn).toBeTruthy();

    // Select Aplicação + toggle Modo simulação
    fireEvent.click(applyBtn);
    fireEvent.click(within(stepGroup).getByRole("button", { name: /Ingestão/i }));
    fireEvent.click(advancedBtn);
    fireEvent.click(screen.getByLabelText(/Modo simulação/i));

    // Verify ZERO visible snake_case parameter names anywhere in rendered textContent
    const text = container.textContent ?? "";
    for (const forbidden of [
      "max_emails",
      "max_jobs",
      "mark_as_read",
      "dry_run",
      "auto_submit",
      "retry_hitl",
      "retry_errors",
      "job_id",
      "concurrency",
    ]) {
      expect(text).not.toContain(forbidden);
    }

    expect(screen.getByText("Simulação")).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas/i }),
    );
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith(
        expect.objectContaining({
          step: "apply",
          dry_run: true,
        }),
      );
    });

    // "Limpar ajustes" clears active override chips
    fireEvent.click(screen.getByRole("button", { name: /Limpar ajustes/i }));
    expect(screen.queryByText("Simulação")).toBeNull();
    expect(screen.getByText("Usando padrões")).toBeTruthy();
  });

  it("supports keyboard navigation (ArrowDown/ArrowUp/Enter/Escape) in the job combobox and routes trigger errors to ToastStack", async () => {
    const onRunStep = vi.fn(async () => {
      throw new Error("Serviço de aplicação ocupado no momento.");
    });

    render(
      <DashboardWithToasts
        summary={summaryFixture}
        pipeline={idlePipeline}
        loading={false}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={onRunStep}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Switch to Etapas Personalizadas -> Aplicação only -> expand advanced params
    fireEvent.click(
      screen.getByRole("button", { name: /Etapas Personalizadas/i }),
    );
    const stepGroup = screen.getByRole("group", {
      name: /Selecionar etapas personalizadas/i,
    });
    fireEvent.click(within(stepGroup).getByRole("button", { name: /Aplicação/i }));
    fireEvent.click(within(stepGroup).getByRole("button", { name: /Ingestão/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Parâmetros avançados/i }),
    );

    const combobox = screen.getByRole("combobox", {
      name: /Vaga específica \(opcional\)/i,
    });

    // Wait for jobs list fetch to settle, then navigate via keyboard
    fireEvent.focus(combobox);
    await waitFor(() => {
      expect(screen.getByText("Staff Python Engineer")).toBeTruthy();
      expect(screen.getByText("Backend Developer")).toBeTruthy();
    });

    // ArrowDown highlights first sorted option (CV_READY is preferred before HITL_PENDING for apply)
    fireEvent.keyDown(combobox, { key: "ArrowDown" });
    expect(combobox.getAttribute("aria-activedescendant")).toBe(
      "dashboard-job-option-job-cv-202",
    );

    // ArrowDown moves to second option (HITL_PENDING)
    fireEvent.keyDown(combobox, { key: "ArrowDown" });
    expect(combobox.getAttribute("aria-activedescendant")).toBe(
      "dashboard-job-option-job-hitl-101",
    );

    // ArrowUp moves back to first option
    fireEvent.keyDown(combobox, { key: "ArrowUp" });
    expect(combobox.getAttribute("aria-activedescendant")).toBe(
      "dashboard-job-option-job-cv-202",
    );

    // Escape closes the listbox
    fireEvent.keyDown(combobox, { key: "Escape" });
    expect(screen.queryByRole("listbox", { name: /Vagas existentes/i })).toBeNull();
    expect(combobox.getAttribute("aria-expanded")).toBe("false");

    // ArrowDown re-opens at index 0, ArrowDown to index 1 (HITL), Enter selects it
    fireEvent.keyDown(combobox, { key: "ArrowDown" });
    fireEvent.keyDown(combobox, { key: "ArrowDown" });
    fireEvent.keyDown(combobox, { key: "Enter" });

    expect(screen.getByText("Staff Python Engineer")).toBeTruthy();
    // Auto-enables Retentar pendências HITL for HITL_PENDING job
    expect(
      (screen.getByLabelText(/Retentar pendências HITL/i) as HTMLInputElement)
        .checked,
    ).toBe(true);

    // Triggering with failing onRunStep dispatches an error toast in ToastStack (no inline error banner)
    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas/i }),
    );

    await waitFor(() => {
      const toastRegion = screen.getByLabelText("Notificações ativas");
      expect(within(toastRegion).getByText("Falha ao disparar execução")).toBeTruthy();
      expect(
        within(toastRegion).getByText("Serviço de aplicação ocupado no momento."),
      ).toBeTruthy();
    });
  });
});
