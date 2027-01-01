import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type {
  SessionDetailResponse,
  SessionLogsResponse,
  SessionReportDocument,
  SessionSummary,
} from "../lib/types";
import { SessionsPage } from "../pages/SessionsPage";

const sampleReport: SessionReportDocument = {
  task_id: "task-ux4-1",
  session_id: "20261231_140000_ui_pipeline_501",
  step: "pipeline",
  steps: ["ingest", "triage"],
  status: "finished",
  started_at: "2026-12-31T14:00:00Z",
  finished_at: "2026-12-31T14:02:15Z",
  duration_seconds: 135,
  params: { max_jobs: 20, dry_run: false },
  report: {
    ingest: {
      emails_processed: 4,
      jobs_inserted: 6,
    },
    triage: {
      jobs_evaluated: 6,
      jobs_approved: 3,
      jobs_rejected: 2,
      jobs_hitl: 1,
    },
  },
  error: null,
};

const sessionWithReport: SessionSummary = {
  session_id: "20261231_140000_ui_pipeline_501",
  has_jsonl: true,
  line_count: 250,
  size_bytes: 16384,
  artifacts_count: 2,
  modified_at: 1798725735,
  cost_usd: 0.0125,
  has_report: true,
  step: "pipeline",
  steps: ["ingest", "triage"],
  status: "finished",
  duration_seconds: 135,
};

const legacySession: SessionSummary = {
  session_id: "20261220_100000_cli_apply_102",
  has_jsonl: true,
  line_count: 3,
  size_bytes: 1024,
  artifacts_count: 0,
  modified_at: 1797760800,
  has_report: false,
  step: null,
  status: null,
  duration_seconds: null,
};

function makeDetailWithReport(
  overrides: Partial<SessionDetailResponse> = {},
): SessionDetailResponse {
  return {
    session_id: sessionWithReport.session_id,
    has_report: true,
    report: sampleReport,
    total_lines: 250,
    total: 205,
    unfiltered_total: 250,
    offset: 0,
    limit: 200,
    has_more: true,
    filtered_noise_count: 15,
    level_counts: {
      "INFO+": 205,
      ALL: 235,
      DEBUG: 30,
      INFO: 190,
      WARNING: 10,
      ERROR: 5,
    },
    entries: [
      {
        ts: "2026-12-31T14:00:05Z",
        level: "INFO",
        logger: "triage",
        message: "Triagem concluída com 3 aprovadas",
      },
      {
        ts: "2026-12-31T14:00:09Z",
        level: "ERROR",
        logger: "triage",
        message: "Timeout ao consultar vaga externa",
      },
    ],
    artifacts: ["step_01_form.json", "step_02_transcript.json"],
    ...overrides,
  };
}

function makeLegacyDetail(): SessionDetailResponse {
  return {
    session_id: legacySession.session_id,
    has_report: false,
    report: null,
    total_lines: 3,
    total: 2,
    unfiltered_total: 3,
    offset: 0,
    limit: 200,
    has_more: false,
    filtered_noise_count: 1,
    level_counts: {
      "INFO+": 2,
      ALL: 2,
      DEBUG: 0,
      INFO: 2,
      WARNING: 0,
      ERROR: 0,
    },
    entries: [
      {
        ts: "2026-12-20T10:00:01Z",
        level: "INFO",
        logger: "apply",
        message: "Log legado sem report.json",
      },
    ],
    artifacts: [],
  };
}

