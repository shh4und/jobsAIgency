import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HitlReviewPage } from "../pages/HitlReviewPage";
import { JobsPage } from "../pages/JobsPage";
import type { SummaryResponse } from "../lib/types";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SUMMARY: SummaryResponse = {
  counts: {
    NEW: 0,
    EXPIRED: 0,
    JD_FETCHED: 0,
    TRIAGED_IN: 0,
    TRIAGED_OUT: 0,
    CV_READY: 1,
    HITL_PENDING: 2,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 3,
  applied_today: 0,
  avg_match_score: 82,
  avg_ats_score: 79,
  max_daily_applications: 10,
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F3 — Advanced sorting and HITL filters", () => {
  it("JobsPage sends sort_by, sort_dir, has_pdf and tag params to /api/jobs", async () => {
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
    });

    render(
      <JobsPage
        summary={SUMMARY}
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => {})}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(requestedUrls.length).toBeGreaterThan(0);
    });

    // Change sort_by to ATS Score
    fireEvent.click(screen.getByLabelText("Ordenar por"));
    fireEvent.click(screen.getByRole("option", { name: "ATS Score" }));

    // Toggle sort direction to asc
    fireEvent.click(screen.getByLabelText("Alternar direção da ordenação"));

    // Open compact Filters popover (Platform, PDF, Duplicates)
    fireEvent.click(screen.getByRole("button", { name: /^Filtros/i }));

    // Filter by Com PDF
    fireEvent.click(screen.getByLabelText("Filtrar por PDF"));
    fireEvent.click(screen.getByRole("option", { name: "Com PDF" }));

    // Toggle Possível duplicata tag
    fireEvent.click(screen.getByRole("button", { name: /Possível duplicata/i }));

    await waitFor(() => {
      const last = requestedUrls[requestedUrls.length - 1];
      expect(last).toContain("sort_by=ats_score");
      expect(last).toContain("sort_dir=asc");
      expect(last).toContain("has_pdf=true");
      expect(last).toContain("tag=possible_duplicate");
    });
  });

  it("HitlReviewPage sends sort_by, has_pdf and tag params when filtering queue", async () => {
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
    });

    render(
      <HitlReviewPage
        refreshSignal={0}
        pipelineRunning={false}
        onLaunchBrowser={vi.fn(async () => {})}
        onRunApplyRetryHitl={vi.fn(async () => {})}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(requestedUrls.length).toBeGreaterThan(0);
    });

    // Open the compact Filters & Sorting popover in the HITL queue header
    fireEvent.click(screen.getByLabelText("Filtros e ordenação da fila"));

    fireEvent.click(screen.getByLabelText("Ordenar fila HITL"));
    fireEvent.click(screen.getByRole("option", { name: "Match Score" }));

    fireEvent.click(screen.getByLabelText("Filtrar fila HITL por PDF"));
    fireEvent.click(screen.getByRole("option", { name: "Sem PDF" }));

    fireEvent.click(screen.getByRole("button", { name: /Duplicatas/i }));

    await waitFor(() => {
      const last = requestedUrls[requestedUrls.length - 1];
      expect(last).toContain("status=HITL_PENDING");
      expect(last).toContain("sort_by=match_score");
      expect(last).toContain("has_pdf=false");
      expect(last).toContain("tag=possible_duplicate");
    });
  });
});
