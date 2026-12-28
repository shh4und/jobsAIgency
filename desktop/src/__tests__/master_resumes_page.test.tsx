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
  translateMasterResumeMock,
  deleteMasterResumeMock,
} = vi.hoisted(() => ({
  listMasterResumesMock: vi.fn(),
  getMasterResumeMock: vi.fn(),
  uploadMasterResumeMock: vi.fn(),
  pasteMasterResumeMock: vi.fn(),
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
});
