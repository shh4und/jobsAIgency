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
import {
  FALLBACK_DEFAULT_TEMPLATE_SETTINGS,
  FALLBACK_TEMPLATE_PRESETS,
  MasterResumeEditor,
} from "../components/MasterResumeEditor";
import { ToastStack } from "../components/ToastStack";
import * as notifications from "../lib/notifications";
import type {
  MasterResumeSlot,
  MasterResumesListResponse,
  RecommendedModelPreset,
} from "../lib/types";
import { MasterResumesPage } from "../pages/MasterResumesPage";

const {
  listMasterResumesMock,
  getMasterResumeMock,
  extractMasterResumeMock,
  updateMasterResumeMock,
  previewMasterResumePdfMock,
  deleteMasterResumeMock,
  getSettingsMock,
} = vi.hoisted(() => ({
  listMasterResumesMock: vi.fn(),
  getMasterResumeMock: vi.fn(),
  extractMasterResumeMock: vi.fn(),
  updateMasterResumeMock: vi.fn(),
  previewMasterResumePdfMock: vi.fn(),
  deleteMasterResumeMock: vi.fn(),
  getSettingsMock: vi.fn(),
}));

vi.mock("../components/PdfViewer", () => ({
  PdfViewer: ({
    pdfBytes,
    url,
    className,
    fill,
    headerLeading,
    headerTrailing,
  }: {
    pdfBytes?: Uint8Array | null;
    url?: string;
    className?: string;
    fill?: boolean;
    headerLeading?: ReactNode;
    headerTrailing?: ReactNode;
  }) => (
    <div
      data-testid="pdf-viewer-unified"
      data-url={url ?? ""}
      data-bytes-len={pdfBytes ? pdfBytes.byteLength : 0}
      data-class={className ?? ""}
      data-fill={fill ? "true" : "false"}
    >
      <div data-testid="pdf-header-leading">{headerLeading}</div>
      <div data-testid="pdf-header-trailing">{headerTrailing}</div>
      <div>PDF Canvas Mock</div>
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
    extractMasterResume: extractMasterResumeMock,
    updateMasterResume: updateMasterResumeMock,
    previewMasterResumePdf: previewMasterResumePdfMock,
    getMasterResumePdfUrl: (slot: string, v?: string | number) =>
      `/api/master-resumes/${slot}/pdf${v ? `?v=${v}` : ""}`,
    deleteMasterResume: deleteMasterResumeMock,
    getSettings: getSettingsMock,
  },
}));

const sampleModels: RecommendedModelPreset[] = [
  {
    id: "recommended",
    model: "anthropic/claude-haiku-5.5",
    label: "Recomendado (Equilíbrio)",
    tier: "recommended",
    description: "Ótimo equilíbrio entre custo e precisão.",
    estimated_cost_usd: 0.002,
    is_default: true,
    supports_json_mode: true,
  },
  {
    id: "high_precision",
    model: "anthropic/claude-sonnet-4.5",
    label: "Alta Precisão",
    tier: "high_precision",
    description: "Ideal para layouts complexos.",
    estimated_cost_usd: 0.015,
    is_default: false,
    supports_json_mode: true,
  },
];

