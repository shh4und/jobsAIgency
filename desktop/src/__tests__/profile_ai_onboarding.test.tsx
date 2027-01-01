import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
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

const mockMasterList: MasterResumesListResponse = {
  slots: [
    {
      slot: "pt",
      label: "Master PT-BR",
      language: "pt-BR",
      description: "Currículo principal em português",
      status: "ready",
      is_reviewed: true,
      title: "CV Master Marina",
      source_filename: "marina_master_pt.pdf",
      has_raw_text: true,
      raw_text_length: 1400,
      raw_text_preview: "Marina Costa...",
      has_structured_data: true,
      structured_summary: {
        name: "Marina Costa",
        headline: "Backend Engineer",
        experience_count: 1,
        education_count: 1,
        projects_count: 0,
        skills_count: 2,
        languages_count: 2,
        certifications_count: 1,
        has_summary: true,
      },
      content_hash: "abc",
      legacy_resume_id: null,
      created_at: "2026-12-29T00:00:00Z",
      updated_at: "2026-12-29T00:00:00Z",
      can_translate_from_other: false,
      other_slot: "en",
    },
    {
      slot: "en",
      label: "Master EN",
      language: "en",
      description: "Primary English resume",
      status: "ready",
      is_reviewed: true,
      title: "CV Master Marina EN",
      source_filename: "marina_master_en.pdf",
      has_raw_text: true,
      raw_text_length: 1380,
      raw_text_preview: "Marina Costa...",
      has_structured_data: true,
      structured_summary: null,
      content_hash: "def",
      legacy_resume_id: null,
      created_at: "2026-12-29T00:00:00Z",
      updated_at: "2026-12-29T00:00:00Z",
      can_translate_from_other: true,
      other_slot: "pt",
    },
  ],
  ready_count: 2,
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

const mockRecommendedModels: RecommendedModelsResponse = {
  task: "profile_extraction",
  default_model: "google/gemini-2.5-flash",
  models: [
    {
      id: "recommended",
      model: "google/gemini-2.5-flash",
      label: "Recomendado (Equilíbrio JSON × Custo)",
      tier: "recommended",
      description:
        "Consolida seu Currículo Master + documentos/texto de contexto no schema de perfil.",
      estimated_cost_usd: 0.004,
      is_default: true,
      supports_json_mode: true,
    },
    {
      id: "high_precision",
      model: "anthropic/claude-sonnet-4.5",
      label: "Alta Precisão (CV extenso + contexto detalhado)",
      tier: "high_precision",
      description: "Melhor síntese com contexto detalhado.",
      estimated_cost_usd: 0.025,
      is_default: false,
      supports_json_mode: true,
    },
  ],
};

const draftMissingZip: CandidateProfile = {
  schema_version: 2,
  target_seniority: ["Pleno"],
  personal: {
    full_name: "Marina Costa",
    preferred_name: "Marina",
    email: "marina@devmail.org",
    phone: "+5511977776666",
    date_of_birth: null,
    nationality: "Brasileira",
    pronouns: null,
    cpf: null,
    national_id: null,
    city: "Campinas",
    state: "SP",
    country: "Brasil",
    zip_code: "",
  },
  links: {
    github: "https://github.com/marinacosta",
    linkedin: null,
    portfolio: null,
    other: {},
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
    familiar_concepts: [],
    certifications: [],
  },
  experience: [
    {
      role: "Backend Engineer",
      company: "NuvemPay",
      employment_type: "CLT",
      location: "Remoto",
      start_date: "2022-03",
      end_date: null,
      current: true,
      highlights: ["APIs Python/FastAPI"],
    },
  ],
  education: [],
  projects: [],
  languages: [{ language: "Português", proficiency: "native" }],
  salary: {
    currency: "BRL",
    period: "monthly",
    contract_types: ["CLT"],
    minimum: 11000,
    target: 13500,
    negotiable: true,
  },
  location: {
    current_location: "Campinas, SP, Brasil",
    work_models: ["remote"],
    willing_to_relocate: false,
    relocation_targets: [],
    accepted_timezones: ["America/Sao_Paulo"],
    work_authorization: [],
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
  summary: "Engenheira Backend Python.",
  strict_constraints: {
    unknown_answer_policy: "leave_blank_and_flag_hitl",
    never_claim_skills: [],
    require_human_review_for: [],
    forbidden_actions: [],
    fixed_answers: {},
    rules: [],
  },
};

const mockExtractResponse: ExtractProfileResponse = {
  draft_profile: draftMissingZip,
  missing_essential_fields: ["personal.zip_code"],
  essential_checks: [],
  warnings: [
    "Campos não encontrados nas fontes foram limpos pela política anti-alucinação: personal.zip_code.",
  ],
  grounding: {
    strict_checks_passed: false,
    stripped_ungrounded_fields: ["personal.zip_code"],
    placeholder_fields_cleared: [],
    ungrounded_skills_removed: [],
  },
  sources_used: [
    {
      kind: "primary_resume",
      label: "Master PT-BR (marina_master_pt.pdf)",
      char_count: 1400,
      has_structured_data: true,
    },
    {
      kind: "context_document",
      label: "linkedin.md",
      char_count: 120,
    },
    {
      kind: "context_text",
      label: "Texto livre de contexto",
      char_count: 55,
    },
  ],
  model: "google/gemini-2.5-flash",
  llm_usage: [
    {
      operation: "extract_profile",
      model: "google/gemini-2.5-flash",
      provider: "openrouter",
      input_tokens: 1100,
      output_tokens: 600,
      cached_tokens: null,
      reasoning_tokens: null,
      cost_usd: 0.0042,
      latency_ms: 820,
      generation_id: "gen-1",
    },
  ],
};

describe("FUT-3 Profile AI Onboarding (Master CV + up to 2 docs + free text + mandatory review)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    notifications.resetNotificationsStoreForTests();
    apiMock.getProfile.mockRejectedValue(
      new ApiError("Arquivo de perfil não encontrado.", 404, undefined),
    );
    apiMock.listMasterResumes.mockResolvedValue(mockMasterList);
    apiMock.getRecommendedModels.mockResolvedValue(mockRecommendedModels);
    apiMock.extractOnboardingProfile.mockResolvedValue(mockExtractResponse);
    apiMock.saveProfile.mockImplementation(async (p: CandidateProfile) => p);
  });

  afterEach(() => {
    cleanup();
  });

  it("enforces max 2 complementary docs, extracts from 1 Master CV + context, and blocks save until essentials + explicit review checkbox are satisfied", async () => {
    const pushSpy = vi.spyOn(notifications, "pushNotification");
    render(<ProfilePage />);

    // 1. Missing profile state shows CTA to generate with AI (opens dedicated Modal)
    const openBtn = await screen.findByRole("button", {
      name: /Gerar perfil com IA \(Master CV \+ Contexto\)/i,
    });
    fireEvent.click(openBtn);
    expect(
      screen.getByRole("dialog", { name: /Gerar ou atualizar perfil com IA/i }),
    ).toBeTruthy();

    // 2. Generator loads Master CVs (PT-BR pre-selected) & recommended models
    await waitFor(() => {
      expect(screen.getByText("marina_master_pt.pdf")).toBeTruthy();
      expect(
        screen.getByText("Recomendado (Equilíbrio JSON × Custo)"),
      ).toBeTruthy();
    });

    // 3. Attach 3 complementary documents -> enforces max 2 limit
    const fileInput = screen.getByLabelText("Anexar documentos complementares");
    const doc1 = new File(["LinkedIn notes"], "linkedin.md", {
      type: "text/markdown",
    });
    const doc2 = new File(["Salary notes"], "prefs.txt", {
      type: "text/plain",
    });
    const doc3 = new File(["Extra doc"], "extra.txt", {
      type: "text/plain",
    });

    fireEvent.change(fileInput, { target: { files: [doc1, doc2, doc3] } });

    expect(
      screen.getByText(/Limite máximo de 2 documentos complementares atingido/i),
    ).toBeTruthy();
    expect(screen.getByText(/linkedin\.md/)).toBeTruthy();
    expect(screen.getByText(/prefs\.txt/)).toBeTruthy();
    expect(screen.queryByText(/extra\.txt/)).toBeNull();
    expect(screen.getByText(/\(2\/2/)).toBeTruthy();

    // 4. Add free-text context and trigger extraction
    const contextTextarea = screen.getByLabelText(
      /Texto adicional \(digitar ou colar contexto\)/i,
    );
    fireEvent.change(contextTextarea, {
      target: {
        value: "Pretensão CLT 11000 a 13500. Remoto. Não sou PcD.",
      },
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Gerar rascunho de perfil com IA/i }),
    );

    await waitFor(() => {
      expect(apiMock.extractOnboardingProfile).toHaveBeenCalledWith({
        master_slot: "pt",
        resume_file: null,
        resume_text: null,
        context_files: [doc1, doc2],
        context_text: "Pretensão CLT 11000 a 13500. Remoto. Não sou PcD.",
        model: "google/gemini-2.5-flash",
      });
    });

    // 5. Draft loads with mandatory review checklist; save button is disabled due to missing zip_code
    await waitFor(() => {
      expect(
        screen.getByText(/Revisão & Confirmação Obrigatória/i),
      ).toBeTruthy();
    });

    const saveBtn = screen.getByRole("button", {
      name: /Confirmar e Salvar Perfil/i,
    }) as HTMLButtonElement;
    expect(saveBtn.disabled).toBe(true);

    // Even checking confirmation checkbox in the sticky save bar while zip_code is missing keeps save disabled
    const confirmCheckbox = screen.getByLabelText(
      /Confirmo que revisei os dados essenciais gerados pela IA e estão corretos/i,
    );
    fireEvent.click(confirmCheckbox);
    expect(saveBtn.disabled).toBe(true);

    // 6. Clicking missing CEP item in checklist focuses CEP input; filling it enables save
    fireEvent.click(screen.getByRole("button", { name: /CEP \/ Código postal/i }));
    const cepInput = screen.getByLabelText(/^CEP \*$/i) as HTMLInputElement;
    await waitFor(() => {
      expect(document.activeElement).toBe(cepInput);
    });
    fireEvent.change(cepInput, { target: { value: "13010-100" } });

    await waitFor(() => {
      expect(saveBtn.disabled).toBe(false);
    });

    // 7. Confirm and save calls PUT /api/config/profile and notifies via ToastStack
    fireEvent.click(saveBtn);
    await waitFor(() => {
      expect(apiMock.saveProfile).toHaveBeenCalledWith(
        expect.objectContaining({
          personal: expect.objectContaining({
            full_name: "Marina Costa",
            zip_code: "13010-100",
          }),
        }),
      );
    });

    // Checklist banner is dismissed after successful save and toast is pushed
    await waitFor(() => {
      expect(
        screen.queryByText(/Revisão & Confirmação Obrigatória/i),
      ).toBeNull();
    });
    expect(pushSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "success",
        title: "Perfil salvo com sucesso",
      }),
    );
    pushSpy.mockRestore();
  });
});
