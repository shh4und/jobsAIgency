import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastStack } from "../components/ToastStack";
import {
  resetNotificationsStoreForTests,
  useNotifications,
} from "../lib/notifications";
import type {
  MasterResumeExtractResponse,
  MasterResumeIngestResponse,
  MasterResumeSlot,
  MasterResumeTranslateResponse,
  MasterResumesListResponse,
} from "../lib/types";
import { MasterResumesPage } from "../pages/MasterResumesPage";

function TestHarness() {
  const { toasts } = useNotifications();
  return (
    <>
      <MasterResumesPage />
      <ToastStack toasts={toasts} onNavigateAction={vi.fn()} />
    </>
  );
}

const {
  listMasterResumesMock,
  getMasterResumeMock,
  uploadMasterResumeMock,
  pasteMasterResumeMock,
  extractMasterResumeMock,
  translateMasterResumeMock,
  updateMasterResumeMock,
  previewMasterResumeHtmlMock,
  previewMasterResumePdfMock,
  deleteMasterResumeMock,
} = vi.hoisted(() => ({
  listMasterResumesMock: vi.fn(),
  getMasterResumeMock: vi.fn(),
  uploadMasterResumeMock: vi.fn(),
  pasteMasterResumeMock: vi.fn(),
  extractMasterResumeMock: vi.fn(),
  translateMasterResumeMock: vi.fn(),
  updateMasterResumeMock: vi.fn(),
  previewMasterResumeHtmlMock: vi.fn(),
  previewMasterResumePdfMock: vi.fn(),
  deleteMasterResumeMock: vi.fn(),
}));

