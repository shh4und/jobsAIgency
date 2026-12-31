import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SettingsPage } from "../pages/SettingsPage";
import type { AccountsStatus, PublicSettings, ServicesHealth } from "../lib/types";

const apiMock = vi.hoisted(() => ({
  getAccountsStatus: vi.fn(),
  getServicesStatus: vi.fn(),
  getSettings: vi.fn(),
  patchSettings: vi.fn(),
  launchBrowser: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    status: number;
    details?: unknown;
    constructor(message: string, status = 400, details?: unknown) {
      super(message);
      this.status = status;
      this.details = details;
    }
  },
}));

const cliOnlyAccounts: AccountsStatus = {
  openrouter: {
    configured: false,
    base_url: "https://openrouter.ai/api/v1",
    triage_model: "deepseek/deepseek-v4.1-flash-1214",
    browser_model: "mistralai/mistral-5-flash",
    jev_enabled: false,
  },
  llm_providers: {
    mode: "cli_only",
    global_provider: "agy_cli",
    has_openrouter_key: false,
    cli_only_no_openrouter_key: true,
    installed_count: 2,
    cli_triage_concurrency: 2,
    cli_llm_concurrency: 2,
    providers: {
      agy_cli: {
        provider: "agy_cli",
        cli_name: "agy",
        label: "Antigravity CLI (agy)",
        available: true,
        binary_path: "/home/user/.local/bin/agy",
        configured_model: null,
        cost_usd: 0,
      },
      claude_cli: {
        provider: "claude_cli",
        cli_name: "claude",
        label: "Claude Code CLI (claude)",
        available: true,
        binary_path: "/usr/local/bin/claude",
        configured_model: "haiku",
        cost_usd: 0,
      },
      codex_cli: {
        provider: "codex_cli",
        cli_name: "codex",
        label: "Codex CLI (codex)",
        available: false,
        binary_path: null,
        configured_model: null,
        cost_usd: 0,
      },
      opencode_cli: {
        provider: "opencode_cli",
        cli_name: "opencode",
        label: "OpenCode CLI (opencode)",
        available: false,
        binary_path: null,
        configured_model: null,
        cost_usd: 0,
      },
    },
    stages: {
      triage: {
        provider: "claude_cli",
        model: "haiku",
        is_cli: true,
        ready: true,
      },
      "build-cv": {
        provider: "agy_cli",
        model: "agy:default",
        is_cli: true,
        ready: true,
      },
      apply: {
        provider: "agy_cli",
        model: "agy:default",
        is_cli: true,
        ready: true,
      },
    },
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

const baseSettings: PublicSettings = {
  has_openrouter_key: false,
  openrouter_api_key_masked: "",
  OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
  LLM_PROVIDER: "openrouter",
  TRIAGE_PROVIDER: "",
  TAILORING_PROVIDER: "",
  MASTER_CV_PROVIDER: "",
  ONBOARDING_PROVIDER: "",
  CAREER_KIT_PROVIDER: "",
  APPLY_PROVIDER: "",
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
  GMAIL_QUERY: "label:vagas is:unread",
  SESSION_LOGS_ENABLED: true,
};

const servicesHealth: ServicesHealth = {
  native_resume_engine: {
    url: "in-process://src.resume.engine",
    healthy: true,
    mode: "native",
    renderer: "typst_swiss_single",
    pdf_engine: "auto",
    typst_available: true,
    master_slots: ["pt", "en"],
    tailored_count: 10,
  },
};

describe("SettingsPage — Provedores CLI Locais", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.getAccountsStatus.mockResolvedValue(cliOnlyAccounts);
    apiMock.getServicesStatus.mockResolvedValue(servicesHealth);
    apiMock.getSettings.mockResolvedValue(baseSettings);
    apiMock.patchSettings.mockImplementation(async (patch) => ({
      ...baseSettings,
      ...patch,
    }));
  });

  it("exibe status dos 4 CLIs locais e modo 100% CLI na aba Contas & Serviços", async () => {
    render(<SettingsPage initialTab="accounts" />);

    await waitFor(() => {
      expect(screen.getByText("Provedores LLM via CLI Local")).toBeTruthy();
    });

    expect(screen.getByText("Modo 100% CLI ativo")).toBeTruthy();
    expect(screen.getByText("Opcional (modo CLI)")).toBeTruthy();
    expect(screen.getByText("Antigravity CLI (agy)")).toBeTruthy();
    expect(screen.getByText("Claude Code CLI (claude)")).toBeTruthy();
    expect(screen.getByText("Codex CLI (codex)")).toBeTruthy();
    expect(screen.getByText("OpenCode CLI (opencode)")).toBeTruthy();
    expect(screen.getByText(/Apply \(Navegador\)/i)).toBeTruthy();
  });

  it("permite configurar LLM_PROVIDER, APPLY_PROVIDER, CLI_TRIAGE_CONCURRENCY e binários CLI na aba Configurações (.env)", async () => {
    render(<SettingsPage initialTab="env" />);

    await waitFor(() => {
      expect(screen.getByText("Provedor LLM padrão global")).toBeTruthy();
      expect(screen.getByText("LLM_PROVIDER")).toBeTruthy();
      expect(screen.getByText("APPLY_PROVIDER")).toBeTruthy();
    });

    // Sub-seção CLIs Locais & Binários inicia recolhida por padrão
    const cliSectionToggle = screen.getByRole("button", {
      name: /CLIs Locais & Binários/i,
    });
    expect(cliSectionToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(cliSectionToggle);
    expect(cliSectionToggle.getAttribute("aria-expanded")).toBe("true");

    const concurrencyInput = screen.getByLabelText(/CLI_TRIAGE_CONCURRENCY/i);
    fireEvent.change(concurrencyInput, { target: { value: "1" } });

    const agyBinInput = screen.getByLabelText(/AGY_CLI_BIN/i);
    fireEvent.change(agyBinInput, {
      target: { value: "/opt/bin/agy" },
    });

    const saveBtn = screen.getByRole("button", { name: /Salvar no \.env/i });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(apiMock.patchSettings).toHaveBeenCalledWith({
        CLI_TRIAGE_CONCURRENCY: 1,
        AGY_CLI_BIN: "/opt/bin/agy",
      });
    });
  });
});
