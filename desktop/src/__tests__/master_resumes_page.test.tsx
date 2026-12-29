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
  MasterResumeExtractResponse,
  MasterResumeIngestResponse,
  MasterResumeSlot,
  MasterResumeTranslateResponse,
  MasterResumesListResponse,
} from "../lib/types";
import { MasterResumesPage } from "../pages/MasterResumesPage";

const {
  listMasterResumesMock,
  getMasterResumeMock,
  uploadMasterResumeMock,
  pasteMasterResumeMock,
  extractMasterResumeMock,
  translateMasterResumeMock,
  deleteMasterResumeMock,
} = vi.hoisted(() => ({
  listMasterResumesMock: vi.fn(),
  getMasterResumeMock: vi.fn(),
  uploadMasterResumeMock: vi.fn(),
  pasteMasterResumeMock: vi.fn(),
  extractMasterResumeMock: vi.fn(),
  translateMasterResumeMock: vi.fn(),
  deleteMasterResumeMock: vi.fn(),
}));

vi.mock("../lib/api", () => ({
  ApiError: class ApiError extends Error {
    readonly status: number;
    constructor(message: string, status = 400) {
      super(message);
      this.status = status;
    }
  },
  api: {
    listMasterResumes: listMasterResumesMock,
    getMasterResume: getMasterResumeMock,
    uploadMasterResume: uploadMasterResumeMock,
    pasteMasterResume: pasteMasterResumeMock,
    extractMasterResume: extractMasterResumeMock,
    translateMasterResume: translateMasterResumeMock,
    deleteMasterResume: deleteMasterResumeMock,
  },
}));

const ptReadySlot: MasterResumeSlot = {
  slot: "pt",
  language: "pt-BR",
  label: "Master PT-BR",
  description: "Usado automaticamente para vagas em português.",
  status: "ready",
  title: "CV Principal PT",
  source_filename: "cv_pt.pdf",
  has_raw_text: true,
  raw_text_length: 1200,
  raw_text_preview: "# Maria Silva\nEngenheira de Software",
  has_structured_data: true,
  structured_summary: {
    name: "Maria Silva",
    headline: "Engenheira de Software Pleno",
    experience_count: 3,
    education_count: 1,
    projects_count: 2,
    skills_count: 12,
  },
  content_hash: "abc123",
  legacy_resume_id: null,
  created_at: "2026-12-28T10:00:00Z",
  updated_at: "2026-12-28T12:00:00Z",
  can_translate_from_other: false,
  other_slot: "en",
};

const enEmptySlot: MasterResumeSlot = {
  slot: "en",
  language: "en",
  label: "Master EN",
  description: "Usado automaticamente para vagas em inglês.",
  status: "empty",
  title: null,
  source_filename: null,
  has_raw_text: false,
  raw_text_length: 0,
  raw_text_preview: "",
  has_structured_data: false,
  structured_summary: null,
  content_hash: null,
  legacy_resume_id: null,
  created_at: null,
  updated_at: null,
  can_translate_from_other: true,
  other_slot: "pt",
};

const baseListResponse: MasterResumesListResponse = {
  slots: [ptReadySlot, enEmptySlot],
  ready_count: 1,
  limits: {
    allowed_extensions: [".docx", ".md", ".pdf", ".txt"],
    max_upload_bytes: 5 * 1024 * 1024,
    max_text_chars: 120_000,
    min_text_chars: 30,
  },
  default_translation_model: "google/gemini-2.5-flash",
  default_extraction_model: "google/gemini-2.5-flash",
  recommended_extraction_models: [
    {
      id: "recommended",
      model: "google/gemini-2.5-flash",
      label: "Recomendado (Equilíbrio JSON × Custo)",
      tier: "recommended",
      description: "Alta fidelidade factual e custo baixo.",
      estimated_cost_usd: 0.002,
      is_default: true,
      supports_json_mode: true,
    },
    {
      id: "high_precision",
      model: "anthropic/claude-sonnet-4.5",
      label: "Alta Precisão (CVs complexos / tabelas)",
      tier: "high_precision",
      description: "Indicado para PDFs longos e layouts complexos.",
      estimated_cost_usd: 0.018,
      is_default: false,
      supports_json_mode: true,
    },
  ],
};

