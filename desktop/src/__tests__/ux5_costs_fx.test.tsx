import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  FX_IOF_STORAGE_KEY,
  buildFxTooltip,
  convertUsdToBrl,
  formatUsdBrlAnnotation,
} from "../components/costs/fxUtils";
import { api } from "../lib/api";
import * as notifications from "../lib/notifications";
import type {
  CostsSummaryResponse,
  FxRateResponse,
  LlmUsageEventsResponse,
  OpenRouterCreditsResponse,
} from "../lib/types";
import { CostsPage } from "../pages/CostsPage";

const summaryFixture: CostsSummaryResponse = {
  total_usd: 10.0,
  today_usd: 2.0,
  week_usd: 5.0,
  month_usd: 10.0,
  total_calls: 20,
  total_input_tokens: 40000,
  total_output_tokens: 8000,
  by_stage: [
    {
      stage: "triage",
      cost_usd: 6.0,
      calls: 10,
      input_tokens: 20000,
      output_tokens: 4000,
    },
    {
      stage: "build-cv",
      cost_usd: 3.0,
      calls: 6,
      input_tokens: 12000,
      output_tokens: 2500,
    },
    {
      stage: "apply",
      cost_usd: 1.0,
      calls: 4,
      input_tokens: 8000,
      output_tokens: 1500,
    },
  ],
  by_model: [
    {
      model: "deepseek/deepseek-chat",
      cost_usd: 7.0,
      calls: 14,
      input_tokens: 28000,
      output_tokens: 5500,
    },
    {
      model: "google/gemma-4-31b-it",
      cost_usd: 3.0,
      calls: 6,
      input_tokens: 12000,
      output_tokens: 2500,
    },
  ],
  series: [
    { bucket: "2026-12-30", cost_usd: 4.0, calls: 8 },
    { bucket: "2026-12-31", cost_usd: 6.0, calls: 12 },
  ],
  available_models: ["deepseek/deepseek-chat", "google/gemma-4-31b-it"],
  available_stages: ["triage", "build-cv", "apply"],
};

