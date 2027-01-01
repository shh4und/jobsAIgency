import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AccountsStatus,
  CandidateProfile,
  JobDetail,
  JobRecord,
  PipelineStatusResponse,
  PublicSettings,
  ServicesHealth,
  SummaryResponse,
} from "../lib/types";

const apiMock = vi.hoisted(() => ({
  baseUrl: "http://127.0.0.1:8788",
  listJobs: vi.fn(),
  getJobDetail: vi.fn(),
  updateJobStatus: vi.fn(),
  updateJobDetails: vi.fn(),
  listSessions: vi.fn(),
  getProfile: vi.fn(),
  saveProfile: vi.fn(),
  getSettings: vi.fn(),
  patchSettings: vi.fn(),
  getAccountsStatus: vi.fn(),
  getServicesStatus: vi.fn(),
  startService: vi.fn(),
  stopService: vi.fn(),
  restartService: vi.fn(),
  reexportJobPdf: vi.fn(),
  launchBrowser: vi.fn(),
  getJobPdfUrl: vi.fn(
    (jobId: string) => `http://127.0.0.1:8788/api/jobs/${jobId}/pdf`,
  ),
}));

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: apiMock,
    getJobPdfUrl: apiMock.getJobPdfUrl,
  };
});

vi.mock("../lib/tauri", () => ({
  isTauri: () => false,
  revealInFileManager: vi.fn(async () => undefined),
}));

import { DashboardPage } from "../pages/DashboardPage";
import { JobsPage } from "../pages/JobsPage";
import { ProfilePage } from "../pages/ProfilePage";

const baseSummary: SummaryResponse = {
  counts: {
    NEW: 2,
    EXPIRED: 0,
    JD_FETCHED: 3,
    TRIAGED_IN: 2,
    TRIAGED_OUT: 1,
    CV_READY: 1,
    HITL_PENDING: 0,
    APPLIED: 4,
    ERROR: 0,
  },
  total_jobs: 13,
  applied_today: 2,
  avg_match_score: 82,
  avg_ats_score: 89,
  max_daily_applications: 10,
};

const basePipeline: PipelineStatusResponse = {
  running: false,
  active: null,
  recent: [],
};

