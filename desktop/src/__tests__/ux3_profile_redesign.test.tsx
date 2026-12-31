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
  CandidateProfile,
  ExtractProfileResponse,
  MasterResumesListResponse,
  RecommendedModelsResponse,
} from "../lib/types";

const apiMock = vi.hoisted(() => ({
  baseUrl: "http://127.0.0.1:8788",
  getProfile: vi.fn(),
  saveProfile: vi.fn(),
  listMasterResumes: vi.fn(),
  getRecommendedModels: vi.fn(),
  extractOnboardingProfile: vi.fn(),
}));

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: apiMock,
  };
});

import { ApiError } from "../lib/api";
import * as notifications from "../lib/notifications";
import { ProfilePage } from "../pages/ProfilePage";

function makeProfile(overrides: Partial<CandidateProfile> = {}): CandidateProfile {
  return {
    schema_version: 2,
    target_seniority: ["Pleno"],
    personal: {
      full_name: "Lucas Andrade",
      preferred_name: "Lucas",
      email: "lucas@dev.io",
      phone: "+5511988887777",
      date_of_birth: null,
      nationality: "Brasileira",
      pronouns: "ele/dele",
      cpf: null,
      national_id: null,
      city: "São Paulo",
      state: "SP",
      country: "Brasil",
      zip_code: "01310-100",
    },
    links: {
      github: "https://github.com/lucas",
      linkedin: "https://linkedin.com/in/lucas",
      portfolio: null,
      other: { blog: "https://lucas.dev/blog" },
    },
    tech_stack: {
      primary_role: "Backend Engineer",
      seniority: "mid",
      total_years_of_experience: 4,
      skills: [
        {
          name: "Python",
          years_of_experience: 4,
          level: "advanced",
          last_used_year: 2026,
          professional: true,
        },
      ],
      familiar_concepts: ["GraphQL"],
      certifications: [],
    },
    experience: [
      {
        role: "Backend Engineer",
        company: "Fintech SA",
        employment_type: "CLT",
        location: "Remoto",
        start_date: "2023-01-10",
        end_date: null,
        current: true,
        highlights: ["APIs em FastAPI"],
      },
    ],
    education: [],
    projects: [],
    languages: [{ language: "Português", proficiency: "native" }],
    salary: {
      currency: "BRL",
      period: "monthly",
      contract_types: ["CLT"],
      minimum: 10000,
      target: 13000,
      pj_minimum: null,
      pj_target: null,
      has_active_cnpj: false,
      has_pj_experience: false,
      negotiable: true,
      usd_minimum: null,
      usd_target: null,
      usd_period: "monthly",
      usd_brl_rate: 5.5,
      eur_minimum: null,
      eur_target: null,
      eur_period: "monthly",
      eur_brl_rate: 6.2,
      accept_min_offer_above: null,
      last_remuneration: null,
      last_benefits: null,
      prefer_not_disclose_last_salary: true,
      max_salary_multiplier_hitl: null,
    },
    location: {
      current_location: "São Paulo, SP, Brasil",
      work_models: ["remote"],
      hybrid_cities: [],
      onsite_cities: [],
      willing_to_relocate: false,
      willing_to_travel: false,
      require_explicit_work_model_for_remote: false,
      relocation_targets: [],
      accepted_timezones: ["America/Sao_Paulo"],
      work_authorization: [
        { country: "Brasil", authorized: true, requires_sponsorship: false },
      ],
      notice_period_days: 30,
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
    summary: "Engenheiro Backend Python.",
    open_questions: {
      motivacao: "Construir sistemas distribuídos escaláveis.",
    },
    strict_constraints: {
      unknown_answer_policy: "leave_blank_and_flag_hitl",
      never_claim_skills: ["COBOL"],
      require_human_review_for: [],
      forbidden_actions: [],
      fixed_answers: {},
      rules: [],
    },
    ...overrides,
  };
}

const mockMasters: MasterResumesListResponse = {
  slots: [
    {
      slot: "pt",
      label: "Master PT-BR",
      language: "pt-BR",
      description: "CV principal",
      status: "ready",
      is_reviewed: true,
      title: "CV Lucas",
      source_filename: "lucas_pt.pdf",
      has_raw_text: true,
      raw_text_length: 1200,
      raw_text_preview: "Lucas...",
      has_structured_data: true,
      structured_summary: null,
      content_hash: "123",
      legacy_resume_id: null,
      created_at: "2026-12-30T00:00:00Z",
      updated_at: "2026-12-30T00:00:00Z",
      can_translate_from_other: false,
      other_slot: "en",
    },
  ],
  ready_count: 1,
  needs_review_count: 0,
  limits: {
    max_upload_bytes: 5 * 1024 * 1024,
    allowed_extensions: [".pdf", ".docx", ".txt", ".md"],
    max_text_chars: 120000,
    min_text_chars: 30,
  },
  default_translation_model: "google/gemini-2.5-flash",
  default_extraction_model: "google/gemini-2.5-flash",
  recommended_extraction_models: [],
  template_presets: [],
};

const mockModels: RecommendedModelsResponse = {
  task: "profile_extraction",
  default_model: "google/gemini-2.5-flash",
  models: [
    {
      id: "recommended",
      model: "google/gemini-2.5-flash",
      label: "Recomendado",
      tier: "recommended",
      description: "Equilíbrio JSON x Custo",
      estimated_cost_usd: 0.004,
      is_default: true,
      supports_json_mode: true,
    },
  ],
};

describe("UX-3A — ProfilePage redesign (6 sub-tabs, conditional salary, AI modal, clickable checklist, dirty guard, auto-open cards)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    notifications.resetNotificationsStoreForTests();
    apiMock.getProfile.mockResolvedValue(makeProfile());
    apiMock.saveProfile.mockImplementation(async (p: CandidateProfile) => p);
    apiMock.listMasterResumes.mockResolvedValue(mockMasters);
    apiMock.getRecommendedModels.mockResolvedValue(mockModels);
  });

  afterEach(() => {
    cleanup();
  });

  it("renders 6 cohesive sub-tabs without duplicate header or schema key suffixes", async () => {
    render(<ProfilePage />);

    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });

    // No duplicate top heading or legacy "Formulário Rápido" copy
    expect(screen.queryByText(/Perfil do Candidato/i)).toBeNull();
    expect(screen.queryByText(/Formulário Rápido/i)).toBeNull();

    // All 6 sub-tabs present
    const tablist = screen.getByRole("tablist", { name: /Seções do perfil/i });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs.map((t) => t.textContent?.trim())).toEqual([
      "Identidade & Links",
      "Carreira & Experiência",
      "Salário & Disponibilidade",
      "Diversidade",
      "Regras & Q&A",
      "JSON",
    ]);

    // Identity tab unites personal + links + links.other
    expect(screen.getByDisplayValue("https://github.com/lucas")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Outros Links/i })).toBeTruthy();

    // Career tab has human labels (no (primary_role) / (seniority))
    fireEvent.click(screen.getByRole("tab", { name: /Carreira & Experiência/i }));
    expect(screen.getByLabelText(/Cargo principal \*/i)).toBeTruthy();
    expect(screen.queryByText(/\(primary_role\)/i)).toBeNull();
    expect(screen.queryByText(/\(target_seniority\)/i)).toBeNull();

    // Salary tab has no (usd_minimum) / (hybrid_cities)
    fireEvent.click(
      screen.getByRole("tab", { name: /Salário & Disponibilidade/i }),
    );
    expect(screen.queryByText(/\(hybrid_cities\)/i)).toBeNull();
    expect(screen.queryByText(/\(onsite_cities\)/i)).toBeNull();

    // Rules & Q&A unites strict_constraints + open_questions
    fireEvent.click(screen.getByRole("tab", { name: /Regras & Q&A/i }));
    expect(screen.getByText(/Restrições Anti-Alucinação/i)).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: /Regras, Ações Proibidas & Respostas Fixas/i,
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Respostas Dissertativas Base/i }),
    ).toBeTruthy();
    expect(screen.queryByText(/\(unknown_answer_policy\)/i)).toBeNull();

    // JSON tab renders synced raw editor
    fireEvent.click(screen.getByRole("tab", { name: /^JSON$/i }));
    const jsonArea = screen.getByLabelText(
      /Editor JSON do perfil/i,
    ) as HTMLTextAreaElement;
    expect(jsonArea.value).toContain("Lucas Andrade");
  });

  it("hides PJ/USD/EUR fields behind conditional toggles, auto-opens when pre-populated, and saves extended salary/location fields", async () => {
    render(<ProfilePage />);

    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });

    fireEvent.click(
      screen.getByRole("tab", { name: /Salário & Disponibilidade/i }),
    );

    // Initially hidden because profile has only CLT & BRL with null PJ/USD/EUR
    expect(screen.queryByLabelText(/Mínimo PJ/i)).toBeNull();
    expect(screen.queryByLabelText(/Mínimo em USD/i)).toBeNull();
    expect(screen.queryByLabelText(/Mínimo em EUR/i)).toBeNull();

    // Selecting PJ contract type automatically opens PJ toggle
    fireEvent.click(screen.getByRole("button", { name: /^PJ$/i }));
    expect(screen.getByLabelText(/Mínimo PJ/i)).toBeTruthy();
    expect(screen.getByRole("switch", { name: /Experiência como PJ/i })).toBeTruthy();

    fireEvent.change(screen.getByLabelText(/Mínimo PJ/i), {
      target: { value: "14000" },
    });
    fireEvent.click(screen.getByRole("switch", { name: /Experiência como PJ/i }));

    // Toggle USD & EUR on
    fireEvent.click(screen.getByRole("switch", { name: /Pretensão em USD/i }));
    fireEvent.change(screen.getByLabelText(/Mínimo em USD/i), {
      target: { value: "3000" },
    });
    fireEvent.click(screen.getByRole("switch", { name: /Pretensão em EUR/i }));
    fireEvent.change(screen.getByLabelText(/Mínimo em EUR/i), {
      target: { value: "2800" },
    });

    // Extended salary guardrails & last remuneration fields
    fireEvent.click(
      screen.getByRole("button", {
        name: /Remuneração Anterior & Guardrails de Faixa/i,
      }),
    );
    fireEvent.change(
      screen.getByLabelText(/Aceitar menor faixa acima de/i),
      { target: { value: "11000" } },
    );
    fireEvent.change(
      screen.getByLabelText(/Multiplicador máximo sobre alvo/i),
      { target: { value: "2.5" } },
    );
    fireEvent.change(screen.getByLabelText(/^Última remuneração$/i), {
      target: { value: "9500" },
    });
    fireEvent.change(screen.getByLabelText(/Benefícios anteriores/i), {
      target: { value: "VR, plano de saúde" },
    });

    // Extended location field: require_explicit_work_model_for_remote & willing_to_travel
    fireEvent.click(
      screen.getByRole("switch", {
        name: /Exigir modelo remoto explícito na vaga/i,
      }),
    );
    fireEvent.click(
      screen.getByLabelText(/Disponibilidade para viagens a trabalho/i),
    );
    fireEvent.click(screen.getByRole("option", { name: "Ocasionalmente" }));

    fireEvent.click(screen.getByRole("button", { name: /Salvar perfil/i }));

    await waitFor(() => {
      expect(apiMock.saveProfile).toHaveBeenCalledWith(
        expect.objectContaining({
          salary: expect.objectContaining({
            pj_minimum: 14000,
            has_pj_experience: true,
            usd_minimum: 3000,
            eur_minimum: 2800,
            accept_min_offer_above: 11000,
            max_salary_multiplier_hitl: 2.5,
            last_remuneration: 9500,
            last_benefits: "VR, plano de saúde",
          }),
          location: expect.objectContaining({
            require_explicit_work_model_for_remote: true,
            willing_to_travel: "occasional",
          }),
        }),
      );
    });

    // Reload with pre-populated USD values -> USD toggle opens automatically
    cleanup();
    apiMock.getProfile.mockResolvedValue(
      makeProfile({
        salary: {
          ...makeProfile().salary,
          usd_minimum: 4000,
        },
      }),
    );
    render(<ProfilePage />);
    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });
    fireEvent.click(
      screen.getByRole("tab", { name: /Salário & Disponibilidade/i }),
    );
    expect(screen.getByDisplayValue("4000")).toBeTruthy();
  });

  it("opens ProfileAiGeneratorPanel in a modal closable via Esc, backdrop, and X button", async () => {
    render(<ProfilePage />);
    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });

    // Open via header button
    fireEvent.click(
      screen.getByRole("button", { name: /Gerar \/ atualizar com IA/i }),
    );
    expect(
      screen.getByRole("dialog", { name: /Gerar ou atualizar perfil com IA/i }),
    ).toBeTruthy();

    // Close via Esc
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();

    // Reopen and close via backdrop click
    fireEvent.click(
      screen.getByRole("button", { name: /Gerar \/ atualizar com IA/i }),
    );
    const dialog = screen.getByRole("dialog", {
      name: /Gerar ou atualizar perfil com IA/i,
    });
    fireEvent.click(dialog);
    expect(screen.queryByRole("dialog")).toBeNull();

    // Reopen and close via X button
    fireEvent.click(
      screen.getByRole("button", { name: /Gerar \/ atualizar com IA/i }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /Fechar gerador de perfil/i }),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("jumps across sub-tabs from ProfileReviewChecklist and shows pending tab badges", async () => {
    const draftWithCrossTabGaps = makeProfile({
      tech_stack: {
        primary_role: "Backend Engineer",
        seniority: "mid",
        total_years_of_experience: 4,
        skills: [],
        familiar_concepts: [],
        certifications: [],
      },
      salary: {
        ...makeProfile().salary,
        contract_types: [],
      },
    });
    const extractResp: ExtractProfileResponse = {
      draft_profile: draftWithCrossTabGaps,
      missing_essential_fields: ["tech_stack.skills", "salary.contract_types"],
      essential_checks: [],
      warnings: [],
      grounding: {
        strict_checks_passed: false,
        stripped_ungrounded_fields: [],
        placeholder_fields_cleared: [],
        ungrounded_skills_removed: [],
      },
      sources_used: [
        { kind: "primary_resume", label: "Master PT-BR", char_count: 1000 },
      ],
      model: "google/gemini-2.5-flash",
      llm_usage: [],
    };
    apiMock.extractOnboardingProfile.mockResolvedValue(extractResp);

    render(<ProfilePage />);
    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Gerar \/ atualizar com IA/i }),
    );
    await waitFor(() => {
      expect(screen.getByText("lucas_pt.pdf")).toBeTruthy();
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Gerar rascunho de perfil com IA/i }),
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Revisão & Confirmação Obrigatória/i),
      ).toBeTruthy();
    });

    // Sub-tab badges show 1 pending on Career and 1 pending on Salary
    const careerTab = screen.getByRole("tab", {
      name: /Carreira & Experiência/i,
    });
    const salaryTab = screen.getByRole("tab", {
      name: /Salário & Disponibilidade/i,
    });
    expect(within(careerTab).getByText("1")).toBeTruthy();
    expect(within(salaryTab).getByText("1")).toBeTruthy();

    // Clicking missing skills item switches to Career tab, opens Skills card, and focuses + Skill
    fireEvent.click(
      screen.getByRole("button", {
        name: /Pelo menos 1 skill técnica cadastrada/i,
      }),
    );
    await waitFor(() => {
      expect(careerTab.getAttribute("aria-selected")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-action-add-skill");
    });

    // Clicking missing contract_types item switches to Salary tab
    fireEvent.click(
      screen.getByRole("button", {
        name: /Tipo\(s\) de contrato/i,
      }),
    );
    await waitFor(() => {
      expect(salaryTab.getAttribute("aria-selected")).toBe("true");
    });
  });

  it("auto-opens collapsed SectionCards and focuses the new item when clicking + Skill, + Experiência, + Projeto, + Idioma", async () => {
    render(<ProfilePage />);
    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Carreira & Experiência/i }));

    // Skills card starts collapsed -> clicking + Skill opens it & focuses the new skill input
    const skillsToggle = screen.getByRole("button", {
      name: /Habilidades Técnicas & Certificações/i,
    });
    expect(skillsToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /^Skill$/i }));
    await waitFor(() => {
      expect(skillsToggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-skill-1-name");
    });

    // Experience card starts collapsed -> clicking + Experiência opens it & focuses new role input
    const expToggle = screen.getByRole("button", {
      name: /Experiência Profissional/i,
    });
    expect(expToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /^Experiência$/i }));
    await waitFor(() => {
      expect(expToggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-exp-1-role");
    });

    // Projects card starts collapsed -> clicking + Projeto opens it & focuses new project name input
    const projToggle = screen.getByRole("button", { name: /^Projetos/i });
    expect(projToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /^Projeto$/i }));
    await waitFor(() => {
      expect(projToggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-proj-0-name");
    });

    // Education card collapsed -> clicking + Formação re-opens it & focuses new institution input
    const eduToggle = screen.getByRole("button", {
      name: /Formação Acadêmica & GPA/i,
    });
    if (eduToggle.getAttribute("aria-expanded") === "true") {
      fireEvent.click(eduToggle);
    }
    expect(eduToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /^Formação$/i }));
    await waitFor(() => {
      expect(eduToggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-edu-0-institution");
    });

    // Languages card starts collapsed -> clicking + Idioma opens it & focuses new language input
    const langToggle = screen.getByRole("button", { name: /^Idiomas/i });
    expect(langToggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /^Idioma$/i }));
    await waitFor(() => {
      expect(langToggle.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-lang-1-language");
    });
  });

  it("scrolls and highlights Pydantic 422 errors with clickable jump to tab/conditional toggle, notifies onDirtyChange, and confirms Recarregar when dirty", async () => {
    const pushSpy = vi.spyOn(notifications, "pushNotification");
    const onDirtyChange = vi.fn();
    const scrollIntoViewMock = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    apiMock.saveProfile.mockRejectedValueOnce(
      new ApiError("Erro de validação do perfil", 422, {
        error: "Erro de validação do perfil",
        details: [
          {
            loc: ["body", "salary", "usd_target"],
            msg: "salary.usd_target deve ser >= salary.usd_minimum",
          },
        ],
      }),
    );

    const { unmount } = render(<ProfilePage onDirtyChange={onDirtyChange} />);
    await waitFor(() => {
      expect(screen.getByDisplayValue("Lucas Andrade")).toBeTruthy();
    });
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    // Clicking Recarregar while clean calls getProfile immediately without dialog
    fireEvent.click(screen.getByRole("button", { name: /^Recarregar$/i }));
    await waitFor(() => {
      expect(apiMock.getProfile).toHaveBeenCalledTimes(2);
    });
    expect(screen.queryByRole("dialog")).toBeNull();

    // Edit full_name -> dirty becomes true
    fireEvent.change(screen.getByLabelText(/Nome completo \*/i), {
      target: { value: "Lucas A. Andrade" },
    });
    await waitFor(() => {
      expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    });

    // Clicking Recarregar while dirty opens confirmation dialog
    fireEvent.click(screen.getByRole("button", { name: /^Recarregar$/i }));
    expect(
      screen.getByRole("dialog", { name: /Confirmar recarregamento do perfil/i }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Cancelar$/i }));
    expect(apiMock.getProfile).toHaveBeenCalledTimes(2);
    expect(screen.getByDisplayValue("Lucas A. Andrade")).toBeTruthy();

    // Trigger save -> 422 error appears, scrolls into view, marks Salary tab with error badge
    fireEvent.click(screen.getByRole("button", { name: /Salvar perfil/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeTruthy();
      expect(scrollIntoViewMock).toHaveBeenCalled();
    });

    const salaryTab = screen.getByRole("tab", {
      name: /Salário & Disponibilidade/i,
    });
    expect(
      within(salaryTab).getByLabelText(/1 erro\(s\) de validação/i),
    ).toBeTruthy();

    // Clicking the Pydantic issue jumps to Salary tab, opens USD toggle, and focuses usd_target
    fireEvent.click(
      screen.getByRole("button", {
        name: /salary\.usd_target deve ser >= salary\.usd_minimum/i,
      }),
    );
    await waitFor(() => {
      expect(salaryTab.getAttribute("aria-selected")).toBe("true");
      expect(document.activeElement?.id).toBe("profile-field-salary-usd_target");
    });

    // Confirming reload discards edits and reloads from backend + pushes toast
    fireEvent.click(screen.getByRole("button", { name: /^Recarregar$/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Recarregar e descartar/i }),
    );
    await waitFor(() => {
      expect(apiMock.getProfile).toHaveBeenCalledTimes(3);
    });
    expect(pushSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "info",
        title: "Perfil recarregado",
      }),
    );
    pushSpy.mockRestore();

    // Unmount resets onDirtyChange(false)
    unmount();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });
});