const eventsFixture: LlmUsageEventsResponse = {
  items: [
    {
      id: 1,
      ts: "2026-12-31T14:00:00Z",
      session_id: "20261231_140000_triage_1",
      stage: "triage",
      event_name: "triagem Stage 2",
      job_id: "job-1",
      model: "deepseek/deepseek-chat",
      provider: "openrouter",
      input_tokens: 1000,
      output_tokens: 200,
      cached_tokens: 0,
      cost_usd: 0.01,
      latency_ms: 500,
      source_key: "evt:1",
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
};

const creditsFixture: OpenRouterCreditsResponse = {
  configured: true,
  available: true,
  total_credits: 20.0,
  total_usage: 5.0,
  remaining_credits: 15.0,
  error: null,
};

const fxFixture: FxRateResponse = {
  pair: "USD-BRL",
  rate: 5.0,
  rate_date: "2026-12-31",
  source: "awesomeapi",
  fetched_at: "2026-12-31T10:00:00Z",
  stale: false,
  iof_pct: 3.5,
};

describe("UX-5A fxUtils", () => {
  it("calculates USD → BRL with and without IOF and formats pt-BR tooltip", () => {
    expect(convertUsdToBrl(10, 5.0, 3.5, false)).toBeCloseTo(50.0, 6);
    expect(convertUsdToBrl(10, 5.0, 3.5, true)).toBeCloseTo(51.75, 6);

    const withIof = formatUsdBrlAnnotation(10, fxFixture, true);
    expect(withIof?.text).toBe("~ R$ 51,75 (c/ IOF 3,5%)");
    expect(withIof?.title).toBe(
      "Cotação USD/BRL de 31/12/2026: R$ 5,00 · IOF 3,5% incluído · não considera spread bancário",
    );

    const withoutIof = formatUsdBrlAnnotation(10, fxFixture, false);
    expect(withoutIof?.text).toBe("~ R$ 50,00");
    expect(buildFxTooltip(fxFixture, false)).toContain("sem IOF");

    expect(
      formatUsdBrlAnnotation(10, { ...fxFixture, rate: null }, true),
    ).toBeNull();
  });
});

describe("UX-5A & UX-5B CostsPage enhancements", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
  });

  it("displays BRL annotations with IOF toggle persisted in localStorage, stale badge, and handles null rate gracefully", async () => {
    vi.spyOn(api, "getCostsSummary").mockResolvedValue(summaryFixture);
    vi.spyOn(api, "listCostEvents").mockResolvedValue(eventsFixture);
    vi.spyOn(api, "getOpenRouterCredits").mockResolvedValue(creditsFixture);
    vi.spyOn(api, "getFxRate").mockResolvedValue({
      ...fxFixture,
      rate_date: "2026-12-30",
      stale: true,
    });

    render(<CostsPage />);

    await waitFor(() => {
      expect(screen.getByText(/1 USD ≈ R\$ 5,00/)).toBeTruthy();
    });

    expect(screen.getByText(/30\/12\/2026/)).toBeTruthy();
    expect(screen.getByText("desatualizada")).toBeTruthy();

    // Default: IOF enabled -> $10 * 5.0 * 1.035 = R$ 51,75
    expect(
      screen.getAllByText("~ R$ 51,75 (c/ IOF 3,5%)").length,
    ).toBeGreaterThanOrEqual(2);
    // OpenRouter $15.00 * 5.0 * 1.035 = R$ 77,63 (compact)
    expect(screen.getByText("~ R$ 77,63")).toBeTruthy();

    // Toggle IOF off -> persisted to localStorage and updates annotations
    const iofSwitch = screen.getByRole("switch", {
      name: /Incluir IOF \(3,5%\)/i,
    });
    expect(iofSwitch.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(iofSwitch);

    expect(window.localStorage.getItem(FX_IOF_STORAGE_KEY)).toBe("false");
    expect(screen.getAllByText("~ R$ 50,00").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("~ R$ 75,00")).toBeTruthy();

    // Unmount and render with null rate -> no BRL annotations, no crash
    cleanup();
    vi.spyOn(api, "getFxRate").mockResolvedValue({
      pair: "USD-BRL",
      rate: null,
      rate_date: null,
      source: null,
      fetched_at: null,
      stale: true,
      iof_pct: 3.5,
    });

    render(<CostsPage />);
    await waitFor(() => {
      expect(screen.getByText("$2.0000")).toBeTruthy();
    });
    expect(screen.queryByText(/~ R\$/)).toBeNull();
    expect(screen.queryByText(/1 USD ≈/)).toBeNull();
  });

  it("renders STAGE_META labels, share-normalized bars, clickable cross-filtering, Limpar filtros, bounded series, and unified Atualizar", async () => {
    const summarySpy = vi
      .spyOn(api, "getCostsSummary")
      .mockResolvedValue(summaryFixture);
    vi.spyOn(api, "listCostEvents").mockResolvedValue(eventsFixture);
    const creditsSpy = vi
      .spyOn(api, "getOpenRouterCredits")
      .mockResolvedValue(creditsFixture);
    const fxSpy = vi.spyOn(api, "getFxRate").mockResolvedValue(fxFixture);
    const notifySpy = vi.spyOn(notifications, "pushNotification");

    render(<CostsPage />);

    await waitFor(() => {
      expect(summarySpy).toHaveBeenCalledTimes(1);
    });

    // Stage <Select> renders STAGE_META labels instead of raw slugs
    const stageSelect = screen.getByLabelText("Filtrar por etapa");
    fireEvent.click(stageSelect);
    const listbox = screen.getByRole("listbox");
    const optionTexts = within(listbox)
      .getAllByRole("option")
      .map((opt) => opt.textContent);
    expect(optionTexts).toContain("Triagem");
    expect(optionTexts).toContain("Build CV");
    expect(optionTexts).toContain("Apply");
    expect(optionTexts).not.toContain("triage");
    expect(optionTexts).not.toContain("build-cv");
    fireEvent.keyDown(stageSelect, { key: "Escape" });

    // Bounded time-series container has max-h-[320px] and overflow-y-auto
    const seriesScroll = screen.getByTestId("costs-series-scroll");
    expect(seriesScroll.className).toContain("max-h-[320px]");
    expect(seriesScroll.className).toContain("overflow-y-auto");

    // Share-normalized bars (60%, 30%, 10% instead of 100%, 50%, 17%)
    expect(screen.getByTestId("stage-bar-triage").style.width).toBe("60%");
    expect(screen.getByTestId("stage-bar-build-cv").style.width).toBe("30%");
    expect(screen.getByTestId("stage-bar-apply").style.width).toBe("10%");
    expect(
      screen.getByTestId("model-bar-deepseek/deepseek-chat").style.width,
    ).toBe("70%");
    expect(
      screen.getByTestId("model-bar-google/gemma-4-31b-it").style.width,
    ).toBe("30%");

    // Clickable cross-filtering on stage row
    expect(screen.queryByRole("button", { name: /Limpar filtros/i })).toBeNull();
    const triageRowBtn = screen.getByRole("button", { name: /Triagem.*60\.0%/i });
    fireEvent.click(triageRowBtn);

    await waitFor(() => {
      expect(summarySpy).toHaveBeenLastCalledWith(
        expect.objectContaining({ stage: "triage" }),
        expect.any(AbortSignal),
      );
    });
    expect(triageRowBtn.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: /Limpar filtros/i })).toBeTruthy();

    // Clicking model row applies model filter alongside stage
    const modelRowBtn = screen.getByRole("button", {
      name: /deepseek\/deepseek-chat.*70\.0%/i,
    });
    fireEvent.click(modelRowBtn);
    await waitFor(() => {
      expect(summarySpy).toHaveBeenLastCalledWith(
        expect.objectContaining({
          stage: "triage",
          model: "deepseek/deepseek-chat",
        }),
        expect.any(AbortSignal),
      );
    });

    // Click Limpar filtros clears both filters
    fireEvent.click(screen.getByRole("button", { name: /Limpar filtros/i }));
    await waitFor(() => {
      expect(summarySpy).toHaveBeenLastCalledWith(
        expect.objectContaining({
          stage: undefined,
          model: undefined,
        }),
        expect.any(AbortSignal),
      );
    });

    // Unified Atualizar reloads summary + credits + fx
    const prevSummaryCalls = summarySpy.mock.calls.length;
    const prevCreditsCalls = creditsSpy.mock.calls.length;
    const prevFxCalls = fxSpy.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Atualizar" }));
    await waitFor(() => {
      expect(summarySpy.mock.calls.length).toBeGreaterThan(prevSummaryCalls);
      expect(creditsSpy.mock.calls.length).toBeGreaterThan(prevCreditsCalls);
      expect(fxSpy.mock.calls.length).toBeGreaterThan(prevFxCalls);
    });

    // Backfill error routes to pushNotification
    vi.spyOn(api, "backfillCosts").mockRejectedValueOnce(new Error("boom"));
    fireEvent.click(
      screen.getByRole("button", { name: /Mais ações de custos/i }),
    );
    fireEvent.click(
      screen.getByRole("menuitem", { name: /Importar logs históricos/i }),
    );
    await waitFor(() => {
      expect(notifySpy).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: "error",
          title: "Falha ao importar logs históricos",
        }),
      );
    });
  });
});