const richStructuredData = {
  personalInfo: {
    name: "Maria Silva",
    title: "Engenheira de Software",
    email: "maria@example.com",
    phone: "+55 11 99999-0000",
    location: "São Paulo, Brasil",
  },
  summary: "Especialista em Python e React.",
  workExperience: [
    {
      id: 1,
      title: "Senior Engineer",
      company: "Acme",
      location: "Remoto",
      years: "2022 - Atual",
      description: ["Construiu pipeline assíncrono."],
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
      role: "Autora",
      years: "2025",
      github: "https://github.com/maria/openmonitor",
      website: null,
      description: ["Observabilidade leve."],
      descriptionStyles: ["bullet"],
    },
  ],
  additional: {
    technicalSkills: ["Linguagens: Python, TypeScript"],
    languages: ["Português (Nativo)", "Inglês (Fluente)"],
    certificationsTraining: ["AWS Solutions Architect"],
    awards: [],
  },
  sectionMeta: [
    {
      id: "personalInfo",
      key: "personalInfo",
      displayName: "Informações Pessoais",
      sectionType: "personalInfo" as const,
      isDefault: true,
      isVisible: true,
      order: 0,
    },
    {
      id: "summary",
      key: "summary",
      displayName: "Resumo",
      sectionType: "text" as const,
      isDefault: true,
      isVisible: true,
      order: 1,
    },
    {
      id: "workExperience",
      key: "workExperience",
      displayName: "Experiência",
      sectionType: "itemList" as const,
      isDefault: true,
      isVisible: true,
      order: 2,
    },
    {
      id: "education",
      key: "education",
      displayName: "Formação",
      sectionType: "itemList" as const,
      isDefault: true,
      isVisible: true,
      order: 3,
    },
    {
      id: "personalProjects",
      key: "personalProjects",
      displayName: "Projetos",
      sectionType: "itemList" as const,
      isDefault: true,
      isVisible: true,
      order: 4,
    },
    {
      id: "additional",
      key: "additional",
      displayName: "Habilidades e Prêmios",
      sectionType: "stringList" as const,
      isDefault: true,
      isVisible: true,
      order: 5,
    },
    {
      id: "publications",
      key: "publications",
      displayName: "Publicações",
      sectionType: "itemList" as const,
      isDefault: false,
      isVisible: true,
      order: 6,
    },
    {
      id: "emptyCustom",
      key: "emptyCustom",
      displayName: "Voluntariado",
      sectionType: "text" as const,
      isDefault: false,
      isVisible: true,
      order: 7,
    },
  ],
  customSections: {
    publications: {
      sectionType: "itemList" as const,
      items: [
        {
          id: 1,
          title: "Artigo de Sistemas Distribuídos",
          subtitle: "SBC",
          location: "São Paulo",
          years: "2024",
          description: [],
        },
      ],
    },
  },
};

const ptNeedsReviewSlot: MasterResumeSlot = {
  slot: "pt",
  language: "pt-BR",
  label: "Master PT-BR",
  description: "Usado automaticamente para vagas em português.",
  status: "needs_review",
  is_reviewed: false,
  title: "CV Principal PT",
  source_filename: "cv_pt.pdf",
  has_raw_text: true,
  raw_text_length: 1200,
  raw_text_preview: "# Maria Silva",
  has_structured_data: true,
  structured_summary: {
    name: "Maria Silva",
    headline: "Engenheira de Software",
    experience_count: 1,
    education_count: 1,
    projects_count: 1,
    skills_count: 2,
  },
  structured_data: richStructuredData,
  content_hash: "pt-hash-1",
  legacy_resume_id: null,
  created_at: "2026-12-28T10:00:00Z",
  updated_at: "2026-12-28T12:00:00Z",
  can_translate_from_other: false,
  other_slot: "en",
};

const enReadySlot: MasterResumeSlot = {
  slot: "en",
  language: "en",
  label: "Master EN",
  description: "Usado automaticamente para vagas em inglês.",
  status: "ready",
  is_reviewed: true,
  title: "Main EN Resume",
  source_filename: "cv_en.pdf",
  has_raw_text: true,
  raw_text_length: 1100,
  raw_text_preview: "# Maria Silva",
  has_structured_data: true,
  structured_summary: {
    name: "Maria Silva",
    headline: "Software Engineer",
    experience_count: 1,
    education_count: 1,
    projects_count: 1,
    skills_count: 2,
  },
  structured_data: richStructuredData,
  content_hash: "en-hash-1",
  legacy_resume_id: null,
  created_at: "2026-12-28T10:00:00Z",
  updated_at: "2026-12-28T12:00:00Z",
  can_translate_from_other: false,
  other_slot: "pt",
};

const listPayload: MasterResumesListResponse = {
  slots: [ptNeedsReviewSlot, enReadySlot],
  ready_count: 1,
  needs_review_count: 1,
  limits: {
    allowed_extensions: [".docx", ".md", ".pdf", ".txt"],
    max_upload_bytes: 5 * 1024 * 1024,
    max_text_chars: 120_000,
    min_text_chars: 30,
  },
  default_translation_model: "anthropic/claude-haiku-5.5",
  default_extraction_model: "anthropic/claude-haiku-5.5",
  recommended_extraction_models: sampleModels,
};