describe("FUT-2 Fluxo 1: MasterResumesPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listMasterResumesMock.mockResolvedValue(baseListResponse);
    getMasterResumeMock.mockResolvedValue({
      ...ptReadySlot,
      raw_text: "# Maria Silva\nEngenheira de Software — texto completo",
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders both PT-BR and EN slots, enables Translate only when the other slot is ready, and shows raw preview", async () => {
    render(<MasterResumesPage />);

    await waitFor(() => {
      expect(screen.getByText("1/2 slots prontos")).toBeTruthy();
    });

    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    const enCard = screen.getByRole("region", { name: "Master EN" });

    expect(within(ptCard).getByText("Pronto")).toBeTruthy();
    expect(within(ptCard).getByText("Maria Silva")).toBeTruthy();
    expect(within(enCard).getByText("Vazio")).toBeTruthy();

    // PT não pode traduzir pois EN está vazio; EN pode traduzir do PT
    const ptTranslateTab = within(ptCard).getByRole("tab", { name: "Traduzir" });
    const enTranslateTab = within(enCard).getByRole("tab", { name: "Traduzir" });
    expect((ptTranslateTab as HTMLButtonElement).disabled).toBe(true);
    expect((enTranslateTab as HTMLButtonElement).disabled).toBe(false);

    // Preview de texto bruto sob demanda
    fireEvent.click(within(ptCard).getByRole("button", { name: "Ver texto bruto" }));
    await waitFor(() => {
      expect(getMasterResumeMock).toHaveBeenCalledWith("pt");
      expect(
        within(ptCard).getByText(/texto completo/i),
      ).toBeTruthy();
    });
  });

  it("uploads a valid PDF file and rejects unsupported extensions client-side", async () => {
    const uploadResponse: MasterResumeIngestResponse = {
      slot: {
        ...enEmptySlot,
        status: "raw_only",
        source_filename: "resume_en.pdf",
        has_raw_text: true,
        raw_text_length: 400,
        raw_text: "Maria Silva Software Engineer",
      },
      ingestion: {
        raw_text: "Maria Silva Software Engineer",
        source_type: "upload",
        source_filename: "resume_en.pdf",
        file_extension: ".pdf",
        byte_size: 4096,
        char_count: 400,
        word_count: 65,
        page_count: 1,
        detected_language: "en",
        content_hash: "def456",
        warnings: [],
      },
    };
    uploadMasterResumeMock.mockResolvedValueOnce(uploadResponse);

    render(<MasterResumesPage />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Master EN" })).toBeTruthy();
    });

    const enCard = screen.getByRole("region", { name: "Master EN" });
    const fileInput = enCard.querySelector('input[type="file"]') as HTMLInputElement;

    // Extensão inválida bloqueada antes da chamada de API
    const badFile = new File(["binary"], "foto.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(within(enCard).getByRole("alert").textContent).toContain("Formato não suportado");
    expect(uploadMasterResumeMock).not.toHaveBeenCalled();

    // PDF válido chama uploadMasterResume
    const pdfFile = new File(["%PDF-1.4 sample"], "resume_en.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(fileInput, { target: { files: [pdfFile] } });

    await waitFor(() => {
      expect(uploadMasterResumeMock).toHaveBeenCalledWith(
        "en",
        pdfFile,
        expect.objectContaining({ title: undefined }),
      );
      expect(within(enCard).getByRole("status").textContent).toContain("65 palavras");
    });
  });

  it("pastes resume text and translates EN slot from PT slot", async () => {
    pasteMasterResumeMock.mockResolvedValueOnce({
      slot: {
        ...enEmptySlot,
        status: "raw_only",
        source_filename: "pasted_en.md",
        has_raw_text: true,
        raw_text_length: 120,
      },
      ingestion: {
        raw_text: "# Maria Silva\nSoftware Engineer with Python and React experience.",
        source_type: "paste",
        source_filename: null,
        file_extension: ".txt",
        byte_size: 120,
        char_count: 120,
        word_count: 18,
        page_count: null,
        detected_language: "en",
        content_hash: "pasted123",
        warnings: [],
      },
    });

    const translateResponse: MasterResumeTranslateResponse = {
      slot: {
        ...enEmptySlot,
        status: "ready",
        source_filename: "translated_from_pt.json",
        has_structured_data: true,
      },
      translation: {
        source_slot: "pt",
        target_slot: "en",
        model: "google/gemini-2.5-flash",
        warnings: [],
        llm_usage: [],
      },
    };
    translateMasterResumeMock.mockResolvedValueOnce(translateResponse);

    render(<MasterResumesPage />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Master EN" })).toBeTruthy();
    });

    const enCard = screen.getByRole("region", { name: "Master EN" });

    // Colar texto
    fireEvent.click(within(enCard).getByRole("tab", { name: "Colar texto" }));
    const textarea = within(enCard).getByLabelText("Conteúdo em Markdown ou texto livre");
    fireEvent.change(textarea, {
      target: {
        value:
          "# Maria Silva\nSoftware Engineer with 5 years of Python, FastAPI and React experience.",
      },
    });
    fireEvent.click(within(enCard).getByRole("button", { name: "Salvar texto no slot" }));

    await waitFor(() => {
      expect(pasteMasterResumeMock).toHaveBeenCalledWith(
        "en",
        expect.objectContaining({
          text: expect.stringContaining("Maria Silva"),
        }),
      );
    });

    // Traduzir do slot PT
    fireEvent.click(within(enCard).getByRole("tab", { name: "Traduzir" }));
    const modelInput = within(enCard).getByLabelText("Modelo OpenRouter (opcional)");
    fireEvent.change(modelInput, { target: { value: "google/gemini-2.5-flash" } });
    fireEvent.click(
      within(enCard).getByRole("button", { name: /Gerar versão traduzida/i }),
    );

    await waitFor(() => {
      expect(translateMasterResumeMock).toHaveBeenCalledWith("en", {
        model: "google/gemini-2.5-flash",
      });
      expect(within(enCard).getByRole("status").textContent).toContain(
        "Master EN gerado a partir de Master PT-BR",
      );
    });
  });

  it("extracts structured ResumeData from a raw_only slot with model selection and custom model support (FUT-2 Fluxo 2)", async () => {
    const enRawOnlySlot: MasterResumeSlot = {
      ...enEmptySlot,
      status: "raw_only",
      title: "Master EN Raw",
      source_filename: "resume_en.pdf",
      has_raw_text: true,
      raw_text_length: 850,
      raw_text_preview: "# Maria Silva\nSoftware Engineer",
    };
    listMasterResumesMock.mockResolvedValue({
      ...baseListResponse,
      slots: [ptReadySlot, enRawOnlySlot],
    });

    const extractResponse: MasterResumeExtractResponse = {
      slot: {
        ...enRawOnlySlot,
        status: "ready",
        has_structured_data: true,
        structured_summary: {
          name: "Maria Silva",
          headline: "Software Engineer",
          experience_count: 2,
          education_count: 1,
          projects_count: 1,
          skills_count: 8,
          languages_count: 2,
          certifications_count: 1,
        },
        structured_data: {
          personalInfo: { name: "Maria Silva", title: "Software Engineer" },
          summary: "Backend engineer.",
        },
      },
      extraction: {
        slot: "en",
        model: "anthropic/claude-sonnet-4.5",
        warnings: [
          "Política anti-alucinação removeu skill(s) não encontradas no texto fonte: Rust.",
        ],
        grounding: {
          strict_checks_passed: false,
          stripped_ungrounded_contacts: [],
          ungrounded_dates: [],
          ungrounded_entities: [],
          removed_ungrounded_skills: ["Rust"],
        },
        summary: {
          name: "Maria Silva",
          headline: "Software Engineer",
          experience_count: 2,
          education_count: 1,
          projects_count: 1,
          skills_count: 8,
          languages_count: 2,
          certifications_count: 1,
        },
        llm_usage: [],
      },
    };
    extractMasterResumeMock.mockResolvedValueOnce(extractResponse);

    render(<MasterResumesPage />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Master EN" })).toBeTruthy();
    });

    const enCard = screen.getByRole("region", { name: "Master EN" });
    const modelSelect = within(enCard).getByLabelText(
      "Modelo OpenRouter para extração",
    ) as HTMLSelectElement;
    expect(modelSelect.value).toBe("google/gemini-2.5-flash");

    // Seleciona modelo personalizado vazio -> erro client-side
    fireEvent.change(modelSelect, { target: { value: "__custom__" } });
    fireEvent.click(
      within(enCard).getByRole("button", { name: /Extrair currículo estruturado/i }),
    );
    expect(within(enCard).getByRole("alert").textContent).toContain(
      "modelo OpenRouter personalizado",
    );
    expect(extractMasterResumeMock).not.toHaveBeenCalled();

    // Seleciona preset Alta Precisão e executa extração
    fireEvent.change(modelSelect, {
      target: { value: "anthropic/claude-sonnet-4.5" },
    });
    expect(
      within(enCard).getByText(/Indicado para PDFs longos/i),
    ).toBeTruthy();

    fireEvent.click(
      within(enCard).getByRole("button", { name: /Extrair currículo estruturado/i }),
    );

    await waitFor(() => {
      expect(extractMasterResumeMock).toHaveBeenCalledWith("en", {
        model: "anthropic/claude-sonnet-4.5",
      });
      const status = within(enCard).getByRole("status").textContent ?? "";
      expect(status).toContain("Master EN estruturado em ResumeData");
      expect(status).toContain("anthropic/claude-sonnet-4.5");
      expect(status).toContain("Rust");
    });

    // Verifica visualização sob demanda de ResumeData no slot PT pronto
    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    getMasterResumeMock.mockResolvedValueOnce({
      ...ptReadySlot,
      structured_data: {
        personalInfo: { name: "Maria Silva", email: "maria@example.com" },
      },
    });
    fireEvent.click(within(ptCard).getByRole("button", { name: "Ver ResumeData" }));
    await waitFor(() => {
      expect(getMasterResumeMock).toHaveBeenCalledWith("pt");
      expect(within(ptCard).getByText(/"maria@example.com"/)).toBeTruthy();
    });
  });
});
