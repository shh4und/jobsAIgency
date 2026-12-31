import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type {
  AccountsStatus,
  PublicSettings,
  ServicesHealth,
} from "../lib/types";

const apiMock = vi.hoisted(() => ({
  getSummary: vi.fn(),
  getPipelineStatus: vi.fn(),
  getSettings: vi.fn(),
  getAccountsStatus: vi.fn(),
  getServicesStatus: vi.fn(),
  getProfile: vi.fn(),
  getMasterResumes: vi.fn(),
  patchSettings: vi.fn(),
  saveProfile: vi.fn(),
}));

const wsMock = vi.hoisted(() => ({
  createEventStream: vi.fn(() => ({
    onStateChange: vi.fn(() => () => {}),
    onMessage: vi.fn(() => () => {}),
    connect: vi.fn(),
    disconnect: vi.fn(),
  })),
}));

vi.mock("../lib/api", async () => {
  const actual = await vi.importActual<typeof import("../lib/api")>("../lib/api");
  return { ...actual, api: { ...actual.api, ...apiMock } };
});

vi.mock("../lib/ws", () => wsMock);

const sampleSettings: PublicSettings = {
  has_openrouter_key: true,
  openrouter_api_key_masked: "sk-or-v1-***",
  OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
  LLM_PROVIDER: "openrouter",
  TRIAGE_PROVIDER: "",
  TAILORING_PROVIDER: "",
  MASTER_CV_PROVIDER: "",
  ONBOARDING_PROVIDER: "",
  CAREER_KIT_PROVIDER: "",
  CLI_LLM_CONCURRENCY: 2,
  CLI_TRIAGE_CONCURRENCY: 2,
  CLI_LLM_TIMEOUT_SECONDS: 180,
  AGY_CLI_BIN: "",
  CLAUDE_CLI_BIN: "",
  CODEX_CLI_BIN: "",
  OPENCODE_CLI_BIN: "",
  AGY_CLI_MODEL: "",
  CLAUDE_CLI_MODEL: "",
  CODEX_CLI_MODEL: "",
  OPENCODE_CLI_MODEL: "",
  TRIAGE_MODEL: "deepseek/deepseek-v4.1-flash-1214",
  BROWSER_AGENT_MODEL: "mistralai/mistral-5-flash",
  BROWSER_AGENT_MODE: "ultrafast",
  TRIAGE_CONCURRENCY: 4,
  TRIAGE_MIN_SCORE: 65,
  TRIAGE_MAX_REQUIRED_YEARS: 4,
  MAX_DAILY_APPLICATIONS: 15,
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
  GMAIL_QUERY: "label:vagas is:unread",
  SESSION_LOGS_ENABLED: true,
};

const sampleAccounts: AccountsStatus = {
  openrouter: {
    configured: true,
    base_url: "https://openrouter.ai/api/v1",
    triage_model: "deepseek/deepseek-v4.1-flash-1214",
    browser_model: "mistralai/mistral-5-flash",
    jev_enabled: true,
  },
  llm_providers: {
    mode: "openrouter",
    global_provider: "openrouter",
    has_openrouter_key: true,
    cli_only_no_openrouter_key: false,
    installed_count: 0,
    cli_triage_concurrency: 2,
    cli_llm_concurrency: 2,
    providers: {},
    stages: {},
  },
  gmail: {
    credentials_present: true,
    token_present: true,
    credentials_path: "credentials.json",
    token_path: "token.json",
    query: "label:vagas is:unread",
  },
  profile: {
    exists: true,
    valid: true,
    error: null,
    path: "data/perfil.json",
  },
  browser: {
    user_data_dir: "/tmp/chromium",
    user_data_exists: true,
    executable_path: "/usr/bin/chromium",
    executable_exists: true,
    cdp_url: null,
    headless: false,
  },
};

