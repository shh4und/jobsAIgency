import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  LiveLogDrawer,
  extractEventCostUsd,
  formatEventCostUsd,
  type LiveLogEntry,
} from "../components/LiveLogDrawer";
import { Sidebar } from "../components/Sidebar";
import { api } from "../lib/api";
import * as notifications from "../lib/notifications";
import type {
  CostsSummaryResponse,
  FxRateResponse,
  LlmUsageEventsResponse,
  OpenRouterCreditsResponse,
  SessionDetailResponse,
  SessionSummary,
} from "../lib/types";
import { CostsPage } from "../pages/CostsPage";
import { SessionsPage } from "../pages/SessionsPage";

const mockCostsSummary: CostsSummaryResponse = {
  total_usd: 0.0425,
  today_usd: 0.0032,
  week_usd: 0.0155,
  month_usd: 0.0425,
  total_calls: 12,
  total_input_tokens: 18500,
  total_output_tokens: 3400,
  by_stage: [
    {
      stage: "apply",
      cost_usd: 0.025,
      calls: 6,
      input_tokens: 12000,
      output_tokens: 2000,
    },
    {
      stage: "triage",
      cost_usd: 0.0125,
      calls: 4,
      input_tokens: 4500,
      output_tokens: 900,
    },
    {
      stage: "build-cv",
      cost_usd: 0.005,
      calls: 2,
      input_tokens: 2000,
      output_tokens: 500,
    },
  ],
  by_model: [
    {
      model: "google/gemma-4-31b-it",
      cost_usd: 0.03,
      calls: 8,
      input_tokens: 14000,
      output_tokens: 2500,
    },
    {
      model: "deepseek/deepseek-chat",
      cost_usd: 0.0125,
      calls: 4,
      input_tokens: 4500,
      output_tokens: 900,
    },
  ],
  series: [
    { bucket: "2026-12-18", cost_usd: 0.0123, calls: 5 },
    { bucket: "2026-12-19", cost_usd: 0.0302, calls: 7 },
  ],
  available_models: ["deepseek/deepseek-chat", "google/gemma-4-31b-it"],
  available_stages: ["apply", "build-cv", "triage"],
};