const legacyProfileWithoutDiversity: CandidateProfile = {
  schema_version: 2,
  target_seniority: ["Pleno"],
  personal: {
    full_name: "Carla Mendes",
    preferred_name: "Carla",
    email: "carla@example.com",
    phone: "+5511988887777",
    date_of_birth: null,
    nationality: "Brasileira",
    pronouns: "ela/dela",
    city: "Recife",
    state: "PE",
    country: "Brasil",
    zip_code: "50000-000",
  },
  links: {
    github: "https://github.com/carla",
    linkedin: null,
    portfolio: null,
    other: {},
  },
  tech_stack: {
    primary_role: "Full-Stack Engineer",
    seniority: "mid",
    total_years_of_experience: 4,
    skills: [],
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
    minimum: 8000,
    target: 10000,
    negotiable: true,
  },
  location: {
    current_location: "Recife, PE",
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
  summary: "Engenheira Full-Stack.",
  strict_constraints: {
    unknown_answer_policy: "leave_blank_and_flag_hitl",
    never_claim_skills: [],
    require_human_review_for: [],
    forbidden_actions: [],
    fixed_answers: {},
    rules: [],
  },
};

const mockAccounts: AccountsStatus = {
  openrouter: {
    configured: true,
    base_url: "https://openrouter.ai/api/v1",
    triage_model: "deepseek/deepseek-chat",
    browser_model: "openai/gpt-4o-mini",
    jev_enabled: false,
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
    user_data_dir: "data/chromium-profile",
    user_data_exists: true,
    executable_path: "/usr/bin/chromium",
    executable_exists: true,
    cdp_url: null,
    headless: false,
  },
};

const mockServices: ServicesHealth = {
  native_resume_engine: {
    url: "in-process://src.resume.engine",
    healthy: true,
    mode: "native",
    renderer: "playwright_swiss_single",
    master_slots: ["pt", "en"],
    tailored_count: 5,
  },
};

const mockSettings: PublicSettings = {
  has_openrouter_key: true,
  openrouter_api_key_masked: "sk-or-***1111",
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

describe("Wave 2 UI: Dashboard step-selection, Profile diversity, Jobs dates & duplicates", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.listSessions.mockResolvedValue({ items: [] });
    apiMock.getAccountsStatus.mockResolvedValue(mockAccounts);
    apiMock.getServicesStatus.mockResolvedValue(mockServices);
    apiMock.getSettings.mockResolvedValue(mockSettings);
    apiMock.getProfile.mockResolvedValue(legacyProfileWithoutDiversity);
    apiMock.saveProfile.mockImplementation(async (p: CandidateProfile) => p);
  });

  afterEach(() => {
    cleanup();
  });

  it("DashboardPage supports single-step, multi-step sequences with merged params, and existing job_id selection", async () => {
    const onRunStep = vi.fn(async () => undefined);
    const existingJobs: JobRecord[] = [
      {
        id: "job-hitl-42",
        canonical_url: "https://example.com/jobs/42",
        source_platform: "linkedin",
        title: "Senior Python Engineer",
        company: "Acme Labs",
        status: "HITL_PENDING",
        match_score: 91,
        ats_score: 88,
        ats_details: null,
        missing_requirements: [],
        triage_reasoning: "Bom match",
        pdf_path: "data/resumes/job-hitl-42.pdf",
        has_pdf: true,
        hitl_reason: "Revisar formulário",
        hitl_url: "https://example.com/jobs/42",
        applied_at: null,
        posted_at: null,
        posted_at_source: null,
        expires_at: null,
        possible_duplicate_of: null,
        last_error: null,
        created_at: "2026-12-12T10:00:00Z",
        updated_at: "2026-12-12T10:05:00Z",
        raw_jd_length: 120,
      },
      {
        id: "job-new-7",
        canonical_url: "https://example.com/jobs/7",
        source_platform: "gupy",
        title: "Backend Developer",
        company: "Beta Corp",
        status: "NEW",
        match_score: null,
        ats_score: null,
        ats_details: null,
        missing_requirements: [],
        triage_reasoning: null,
        pdf_path: null,
        has_pdf: false,
        hitl_reason: null,
        hitl_url: null,
        applied_at: null,
        posted_at: null,
        posted_at_source: null,
        expires_at: null,
        possible_duplicate_of: null,
        last_error: null,
        created_at: "2026-12-12T11:00:00Z",
        updated_at: "2026-12-12T11:05:00Z",
        raw_jd_length: 0,
      },
    ];
    apiMock.listJobs.mockResolvedValue({
      items: existingJobs,
      total: existingJobs.length,
      limit: 40,
      offset: 0,
    });

    render(
      <DashboardPage
        summary={baseSummary}
        pipeline={basePipeline}
        loading={false}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={onRunStep}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Switch to Etapas Personalizadas mode
    const modeGroup = screen.getByRole("group", {
      name: /Modo de execução do pipeline/i,
    });
    const fullModeBtn = within(modeGroup).getByRole("button", {
      name: /Pipeline Completo/i,
    });
    const customModeBtn = within(modeGroup).getByRole("button", {
      name: /Etapas Personalizadas/i,
    });
    expect(fullModeBtn.getAttribute("aria-pressed")).toBe("true");
    expect(
      screen.getByRole("button", { name: /Rodar Pipeline Completo/i }),
    ).toBeTruthy();

    fireEvent.click(customModeBtn);
    expect(customModeBtn.getAttribute("aria-pressed")).toBe("true");
    expect(onRunStep).not.toHaveBeenCalled();

    const stepGroup = screen.getByRole("group", {
      name: /Selecionar etapas personalizadas/i,
    });

    // Open progressive-disclosure advanced parameters accordion
    const advancedToggle = screen.getByRole("button", {
      name: /Parâmetros avançados/i,
    });
    expect(advancedToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(advancedToggle);
    expect(advancedToggle.getAttribute("aria-expanded")).toBe("true");

    // Default custom step is "Ingestão" and shows only ingest params
    const ingestCard = within(stepGroup).getByRole("button", {
      name: /Ingestão/i,
    });
    expect(ingestCard.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByLabelText(/Máximo de e-mails/i)).toBeTruthy();
    expect(screen.getByLabelText(/Marcar e-mails como lidos/i)).toBeTruthy();
    expect(screen.queryByLabelText(/Chamadas simultâneas/i)).toBeNull();
    expect(screen.queryByLabelText(/Limite de vagas/i)).toBeNull();
    expect(screen.queryByLabelText(/Vaga específica/i)).toBeNull();

    // Uncheck mark_as_read, set max_emails, and execute ingest
    fireEvent.change(screen.getByLabelText(/Máximo de e-mails/i), {
      target: { value: "25" },
    });
    fireEvent.click(screen.getByLabelText(/Marcar e-mails como lidos/i));
    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas/i }),
    );

    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith({
        step: "ingest",
        max_emails: 25,
        mark_as_read: false,
      });
    });

    // Clicking "Coleta de JD" while "Ingestão" is selected builds a 2-step sequence with merged params
    onRunStep.mockClear();
    const fetchJdCard = within(stepGroup).getByRole("button", {
      name: /Coleta de JD/i,
    });
    fireEvent.click(fetchJdCard);
    expect(onRunStep).not.toHaveBeenCalled();
    expect(ingestCard.getAttribute("aria-pressed")).toBe("true");
    expect(fetchJdCard.getAttribute("aria-pressed")).toBe("true");
    // Merged parameters from BOTH ingest and fetch-jd are shown together
    expect(screen.getByLabelText(/Máximo de e-mails/i)).toBeTruthy();
    expect(screen.getByLabelText(/Marcar e-mails como lidos/i)).toBeTruthy();
    expect(screen.getByLabelText(/Limite de vagas/i)).toBeTruthy();
    expect(screen.getByLabelText("Exibição do navegador")).toBeTruthy();
    // job_id is hidden when ingest is in the sequence
    expect(screen.queryByLabelText(/Vaga específica/i)).toBeNull();

    fireEvent.click(screen.getByLabelText("Exibição do navegador"));
    fireEvent.click(screen.getByRole("option", { name: /Visível \(com janela\)/i }));
    fireEvent.change(screen.getByLabelText(/Limite de vagas/i), {
      target: { value: "10" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas \(2\)/i }),
    );

    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith({
        steps: ["ingest", "fetch-jd"],
        max_emails: 25,
        mark_as_read: false,
        max_jobs: 10,
        headless: false,
      });
    });

    // Unchecking "Ingestão" leaves only "Coleta de JD" and reveals job_id selector
    onRunStep.mockClear();
    fireEvent.click(ingestCard);
    expect(ingestCard.getAttribute("aria-pressed")).toBe("false");
    expect(fetchJdCard.getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByLabelText(/Máximo de e-mails/i)).toBeNull();
    expect(screen.getByLabelText(/Vaga específica/i)).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas/i }),
    );
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith({
        step: "fetch-jd",
        max_jobs: 10,
        headless: false,
      });
    });

    // Switch to Aplicação (deselecting Coleta de JD) and select existing HITL job_id
    onRunStep.mockClear();
    const applyCard = within(stepGroup).getByRole("button", {
      name: /Aplicação/i,
    });
    fireEvent.click(applyCard);
    fireEvent.click(fetchJdCard);
    expect(applyCard.getAttribute("aria-pressed")).toBe("true");
    expect(fetchJdCard.getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByLabelText(/Modo simulação/i)).toBeTruthy();
    expect(screen.getByLabelText(/Envio automático/i)).toBeTruthy();
    expect(
      (screen.getByLabelText(/Limite de vagas/i) as HTMLInputElement).placeholder,
    ).toBe("Padrão: até 10/dia");
    expect(screen.getByLabelText(/Retentar pendências HITL/i)).toBeTruthy();
    expect(screen.getByLabelText(/Retentar vagas com erro/i)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();

    // Pick an existing job from the dropdown (HITL_PENDING auto-enables retry_hitl)
    const jobInput = screen.getByLabelText(/Vaga específica/i);
    fireEvent.focus(jobInput);
    await waitFor(() => {
      expect(screen.getByText("Senior Python Engineer")).toBeTruthy();
    });
    fireEvent.click(screen.getByRole("option", { name: /Senior Python Engineer/i }));

    fireEvent.click(screen.getByLabelText(/Envio automático/i));
    expect(screen.getByRole("alert").textContent).toContain("envio automático");

    fireEvent.click(
      screen.getByRole("button", { name: /Disparar Etapas Selecionadas/i }),
    );
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith({
        step: "apply",
        max_jobs: null,
        job_id: "job-hitl-42",
        dry_run: false,
        auto_submit: true,
        retry_hitl: true,
        retry_errors: false,
      });
    });
  });

  it("ProfilePage renders diversity section, expanded 'Profissional' skill label, and preserves diversity on save", async () => {
    render(<ProfilePage />);

    await waitFor(() => {
      expect(screen.getByDisplayValue("Carla Mendes")).toBeTruthy();
    });

    // Switch to Carreira & Experiência tab, then verify Skills section expands "Prof." to "Profissional"
    fireEvent.click(
      screen.getByRole("tab", { name: /Carreira & Experiência/i }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /Habilidades Técnicas & Certificações/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: /^Skill$/i }));
    expect(screen.getByText("Profissional")).toBeTruthy();
    expect(screen.queryByText("Prof.")).toBeNull();

    // Switch to Diversidade tab — mandatory PcD indicator is visible
    fireEvent.click(screen.getByRole("tab", { name: /Diversidade/i }));
    expect(
      screen.getByText(/Diversidade & Inclusão \(PcD \/ Ações Afirmativas\)/i),
    ).toBeTruthy();
    expect(screen.getByText(/\* obrigatório/i)).toBeTruthy();

    // Default PcD is "Não", so pcd_types and laudo médico are hidden
    const pcdNo = screen.getByRole("radio", { name: "Não" });
    const pcdYes = screen.getByRole("radio", { name: "Sim" });
    expect(pcdNo.getAttribute("aria-checked")).toBe("true");
    expect(pcdYes.getAttribute("aria-checked")).toBe("false");
    expect(screen.queryByText(/Física \/ Motora/i)).toBeNull();
    expect(screen.queryByLabelText("Possui laudo médico com CID?")).toBeNull();

    // Toggle PcD to "Sim" -> conditional fields appear
    fireEvent.click(pcdYes);
    expect(pcdYes.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Física / Motora")).toBeTruthy();
    expect(screen.getByText("Transtorno do Espectro Autista (TEA)")).toBeTruthy();
    expect(screen.getByText("Reabilitado(a) pelo INSS")).toBeTruthy();

    // Select a PcD type & medical report
    fireEvent.click(screen.getByLabelText("Transtorno do Espectro Autista (TEA)"));
    fireEvent.click(screen.getByLabelText("Possui laudo médico com CID?"));
    fireEvent.click(screen.getByRole("option", { name: "Sim" }));

    // Select optional sex / gender / orientation / race-ethnicity
    fireEvent.click(screen.getByLabelText("Sexo designado ao nascer"));
    fireEvent.click(screen.getByRole("option", { name: "Feminino" }));

    fireEvent.click(screen.getByLabelText("Identidade de gênero"));
    fireEvent.click(screen.getByRole("option", { name: "Mulher cisgênero" }));

    fireEvent.click(screen.getByLabelText("Orientação sexual"));
    fireEvent.click(screen.getByRole("option", { name: "Bissexual" }));

    fireEvent.click(screen.getByLabelText("Cor / Raça / Etnia (IBGE)"));
    fireEvent.click(screen.getByRole("option", { name: "Parda" }));

    // Switch back to Identidade & Links tab to fill CPF and additional national ID fields
    fireEvent.click(screen.getByRole("tab", { name: /Identidade & Links/i }));
    const cpfInput = screen.getByPlaceholderText("000.000.000-00");
    fireEvent.change(cpfInput, { target: { value: "123.456.789-00" } });
    const nationalIdInput = screen.getByPlaceholderText(
      /outro documento além do CPF/i,
    );
    fireEvent.change(nationalIdInput, { target: { value: "RG 1234567" } });

    // Save profile and verify diversity + personal ID payload is sent intact
    fireEvent.click(screen.getByRole("button", { name: /Salvar perfil/i }));
    await waitFor(() => {
      expect(apiMock.saveProfile).toHaveBeenCalledWith(
        expect.objectContaining({
          personal: expect.objectContaining({
            cpf: "123.456.789-00",
            national_id: "RG 1234567",
          }),
          diversity: {
            is_pcd: true,
            pcd_types: ["tea"],
            pcd_has_medical_report: true,
            biological_sex: "feminino",
            gender_identity: "mulher_cis",
            sexual_orientation: "bissexual",
            race_ethnicity: "parda",
          },
        }),
      );
    });
  });

  it("JobsPage renders posted_at, expires_at, and possible_duplicate_of badge in list row and detail header", async () => {
    const jobWithDatesAndDup: JobRecord = {
      id: "job-dup-2",
      canonical_url: "https://gupy.io/jobs/999",
      source_platform: "gupy",
      title: "Backend Python Pleno",
      company: "Beta Tech",
      status: "TRIAGED_IN",
      match_score: 86,
      ats_score: null,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: "Ótimo alinhamento com Python.",
      pdf_path: null,
      has_pdf: false,
      hitl_reason: null,
      hitl_url: null,
      applied_at: null,
      posted_at: "2026-12-12",
      posted_at_source: "dom_relative",
      expires_at: "2027-04-30",
      possible_duplicate_of: {
        id: "job-orig-1",
        status: "APPLIED",
        title: "Backend Python Engineer",
        company: "Beta Tech",
      },
      last_error: null,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:05:00Z",
      raw_jd_length: 80,
    };

    const detailWithDatesAndDup: JobDetail = {
      ...jobWithDatesAndDup,
      raw_jd: "Descrição detalhada da vaga Backend Python Pleno.",
    };

    apiMock.listJobs.mockResolvedValue({
      items: [jobWithDatesAndDup],
      total: 1,
      limit: 50,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValue(detailWithDatesAndDup);

    render(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Ótimo alinhamento com Python.")).toBeTruthy();
    });

    // Non-urgent dates live in the detail inspector (keeping master list cards compact);
    // duplicate alert remains highlighted on both list card and detail header.
    const postedBadges = screen.getAllByText("Publicada ~12/12/2026");
    expect(postedBadges.length).toBeGreaterThanOrEqual(1);
    expect(postedBadges[0].closest("[title]")?.getAttribute("title")).toMatch(
      /relativo|aproximada/i,
    );

    const expiresBadges = screen.getAllByText("Encerra em 30/04/2027");
    expect(expiresBadges.length).toBeGreaterThanOrEqual(1);

    const dupBadges = screen.getAllByText("Possível duplicata (APPLIED)");
    expect(dupBadges.length).toBeGreaterThanOrEqual(2);
    const dupTooltip = dupBadges[0].closest("[title]")?.getAttribute("title") ?? "";
    expect(dupTooltip).toContain("Backend Python Engineer");
    expect(dupTooltip).toContain("Beta Tech");
    expect(dupTooltip).toContain("job-orig-1");
  });

  it("JobsPage formats exact posted_at without tilde and highlights expired deadline", async () => {
    const expiredJob: JobRecord = {
      id: "job-exp-1",
      canonical_url: "https://linkedin.com/jobs/view/555",
      source_platform: "linkedin",
      title: "Staff Go Engineer",
      company: "Gamma Labs",
      status: "JD_FETCHED",
      match_score: null,
      ats_score: null,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: null,
      pdf_path: null,
      has_pdf: false,
      hitl_reason: null,
      hitl_url: null,
      applied_at: null,
      posted_at: "2025-05-10",
      posted_at_source: "json_ld",
      expires_at: "2025-05-20",
      possible_duplicate_of: null,
      last_error: null,
      created_at: "2025-05-10T10:00:00Z",
      updated_at: "2025-05-10T10:05:00Z",
      raw_jd_length: 40,
    };

    apiMock.listJobs.mockResolvedValue({
      items: [expiredJob],
      total: 1,
      limit: 50,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValue({
      ...expiredJob,
      raw_jd: "Go microservices role.",
    });

    render(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Go microservices role.")).toBeTruthy();
    });

    const exactPosted = screen.getAllByText("Publicada em 10/05/2025");
    expect(exactPosted.length).toBeGreaterThanOrEqual(1);
    expect(exactPosted[0].closest("[title]")?.getAttribute("title")).toContain(
      "JSON-LD",
    );

    // Expired deadline is urgent and highlighted on both list card and detail
    const expiredBadges = screen.getAllByText("Encerra em 20/05/2025");
    expect(expiredBadges.length).toBeGreaterThanOrEqual(2);
    expect(
      expiredBadges[0].closest("span")?.parentElement?.className ??
        expiredBadges[0].closest("[title]")?.className,
    ).toContain("text-status-err");
  });

  it("DashboardPage displays explicit active funnel universe and JobsPage renders actionable error actions", async () => {
    const onRunStep = vi.fn(async () => undefined);
    const onNavigateToSettings = vi.fn();

    render(
      <DashboardPage
        summary={baseSummary}
        pipeline={basePipeline}
        loading={false}
        onNavigateToJobs={vi.fn()}
        onNavigateToHitl={vi.fn()}
        onNavigateToSession={vi.fn()}
        onRunStep={onRunStep}
        onCancelPipeline={vi.fn(async () => undefined)}
        onRefresh={vi.fn(async () => undefined)}
      />,
    );

    // Active flow count = NEW(2)+JD_FETCHED(3)+TRIAGED_IN(2)+CV_READY(1)+HITL(0)+APPLIED(4) = 12 of 13
    expect(screen.getByText("12 ativas de 13")).toBeTruthy();

    cleanup();

    const errorJob: JobRecord = {
      id: "job-err-429",
      canonical_url: "https://example.com/jobs/429",
      source_platform: "other",
      title: "Backend Engineer",
      company: "RateLimit Co",
      status: "ERROR",
      match_score: 88,
      ats_score: 90,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: null,
      pdf_path: null,
      has_pdf: false,
      hitl_reason: null,
      hitl_url: null,
      applied_at: null,
      last_error:
        "apply failed: Error code: 429 - {'error': {'message': 'google/gemma-4-31b-it is temporarily rate-limited upstream.', 'code': 429}}",
      created_at: "2026-12-20T10:00:00Z",
      updated_at: "2026-12-20T10:05:00Z",
      raw_jd_length: 100,
    };

    apiMock.listJobs.mockResolvedValue({
      items: [errorJob],
      total: 1,
      limit: 200,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValue({
      ...errorJob,
      raw_jd: "Python & distributed systems.",
    });

    render(
      <JobsPage
        initialStatus="ALL"
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
        onRunStep={onRunStep}
        onNavigateToSettings={onNavigateToSettings}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("429 Rate Limit")).toBeTruthy();
      expect(screen.getByText("google/gemma-4-31b-it")).toBeTruthy();
      expect(
        screen.getByText("google/gemma-4-31b-it is temporarily rate-limited upstream."),
      ).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /Retentar/i }));
    await waitFor(() => {
      expect(onRunStep).toHaveBeenCalledWith({
        step: "apply",
        job_id: "job-err-429",
        retry_errors: true,
        retry_hitl: false,
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /Trocar modelo/i }));
    expect(onNavigateToSettings).toHaveBeenCalledWith("env");
  });
});