vi.mock("../components/PdfViewer", () => ({
  PdfViewer: ({
    pdfBytes,
    url,
    className,
    headerLeading,
    headerTrailing,
  }: {
    pdfBytes?: Uint8Array | null;
    url?: string;
    className?: string;
    headerLeading?: ReactNode;
    headerTrailing?: ReactNode;
  }) => (
    <div
      data-testid="mock-pdf-viewer"
      data-bytes-len={pdfBytes ? pdfBytes.byteLength : 0}
      data-url={url ?? ""}
      data-class={className ?? ""}
    >
      <div data-testid="mock-pdf-header-leading">{headerLeading}</div>
      <div data-testid="mock-pdf-header-trailing">{headerTrailing}</div>
      PDF Preview Mock
    </div>
  ),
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
    updateMasterResume: updateMasterResumeMock,
    previewMasterResumeHtml: previewMasterResumeHtmlMock,
    previewMasterResumePdf: previewMasterResumePdfMock,
    getMasterResumePdfUrl: (slot: string, v?: string | number) =>
      `/api/master-resumes/${slot}/pdf${v ? `?v=${v}` : ""}`,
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
    resetNotificationsStoreForTests();
    listMasterResumesMock.mockResolvedValue(baseListResponse);
    getMasterResumeMock.mockResolvedValue({
      ...ptReadySlot,
      raw_text: "# Maria Silva\nEngenheira de Software — texto completo",
    });
  });

  afterEach(() => {
    cleanup();
    resetNotificationsStoreForTests();
  });

  it("renders both PT-BR and EN slots with header actions, inline title rename, collapsed input on ready slots, and outgoing PT->EN translation", async () => {
    updateMasterResumeMock.mockResolvedValueOnce({
      saved: true,
      slot: { ...ptReadySlot, title: "CV Backend PT" },
    });

    render(<MasterResumesPage />);

    await waitFor(() => {
      expect(screen.getByText("1/2 slots prontos")).toBeTruthy();
    });

    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    const enCard = screen.getByRole("region", { name: "Master EN" });

    expect(within(ptCard).getByText("Pronto")).toBeTruthy();
    expect(within(ptCard).getByText("Maria Silva")).toBeTruthy();
    expect(within(enCard).getByText("Vazio")).toBeTruthy();

    // Nome do arquivo fonte (.pdf/.json) não polui o card; ações Editar/Re-extrair ficam no header
    expect(within(ptCard).queryByText("(cv_pt.pdf)")).toBeNull();
    expect(within(ptCard).getByRole("button", { name: "Editar" })).toBeTruthy();
    expect(within(ptCard).getByRole("button", { name: "Re-extrair" })).toBeTruthy();
    expect(within(ptCard).getByRole("button", { name: "Limpar" })).toBeTruthy();

    // Renomear título inline via ícone de lápis
    fireEvent.click(within(ptCard).getByRole("button", { name: "Renomear Master PT-BR" }));
    const titleInput = within(ptCard).getByLabelText("Editar título de Master PT-BR");
    fireEvent.change(titleInput, { target: { value: "CV Backend PT" } });
    fireEvent.click(within(ptCard).getByRole("button", { name: "Salvar título" }));
    await waitFor(() => {
      expect(updateMasterResumeMock).toHaveBeenCalledWith("pt", {
        title: "CV Backend PT",
      });
    });

    // Slot pronto mantém painel de Upload/Colar/Traduzir recolhido por padrão; expandir revela Traduzir -> EN
    expect(within(ptCard).queryByRole("tab", { name: "Upload" })).toBeNull();
    fireEvent.click(
      within(ptCard).getByRole("button", {
        name: /Substituir currículo ou traduzir para Inglês/i,
      }),
    );
    const ptTranslateTab = within(ptCard).getByRole("tab", { name: /Traduzir → EN/i });
    expect((ptTranslateTab as HTMLButtonElement).disabled).toBe(false);

    // Slot EN vazio já abre expandido com Traduzir habilitado a partir de PT
    const enTranslateTab = within(enCard).getByRole("tab", { name: "Traduzir" });
    expect((enTranslateTab as HTMLButtonElement).disabled).toBe(false);

    // Preview do Master CV inicia recolhido (compacto) para evitar scroll trap duplo;
    // expandir sob demanda monta o PdfViewer com toolbar unificada.
    expect(within(ptCard).queryByTestId("mock-pdf-viewer")).toBeNull();
    fireEvent.click(
      within(ptCard).getByRole("button", { name: /Expandir preview PDF/i }),
    );
    expect(within(ptCard).getByTestId("mock-pdf-viewer")).toBeTruthy();
    expect(within(ptCard).queryByRole("button", { name: "Ver texto bruto" })).toBeNull();
    expect(within(ptCard).queryByRole("button", { name: "Ver ResumeData" })).toBeNull();
    expect(within(enCard).queryByTestId("mock-pdf-viewer")).toBeNull();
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

    render(<TestHarness />);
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

    // PDF válido chama uploadMasterResume e notifica via ToastStack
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
      expect(screen.getByRole("status").textContent).toContain("65 palavras");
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

    render(<TestHarness />);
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

    // Traduzir do slot PT usando o Select temático
    fireEvent.click(within(enCard).getByRole("tab", { name: "Traduzir" }));
    fireEvent.click(within(enCard).getByLabelText("Modelo OpenRouter (opcional)"));
    fireEvent.click(
      screen.getByRole("option", { name: /Recomendado .* google\/gemini-2\.5-flash/i }),
    );
    fireEvent.click(
      within(enCard).getByRole("button", { name: /Gerar versão em Inglês/i }),
    );

    await waitFor(() => {
      expect(translateMasterResumeMock).toHaveBeenCalledWith("en", {
        model: "google/gemini-2.5-flash",
      });
      const toasts = screen.getAllByRole("status").map((el) => el.textContent ?? "").join(" ");
      expect(toasts).toContain("Master EN gerado a partir de Master PT-BR");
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

    render(<TestHarness />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Master EN" })).toBeTruthy();
    });

    const enCard = screen.getByRole("region", { name: "Master EN" });
    const modelSelectTrigger = within(enCard).getByLabelText(
      "Modelo OpenRouter para extração",
    );
    expect(modelSelectTrigger.textContent).toContain("google/gemini-2.5-flash");

    // Seleciona modelo personalizado vazio -> erro client-side
    fireEvent.click(modelSelectTrigger);
    fireEvent.click(
      screen.getByRole("option", { name: /Outro modelo OpenRouter/i }),
    );
    fireEvent.click(
      within(enCard).getByRole("button", { name: /Extrair currículo estruturado/i }),
    );
    expect(within(enCard).getByRole("alert").textContent).toContain(
      "modelo OpenRouter personalizado",
    );
    expect(extractMasterResumeMock).not.toHaveBeenCalled();

    // Seleciona preset Alta Precisão e executa extração
    fireEvent.click(modelSelectTrigger);
    fireEvent.click(
      screen.getByRole("option", { name: /Alta Precisão .* anthropic\/claude-sonnet-4\.5/i }),
    );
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
      const note = within(enCard).getByRole("note").textContent ?? "";
      expect(note).toContain("Master EN estruturado em ResumeData");
      expect(note).toContain("anthropic/claude-sonnet-4.5");
      expect(note).toContain("Rust");
    });

    // Slot PT pronto permite expandir preview PDF sob demanda sem botão "Ver ResumeData"
    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    fireEvent.click(
      within(ptCard).getByRole("button", { name: /Expandir preview PDF/i }),
    );
    expect(within(ptCard).getByTestId("mock-pdf-viewer")).toBeTruthy();
    expect(within(ptCard).queryByRole("button", { name: "Ver ResumeData" })).toBeNull();
  });

  it("opens split-screen template & drag-and-drop review editor for needs_review slot, previews PDF/HTML, and marks slot Ready (FUT-2 Fluxo 3)", async () => {
    const ptNeedsReviewSlot: MasterResumeSlot = {
      ...ptReadySlot,
      status: "needs_review",
      is_reviewed: false,
      structured_data: {
        personalInfo: {
          name: "Maria Silva",
          title: "Engenheira de Software",
          email: "maria@example.com",
          phone: "+55 11 99999-0000",
          location: "São Paulo, Brasil",
        },
        summary: "Especialista em Python e sistemas distribuídos.",
        workExperience: [
          {
            id: 1,
            title: "Engenheira Backend",
            company: "Acme Tecnologia",
            location: "São Paulo",
            years: "2022 - Atual",
            description: ["Criou APIs em FastAPI."],
            descriptionStyles: ["bullet"],
            condensed: false,
          },
        ],
        education: [
          {
            id: 1,
            institution: "USP",
            degree: "Ciência da Computação",
            years: "2017 - 2021",
            description: null,
          },
        ],
        personalProjects: [
          {
            id: 1,
            name: "OpenMonitor",
            role: "Criadora",
            years: "2024",
            github: "https://github.com/mariasilva/openmonitor",
            website: null,
            description: ["Dashboard de observabilidade."],
            descriptionStyles: ["bullet"],
          },
        ],
        additional: {
          technicalSkills: ["Linguagens: Python, TypeScript"],
          languages: ["Português (Nativo)"],
          certificationsTraining: [],
          awards: [],
        },
        sectionMeta: [
          {
            id: "personalInfo",
            key: "personalInfo",
            displayName: "Informações Pessoais",
            sectionType: "personalInfo",
            isDefault: true,
            isVisible: true,
            order: 0,
          },
          {
            id: "summary",
            key: "summary",
            displayName: "Resumo",
            sectionType: "text",
            isDefault: true,
            isVisible: true,
            order: 1,
          },
          {
            id: "workExperience",
            key: "workExperience",
            displayName: "Experiência",
            sectionType: "itemList",
            isDefault: true,
            isVisible: true,
            order: 2,
          },
          {
            id: "education",
            key: "education",
            displayName: "Formação",
            sectionType: "itemList",
            isDefault: true,
            isVisible: true,
            order: 3,
          },
          {
            id: "personalProjects",
            key: "personalProjects",
            displayName: "Projetos",
            sectionType: "itemList",
            isDefault: true,
            isVisible: true,
            order: 4,
          },
          {
            id: "additional",
            key: "additional",
            displayName: "Habilidades e Prêmios",
            sectionType: "stringList",
            isDefault: true,
            isVisible: true,
            order: 5,
          },
        ],
        customSections: {},
      },
    };

    listMasterResumesMock.mockResolvedValue({
      ...baseListResponse,
      slots: [ptNeedsReviewSlot, enEmptySlot],
      ready_count: 0,
      needs_review_count: 1,
    });
    getMasterResumeMock.mockResolvedValueOnce(ptNeedsReviewSlot);
    previewMasterResumePdfMock.mockResolvedValue(
      new Uint8Array([37, 80, 68, 70, 45, 49, 46, 52]),
    );
    previewMasterResumeHtmlMock.mockResolvedValue({
      slot: "pt",
      html: "<!DOCTYPE html><html><body><h1>Maria Silva</h1></body></html>",
      template_settings: {
        template: "swiss-single",
        pageSize: "A4",
        margins: { top: 10, bottom: 10, left: 10, right: 10 },
        spacing: { section: 3, item: 2, lineHeight: 3 },
        fontSize: {
          base: 2,
          headerScale: 3,
          headerFont: "sans-serif",
          bodyFont: "sans-serif",
        },
        compactMode: false,
        showContactIcons: true,
        accentColor: "green",
        linkStyle: "url",
        listStyle: {
          skills: "pills",
          languages: "comma",
          certifications: "pills",
          awards: "pills",
        },
        photoSide: "right",
      },
    });
    updateMasterResumeMock.mockResolvedValueOnce({
      saved: true,
      slot: {
        ...ptNeedsReviewSlot,
        status: "ready",
        is_reviewed: true,
      },
    });

    render(<TestHarness />);

    await waitFor(() => {
      expect(screen.getByText("1 aguardando revisão")).toBeTruthy();
    });

    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    expect(within(ptCard).getByText("Aguardando revisão")).toBeTruthy();

    // Abre o editor split-screen
    fireEvent.click(
      within(ptCard).getByRole("button", {
        name: /Revisar Template & Marcar como Pronto/i,
      }),
    );

    await waitFor(() => {
      expect(
        screen.getByLabelText("Editor de template e revisão para Master PT-BR"),
      ).toBeTruthy();
    });

    // Preview PDF é renderizado via PdfViewer
    await waitFor(
      () => {
        expect(previewMasterResumePdfMock).toHaveBeenCalled();
        expect(screen.getByTestId("mock-pdf-viewer")).toBeTruthy();
      },
      { timeout: 2500 },
    );

    // Reordena seção Projetos para cima (antes de Formação)
    fireEvent.click(screen.getByRole("button", { name: "Subir seção Projetos" }));

    // Aba JSON e Preview HTML foram removidos; aba Template não menciona swiss-single
    expect(screen.queryByRole("tab", { name: "JSON" })).toBeNull();
    expect(screen.queryByRole("tab", { name: /Preview HTML/i })).toBeNull();

    // Aplica preset de estilo Padrão (substituiu Compacto 1 Página e o botão Restaurar padrão)
    fireEvent.click(screen.getByRole("tab", { name: /^Template$/i }));
    expect(screen.queryByRole("button", { name: /Restaurar padrão/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Compacto 1/i })).toBeNull();
    expect(screen.getByRole("button", { name: "Padrão" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Neutro" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Moderno Sans/i }));
    fireEvent.click(screen.getByRole("button", { name: "Padrão" }));

    // Salva e marca como Pronto -> notifica via ToastStack
    fireEvent.click(
      screen.getByRole("button", { name: /Salvar & Marcar como Pronto/i }),
    );

    await waitFor(() => {
      expect(updateMasterResumeMock).toHaveBeenCalledWith(
        "pt",
        expect.objectContaining({
          mark_ready: true,
          template_settings: expect.objectContaining({
            accentColor: "neutral",
            linkStyle: "url",
            listStyle: expect.objectContaining({
              skills: "pills",
              languages: "pills",
            }),
          }),
          structured_data: expect.objectContaining({
            sectionMeta: expect.arrayContaining([
              expect.objectContaining({ key: "personalProjects", order: 3 }),
              expect.objectContaining({ key: "education", order: 4 }),
            ]),
          }),
        }),
      );
      expect(screen.getByRole("status").textContent).toContain(
        "marcado como Pronto",
      );
    });
  });

  it("opens dedicated popup modals for Re-extrair and Limpar actions", async () => {
    deleteMasterResumeMock.mockResolvedValueOnce({ deleted: true, slot: "pt" });

    render(<MasterResumesPage />);
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Master PT-BR" })).toBeTruthy();
    });

    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });

    // Re-extrair abre popup modal centralizado
    fireEvent.click(within(ptCard).getByRole("button", { name: "Re-extrair" }));
    const reextractDialog = screen.getByRole("dialog", {
      name: "Re-extrair Master PT-BR",
    });
    expect(reextractDialog).toBeTruthy();
    expect(
      within(reextractDialog).getByRole("button", {
        name: /Re-extrair currículo \(LLM\)/i,
      }),
    ).toBeTruthy();
    fireEvent.click(within(reextractDialog).getByRole("button", { name: "Cancelar" }));
    expect(
      screen.queryByRole("dialog", { name: "Re-extrair Master PT-BR" }),
    ).toBeNull();

    // Limpar abre popup modal de confirmação
    fireEvent.click(within(ptCard).getByRole("button", { name: "Limpar" }));
    const clearDialog = screen.getByRole("dialog", {
      name: "Limpar Master PT-BR",
    });
    expect(clearDialog).toBeTruthy();
    fireEvent.click(
      within(clearDialog).getByRole("button", { name: "Confirmar limpeza" }),
    );

    await waitFor(() => {
      expect(deleteMasterResumeMock).toHaveBeenCalledWith("pt");
    });
  });
});