const sampleServices: ServicesHealth = {
  native_resume_engine: {
    url: "in-process://src.resume.engine",
    healthy: true,
    mode: "native",
    renderer: "typst_swiss_single",
    pdf_engine: "auto",
    typst_available: true,
    master_slots: ["pt", "en"],
    tailored_count: 0,
  },
};

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getSummary.mockResolvedValue({
    counts: {},
    total_jobs: 0,
    applied_today: 0,
    avg_match_score: null,
    avg_ats_score: null,
    pending_questions: 0,
    platforms: [],
    max_daily_applications: 15,
  });
  apiMock.getPipelineStatus.mockResolvedValue({
    running: false,
    active: null,
    recent: [],
  });
  apiMock.getSettings.mockResolvedValue(sampleSettings);
  apiMock.getAccountsStatus.mockResolvedValue(sampleAccounts);
  apiMock.getServicesStatus.mockResolvedValue(sampleServices);
  apiMock.getProfile.mockResolvedValue({
    schema_version: 2,
    target_seniority: ["Sênior"],
    personal: {
      full_name: "Ana Silva",
      preferred_name: "Ana",
      email: "ana@example.com",
      phone: "+55 11 99999-0000",
      date_of_birth: null,
      nationality: "Brasileira",
      pronouns: null,
      cpf: null,
      national_id: null,
      city: "São Paulo",
      state: "SP",
      country: "Brasil",
      zip_code: null,
    },
    links: { github: null, linkedin: null, portfolio: null, other: {} },
    tech_stack: {
      primary_role: "Backend Engineer",
      seniority: "senior",
      total_years_of_experience: 6,
      skills: [],
      certifications: [],
    },
    experience: [],
    education: [],
    projects: [],
    languages: [],
    salary: {
      currency: "BRL",
      period: "monthly",
      contract_types: ["CLT"],
      minimum: null,
      target: null,
      pj_minimum: null,
      pj_target: null,
      has_active_cnpj: null,
      has_pj_experience: null,
      negotiable: true,
      usd_minimum: null,
      usd_target: null,
      usd_period: "monthly",
      usd_brl_rate: null,
      eur_minimum: null,
      eur_target: null,
      eur_period: "monthly",
      eur_brl_rate: null,
      accept_min_offer_above: null,
      last_remuneration: null,
      last_benefits: null,
      prefer_not_disclose_last_salary: true,
      max_salary_multiplier_hitl: null,
    },
    availability: {
      current_location: "São Paulo, SP",
      work_models: ["remote"],
      hybrid_cities: [],
      onsite_cities: [],
      willing_to_relocate: false,
      willing_to_travel: false,
      require_explicit_work_model_for_remote: false,
      relocation_targets: [],
      accepted_timezones: [],
      work_authorization: [],
      notice_period_days: null,
      available_from: null,
    },
    diversity: {
      is_pcd: false,
      pcd_types: [],
      pcd_has_medical_report: null,
      biological_sex: null,
      gender_identity: null,
      sexual_orientation: null,
      race_ethnicity: null,
    },
    strict_constraints: {
      unknown_answer_policy: "leave_blank_and_flag_hitl",
      never_claim_skills: [],
      require_human_review_for: [],
      forbidden_actions: [],
      fixed_answers: {},
      rules: [],
    },
    open_questions: {},
    summary: "Engenheira backend.",
  });
  apiMock.getMasterResumes.mockResolvedValue({ slots: [] });
});

afterEach(() => {
  cleanup();
});

describe("UX-3 global navigation unsaved-changes guard", () => {
  it("prompts confirmation when leaving SettingsPage with dirty .env edits", async () => {
    render(<App />);

    // Navigate to Configurações
    fireEvent.click(screen.getByRole("button", { name: /Configurações/i }));

    // Open .env tab
    const envTab = await screen.findByRole("button", {
      name: /Configurações \(\.env\)/i,
    });
    fireEvent.click(envTab);

    // Search for MAX_DAILY_APPLICATIONS to expand its accordion and edit it
    const searchInput = await screen.findByPlaceholderText(
      /Buscar por nome/i,
    );
    fireEvent.change(searchInput, {
      target: { value: "MAX_DAILY_APPLICATIONS" },
    });

    const maxDailyInput = await screen.findByDisplayValue("15");
    fireEvent.change(maxDailyInput, { target: { value: "25" } });

    // Attempt to leave Configurações via Sidebar -> guard dialog appears
    fireEvent.click(screen.getByRole("button", { name: /Dashboard/i }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toMatch(/Descartar alterações não salvas\?/i);
    expect(dialog.textContent).toMatch(/Configurações \(\.env\)/i);

    // Cancel -> stays on SettingsPage with edited value preserved
    fireEvent.click(
      screen.getByRole("button", { name: /Continuar editando/i }),
    );
    expect(screen.queryByText(/Descartar alterações não salvas\?/i)).toBeNull();
    expect(screen.getByDisplayValue("25")).toBeTruthy();

    // Attempt to leave again and confirm -> navigates to Dashboard
    fireEvent.click(screen.getByRole("button", { name: /Dashboard/i }));
    fireEvent.click(
      await screen.findByRole("button", { name: /Descartar e sair/i }),
    );

    await waitFor(() => {
      expect(screen.queryByDisplayValue("25")).toBeNull();
    });
  });

  it("prompts confirmation when leaving ProfilePage with unsaved edits", async () => {
    render(<App />);

    // Navigate to Perfil
    fireEvent.click(screen.getByRole("button", { name: /^Perfil$/i }));

    const nameInput = await screen.findByDisplayValue("Ana Silva");
    fireEvent.change(nameInput, { target: { value: "Ana Paula Silva" } });

    // Attempt to leave Perfil via Sidebar -> guard dialog appears
    fireEvent.click(screen.getByRole("button", { name: /Dashboard/i }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toMatch(/Descartar alterações não salvas\?/i);
    expect(dialog.textContent).toMatch(/Perfil do Candidato/i);

    // Confirm discard -> leaves ProfilePage
    fireEvent.click(
      screen.getByRole("button", { name: /Descartar e sair/i }),
    );

    await waitFor(() => {
      expect(screen.queryByDisplayValue("Ana Paula Silva")).toBeNull();
    });
  });
});
