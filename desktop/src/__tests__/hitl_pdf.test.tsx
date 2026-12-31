import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { getHitlOrigin, parseHitlReason } from "../lib/hitlParser";

const pdfjsMock = vi.hoisted(() => ({
  getDocument: vi.fn((_src?: unknown) => ({
    promise: Promise.resolve({
      numPages: 1,
      getPage: vi.fn(async () => ({
        getViewport: ({ scale }: { scale: number }) => ({
          width: 595 * scale,
          height: 842 * scale,
        }),
        render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
      })),
    }),
    destroy: vi.fn(async () => undefined),
  })),
}));

vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: pdfjsMock.getDocument,
}));

const apiMock = vi.hoisted(() => ({
  listJobs: vi.fn(),
  getJobDetail: vi.fn(),
  updateJobStatus: vi.fn(),
  reexportJobPdf: vi.fn(),
  getJobPdfUrl: vi.fn(
    (jobId: string, opts?: { cacheKey?: string | number | null }) =>
      `http://127.0.0.1:8788/api/jobs/${jobId}/pdf?v=${opts?.cacheKey ?? "1"}`,
  ),
}));

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, ...apiMock },
    getJobPdfUrl: apiMock.getJobPdfUrl,
  };
});

import { PdfViewer } from "../components/PdfViewer";
import { HitlReviewPage } from "../pages/HitlReviewPage";

describe("parseHitlReason", () => {
  it("extracts canonical blocker chips and quoted field names up to 6 items", () => {
    const reason =
      "Bloqueio detectado: CAPTCHA ativo e campos obrigatórios: Preferred Name, Export Controls, 'LinkedIn URL', `GitHub`. Também pede pretensão salarial e visa sponsorship para atuação remota nos EUA com verificação 2FA adicional.";
    const parsed = parseHitlReason(reason);

    expect(parsed.isTruncatable).toBe(true);
    expect(parsed.chips.length).toBeLessThanOrEqual(6);
    expect(parsed.chips).toContain("CAPTCHA");
    expect(parsed.chips).toContain("Preferred Name");
    expect(parsed.chips).toContain("Export Controls");
    expect(parsed.chips).toContain("Salário");
    expect(parsed.chips).toContain("Sponsorship");
  });

  it("extracts list items after explicit prefixes and stays non-truncatable for short reasons", () => {
    const parsed = parseHitlReason(
      "Missing fields: Start Date, Portfolio Link, Notice Period",
    );
    expect(parsed.isTruncatable).toBe(false);
    expect(parsed.chips).toEqual([
      "Start Date",
      "Portfolio Link",
      "Notice Period",
    ]);
  });

  it("handles empty reason cleanly", () => {
    expect(parseHitlReason("   ")).toEqual({
      summary: "",
      chips: [],
      isTruncatable: false,
    });
  });

  it("classifies HITL origin as apply vs triage based on CV/PDF presence", () => {
    expect(
      getHitlOrigin({ status: "HITL_PENDING", has_pdf: false, pdf_path: null }),
    ).toBe("triage");
    expect(
      getHitlOrigin({
        status: "HITL_PENDING",
        has_pdf: true,
        pdf_path: "data/cvs/cv.pdf",
      }),
    ).toBe("apply");
    expect(
      getHitlOrigin({ status: "CV_READY", has_pdf: false, pdf_path: null }),
    ).toBe("apply");
  });
});