describe("UX-4A & UX-4B: SessionsPage Report Precedence, Merged Header, Server Filters & Artifacts UX", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    window.localStorage.clear();
  });

  it("prioritizes Relatório as 1st tab when report.json exists, enforces exact tab order, and shows enriched session metadata without top utility bar", async () => {
    vi.spyOn(api, "listSessions").mockResolvedValue({
      items: [sessionWithReport, legacySession],
    });
    const detailSpy = vi
      .spyOn(api, "getSessionDetail")
      .mockImplementation(async (sessionId) => {
        if (sessionId === legacySession.session_id) return makeLegacyDetail();
        return makeDetailWithReport();
      });

    render(<SessionsPage activeSessionId={sessionWithReport.session_id} />);

    // Report tab is selected by default and renders SessionReportView content
    await waitFor(() => {
      expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
      expect(screen.getByText("Vagas inseridas")).toBeTruthy();
    });

    // Exact tab order: Relatório -> Logs -> Artefatos
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(3);
    expect(tabs[0].textContent).toContain("Relatório");
    expect(tabs[1].textContent).toContain("Logs");
    expect(tabs[2].textContent).toContain("Artefatos");
    expect(tabs[0].getAttribute("aria-selected")).toBe("true");
    expect(tabs[1].getAttribute("aria-selected")).toBe("false");

    // Top utility bar was removed (no "data/logs/sessions/" strip); Refresh & pinned "Ir para ativa" live in the left list
    expect(screen.queryByText(/data\/logs\/sessions\//i)).toBeNull();
    expect(screen.getByRole("button", { name: /Atualizar/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Ir para ativa/i })).toBeTruthy();

    // Enriched session list metadata: translated step label, status badge, duration
    expect(screen.getAllByText(/Pipeline Completo/i).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("Concluída").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("2m 15s").length).toBeGreaterThanOrEqual(1);

    // Initial getSessionDetail passes server-side log query defaults
    expect(detailSpy).toHaveBeenCalledWith(
      sessionWithReport.session_id,
      expect.objectContaining({
        limit: 200,
        offset: 0,
        level: "INFO+",
        hide_transport_noise: true,
      }),
      expect.any(AbortSignal),
    );
  });

  it("opens Logs automatically for legacy sessions without report.json and provides 1-click shortcut from Relatório empty state", async () => {
    vi.spyOn(api, "listSessions").mockResolvedValue({
      items: [legacySession],
    });
    vi.spyOn(api, "getSessionDetail").mockResolvedValue(makeLegacyDetail());

    render(<SessionsPage />);

    await waitFor(() => {
      expect(screen.getByText("Log legado sem report.json")).toBeTruthy();
    });

    const tabs = screen.getAllByRole("tab");
    expect(tabs[0].textContent).toContain("Relatório");
    expect(tabs[0].getAttribute("aria-selected")).toBe("false");
    expect(tabs[1].getAttribute("aria-selected")).toBe("true");

    // Clicking Relatório displays clean empty state + 1-click button back to Logs
    fireEvent.click(tabs[0]);
    expect(screen.getByText("Relatório estruturado indisponível")).toBeTruthy();
    const openLogsBtn = screen.getByRole("button", {
      name: /Abrir Logs \(session\.jsonl\)/i,
    });
    fireEvent.click(openLogsBtn);

    expect(screen.getAllByRole("tab")[1].getAttribute("aria-selected")).toBe(
      "true",
    );
    expect(screen.getByText("Log legado sem report.json")).toBeTruthy();
  });

  it("connects level Select, search q, transport noise, and unified page pagination to api.getSessionLogs while preserving hideTransportNoise on clear filters", async () => {
    vi.spyOn(api, "listSessions").mockResolvedValue({
      items: [sessionWithReport],
    });
    vi.spyOn(api, "getSessionDetail").mockResolvedValue(makeDetailWithReport());

    const logsSpy = vi
      .spyOn(api, "getSessionLogs")
      .mockImplementation(async (sessionId, query): Promise<SessionLogsResponse> => {
        const offset = query?.offset ?? 0;
        const level = query?.level ?? "ALL";
        const q = query?.q ?? "";
        if (q === "inexistente") {
          return {
            session_id: sessionId,
            total: 0,
            unfiltered_total: 250,
            offset,
            limit: 200,
            has_more: false,
            filtered_noise_count: 15,
            level_counts: {
              "INFO+": 205,
              ALL: 235,
              DEBUG: 30,
              INFO: 190,
              WARNING: 10,
              ERROR: 5,
            },
            entries: [],
          };
        }
        if (offset === 200) {
          return {
            session_id: sessionId,
            total: 205,
            unfiltered_total: 250,
            offset: 200,
            limit: 200,
            has_more: false,
            filtered_noise_count: 15,
            level_counts: {
              "INFO+": 205,
              ALL: 235,
              DEBUG: 30,
              INFO: 190,
              WARNING: 10,
              ERROR: 5,
            },
            entries: [
              {
                ts: "2026-12-31T14:01:55Z",
                level: "INFO",
                logger: "triage",
                message: "Entrada da página 2",
              },
            ],
          };
        }
        if (level === "ERROR") {
          return {
            session_id: sessionId,
            total: 5,
            unfiltered_total: 250,
            offset: 0,
            limit: 200,
            has_more: false,
            filtered_noise_count: 15,
            level_counts: {
              "INFO+": 205,
              ALL: 235,
              DEBUG: 30,
              INFO: 190,
              WARNING: 10,
              ERROR: 5,
            },
            entries: [
              {
                ts: "2026-12-31T14:00:09Z",
                level: "ERROR",
                logger: "triage",
                message: "Timeout ao consultar vaga externa",
              },
            ],
          };
        }
        return {
          session_id: sessionId,
          total: 235,
          unfiltered_total: 250,
          offset: 0,
          limit: 200,
          has_more: true,
          filtered_noise_count: 15,
          level_counts: {
            "INFO+": 205,
            ALL: 235,
            DEBUG: 30,
            INFO: 190,
            WARNING: 10,
            ERROR: 5,
          },
          entries: [
            {
              ts: "2026-12-31T14:00:05Z",
              level: "INFO",
              logger: "triage",
              message: "Triagem concluída com 3 aprovadas",
            },
          ],
        };
      });

    render(<SessionsPage />);

    await waitFor(() => {
      expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    });

    // Switch to Logs tab
    fireEvent.click(screen.getByRole("tab", { name: /Logs/i }));
    expect(screen.getByText("Triagem concluída com 3 aprovadas")).toBeTruthy();

    // Unified pagination: no "Carregar mais" append button
    expect(screen.queryByRole("button", { name: /Carregar mais/i })).toBeNull();
    expect(screen.getByText(/Página 1 de 2/i)).toBeTruthy();

    // Next page -> calls api.getSessionLogs with offset 200
    fireEvent.click(screen.getByRole("button", { name: /Próxima/i }));
    await waitFor(() => {
      expect(logsSpy).toHaveBeenCalledWith(
        sessionWithReport.session_id,
        expect.objectContaining({
          limit: 200,
          offset: 200,
          level: "INFO+",
          hide_transport_noise: true,
        }),
        expect.any(AbortSignal),
      );
      expect(screen.getByText("Entrada da página 2")).toBeTruthy();
    });

    // Previous page -> offset back to 0
    fireEvent.click(screen.getByRole("button", { name: /Anterior/i }));
    await waitFor(() => {
      expect(logsSpy).toHaveBeenLastCalledWith(
        sessionWithReport.session_id,
        expect.objectContaining({
          offset: 0,
          level: "INFO+",
          hide_transport_noise: true,
        }),
        expect.any(AbortSignal),
      );
    });

    // Compact level Select -> filter ERROR
    fireEvent.click(screen.getByLabelText("Filtrar por nível de log"));
    fireEvent.click(screen.getByRole("option", { name: /^ERROR \(5\)$/ }));
    await waitFor(() => {
      expect(logsSpy).toHaveBeenLastCalledWith(
        sessionWithReport.session_id,
        expect.objectContaining({
          offset: 0,
          level: "ERROR",
          hide_transport_noise: true,
        }),
        expect.any(AbortSignal),
      );
    });

    // Search q that yields 0 results
    const searchInput = screen.getByPlaceholderText(
      /Filtrar mensagem, logger ou JSON/i,
    );
    fireEvent.change(searchInput, { target: { value: "inexistente" } });
    await waitFor(() => {
      expect(
        screen.getByText(/Nenhuma linha corresponde aos filtros aplicados/i),
      ).toBeTruthy();
    });

    // Clicking "Limpar filtros" clears level & search but PRESERVES hideTransportNoise = true
    const noiseCheckbox = screen.getByLabelText(
      /Ocultar WebSocket\/CDP/i,
    ) as HTMLInputElement;
    expect(noiseCheckbox.checked).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Limpar filtros/i }));
    await waitFor(() => {
      expect(logsSpy).toHaveBeenLastCalledWith(
        sessionWithReport.session_id,
        expect.objectContaining({
          offset: 0,
          level: "ALL",
          q: undefined,
          hide_transport_noise: true,
        }),
        expect.any(AbortSignal),
      );
    });
    expect(noiseCheckbox.checked).toBe(true);
    expect((searchInput as HTMLInputElement).value).toBe("");
  });

  it("uses compact artifact Select + prev/next controls and supports collapsing sessions list with '[' shortcut", async () => {
    vi.spyOn(api, "listSessions").mockResolvedValue({
      items: [sessionWithReport],
    });
    vi.spyOn(api, "getSessionDetail").mockResolvedValue(makeDetailWithReport());
    const artifactSpy = vi
      .spyOn(api, "getSessionArtifact")
      .mockImplementation(async (_sessionId, name) => {
        if (name === "step_02_transcript.json") {
          return { transcript: "ok", turns: 7 };
        }
        return { url: "https://example.com/form", fields: 4 };
      });

    render(<SessionsPage />);

    await waitFor(() => {
      expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    });

    // Switch to Artifacts tab -> auto-selects 1st artifact and renders compact Select toolbar
    fireEvent.click(screen.getByRole("tab", { name: /Artefatos/i }));
    await waitFor(() => {
      expect(artifactSpy).toHaveBeenCalledWith(
        sessionWithReport.session_id,
        "step_01_form.json",
        expect.any(AbortSignal),
      );
      expect(screen.getByText('"fields"')).toBeTruthy();
    });

    expect(screen.getByText("1/2")).toBeTruthy();

    // Switch artifact via compact Select
    fireEvent.click(screen.getByLabelText("Selecionar artefato"));
    fireEvent.click(
      screen.getByRole("option", { name: "step_02_transcript.json" }),
    );
    await waitFor(() => {
      expect(artifactSpy).toHaveBeenCalledWith(
        sessionWithReport.session_id,
        "step_02_transcript.json",
        expect.any(AbortSignal),
      );
      expect(screen.getByText('"turns"')).toBeTruthy();
      expect(screen.getByText("2/2")).toBeTruthy();
    });

    // Sessions list is visible initially and collapses/expands via '[' keyboard shortcut
    expect(screen.getByLabelText("Lista de sessões")).toBeTruthy();
    fireEvent.keyDown(window, { key: "[" });
    expect(screen.queryByLabelText("Lista de sessões")).toBeNull();
    expect(screen.getByLabelText("Expandir lista de sessões")).toBeTruthy();

    fireEvent.keyDown(window, { key: "[" });
    expect(screen.getByLabelText("Lista de sessões")).toBeTruthy();
  });

  it("switches tabs cleanly between report-enabled and legacy sessions and jumps back via pinned 'Ir para ativa'", async () => {
    vi.spyOn(api, "listSessions").mockResolvedValue({
      items: [sessionWithReport, legacySession],
    });
    vi.spyOn(api, "getSessionDetail").mockImplementation(async (sessionId) => {
      if (sessionId === legacySession.session_id) return makeLegacyDetail();
      return makeDetailWithReport();
    });

    render(<SessionsPage activeSessionId={sessionWithReport.session_id} />);

    // Starts on active session (has report -> Relatório tab)
    await waitFor(() => {
      expect(screen.getAllByRole("tab")[0].getAttribute("aria-selected")).toBe(
        "true",
      );
      expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    });

    // Click legacy session in left list -> automatically opens Logs tab
    fireEvent.click(screen.getByText(legacySession.session_id));
    await waitFor(() => {
      expect(screen.getAllByRole("tab")[1].getAttribute("aria-selected")).toBe(
        "true",
      );
      expect(screen.getByText("Log legado sem report.json")).toBeTruthy();
    });

    // Click pinned "Ir para ativa" -> returns to active session and opens Relatório
    fireEvent.click(screen.getByRole("button", { name: /Ir para ativa/i }));
    await waitFor(() => {
      expect(screen.getAllByRole("tab")[0].getAttribute("aria-selected")).toBe(
        "true",
      );
      expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    });
  });
});
