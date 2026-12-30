import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { parseHitlReason } from "../lib/hitlParser";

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
});

describe("HitlReviewPage compact reason banner & workspace modes", () => {
  let fetchSpy: MockInstance<typeof globalThis.fetch>;

  beforeEach(() => {
    vi.clearAllMocks();
    fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      }),
    );

    const longReason =
      "Formulário bloqueado por CAPTCHA e campos obrigatórios: Preferred Name, Export Controls. O portal também exige confirmação manual de pretensão salarial e autorização de trabalho antes de prosseguir para o envio final.";

    const job = {
      id: "job-long-1",
      canonical_url: "https://example.com/jobs/1",
      source_platform: "greenhouse" as const,
      title: "Staff Backend Engineer",
      company: "Canonical",
      status: "HITL_PENDING" as const,
      match_score: 91,
      ats_score: 89,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: "Alinhamento forte em Python e sistemas distribuídos.",
      pdf_path: "data/cvs/curriculo_job-long-1.pdf",
      has_pdf: true,
      hitl_reason: longReason,
      hitl_url: "https://example.com/jobs/1",
      applied_at: null,
      last_error: null,
      created_at: "2026-12-20T10:00:00Z",
      updated_at: "2026-12-20T10:15:00Z",
      raw_jd_length: 90,
    };

    apiMock.listJobs.mockResolvedValue({
      items: [job],
      total: 1,
      limit: 100,
      offset: 0,
    });
    apiMock.getJobDetail.mockResolvedValue({
      ...job,
      raw_jd: "Build resilient distributed systems in Python.",
    });
  });

  afterEach(() => {
    fetchSpy.mockRestore();
    cleanup();
  });

  it("renders extracted chips, Expandir/Recolher toggle, domain verbs, and workspace mode tabs", async () => {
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
      expect(screen.getByText("CAPTCHA")).toBeTruthy();
      expect(screen.getByText("Preferred Name")).toBeTruthy();
      expect(screen.getByText("Export Controls")).toBeTruthy();
      expect(screen.getByText("Salário")).toBeTruthy();
    });

    // Toggle expand/collapse on long HITL reason
    const expandBtn = screen.getByRole("button", { name: /Expandir/i });
    fireEvent.click(expandBtn);
    expect(screen.getByRole("button", { name: /Recolher/i })).toBeTruthy();

    // Clean domain verbs with tooltips preserving internal enums
    expect(screen.getByText("Confirmar envio").closest("button")?.title).toBe(
      "Marcar vaga como APPLIED",
    );
    expect(screen.getByText("Retentar agente").closest("button")?.title).toBe(
      "Executar apply --retry-hitl para esta vaga",
    );
    expect(screen.getByText("Descartar").closest("button")?.title).toBe(
      "Mover vaga para TRIAGED_OUT",
    );

    // Switch to PDF-only mode hides JD pane; switch to JD-only hides PDF viewer
    fireEvent.click(screen.getByRole("button", { name: "Currículo PDF" }));
    expect(screen.queryByText("Descrição da Vaga & Triagem")).toBeNull();
    expect(screen.getByTestId("pdf-viewer")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "JD / Triagem" }));
    expect(screen.getByText("Descrição da Vaga & Triagem")).toBeTruthy();
    expect(screen.queryByTestId("pdf-viewer")).toBeNull();
  });
});