describe("PdfViewer fit-width & custom zoom", () => {
  let fetchSpy: MockInstance<typeof globalThis.fetch>;
  let resizeCallback: ResizeObserverCallback | null = null;
  const originalResizeObserver = globalThis.ResizeObserver;

  beforeEach(() => {
    vi.clearAllMocks();
    resizeCallback = null;
    fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      }),
    );

    class MockResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        resizeCallback = cb;
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    globalThis.ResizeObserver =
      MockResizeObserver as unknown as typeof ResizeObserver;
  });

  afterEach(() => {
    fetchSpy.mockRestore();
    globalThis.ResizeObserver = originalResizeObserver;
    cleanup();
  });

  it("computes fit-width scale from container width and toggles custom zoom vs Ajustar", async () => {
    render(<PdfViewer url="http://127.0.0.1:8788/api/jobs/j1/pdf" />);

    await waitFor(() => {
      expect(screen.getByText("1 página")).toBeTruthy();
    });

    const viewer = screen.getByTestId("pdf-viewer");
    expect(viewer.getAttribute("data-zoom-mode")).toBe("fit-width");

    // Simulate container width = 500px -> (500 - 24) / 595 = 0.80
    act(() => {
      resizeCallback?.(
        [
          {
            contentRect: { width: 500, height: 700 },
          } as unknown as ResizeObserverEntry,
        ],
        {} as ResizeObserver,
      );
    });

    await waitFor(() => {
      expect(viewer.getAttribute("data-scale")).toBe("0.80");
      expect(screen.getByText("80%")).toBeTruthy();
    });

    // Clicking '+' switches to custom zoom
    fireEvent.click(screen.getByLabelText("Aumentar zoom"));
    expect(viewer.getAttribute("data-zoom-mode")).toBe("custom");
    expect(viewer.getAttribute("data-scale")).toBe("0.95");
    expect(screen.getByText("95%")).toBeTruthy();

    // Clicking 'Ajustar' returns to fit-width
    fireEvent.click(screen.getByRole("button", { name: /Ajustar/i }));
    expect(viewer.getAttribute("data-zoom-mode")).toBe("fit-width");
    expect(viewer.getAttribute("data-scale")).toBe("0.80");
  });

  it("double-buffers pdfBytes updates without blanking existing canvases or flashing loading", async () => {
    const firstBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x31]);
    const secondBytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x32]);

    let resolveSecondDoc!: (doc: unknown) => void;
    const secondDocPromise = new Promise((resolve) => {
      resolveSecondDoc = resolve;
    });

    pdfjsMock.getDocument
      .mockImplementationOnce(() => ({
        promise: Promise.resolve({
          numPages: 1,
          getPage: vi.fn(async () => ({
            getViewport: ({ scale }: { scale: number }) => ({
              width: 595 * scale,
              height: 842 * scale,
            }),
            render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
          })),
        }),
        destroy: vi.fn(async () => undefined),
      }))
      .mockImplementationOnce(() => ({
        promise: secondDocPromise as never,
        destroy: vi.fn(async () => undefined),
      }));

    const { rerender, container } = render(<PdfViewer pdfBytes={firstBytes} />);

    await waitFor(() => {
      expect(container.querySelectorAll("canvas").length).toBe(1);
    });
    const firstCanvas = container.querySelector("canvas");
    expect(screen.queryByText("Renderizando PDF...")).toBeNull();

    // Update pdfBytes while second document is still loading
    rerender(<PdfViewer pdfBytes={secondBytes} />);

    // Existing canvas stays mounted and no loading overlay flashes
    expect(container.querySelectorAll("canvas").length).toBe(1);
    expect(container.querySelector("canvas")).toBe(firstCanvas);
    expect(screen.queryByText("Renderizando PDF...")).toBeNull();

    // Resolve second document (2 pages) and verify atomic canvas swap
    await act(async () => {
      resolveSecondDoc({
        numPages: 2,
        getPage: vi.fn(async () => ({
          getViewport: ({ scale }: { scale: number }) => ({
            width: 595 * scale,
            height: 842 * scale,
          }),
          render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
        })),
      });
    });

    await waitFor(() => {
      expect(container.querySelectorAll("canvas").length).toBe(2);
      expect(screen.getByText("2 páginas")).toBeTruthy();
    });
    expect(screen.queryByText("Renderizando PDF...")).toBeNull();
  });

  it("renders unified toolbar when headerLeading is provided", async () => {
    render(
      <PdfViewer
        url="http://127.0.0.1:8788/api/jobs/j1/pdf"
        headerLeading={<span>Currículo PDF</span>}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Currículo PDF")).toBeTruthy();
      expect(screen.getByText("1 página")).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: /Ajustar/i })).toBeTruthy();
  });
});