const mockEventsResponse: LlmUsageEventsResponse = {
  items: [
    {
      id: 1,
      ts: "2026-12-19T14:20:00Z",
      session_id: "20261219_142000_apply_101",
      stage: "apply",
      event_name: "apply: custo passo",
      job_id: "job-abc",
      model: "google/gemma-4-31b-it",
      provider: "openrouter",
      input_tokens: 2100,
      output_tokens: 310,
      cached_tokens: 0,
      cost_usd: 0.0016,
      latency_ms: 920,
      source_key: "20261219_142000_apply_101:12",
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
};

const mockCredits: OpenRouterCreditsResponse = {
  configured: true,
  available: true,
  total_credits: 20.0,
  total_usage: 4.5,
  remaining_credits: 15.5,
  error: null,
};

const mockFxRate: FxRateResponse = {
  pair: "USD-BRL",
  rate: 5.5,
  rate_date: "2026-12-31",
  source: "awesomeapi",
  fetched_at: "2026-12-31T10:00:00Z",
  stale: false,
  iof_pct: 3.5,
};

describe("extractEventCostUsd & formatEventCostUsd", () => {
  it("extracts positive USD costs from all supported shapes", () => {
    expect(extractEventCostUsd({ cost_usd: 0.0016 })).toBeCloseTo(0.0016, 8);
    expect(extractEventCostUsd({ usage: { cost: 0.00003 } })).toBeCloseTo(
      0.00003,
      8,
    );
    expect(extractEventCostUsd({ extras: { cost_usd: 0.0042 } })).toBeCloseTo(
      0.0042,
      8,
    );
    expect(
      extractEventCostUsd({ extras: { usage: { cost: "0.0025" } } }),
    ).toBeCloseTo(0.0025, 8);
  });

  it("returns null for zero, negative, invalid, or non-LLM entries", () => {
    expect(extractEventCostUsd({ cost_usd: 0 })).toBeNull();
    expect(extractEventCostUsd({ usage: { cost: 0 } })).toBeNull();
    expect(extractEventCostUsd({ extras: { cost_usd: -0.01 } })).toBeNull();
    expect(extractEventCostUsd({ extras: { usage: { cost: Number.NaN } } })).toBeNull();
    expect(extractEventCostUsd({ message: "sessão iniciada" })).toBeNull();
    expect(extractEventCostUsd(null)).toBeNull();
  });

  it("formats standard and micro USD amounts cleanly", () => {
    expect(formatEventCostUsd(0.0016)).toBe("$0.0016");
    expect(formatEventCostUsd(0.00003)).toBe("$0.00003");
  });
});

describe("CostsPage, Sidebar, LiveLogDrawer & SessionsPage costs UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("renders CostsPage KPIs, breakdowns, events, and triggers filter & backfill calls", async () => {
    const summarySpy = vi
      .spyOn(api, "getCostsSummary")
      .mockResolvedValue(mockCostsSummary);
    const eventsSpy = vi
      .spyOn(api, "listCostEvents")
      .mockResolvedValue(mockEventsResponse);
    const creditsSpy = vi
      .spyOn(api, "getOpenRouterCredits")
      .mockResolvedValue(mockCredits);
    const fxSpy = vi.spyOn(api, "getFxRate").mockResolvedValue(mockFxRate);
    const notifySpy = vi.spyOn(notifications, "pushNotification");
    const backfillSpy = vi.spyOn(api, "backfillCosts").mockResolvedValue({
      sessions_scanned: 4,
      events_found: 9,
      inserted: 3,
      skipped: 6,
    });

    const onNavigateToSession = vi.fn();
    render(<CostsPage onNavigateToSession={onNavigateToSession} />);

    await waitFor(() => {
      expect(summarySpy).toHaveBeenCalledTimes(1);
      expect(eventsSpy).toHaveBeenCalledTimes(1);
      expect(creditsSpy).toHaveBeenCalledTimes(1);
      expect(fxSpy).toHaveBeenCalledTimes(1);
    });

    // KPI values & OpenRouter balance pill
    expect(screen.getByText("$0.0032")).toBeTruthy();
    expect(screen.getByText("$0.0155")).toBeTruthy();
    expect(screen.getAllByText("$0.0425").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("$15.50 restantes")).toBeTruthy();

    // Stage, model, series (BR short date DD/MM, average legend & $/call efficiency), and event row
    expect(screen.getByText("19/12")).toBeTruthy();
    expect(screen.getByText("Média: $0.0213/período")).toBeTruthy();
    expect(screen.getByText("$/call")).toBeTruthy();
    expect(screen.getAllByText("google/gemma-4-31b-it").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("apply: custo passo")).toBeTruthy();
    expect(screen.getByText("$0.0016")).toBeTruthy();

    // Switch group_by to "Semanal"
    fireEvent.click(screen.getByRole("button", { name: "Semanal" }));
    await waitFor(() => {
      expect(summarySpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ group_by: "week" }),
        expect.any(AbortSignal),
      );
    });

    // Click quick range "7d"
    fireEvent.click(screen.getByRole("button", { name: "7d" }));
    await waitFor(() => {
      expect(summarySpy).toHaveBeenLastCalledWith(
        expect.objectContaining({
          group_by: "week",
          date_from: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
          date_to: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
        }),
        expect.any(AbortSignal),
      );
    });

    // Trigger historical backfill from secondary overflow menu
    fireEvent.click(
      screen.getByRole("button", { name: /Mais ações de custos/i }),
    );
    fireEvent.click(
      screen.getByRole("menuitem", { name: /Importar logs históricos/i }),
    );
    await waitFor(() => {
      expect(backfillSpy).toHaveBeenCalledTimes(1);
      expect(notifySpy).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: "success",
          title: "Logs históricos importados",
          body: expect.stringMatching(/3 novos eventos importados/i),
        }),
      );
    });
  });

  it("renders Custos & Créditos in Sidebar and invokes onSelectView('costs')", () => {
    const onSelectView = vi.fn();
    render(
      <Sidebar
        activeView="dashboard"
        onSelectView={onSelectView}
        hitlCount={0}
        totalJobs={5}
        wsState="connected"
        sidecarStatus={null}
        inTauri={false}
        restartingBackend={false}
        pipelineRunning={false}
        onRestartBackend={vi.fn()}
      />,
    );

    const costsBtn = screen.getByRole("button", {
      name: /Custos & Créditos/i,
    });
    fireEvent.click(costsBtn);
    expect(onSelectView).toHaveBeenCalledWith("costs");
  });

  it("renders USD badge in LiveLogDrawer ONLY for billable events (> 0)", () => {
    const logs: LiveLogEntry[] = [
      {
        id: 1,
        ts: "2026-12-19T10:00:00Z",
        level: "INFO",
        logger: "pipeline",
        message: "Navegando para página",
      },
      {
        id: 2,
        ts: "2026-12-19T10:00:02Z",
        level: "INFO",
        logger: "triage",
        message: "triagem Stage 2 LLM resposta",
        extras: { usage: { cost: 0.0016 }, model: "deepseek/deepseek-chat" },
      },
      {
        id: 3,
        ts: "2026-12-19T10:00:03Z",
        level: "INFO",
        logger: "triage",
        message: "evento gratuito",
        extras: { cost_usd: 0 },
      },
    ];

    render(
      <LiveLogDrawer
        logs={logs}
        isOpen={true}
        onToggle={vi.fn()}
        onClear={vi.fn()}
      />,
    );

    expect(screen.getByText("$0.0016")).toBeTruthy();
    expect(screen.queryByText(/^\$0(\.0+)?$/)).toBeNull();
  });

  it("renders session total cost and per-event cost badge in SessionsPage", async () => {
    const session: SessionSummary = {
      session_id: "20261219_150000_apply_42",
      has_jsonl: true,
      line_count: 2,
      size_bytes: 512,
      artifacts_count: 0,
      modified_at: 1766156400,
      cost_usd: 0.0045,
    };
    const detail: SessionDetailResponse = {
      session_id: session.session_id,
      total_lines: 2,
      offset: 0,
      limit: 200,
      entries: [
        {
          ts: "2026-12-19T15:00:01Z",
          level: "INFO",
          logger: "apply",
          message: "Abrindo formulário",
        },
        {
          ts: "2026-12-19T15:00:05Z",
          level: "INFO",
          logger: "apply",
          message: "apply: custo passo",
          cost_usd: 0.00003,
        },
      ],
      artifacts: [],
    };

    vi.spyOn(api, "listSessions").mockResolvedValue({ items: [session] });
    vi.spyOn(api, "getSessionDetail").mockResolvedValue(detail);

    render(<SessionsPage />);

    await waitFor(() => {
      // Session cost shown in both session list and session detail header
      expect(screen.getAllByText("$0.0045").length).toBeGreaterThanOrEqual(2);
      // Event cost badge shown for billable row, never $0 for non-LLM row
      expect(screen.getByText("$0.00003")).toBeTruthy();
      expect(screen.queryByText(/^\$0(\.0+)?$/)).toBeNull();
    });
  });
});