function ToastHost() {
  const { toasts } = notifications.useNotifications();
  return <ToastStack toasts={toasts} onNavigateAction={vi.fn()} />;
}

describe("UX-4D: MasterResumesPage & MasterResumeEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    notifications.resetNotificationsStoreForTests();
    listMasterResumesMock.mockResolvedValue(listPayload);
    getMasterResumeMock.mockResolvedValue(ptNeedsReviewSlot);
    previewMasterResumePdfMock.mockResolvedValue(
      new Uint8Array([37, 80, 68, 70, 45, 49, 46, 52]),
    );
    getSettingsMock.mockResolvedValue({ PDF_ENGINE: "auto" });
  });

  afterEach(() => {
    cleanup();
    notifications.resetNotificationsStoreForTests();
  });

  it("removes redundant footer, places Atualizar in top bar, promotes needs_review above preview without duplicating CTA, and collapses PDF previews by default", async () => {
    render(
      <>
        <MasterResumesPage />
        <ToastHost />
      </>,
    );

    await waitFor(() => {
      expect(screen.getByText("1/2 slots prontos")).toBeTruthy();
    });

    // Sem <footer> redundante; Atualizar fica na barra leve no topo
    expect(document.querySelector("footer")).toBeNull();
    const topBar = screen.getByLabelText("Resumo dos currículos Master");
    expect(within(topBar).getByText("1/2 slots prontos")).toBeTruthy();
    expect(within(topBar).getByText("1 aguardando revisão")).toBeTruthy();
    fireEvent.click(within(topBar).getByRole("button", { name: "Atualizar" }));
    await waitFor(() => {
      expect(listMasterResumesMock).toHaveBeenCalledTimes(2);
    });

    // Nenhum PdfViewer h-[480px] aberto por padrão (zero scroll trap duplo)
    expect(screen.queryByTestId("pdf-viewer-unified")).toBeNull();

    // No slot needs_review: alerta promovido ACIMA do preview e sem botão "Revisar" duplicado no header
    const ptCard = screen.getByRole("region", { name: "Master PT-BR" });
    expect(within(ptCard).queryByRole("button", { name: /^Revisar$/ })).toBeNull();
    expect(within(ptCard).queryByRole("button", { name: /^Editar$/ })).toBeNull();
    expect(
      within(ptCard).getByRole("button", {
        name: /Revisar Template & Marcar como Pronto/i,
      }),
    ).toBeTruthy();

    const reviewBanner = within(ptCard).getByLabelText(
      "Revisão pendente para Master PT-BR",
    );
    const previewContainer = within(ptCard).getByLabelText(
      "Preview PDF de Master PT-BR",
    );
    expect(
      Boolean(
        reviewBanner.compareDocumentPosition(previewContainer) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ).toBe(true);

    // Expandir preview sob demanda usa PdfViewer com headerLeading/headerTrailing unificados (e não h-[480px])
    fireEvent.click(
      within(ptCard).getByRole("button", { name: /Expandir preview PDF/i }),
    );
    const viewer = within(ptCard).getByTestId("pdf-viewer-unified");
    expect(viewer.getAttribute("data-class")).not.toContain("h-[480px]");
    expect(
      within(viewer).getByTestId("pdf-header-leading").textContent,
    ).toContain("Preview PDF");
    expect(
      within(viewer).getByTestId("pdf-header-trailing").textContent,
    ).toContain("Recolher preview");

    // Abrir modal em tela cheia com PdfViewer unificado e fechar com Esc
    fireEvent.click(
      within(viewer).getByRole("button", { name: /Tela cheia/i }),
    );
    const fullscreenDialog = screen.getByRole("dialog", {
      name: /Preview PDF em tela cheia de Master PT-BR/i,
    });
    expect(
      within(fullscreenDialog).getByTestId("pdf-viewer-unified").getAttribute("data-fill"),
    ).toBe("true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(
      screen.queryByRole("dialog", {
        name: /Preview PDF em tela cheia de Master PT-BR/i,
      }),
    ).toBeNull();

    // Recolher preview volta ao estado compacto
    fireEvent.click(
      within(viewer).getByRole("button", { name: /Recolher preview/i }),
    );
    expect(within(ptCard).queryByTestId("pdf-viewer-unified")).toBeNull();
  });

  it("guards isDirty on 'Voltar aos slots' with Continuar editando and Descartar e voltar", async () => {
    const onClose = vi.fn();
    render(
      <>
        <MasterResumeEditor
          slot={ptNeedsReviewSlot}
          templatePresets={FALLBACK_TEMPLATE_PRESETS}
          defaultTemplateSettings={FALLBACK_DEFAULT_TEMPLATE_SETTINGS}
          defaultExtractionModel="anthropic/claude-haiku-5.5"
          recommendedExtractionModels={sampleModels}
          onClose={onClose}
          onSaved={vi.fn()}
        />
        <ToastHost />
      </>,
    );

    // Sem alterações pendentes, voltar fecha imediatamente
    fireEvent.click(screen.getByRole("button", { name: /Voltar aos slots/i }));
    expect(onClose).toHaveBeenCalledTimes(1);
    onClose.mockClear();

    // Faz uma edição para marcar isDirty = true
    const nameInput = screen.getByLabelText("Nome completo");
    fireEvent.change(nameInput, { target: { value: "Maria Clara Silva" } });
    expect(screen.getByText(/Não salvo/i)).toBeTruthy();

    // Clicar "Voltar aos slots" abre modal de confirmação em vez de descartar silenciosamente
    fireEvent.click(screen.getByRole("button", { name: /Voltar aos slots/i }));
    expect(onClose).not.toHaveBeenCalled();

    const dialog = screen.getByRole("dialog", { name: /Alterações não salvas/i });
    expect(dialog).toBeTruthy();

    // "Continuar editando" mantém o editor aberto e preserva a alteração
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Continuar editando" }),
    );
    expect(screen.queryByRole("dialog", { name: /Alterações não salvas/i })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    expect((screen.getByLabelText("Nome completo") as HTMLInputElement).value).toBe(
      "Maria Clara Silva",
    );

    // Reabre e clica "Descartar e voltar" -> chama onClose
    fireEvent.click(screen.getByRole("button", { name: /Voltar aos slots/i }));
    const dialog2 = screen.getByRole("dialog", { name: /Alterações não salvas/i });
    fireEvent.click(
      within(dialog2).getByRole("button", { name: "Descartar e voltar" }),
    );
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("starts secondary sections collapsed, provides Expandir tudo / Recolher tudo, removes dead 'aba JSON' copy, and unifies PdfViewer toolbar", async () => {
    render(
      <>
        <MasterResumeEditor
          slot={ptNeedsReviewSlot}
          templatePresets={FALLBACK_TEMPLATE_PRESETS}
          defaultTemplateSettings={FALLBACK_DEFAULT_TEMPLATE_SETTINGS}
          defaultExtractionModel="anthropic/claude-haiku-5.5"
          recommendedExtractionModels={sampleModels}
          onClose={vi.fn()}
          onSaved={vi.fn()}
        />
        <ToastHost />
      </>,
    );

    // Primárias iniciam expandidas (Cabeçalho & Contato, Resumo, Experiência)
    expect(screen.getByLabelText("Nome completo")).toBeTruthy();
    expect(screen.getByLabelText("Resumo profissional")).toBeTruthy();
    expect(screen.getByLabelText("Cargo da experiência 1")).toBeTruthy();

    // Secundárias iniciam recolhidas (Formação, Projetos, Habilidades e Prêmios, Custom)
    expect(screen.queryByPlaceholderText("Instituição")).toBeNull();
    expect(screen.queryByPlaceholderText("Nome do projeto")).toBeNull();
    expect(screen.queryByText("Habilidades Técnicas")).toBeNull();
    expect(screen.queryByDisplayValue("Artigo de Sistemas Distribuídos")).toBeNull();

    // Botão "Expandir tudo" no topo expande todas as seções e alterna para "Recolher tudo"
    const toggleAllBtn = screen.getByRole("button", { name: "Expandir tudo" });
    fireEvent.click(toggleAllBtn);

    expect(screen.getByPlaceholderText("Instituição")).toBeTruthy();
    expect(screen.getByPlaceholderText("Nome do projeto")).toBeTruthy();
    expect(screen.getByText("Habilidades Técnicas")).toBeTruthy();
    expect(screen.getByDisplayValue("Artigo de Sistemas Distribuídos")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Recolher tudo" })).toBeTruthy();

    // Nenhuma referência morta à "aba JSON" em seções personalizadas (nem vazia nem itemList)
    expect(document.body.textContent ?? "").not.toMatch(/aba JSON/i);

    // Clicar "Recolher tudo" recolhe todas as seções
    fireEvent.click(screen.getByRole("button", { name: "Recolher tudo" }));
    expect(screen.queryByLabelText("Nome completo")).toBeNull();
    expect(screen.queryByLabelText("Resumo profissional")).toBeNull();
    expect(screen.getByRole("button", { name: "Expandir tudo" })).toBeTruthy();

    // PdfViewer no editor usa headerLeading e headerTrailing unificados
    await waitFor(
      () => {
        const viewer = screen.getByTestId("pdf-viewer-unified");
        expect(
          within(viewer).getByTestId("pdf-header-leading").textContent,
        ).toContain("Preview PDF");
        expect(
          within(viewer).getByTestId("pdf-header-trailing").textContent,
        ).toContain("Baixar PDF");
      },
      { timeout: 2500 },
    );
  });

  it("uses shared ExtractionModelPicker in MasterResumeEditor Re-extrair modal and migrates confirmations to ToastStack while keeping errors inline", async () => {
    const pushSpy = vi.spyOn(notifications, "pushNotification");
    updateMasterResumeMock.mockRejectedValueOnce(new Error("Erro de escrita no banco"));
    extractMasterResumeMock.mockResolvedValueOnce({
      slot: {
        ...ptNeedsReviewSlot,
        status: "needs_review",
      },
      extraction: {
        slot: "pt",
        model: "anthropic/claude-sonnet-4.5",
        warnings: [],
        grounding: {
          strict_checks_passed: true,
          stripped_ungrounded_contacts: [],
          ungrounded_dates: [],
          ungrounded_entities: [],
          removed_ungrounded_skills: [],
        },
        summary: ptNeedsReviewSlot.structured_summary,
        llm_usage: [],
      },
    });

    render(
      <>
        <MasterResumeEditor
          slot={ptNeedsReviewSlot}
          templatePresets={FALLBACK_TEMPLATE_PRESETS}
          defaultTemplateSettings={FALLBACK_DEFAULT_TEMPLATE_SETTINGS}
          defaultExtractionModel="anthropic/claude-haiku-5.5"
          recommendedExtractionModels={sampleModels}
          onClose={vi.fn()}
          onSaved={vi.fn()}
        />
        <ToastHost />
      </>,
    );

    // Erro de salvamento permanece visível inline (role="alert")
    fireEvent.click(
      screen.getByRole("button", { name: /Salvar & Marcar como Pronto/i }),
    );
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain(
        "Erro de escrita no banco",
      );
    });

    // Re-extrair no editor usa <ExtractionModelPicker /> compartilhado e emite ToastStack
    fireEvent.click(screen.getByRole("button", { name: "Re-extrair" }));
    const reextractDialog = screen.getByRole("dialog", {
      name: "Re-extrair Master PT-BR",
    });
    const pickerTrigger = within(reextractDialog).getByLabelText(
      "Modelo OpenRouter para re-extração",
    );
    fireEvent.click(pickerTrigger);
    fireEvent.click(
      screen.getByRole("option", {
        name: /Alta Precisão .* anthropic\/claude-sonnet-4\.5/i,
      }),
    );
    fireEvent.click(
      within(reextractDialog).getByRole("button", {
        name: /Re-extrair currículo \(LLM\)/i,
      }),
    );

    await waitFor(() => {
      expect(extractMasterResumeMock).toHaveBeenCalledWith("pt", {
        model: "anthropic/claude-sonnet-4.5",
      });
      expect(pushSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: "success",
          title: expect.stringContaining("re-extraído"),
        }),
      );
    });
  });
});