describe("HitlReviewPage UX redesign: compact header, sub-tabs, mini-popovers, collapsible queue & shortcuts", () => {
  let fetchSpy: MockInstance<typeof globalThis.fetch>;

  const longReason =
    "Formulário bloqueado por CAPTCHA e campos obrigatórios: Preferred Name, Export Controls. O portal também exige confirmação manual de pretensão salarial e autorização de trabalho antes de prosseguir para o envio final.";

  const job1 = {
    id: "job-long-1",
    canonical_url: "https://example.com/jobs/1",
    source_platform: "greenhouse" as const,
    title: "Staff Backend Engineer",
    company: "Canonical",
    status: "HITL_PENDING" as const,
    match_score: 91,
    ats_score: 89,
    ats_details: { tailored_resume_id: "res-1" },
    missing_requirements: ["Rust", "Kubernetes"],
    triage_reasoning: "Alinhamento forte em Python e sistemas distribuídos.",
    pdf_path: "data/cvs/curriculo_job-long-1.pdf",
    has_pdf: true,
    hitl_reason: longReason,
    hitl_url: "https://boards.greenhouse.io/canonical/jobs/1/apply",
    applied_at: null,
    last_error: "Timeout ao aguardar confirmação de captcha",
    created_at: "2026-12-20T10:00:00Z",
    updated_at: "2026-12-20T10:15:00Z",
    raw_jd_length: 90,
  };

  const job2 = {
    ...job1,
    id: "job-long-2",
    canonical_url: "https://example.com/jobs/2",
    hitl_url: "https://example.com/jobs/2",
    title: "Principal Platform Engineer",
    company: "Datadog",
    hitl_reason: "Pergunta sobre pretensão salarial",
    last_error: null,
    missing_requirements: [],
    triage_reasoning: "Ótimo match em observabilidade.",
  };

  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      }),
    );

    apiMock.listJobs.mockResolvedValue({
      items: [job1, job2],
      total: 2,
      limit: 100,
      offset: 0,
    });
    apiMock.getJobDetail.mockImplementation(async (id: string) =>
      id === job2.id
        ? { ...job2, raw_jd: "Design high-throughput telemetry pipelines." }
        : { ...job1, raw_jd: "Build resilient distributed systems in Python." },
    );
    apiMock.updateJobStatus.mockResolvedValue({ ...job1, status: "APPLIED" });
    apiMock.reexportJobPdf.mockResolvedValue({
      job_id: job1.id,
      pdf_path: job1.pdf_path,
      bytes: 42000,
    });
  });

  afterEach(() => {
    fetchSpy.mockRestore();
    cleanup();
  });

  it("renders unified blocker banner, sub-tabs, domain verbs, and workspace mode switcher", async () => {
    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getAllByText("CAPTCHA").length).toBeGreaterThan(0);
      expect(screen.getByText("Preferred Name")).toBeTruthy();
      expect(screen.getByText("Export Controls")).toBeTruthy();
      expect(screen.getAllByText("Salário").length).toBeGreaterThan(0);
    });

    // Unified banner shows technical error indicator and expands both reason + last_error
    expect(screen.getByText("Erro técnico")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Expandir$/i }));
    expect(screen.getByRole("button", { name: /^Recolher$/i })).toBeTruthy();
    expect(
      screen.getByText("Timeout ao aguardar confirmação de captcha"),
    ).toBeTruthy();

    // Clean domain verbs with tooltips preserving internal enums (Retentar agente kept visible)
    expect(screen.getByText("Confirmar envio").closest("button")?.title).toBe(
      "Marcar vaga como APPLIED",
    );
    expect(screen.getByText("Retentar agente").closest("button")?.title).toBe(
      "Executar apply --retry-hitl para esta vaga",
    );
    expect(screen.getByText("Descartar").closest("button")?.title).toBe(
      "Mover vaga para TRIAGED_OUT",
    );

    // JD sub-tab is active by default; Triagem & Gaps sub-tab reveals reasoning & missing requirements
    expect(
      screen.getByText("Build resilient distributed systems in Python."),
    ).toBeTruthy();
    expect(
      screen.queryByText("Alinhamento forte em Python e sistemas distribuídos."),
    ).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: /Triagem & Gaps/i }));
    expect(
      screen.getByText("Alinhamento forte em Python e sistemas distribuídos."),
    ).toBeTruthy();
    expect(screen.getByText("Rust")).toBeTruthy();
    expect(screen.getByText("Kubernetes")).toBeTruthy();

    // Switch to PDF-only mode hides JD tablist; switch to JD-only hides PDF viewer
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    expect(screen.queryByRole("tab", { name: "Job Description" })).toBeNull();
    expect(screen.getByTestId("pdf-viewer")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "JD" }));
    expect(screen.getByRole("tab", { name: "Job Description" })).toBeTruthy();
    expect(screen.queryByTestId("pdf-viewer")).toBeNull();
  });

  it("uses mini-popovers with optional notes for Confirmar envio and Descartar, and supports Escape to cancel", async () => {
    const onSummaryChanged = vi.fn();

    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={onSummaryChanged}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Confirmar envio")).toBeTruthy();
    });

    // Open Confirmar envio popover and cancel via Escape (also verify shortcuts paused)
    fireEvent.click(screen.getByText("Confirmar envio"));
    const noteInput = screen.getByLabelText("Nota opcional");
    fireEvent.keyDown(noteInput, { key: "j" });
    expect(
      screen.getByText("Build resilient distributed systems in Python."),
    ).toBeTruthy();
    fireEvent.change(noteInput, { target: { value: "Não deve enviar" } });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByLabelText("Nota opcional")).toBeNull();
    expect(apiMock.updateJobStatus).not.toHaveBeenCalled();

    // Open Confirmar envio popover again, type note, and confirm
    fireEvent.click(screen.getByText("Confirmar envio"));
    fireEvent.change(screen.getByLabelText("Nota opcional"), {
      target: { value: "Enviado após resolver CAPTCHA" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Confirmar$/ }));

    await waitFor(() => {
      expect(apiMock.updateJobStatus).toHaveBeenCalledWith("job-long-1", {
        status: "APPLIED",
        notes: "Enviado após resolver CAPTCHA",
      });
      expect(onSummaryChanged).toHaveBeenCalledTimes(1);
    });

    // Open Descartar popover and confirm discard with note
    fireEvent.click(screen.getByText("Descartar"));
    fireEvent.change(screen.getByLabelText("Nota opcional"), {
      target: { value: "Exige relocação" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Confirmar descarte" }),
    );

    await waitFor(() => {
      expect(apiMock.updateJobStatus).toHaveBeenCalledWith("job-long-1", {
        status: "TRIAGED_OUT",
        notes: "Exige relocação",
      });
    });
  });

  it("supports collapsible queue, micro-stepper, split Chromium button, overflow menu, and keyboard shortcuts", async () => {
    const onLaunchBrowser = vi.fn(async () => undefined);

    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={onLaunchBrowser}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Build resilient distributed systems in Python."),
      ).toBeTruthy();
    });

    // Split Chromium button opens canonical_url via dropdown menu
    fireEvent.click(screen.getByLabelText("Outras opções do Chromium"));
    fireEvent.click(
      screen.getByRole("menuitem", { name: "Abrir link original da vaga" }),
    );
    await waitFor(() => {
      expect(onLaunchBrowser).toHaveBeenCalledWith("https://example.com/jobs/1");
    });

    // Overflow ••• menu triggers Re-exportar PDF
    fireEvent.click(screen.getByLabelText("Mais ações"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Re-exportar PDF" }));
    await waitFor(() => {
      expect(apiMock.reexportJobPdf).toHaveBeenCalledWith("job-long-1");
    });

    // Collapse queue via button -> shows micro-stepper 1/2
    fireEvent.click(screen.getByLabelText("Recolher fila"));
    expect(screen.queryByLabelText("Fila de Revisão HITL")).toBeNull();
    expect(screen.getByText("1/2")).toBeTruthy();

    // Navigate to next job via keyboard shortcut 'j'
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(
        screen.getByText("Design high-throughput telemetry pipelines."),
      ).toBeTruthy();
      expect(screen.getByText("2/2")).toBeTruthy();
    });

    // Keyboard shortcut 'o' launches Chromium for job2
    fireEvent.keyDown(window, { key: "o" });
    await waitFor(() => {
      expect(onLaunchBrowser).toHaveBeenCalledWith("https://example.com/jobs/2");
    });

    // Keyboard shortcut '[' re-expands queue
    fireEvent.keyDown(window, { key: "[" });
    expect(screen.getByLabelText("Fila de Revisão HITL")).toBeTruthy();
  });

  it("hides PDF preview, mode switcher, Confirmar envio, and Retentar agente for triage HITL jobs without PDF, showing Aprovada (TRIAGED_IN) instead", async () => {
    const onSummaryChanged = vi.fn();
    const triageHitlJob = {
      ...job1,
      id: "job-triage-hitl-1",
      title: "Desenvolvedor Fullstack Pleno",
      company: "Jobbol",
      status: "HITL_PENDING" as const,
      match_score: 0,
      ats_score: null,
      ats_details: null,
      pdf_path: null,
      has_pdf: false,
      hitl_reason: "Possível clone cross-city (similaridade=100%) de e44625cc.",
      hitl_url: "https://example.com/jobs/triage-1",
      last_error: null,
    };

    apiMock.listJobs.mockResolvedValueOnce({
      items: [triageHitlJob],
      total: 1,
      limit: 100,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValueOnce({
      ...triageHitlJob,
      raw_jd: "Empresa de Tecnologia busca Desenvolvedor Fullstack Pleno.",
    });
    apiMock.updateJobStatus.mockResolvedValueOnce({
      ...triageHitlJob,
      status: "TRIAGED_IN",
    });

    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => undefined)}
        onRunApplyRetryHitl={vi.fn(async () => undefined)}
        onSummaryChanged={onSummaryChanged}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText(
          "Empresa de Tecnologia busca Desenvolvedor Fullstack Pleno.",
        ),
      ).toBeTruthy();
    });

    // No PDF pane and no workspace mode switcher when job has no PDF
    expect(screen.queryByTestId("pdf-viewer")).toBeNull();
    expect(screen.queryByText(/Nenhum PDF gerado/i)).toBeNull();
    expect(
      screen.queryByRole("group", { name: "Modo de visualização do workspace" }),
    ).toBeNull();

    // No apply-only buttons; Aprovada + Descartar are shown instead
    expect(screen.queryByText("Confirmar envio")).toBeNull();
    expect(screen.queryByText("Retentar agente")).toBeNull();
    expect(screen.getByText("Descartar")).toBeTruthy();

    const approveBtn = screen.getByText("Aprovada").closest("button");
    expect(approveBtn?.title).toBe(
      "Aprovar vaga na triagem (mover para TRIAGED_IN)",
    );

    // Approve via mini-popover -> sends TRIAGED_IN with optional note
    fireEvent.click(screen.getByText("Aprovada"));
    fireEvent.change(screen.getByLabelText("Nota opcional"), {
      target: { value: "Não é duplicata, vaga distinta" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Aprovar$/ }));

    await waitFor(() => {
      expect(apiMock.updateJobStatus).toHaveBeenCalledWith(
        "job-triage-hitl-1",
        {
          status: "TRIAGED_IN",
          notes: "Não é duplicata, vaga distinta",
        },
      );
      expect(onSummaryChanged).toHaveBeenCalledTimes(1);
    });
  });
});
