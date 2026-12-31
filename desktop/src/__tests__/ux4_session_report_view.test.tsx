import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SessionReportView,
  formatReportDuration,
  getReportStepLabel,
  taskRunStateToSessionReport,
} from "../components/SessionReportView";
import { API_BASE_URL, getSessionDetail, getSessionLogs } from "../lib/api";
import { formatDateTime } from "../lib/dateFormat";
import type { SessionReportDocument, TaskRunState } from "../lib/types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SessionReportView", () => {
  it("renders a clean empty state when report is null and wires onOpenLogs", () => {
    const onOpenLogs = vi.fn();
    render(<SessionReportView report={null} onOpenLogs={onOpenLogs} />);

    expect(
      screen.getByText(/Relatório estruturado indisponível/i),
    ).toBeTruthy();
    const openBtn = screen.getByRole("button", {
      name: /Abrir Logs \(session\.jsonl\)/i,
    });
    fireEvent.click(openBtn);
    expect(onOpenLogs).toHaveBeenCalledTimes(1);
  });

  it("renders single-step flat report with Portuguese labels, BR date, params, and unknown keys", () => {
    const doc: SessionReportDocument = {
      task_id: "task-123",
      session_id: "20261231_140000_ui_triage_1",
      step: "triage",
      steps: ["triage"],
      status: "finished",
      started_at: "2026-12-31T14:00:00.000Z",
      finished_at: "2026-12-31T14:00:12.400Z",
      duration_seconds: 12.4,
      params: {
        max_jobs: 20,
        concurrency: 4,
      },
      report: {
        jobs_evaluated: 15,
        jobs_approved: 6,
        jobs_rejected: 8,
        jobs_hitl: 1,
        custom_extra_counter: 9,
      },
      error: null,
    };

    render(<SessionReportView report={doc} />);

    expect(screen.getByText("Triagem")).toBeTruthy();
    expect(screen.getByText("Concluída")).toBeTruthy();
    expect(screen.getByText("12,4s")).toBeTruthy();
    expect(
      screen.getByText(formatDateTime("2026-12-31T14:00:00.000Z")),
    ).toBeTruthy();

    // Translated metrics
    expect(screen.getByText("Vagas avaliadas")).toBeTruthy();
    expect(screen.getByText("15")).toBeTruthy();
    expect(screen.getByText("Aprovadas")).toBeTruthy();
    expect(screen.getByText("6")).toBeTruthy();
    expect(screen.getByText("Rejeitadas")).toBeTruthy();
    expect(screen.getByText("8")).toBeTruthy();
    expect(screen.getByText("Revisão HITL")).toBeTruthy();

    // Unknown extra key humanized
    expect(screen.getByText("Custom extra counter")).toBeTruthy();
    expect(screen.getByText("9")).toBeTruthy();

    // Parameters chips
    expect(screen.getByText("Máx. vagas:")).toBeTruthy();
    expect(screen.getByText("20")).toBeTruthy();
    expect(screen.getByText("Concorrência:")).toBeTruthy();
    expect(screen.getByText("4")).toBeTruthy();
  });

  it("renders multi-step nested pipeline report with stage cards, breakdowns, ATS avg, and raw JSON toggle", () => {
    const doc: SessionReportDocument = {
      task_id: "task-pipe-1",
      session_id: "20261231_150000_ui_pipeline_2",
      step: "pipeline",
      steps: ["ingest", "fetch-jd", "triage", "build-cv"],
      status: "finished",
      started_at: "2026-12-31T15:00:00.000Z",
      finished_at: "2026-12-31T15:02:15.000Z",
      duration_seconds: 135,
      params: { mark_as_read: true },
      report: {
        ingest: {
          emails_processed: 5,
          jobs_inserted: 11,
          inserted_by_platform: { linkedin: 8, gupy: 3 },
        },
        fetch_jd: {
          jobs_fetched: 9,
          jobs_expired: 2,
        },
        triage: {
          jobs_evaluated: 9,
          jobs_approved: 4,
        },
        build_cv: {
          cvs_built: 4,
          ats_scores: [{ ats_score: 84 }, { ats_score: 90 }],
          proxy_spawned: false,
        },
        total_cost_usd: 0.0425,
      },
      error: null,
    };

    render(<SessionReportView report={doc} />);

    expect(screen.getByText("Pipeline Completo")).toBeTruthy();
    expect(screen.getByText("2m 15s")).toBeTruthy();
    expect(screen.getByText("E-mails processados")).toBeTruthy();
    expect(screen.getByText("Vagas inseridas")).toBeTruthy();
    expect(screen.getByText("Inseridas por plataforma:")).toBeTruthy();
    expect(screen.getByText("JDs coletadas")).toBeTruthy();
    expect(screen.getByText("CVs gerados")).toBeTruthy();
    expect(screen.getByText("Score ATS médio")).toBeTruthy();
    expect(screen.getByText("87,0")).toBeTruthy();
    expect(screen.getByText("Custo total")).toBeTruthy();
    expect(screen.getByText("$0.04")).toBeTruthy();

    // Raw JSON is collapsed by default
    const jsonToggle = screen.getByRole("button", { name: /Ver JSON bruto/i });
    expect(jsonToggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/"task-pipe-1"/)).toBeNull();

    // Clicking expands EditorialJsonView
    fireEvent.click(jsonToggle);
    expect(jsonToggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText(/"task-pipe-1"/)).toBeTruthy();

    // Clicking again collapses it
    fireEvent.click(jsonToggle);
    expect(jsonToggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("renders error banner, cancelled/running statuses, compact mode actions, and TaskRunState helper", () => {
    const onOpenLogs = vi.fn();
    const onOpenSession = vi.fn();
    const failedTask: TaskRunState = {
      task_id: "t-err",
      step: "apply",
      steps: ["apply"],
      status: "failed",
      started_at: "2026-12-31T16:00:00.000Z",
      finished_at: "2026-12-31T16:00:08.500Z",
      session_id: "20261231_160000_ui_apply_9",
      params: { dry_run: true },
      report: { applied: 0, jobs_failed: 1 },
      error: "CDP connection refused on port 9222",
    };

    const doc = taskRunStateToSessionReport(failedTask);
    expect(doc.duration_seconds).toBe(8.5);
    expect(formatReportDuration(135)).toBe("2m 15s");
    expect(getReportStepLabel("fetch-jd → triage")).toBe(
      "Coleta de JD → Triagem",
    );

    render(
      <SessionReportView
        report={doc}
        compact
        onOpenLogs={onOpenLogs}
        onOpenSession={onOpenSession}
      />,
    );

    expect(screen.getByText("Aplicação")).toBeTruthy();
    expect(screen.getByText("Falhou")).toBeTruthy();
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(
      screen.getByText(/CDP connection refused on port 9222/i),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Ver logs/i }));
    fireEvent.click(screen.getByRole("button", { name: /Ver sessão/i }));
    expect(onOpenLogs).toHaveBeenCalledTimes(1);
    expect(onOpenSession).toHaveBeenCalledTimes(1);
  });

  it("serializes level, q, and hide_transport_noise in getSessionLogs and getSessionDetail", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            session_id: "s-1",
            total: 1,
            unfiltered_total: 10,
            offset: 0,
            limit: 100,
            has_more: false,
            entries: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            session_id: "s-1",
            has_report: true,
            report: null,
            total_lines: 10,
            total: 1,
            unfiltered_total: 10,
            offset: 0,
            limit: 50,
            has_more: false,
            entries: [],
            artifacts: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );

    await getSessionLogs("s-1", {
      limit: 100,
      offset: 0,
      level: "INFO+",
      q: "timeout",
      hide_transport_noise: true,
    });

    const logsUrl = new URL(fetchSpy.mock.calls[0][0] as string);
    expect(logsUrl.origin + logsUrl.pathname).toBe(
      `${API_BASE_URL}/api/sessions/s-1/logs`,
    );
    expect(logsUrl.searchParams.get("level")).toBe("INFO+");
    expect(logsUrl.searchParams.get("q")).toBe("timeout");
    expect(logsUrl.searchParams.get("hide_transport_noise")).toBe("true");
    expect(logsUrl.searchParams.get("limit")).toBe("100");
    expect(logsUrl.searchParams.get("offset")).toBe("0");

    await getSessionDetail("s-1", {
      limit: 50,
      offset: 0,
      level: "ERROR",
      hide_transport_noise: false,
    });

    const detailUrl = new URL(fetchSpy.mock.calls[1][0] as string);
    expect(detailUrl.pathname).toBe("/api/sessions/s-1");
    expect(detailUrl.searchParams.get("level")).toBe("ERROR");
    expect(detailUrl.searchParams.get("hide_transport_noise")).toBe("false");
  });
});
