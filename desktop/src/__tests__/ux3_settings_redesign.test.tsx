import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  resetNotificationsStoreForTests,
  useNotifications,
} from "../lib/notifications";
import type {
  AccountsStatus,
  PublicSettings,
  ServicesHealth,
} from "../lib/types";
import { SettingsPage } from "../pages/SettingsPage";

const { apiMock, MockApiError } = vi.hoisted(() => {
  class MockApiError extends Error {
    status: number;
    details?: unknown;
    constructor(message: string, status = 400, details?: unknown) {
      super(message);
      this.status = status;
      this.details = details;
    }
  }
  return {
    MockApiError,
    apiMock: {
      getAccountsStatus: vi.fn(),
      getServicesStatus: vi.fn(),
      getSettings: vi.fn(),
      patchSettings: vi.fn(),
      launchBrowser: vi.fn(),
    },
  };
});

vi.mock("@/lib/api", () => ({
  api: apiMock,
  ApiError: MockApiError,
}));

const problemAccounts: AccountsStatus = {
  openrouter: {
    configured: false,
    base_url: "https://openrouter.ai/api/v1",
    triage_model: "deepseek/deepseek-v4.1-flash-1214",
    browser_model: "mistralai/mistral-5-flash",
    jev_enabled: true,
  },
  llm_providers: {
    mode: "hybrid",
    global_provider: "openrouter",
    has_openrouter_key: false,
    cli_only_no_openrouter_key: false,
    installed_count: 1,
    cli_triage_concurrency: 2,
    cli_llm_concurrency: 2,
    providers: {
      agy_cli: {
        provider: "agy_cli",
        cli_name: "agy",
        label: "Antigravity CLI (agy)",
        available: true,
        binary_path: "/usr/local/bin/agy",
        configured_model: null,
        cost_usd: 0,
      },
      claude_cli: {
        provider: "claude_cli",
        cli_name: "claude",
        label: "Claude Code CLI (claude)",
        available: false,
        binary_path: null,
        configured_model: null,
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
        provider: "openrouter",
        model: "deepseek/deepseek-v4.1-flash-1214",
        is_cli: false,
        ready: false,
      },
    },
  },
  gmail: {
    credentials_present: true,
    token_present: false,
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
    executable_path: "/missing/chromium",
    executable_exists: false,
    cdp_url: null,
    headless: true,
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

function ToastObserver() {
  const { toasts } = useNotifications();
  return (
    <div data-testid="toast-observer">
      {toasts.map((t) => (
        <div key={t.id} data-kind={t.kind}>
          <span>{t.title}</span>
          {t.body && <span>{t.body}</span>}
        </div>
      ))}
    </div>
  );
}

describe("UX-3B: SettingsPage Redesign", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    resetNotificationsStoreForTests();
    apiMock.getAccountsStatus.mockResolvedValue(problemAccounts);
    apiMock.getServicesStatus.mockResolvedValue(servicesHealth);
    apiMock.getSettings.mockResolvedValue(baseSettings);
    apiMock.patchSettings.mockImplementation(async (patch) => ({
      ...baseSettings,
      ...patch,
    }));
    apiMock.launchBrowser.mockResolvedValue({
      launched: true,
      pid: 1234,
      url: "https://www.linkedin.com/login",
    });
  });

  afterEach(() => {
    cleanup();
    resetNotificationsStoreForTests();
  });

  it("applies lazy-load per tab: only fetches endpoints for the active tab on first visit", async () => {
    render(<SettingsPage initialTab="appearance" />);

    expect(apiMock.getAccountsStatus).not.toHaveBeenCalled();
    expect(apiMock.getServicesStatus).not.toHaveBeenCalled();
    expect(apiMock.getSettings).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Notificações/i }));
    expect(apiMock.getAccountsStatus).not.toHaveBeenCalled();
    expect(apiMock.getSettings).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Contas & Serviços/i }));
    await waitFor(() => {
      expect(apiMock.getAccountsStatus).toHaveBeenCalledTimes(1);
      expect(apiMock.getServicesStatus).toHaveBeenCalledTimes(1);
    });
    expect(apiMock.getSettings).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: /Configurações \(\.env\)/i }),
    );
    await waitFor(() => {
      expect(apiMock.getSettings).toHaveBeenCalledTimes(1);
    });

    // Revisiting tabs must not trigger redundant fetches
    fireEvent.click(screen.getByRole("button", { name: /Contas & Serviços/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Configurações \(\.env\)/i }),
    );
    expect(apiMock.getAccountsStatus).toHaveBeenCalledTimes(1);
    expect(apiMock.getSettings).toHaveBeenCalledTimes(1);
  });

  it("organizes .env into collapsible accordions, removes internal roadmap copy, and supports Expand/Collapse all", async () => {
    const { container } = render(<SettingsPage initialTab="env" />);

    await waitFor(() => {
      expect(
        screen.getByText("Configurações de Ambiente (.env)"),
      ).toBeTruthy();
    });

    // Never duplicates H1 from TopBar and never leaks internal roadmap text
    expect(container.querySelector("h1")).toBeNull();
    expect(screen.queryByText(/FUT-5A/i)).toBeNull();
    expect(screen.queryByText(/Fase 4/i)).toBeNull();

    const llmBtn = screen.getByRole("button", {
      name: /Modelos & Provedores LLM/i,
    });
    const triageBtn = screen.getByRole("button", {
      name: /Limites, Triagem & Pipeline/i,
    });
    const cliBtn = screen.getByRole("button", {
      name: /CLIs Locais & Binários/i,
    });
    const browserBtn = screen.getByRole("button", {
      name: /Navegador & Automação Apply/i,
    });
    const gmailBtn = screen.getByRole("button", {
      name: /Gmail & Ingestão/i,
    });
    const systemBtn = screen.getByRole("button", {
      name: /Caminhos, PDF & Sistema/i,
    });

    expect(llmBtn.getAttribute("aria-expanded")).toBe("true");
    expect(triageBtn.getAttribute("aria-expanded")).toBe("true");
    expect(cliBtn.getAttribute("aria-expanded")).toBe("false");
    expect(browserBtn.getAttribute("aria-expanded")).toBe("false");
    expect(gmailBtn.getAttribute("aria-expanded")).toBe("false");
    expect(systemBtn.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: "Expandir tudo" }));
    expect(cliBtn.getAttribute("aria-expanded")).toBe("true");
    expect(browserBtn.getAttribute("aria-expanded")).toBe("true");
    expect(gmailBtn.getAttribute("aria-expanded")).toBe("true");
    expect(systemBtn.getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Recolher tudo" }));
    expect(llmBtn.getAttribute("aria-expanded")).toBe("false");
    expect(triageBtn.getAttribute("aria-expanded")).toBe("false");
  });

  it("filters .env fields by Portuguese label, ENV_VAR name, and description, auto-expanding matches with empty state", async () => {
    render(<SettingsPage initialTab="env" />);

    await waitFor(() => {
      expect(
        screen.getByLabelText("Buscar configuração no .env"),
      ).toBeTruthy();
    });

    const searchInput = screen.getByLabelText("Buscar configuração no .env");

    // Search by ENV_VAR inside a collapsed section
    fireEvent.change(searchInput, { target: { value: "OPENCODE_CLI_BIN" } });
    expect(screen.getByLabelText(/OPENCODE_CLI_BIN/i)).toBeTruthy();
    expect(screen.getByText(/1 campo encontrado/i)).toBeTruthy();

    // Search by Portuguese label / accent-insensitive description
    fireEvent.change(searchInput, { target: { value: "caixa de entrada" } });
    expect(screen.getByLabelText(/GMAIL_QUERY/i)).toBeTruthy();

    // Empty state + clear search button
    fireEvent.change(searchInput, {
      target: { value: "variavel_inexistente_xyz" },
    });
    expect(screen.getByText(/Nenhuma configuração encontrada/i)).toBeTruthy();
    const clearButtons = screen.getAllByRole("button", {
      name: /Limpar busca/i,
    });
    fireEvent.click(clearButtons[clearButtons.length - 1]);
    expect((searchInput as HTMLInputElement).value).toBe("");
    expect(screen.getByText("Modelos & Provedores LLM")).toBeTruthy();
  });

  it("exposes all 4 *_CLI_BIN fields and HEADLESS switch and includes them in PATCH payload", async () => {
    render(<SettingsPage initialTab="env" />);

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /CLIs Locais & Binários/i }),
      ).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Expandir tudo" }));

    fireEvent.change(screen.getByLabelText(/AGY_CLI_BIN/i), {
      target: { value: "/bin/agy" },
    });
    fireEvent.change(screen.getByLabelText(/CLAUDE_CLI_BIN/i), {
      target: { value: "/bin/claude" },
    });
    fireEvent.change(screen.getByLabelText(/CODEX_CLI_BIN/i), {
      target: { value: "/bin/codex" },
    });
    fireEvent.change(screen.getByLabelText(/OPENCODE_CLI_BIN/i), {
      target: { value: "/bin/opencode" },
    });

    const headlessSwitch = screen.getByRole("switch", {
      name: /HEADLESS/i,
    });
    expect(headlessSwitch.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(headlessSwitch);
    expect(headlessSwitch.getAttribute("aria-checked")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: /Salvar no \.env/i }));

    await waitFor(() => {
      expect(apiMock.patchSettings).toHaveBeenCalledWith({
        AGY_CLI_BIN: "/bin/agy",
        CLAUDE_CLI_BIN: "/bin/claude",
        CODEX_CLI_BIN: "/bin/codex",
        OPENCODE_CLI_BIN: "/bin/opencode",
        HEADLESS: true,
      });
    });
  });

  it("notifies onDirtyChange, preserves .env draft across internal tab switches, and confirms Discard/Reload", async () => {
    const onDirtyChange = vi.fn();
    const { unmount } = render(
      <>
        <SettingsPage initialTab="env" onDirtyChange={onDirtyChange} />
        <ToastObserver />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/TRIAGE_MODEL/i)).toBeTruthy();
    });
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    // Edit a field -> dirty becomes true & badge appears on .env tab
    fireEvent.change(screen.getByLabelText(/TRIAGE_MODEL/i), {
      target: { value: "openai/gpt-5-mini" },
    });
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    expect(screen.getByTestId("env-dirty-badge")).toBeTruthy();

    // Switch to another tab and back -> draft is preserved without refetching
    fireEvent.click(screen.getByRole("button", { name: /Aparência/i }));
    expect(screen.getByTestId("env-dirty-badge")).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: /Configurações \(\.env\)/i }),
    );
    expect(
      (screen.getByLabelText(/TRIAGE_MODEL/i) as HTMLInputElement).value,
    ).toBe("openai/gpt-5-mini");
    expect(apiMock.getSettings).toHaveBeenCalledTimes(1);

    // Reload asks for confirmation when dirty
    fireEvent.click(screen.getByRole("button", { name: /^Recarregar$/i }));
    expect(
      screen.getByRole("alertdialog", { name: /Confirmar recarga/i }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(
      (screen.getByLabelText(/TRIAGE_MODEL/i) as HTMLInputElement).value,
    ).toBe("openai/gpt-5-mini");

    // Discard asks for confirmation -> confirming restores value and emits toast
    fireEvent.click(screen.getByRole("button", { name: /^Descartar$/i }));
    expect(
      screen.getByRole("alertdialog", { name: /Confirmar descarte/i }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirmar descarte" }));
    expect(
      (screen.getByLabelText(/TRIAGE_MODEL/i) as HTMLInputElement).value,
    ).toBe("deepseek/deepseek-v4.1-flash-1214");
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    expect(screen.getByText("Alterações descartadas")).toBeTruthy();

    // Make dirty again and verify unmount resets onDirtyChange(false)
    fireEvent.change(screen.getByLabelText(/TRIAGE_MODEL/i), {
      target: { value: "anthropic/claude-sonnet" },
    });
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    unmount();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });

  it("emits ToastStack on save, shows Pydantic 422 error summary in sticky footer, and scrolls to errored field", async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;

    apiMock.patchSettings.mockRejectedValueOnce(
      new MockApiError("Erro de validação", 422, [
        {
          loc: ["body", "CLAUDE_CLI_BIN"],
          msg: "Executável não encontrado",
          type: "value_error",
        },
      ]),
    );

    render(
      <>
        <SettingsPage initialTab="env" />
        <ToastObserver />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByLabelText(/TRIAGE_MODEL/i)).toBeTruthy();
    });

    fireEvent.change(screen.getByLabelText(/TRIAGE_MODEL/i), {
      target: { value: "new/model" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Salvar no \.env/i }));

    await waitFor(() => {
      expect(screen.getByTestId("env-sticky-error-summary")).toBeTruthy();
      expect(screen.getByText("Executável não encontrado")).toBeTruthy();
      expect(
        screen.getByText("Falha ao salvar configurações (.env)"),
      ).toBeTruthy();
    });

    // Collapsed section containing CLAUDE_CLI_BIN must have been auto-expanded and scrolled
    const cliSectionBtn = screen.getByRole("button", {
      name: /CLIs Locais & Binários/i,
    });
    expect(cliSectionBtn.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => {
      expect(scrollSpy).toHaveBeenCalled();
    });

    // Now succeed on retry -> emits success toast
    apiMock.patchSettings.mockResolvedValueOnce({
      ...baseSettings,
      TRIAGE_MODEL: "new/model",
    });
    fireEvent.click(screen.getByRole("button", { name: /Salvar no \.env/i }));
    await waitFor(() => {
      expect(screen.getByText("Configurações salvas no .env")).toBeTruthy();
    });
  });

  it("connects diagnostic CTAs in Contas & Serviços directly to the matching .env field and avoids duplicate launchFeedback", async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
    const onLaunchBrowser = vi.fn(async () => undefined);

    render(
      <>
        <SettingsPage
          initialTab="accounts"
          onLaunchBrowser={onLaunchBrowser}
        />
        <ToastObserver />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByText("OpenRouter & Modelos")).toBeTruthy();
    });

    // Launching Chromium delegates to onLaunchBrowser without rendering inline launchFeedback or extra toast
    fireEvent.click(screen.getByRole("button", { name: /LinkedIn/i }));
    await waitFor(() => {
      expect(onLaunchBrowser).toHaveBeenCalledWith(
        "https://www.linkedin.com/login",
      );
    });
    expect(screen.queryByText(/Chromium persistente aberto em/i)).toBeNull();
    expect(screen.getByTestId("toast-observer").textContent).toBe("");

    // CTA on Chromium card jumps directly to CHROMIUM_EXECUTABLE_PATH and expands Navegador & Automação Apply
    fireEvent.click(
      screen.getByRole("button", { name: /Configurar executável no \.env/i }),
    );
    await waitFor(() => {
      expect(screen.getByLabelText(/CHROMIUM_EXECUTABLE_PATH/i)).toBeTruthy();
    });
    expect(
      screen
        .getByRole("button", { name: /Navegador & Automação Apply/i })
        .getAttribute("aria-expanded"),
    ).toBe("true");
    await waitFor(() => {
      expect(scrollSpy).toHaveBeenCalled();
    });

    // Back to Accounts -> CTA on Gmail card jumps to GMAIL_QUERY
    fireEvent.click(screen.getByRole("button", { name: /Contas & Serviços/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Configurar Gmail no \.env/i }),
    );
    await waitFor(() => {
      expect(screen.getByLabelText(/GMAIL_QUERY/i)).toBeTruthy();
    });
    expect(
      screen
        .getByRole("button", { name: /Gmail & Ingestão/i })
        .getAttribute("aria-expanded"),
    ).toBe("true");

    // Back to Accounts -> CTA on OpenRouter card jumps to OPENROUTER_API_KEY
    fireEvent.click(screen.getByRole("button", { name: /Contas & Serviços/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Configurar chave no \.env/i }),
    );
    await waitFor(() => {
      expect(screen.getByLabelText(/OPENROUTER_API_KEY/i)).toBeTruthy();
    });
  });
});
