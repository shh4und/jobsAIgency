import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PlatformBadge, getPlatformLabel } from "../components/StatusBadge";
import { JobsPage } from "../pages/JobsPage";
import type { JobDetail, JobRecord, SummaryResponse } from "../lib/types";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F5 — Dynamic platforms in UI", () => {
  it("formats known and unknown dynamic platform slugs cleanly", () => {
    expect(getPlatformLabel("workable")).toBe("Workable");
    expect(getPlatformLabel("workatastartup")).toBe("Work at a Startup");
    expect(getPlatformLabel("pandape")).toBe("Pandapé");
    expect(getPlatformLabel("acme_hiring")).toBe("Acme Hiring");

    render(<PlatformBadge platform="geekhunter" />);
    expect(screen.getByText("GeekHunter")).toBeTruthy();
  });

  it("populates JobsPage platform filter dynamically from summary.platforms", async () => {
    const summary: SummaryResponse = {
      counts: {
        NEW: 1,
        EXPIRED: 0,
        JD_FETCHED: 1,
        TRIAGED_IN: 0,
        TRIAGED_OUT: 0,
        CV_READY: 0,
        HITL_PENDING: 0,
        APPLIED: 0,
        ERROR: 0,
      },
      total_jobs: 2,
      applied_today: 0,
      avg_match_score: null,
      avg_ats_score: null,
      max_daily_applications: 10,
      platforms: [
        { id: "workable", label: "Workable", count: 1 },
        { id: "geekhunter", label: "GeekHunter", count: 1 },
      ],
    };

    const workableJob: JobRecord = {
      id: "w".repeat(64),
      canonical_url: "https://apply.workable.com/tuxcare/j/6E1AD13F1F",
      source_platform: "workable",
      title: "Backend Engineer",
      company: "TuxCare",
      status: "JD_FETCHED",
      match_score: null,
      ats_score: null,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: null,
      pdf_path: null,
      has_pdf: false,
      hitl_reason: null,
      hitl_url: null,
      applied_at: null,
      possible_duplicate_of: null,
      last_error: null,
      created_at: "2026-12-26T10:00:00Z",
      updated_at: "2026-12-26T10:00:00Z",
      raw_jd_length: 250,
    };
    const workableDetail: JobDetail = { ...workableJob, raw_jd: "Go Python" };

    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes(`/api/jobs/${workableJob.id}`)) {
        return jsonResponse(workableDetail);
      }
      if (url.includes("/api/jobs")) {
        return jsonResponse({
          items: [workableJob],
          total: 1,
          limit: 200,
          offset: 0,
        });
      }
      return jsonResponse({});
    });

    render(
      <JobsPage
        summary={summary}
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => {})}
        onSummaryChanged={vi.fn()}
      />,
    );

    // Open compact Filters popover first
    fireEvent.click(screen.getByRole("button", { name: /^Filtros/i }));

    const platformTrigger = screen.getByRole("button", {
      name: "Filtrar por plataforma",
    });
    fireEvent.click(platformTrigger);

    const workableOption = await screen.findByRole("option", {
      name: "Workable (1)",
    });
    expect(
      screen.getByRole("option", { name: "GeekHunter (1)" }),
    ).toBeTruthy();

    fireEvent.click(workableOption);

    await waitFor(() => {
      expect(
        requestedUrls.some((u) => u.includes("platform=workable")),
      ).toBe(true);
    });
  });
});
