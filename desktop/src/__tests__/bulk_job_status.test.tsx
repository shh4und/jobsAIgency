import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JobsPage } from "../pages/JobsPage";
import type { JobDetail, JobRecord, SummaryResponse } from "../lib/types";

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
    JD_FETCHED: 3,
    TRIAGED_IN: 0,
    TRIAGED_OUT: 0,
    CV_READY: 0,
    HITL_PENDING: 0,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 3,
  applied_today: 0,
  avg_match_score: 80,
  avg_ats_score: null,
  max_daily_applications: 10,
};

function makeJob(idx: number): JobRecord {
  const id = String(idx).repeat(64);
  return {
    id,
    canonical_url: `https://www.linkedin.com/jobs/view/${1000 + idx}`,
    source_platform: "linkedin",
    title: `Backend Job ${idx}`,
    company: `Company ${idx}`,
    status: "JD_FETCHED",
    match_score: 80 + idx,
    ats_score: null,
    ats_details: null,
    missing_requirements: [],
    triage_reasoning: null,
    pdf_path: null,
    has_pdf: false,
    hitl_reason: null,
    hitl_url: null,
    applied_at: null,
    duplicate_dismissed: false,
    possible_duplicate_of: null,
    last_error: null,
    created_at: "2026-12-28T10:00:00Z",
    updated_at: "2026-12-28T10:00:00Z",
    raw_jd_length: 120,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F4 — Multi-select and Bulk Status Actions", () => {
  it("supports Shift+Click range selection, inline confirmation, and partial failure reporting", async () => {
    const jobs = [makeJob(1), makeJob(2), makeJob(3)];
    const bulkPayloads: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.includes("/api/jobs/bulk-status") && method === "POST") {
        bulkPayloads.push(JSON.parse(String(init?.body ?? "{}")));
        return jsonResponse({
          status: "TRIAGED_OUT",
          requested_count: 3,
          updated_count: 2,
          failed_count: 1,
          updated_ids: [jobs[0].id, jobs[1].id],
          failed: [
            {
              id: jobs[2].id,
              title: jobs[2].title,
              reason: "Falha simulada",
            },
          ],
        });
      }
      if (url.includes(`/api/jobs/${jobs[0].id}`)) {
        const detail: JobDetail = { ...jobs[0], raw_jd: "JD text" };
        return jsonResponse(detail);
      }
      return jsonResponse({ items: jobs, total: 10, limit: 200, offset: 0 });
    });

    const onSummaryChanged = vi.fn();
    render(
      <JobsPage
        summary={SUMMARY}
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => {})}
        onSummaryChanged={onSummaryChanged}
      />,
    );

    // Wait for list to load
    await waitFor(() => {
      expect(screen.getByLabelText("Selecionar vaga Backend Job 1")).toBeTruthy();
    });

    // Click first, then Shift+Click third -> selects all 3
    fireEvent.click(screen.getByLabelText("Selecionar vaga Backend Job 1"));
    fireEvent.click(screen.getByLabelText("Selecionar vaga Backend Job 3"), {
      shiftKey: true,
    });

    expect(screen.getByText("3 vagas selecionadas")).toBeTruthy();

    // Banner to select all 10 matching appears since total (10) > loaded (3)
    expect(
      screen.getByRole("button", {
        name: /Selecionar todas as 10 vagas deste filtro/i,
      }),
    ).toBeTruthy();

    // Default bulk target is TRIAGED_OUT (sensitive) -> triggers inline confirmation
    fireEvent.click(screen.getByRole("button", { name: "Aplicar status" }));
    expect(screen.getByRole("button", { name: "Confirmar" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Confirmar" }));

    await waitFor(() => {
      expect(bulkPayloads).toHaveLength(1);
    });
    expect(bulkPayloads[0]).toMatchObject({
      status: "TRIAGED_OUT",
      job_ids: [jobs[0].id, jobs[1].id, jobs[2].id],
    });

    await waitFor(() => {
      expect(screen.getByText(/2 atualizada\(s\)/i)).toBeTruthy();
      expect(screen.getByText(/Falha simulada/i)).toBeTruthy();
    });
    expect(onSummaryChanged).toHaveBeenCalled();
  });

  it("supports select_all_matching with exclude_ids", async () => {
    const jobs = [makeJob(1), makeJob(2)];
    const bulkPayloads: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.includes("/api/jobs/bulk-status") && method === "POST") {
        bulkPayloads.push(JSON.parse(String(init?.body ?? "{}")));
        return jsonResponse({
          status: "TRIAGED_OUT",
          requested_count: 9,
          updated_count: 9,
          failed_count: 0,
          updated_ids: [jobs[0].id],
          failed: [],
        });
      }
      if (url.includes(`/api/jobs/${jobs[0].id}`)) {
        return jsonResponse({ ...jobs[0], raw_jd: "JD text" });
      }
      return jsonResponse({ items: jobs, total: 10, limit: 200, offset: 0 });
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
      expect(screen.getByLabelText("Selecionar carregadas")).toBeTruthy();
    });

    fireEvent.click(screen.getByLabelText("Selecionar carregadas"));
    fireEvent.click(
      screen.getByRole("button", {
        name: /Selecionar todas as 10 vagas deste filtro/i,
      }),
    );

    // Exclude job 2
    fireEvent.click(screen.getByLabelText("Selecionar vaga Backend Job 2"));
    expect(screen.getByText("9 vagas selecionadas")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Aplicar status" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirmar" }));

    await waitFor(() => {
      expect(bulkPayloads).toHaveLength(1);
    });
    expect(bulkPayloads[0]).toMatchObject({
      status: "TRIAGED_OUT",
      select_all_matching: true,
      exclude_ids: [jobs[1].id],
    });
  });
});
