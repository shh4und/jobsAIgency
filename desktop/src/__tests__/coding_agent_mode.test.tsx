import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentPromptDialog } from "../components/AgentPromptDialog";
import { JobCareerKitPanel } from "../components/JobCareerKitPanel";
import { TopBar } from "../components/TopBar";
import {
  AGENT_PROMPT_EXAMPLES,
  buildAgentPrompt,
  hasAiPipelineStep,
} from "../lib/agentPrompts";
import { api } from "../lib/api";
import { DashboardPage } from "../pages/DashboardPage";
import { QuestionsPage } from "../pages/QuestionsPage";
import { SettingsPage } from "../pages/SettingsPage";

describe("Coding Agent mode (Etapa 2)", () => {
  const writeTextMock = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    vi.clearAllMocks();
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("builds contextualized prompts and classifies AI vs deterministic pipeline steps", () => {
    expect(hasAiPipelineStep("ingest")).toBe(false);
    expect(hasAiPipelineStep("fetch-jd")).toBe(false);
    expect(hasAiPipelineStep("triage")).toBe(true);
    expect(hasAiPipelineStep("build-cv")).toBe(true);
    expect(hasAiPipelineStep("apply")).toBe(true);
    expect(hasAiPipelineStep("pipeline")).toBe(true);
    expect(hasAiPipelineStep(undefined, ["ingest", "fetch-jd"])).toBe(false);
    expect(hasAiPipelineStep(undefined, ["ingest", "triage"])).toBe(true);

    const tailor = buildAgentPrompt({
      task: "tailor_job",
      jobId: "abc123456789",
      jobTitle: "Backend Engineer",
      company: "Acme Labs",
    });
    expect(tailor.prompt).toContain("abc123456789");
    expect(tailor.prompt).toContain("Backend Engineer — Acme Labs");
    expect(tailor.prompt).toContain("save_tailored_resume");

    const cl = buildAgentPrompt({
      task: "cover_letter",
      jobId: "job-99",
      language: "en",
      customInstructions: "Highlight FastAPI",
    });
    expect(cl.prompt).toContain("inglês (en)");
    expect(cl.prompt).toContain("Highlight FastAPI");
    expect(cl.prompt).toContain("save_cover_letter");

    const master = buildAgentPrompt({
      task: "translate_master",
      targetSlot: "en",
    });
    expect(master.prompt).toContain("slot 'pt'");
    expect(master.prompt).toContain("slot 'en'");

    expect(AGENT_PROMPT_EXAMPLES.length).toBeGreaterThanOrEqual(6);
  });

  it("renders AgentPromptDialog, copies prompt to clipboard, toggles CLI commands, and closes on Escape", async () => {
    const onClose = vi.fn();
    render(
      <AgentPromptDialog
        request={{
          task: "triage_job",
          jobId: "job-42",
          jobTitle: "Dev Python",
          company: "Beta Co",
        }}
        onClose={onClose}
      />,
    );

    expect(screen.getByText("Modo Coding Agent")).toBeTruthy();
    expect(screen.getByTestId("agent-prompt-text").textContent).toContain(
      "job-42",
    );

    fireEvent.click(screen.getByRole("button", { name: /Copiar prompt/i }));
    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledTimes(1);
      expect(screen.getByText("Copiado!")).toBeTruthy();
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Ver comandos CLI equivalentes/i }),
    );
    expect(
      screen.getByText(/\.\/scripts\/job-agent-tool get_job job_id=job-42/i),
    ).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("switches LLM_PROVIDER to agent from SettingsPage and shows MCP/CLI guide & ready prompts", async () => {
    vi.spyOn(api, "getAccountsStatus").mockResolvedValue({
      llm_provider: "openrouter",
      agent_mode: false,
      openrouter: {
        configured: false,
        base_url: "https://openrouter.ai/api/v1",
        triage_model: "deepseek/deepseek-v4.1-flash-1214",
        browser_model: "mistralai/mistral-5-flash",
        jev_enabled: true,
      },
      gmail: {
        credentials_present: true,
        token_present: true,
        credentials_path: "/tmp/credentials.json",
        token_path: "/tmp/token.json",
        query: "label:vagas",
      },
      profile: {
        exists: true,
        valid: true,
        error: null,
        path: "/tmp/perfil.json",
      },
      browser: {
        user_data_dir: "/tmp/chromium",
        user_data_exists: true,
        executable_path: "/usr/bin/chromium",
        executable_exists: true,
        cdp_url: null,
        headless: false,
      },
    });
    vi.spyOn(api, "getServicesStatus").mockResolvedValue({
      native_resume_engine: {
        url: "in-process://src.resume.engine",
        healthy: true,
        mode: "native",
        renderer: "typst_swiss_single",
        pdf_engine: "auto",
        typst_available: true,
        master_slots: ["pt"],
        tailored_count: 1,
      },
    });
    const patchSpy = vi.spyOn(api, "patchSettings").mockResolvedValue({
      has_openrouter_key: false,
      openrouter_api_key_masked: "",
      agent_mode: true,
      LLM_PROVIDER: "agent",
      OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
      TRIAGE_MODEL: "deepseek/deepseek-v4.1-flash-1214",
      BROWSER_AGENT_MODEL: "mistralai/mistral-5-flash",
      BROWSER_AGENT_MODE: "ultrafast",
      TRIAGE_CONCURRENCY: 4,
      TRIAGE_MIN_SCORE: 65,
      TRIAGE_MAX_REQUIRED_YEARS: 4,
      MAX_DAILY_APPLICATIONS: 10,
      JEV_ENABLED: true,
      JEV_MODEL: "~typesafe/jev-latest",
      JEV_TRIAGE_MODE: "pre_filter",
      JEV_PREFILTER_MIN_SCORE: 0.35,
      JEV_CONCURRENCY: 8,
      JEV_BROWSER_GUARD_ENABLED: true,
      CHROMIUM_USER_DATA_DIR: "/tmp/chromium",
      CHROMIUM_EXECUTABLE_PATH: "/usr/bin/chromium",
      BROWSER_CDP_URL: "",
      HEADLESS: false,
      SCRAPER_MIN_DELAY_SECONDS: 3,
      SCRAPER_MAX_DELAY_SECONDS: 8,
      SCRAPER_NAV_TIMEOUT_MS: 45000,
      TAILORING_MODEL: "anthropic/claude-haiku-5.5",
      TAILORING_PROMPT_ID: "nudge",
      TAILORING_REASONING_MODE: "effort_none",
      PDF_ENGINE: "auto",
      GMAIL_QUERY: "label:vagas",
      SESSION_LOGS_ENABLED: true,
    });
    const onAgentModeChange = vi.fn();

    render(<SettingsPage onAgentModeChange={onAgentModeChange} />);

    await waitFor(() => {
      expect(screen.getByTestId("coding-agent-mode-card")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Coding Agent$/i }));

    await waitFor(() => {
      expect(patchSpy).toHaveBeenCalledWith({ LLM_PROVIDER: "agent" });
      expect(onAgentModeChange).toHaveBeenCalledWith(true);
    });

    expect(
      screen.getByText(/Exemplos de prompts prontos para copiar e colar/i),
    ).toBeTruthy();
    expect(screen.getByText("Opcional (Modo Agente)")).toBeTruthy();
  });

  it("delegates Career Kit generation to AgentPromptDialog when agentMode is active", async () => {
    vi.spyOn(api, "getJobCareerKit").mockResolvedValue({
      job_id: "job-77",
      has_tailored_resume: true,
      tailored_resume_id: "tr-77",
      language: "pt",
      has_raw_jd: true,
      cover_letter: null,
      cover_letter_word_count: 0,
      cover_letter_model: null,
      cover_letter_updated_at: null,
      interview_prep: null,
      interview_prep_model: null,
      interview_prep_updated_at: null,
      job_title: "Engenheiro Backend",
      company: "Gamma",
      default_cover_letter_model: "anthropic/claude-haiku-5.5",
      recommended_cover_letter_models: [],
      default_interview_prep_model: "anthropic/claude-haiku-5.5",
      recommended_interview_prep_models: [],
    });
    const genClSpy = vi.spyOn(api, "generateJobCoverLetter");
    const onOpenAgentPrompt = vi.fn();

    render(
      <JobCareerKitPanel
        jobId="job-77"
        jobTitle="Engenheiro Backend"
        company="Gamma"
        mode="cover_letter"
        agentMode
        onOpenAgentPrompt={onOpenAgentPrompt}
      />,
    );

    const genBtn = await screen.findByRole("button", { name: /Gerar Carta/i });
    fireEvent.click(genBtn);

    expect(genClSpy).not.toHaveBeenCalled();
    expect(onOpenAgentPrompt).toHaveBeenCalledWith(
      expect.objectContaining({
        task: "cover_letter",
        jobId: "job-77",
        jobTitle: "Engenheiro Backend",
        company: "Gamma",
      }),
    );
  });

  it("shows Coding Agent badge in TopBar, banner in Dashboard, and prompt button in QuestionsPage", async () => {
    const onOpenAgentSettings = vi.fn();
    render(
      <TopBar
        activeView="dashboard"
        pipeline={null}
        cancellingPipeline={false}
        agentMode
        onCancelPipeline={vi.fn()}
        onOpenAgentSettings={onOpenAgentSettings}
      />,
    );
    const pill = screen.getByTestId("topbar-agent-mode-pill");
    fireEvent.click(pill);
    expect(onOpenAgentSettings).toHaveBeenCalledTimes(1);

    vi.spyOn(api, "getSettings").mockResolvedValue({
      has_openrouter_key: false,
      openrouter_api_key_masked: "",
      agent_mode: true,
      LLM_PROVIDER: "agent",
      OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
      TRIAGE_MODEL: "m",
      BROWSER_AGENT_MODEL: "m",
      BROWSER_AGENT_MODE: "ultrafast",
      TRIAGE_CONCURRENCY: 4,
      TRIAGE_MIN_SCORE: 65,
      TRIAGE_MAX_REQUIRED_YEARS: 4,
      MAX_DAILY_APPLICATIONS: 10,
      JEV_ENABLED: true,
      JEV_MODEL: "m",
      JEV_TRIAGE_MODE: "pre_filter",
      JEV_PREFILTER_MIN_SCORE: 0.35,
      JEV_CONCURRENCY: 8,
      JEV_BROWSER_GUARD_ENABLED: true,
      CHROMIUM_USER_DATA_DIR: "/tmp/c",
      CHROMIUM_EXECUTABLE_PATH: "",
      BROWSER_CDP_URL: "",
      HEADLESS: false,
      SCRAPER_MIN_DELAY_SECONDS: 3,
      SCRAPER_MAX_DELAY_SECONDS: 8,
      SCRAPER_NAV_TIMEOUT_MS: 45000,
      TAILORING_MODEL: "m",
      TAILORING_PROMPT_ID: "nudge",
      TAILORING_REASONING_MODE: "effort_none",
      PDF_ENGINE: "auto",
      GMAIL_QUERY: "label:vagas",
      SESSION_LOGS_ENABLED: true,
    });
    vi.spyOn(api, "listJobs").mockResolvedValue({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    render(
      <DashboardPage
        summary={null}
        pipeline={null}
        loading={false}
        agentMode
        onOpenAgentSettings={onOpenAgentSettings}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={vi.fn()}
        onCancelPipeline={vi.fn()}
        onRefresh={vi.fn()}
      />,
    );
    expect(
      screen.getByTestId("dashboard-agent-mode-banner"),
    ).toBeTruthy();

    vi.spyOn(api, "listQuestions").mockResolvedValue({
      items: [
        {
          id: "q1",
          normalized_question: "pretensao salarial",
          question_text: "Qual sua pretensão salarial?",
          answer: null,
          category: "salary",
          language: "pt",
          status: "PENDING",
          times_seen: 2,
          last_job_id: null,
          last_company: "Acme",
          first_seen_at: "2026-12-31T12:00:00Z",
          last_seen_at: "2026-12-31T12:00:00Z",
          answered_at: null,
          updated_at: "2026-12-31T12:00:00Z",
        },
      ],
      total: 1,
      limit: 150,
      offset: 0,
      counts: { PENDING: 1, ANSWERED: 0, IGNORED: 0 },
    });
    const onOpenAgentPrompt = vi.fn();
    render(
      <QuestionsPage
        refreshSignal={0}
        agentMode
        onOpenAgentPrompt={onOpenAgentPrompt}
        onSummaryChanged={vi.fn()}
      />,
    );
    await screen.findAllByText("Qual sua pretensão salarial?");
    const qaPromptBtn = screen.getByRole("button", {
      name: /Prompt p\/ Agente/i,
    });
    fireEvent.click(qaPromptBtn);
    expect(onOpenAgentPrompt).toHaveBeenCalledWith(
      expect.objectContaining({
        task: "answer_questions",
        pendingCount: 1,
      }),
    );
  });
});
