import { render, screen, waitFor } from "@testing-library/react";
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
    JD_FETCHED: 0,
    TRIAGED_IN: 0,
    TRIAGED_OUT: 0,
    CV_READY: 0,
    HITL_PENDING: 2,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 2,
  applied_today: 0,
  avg_match_score: 0,
  avg_ats_score: null,
  max_daily_applications: 10,
};

function makeTallHitlJob(idx: number): JobRecord {
  return {
    id: String(idx).repeat(64),
    canonical_url: `https://www.glassdoor.com.br/job-listing/${idx}`,
    source_platform: "glassdoor",
    title: `DESENVOLVEDOR FULL STACK PLENO (${idx})`,
    company: "Jobbol",
    status: "HITL_PENDING",
    match_score: 0,
    ats_score: null,
    ats_details: null,
    missing_requirements: [],
    triage_reasoning: null,
    pdf_path: null,
    has_pdf: false,
    hitl_reason: "Revisão necessária",
    hitl_url: null,
    applied_at: null,
    posted_at: "2026-12-23",
    posted_at_source: "scraped",
    expires_at: "2027-04-27",
    duplicate_dismissed: false,
    possible_duplicate_of: {
      id: "9".repeat(64),
      status: "HITL_PENDING",
      title: `DESENVOLVEDOR FULL STACK PLENO (${idx})`,
      company: "Jobbol",
    },
    last_error: null,
    created_at: "2026-12-23T10:00:00Z",
    updated_at: "2026-12-28T10:00:00Z",
    raw_jd_length: 200,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("JobsPage virtualized list measurement", () => {
  it("preserves measured tall row heights without overlapping adjacent cards", async () => {
    const jobs = [makeTallHitlJob(1), makeTallHitlJob(2)];

    // Simulate realistic DOM height (172px) for measured virtualized rows
    const origGetRect = HTMLElement.prototype.getBoundingClientRect;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
      function (this: HTMLElement) {
        if (this.hasAttribute("data-index")) {
          return {
            x: 0,
            y: 0,
            top: 0,
            left: 0,
            bottom: 172,
            right: 360,
            width: 360,
            height: 172,
            toJSON: () => ({}),
          } as DOMRect;
        }
        return origGetRect.call(this);
      },
    );

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes(`/api/jobs/${jobs[0].id}`)) {
        const detail: JobDetail = { ...jobs[0], raw_jd: "JD" };
        return jsonResponse(detail);
      }
      return jsonResponse({ items: jobs, total: 2, limit: 200, offset: 0 });
    });

    const { container } = render(
      <JobsPage
        summary={SUMMARY}
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => {})}
        onSummaryChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("DESENVOLVEDOR FULL STACK PLENO (2)")).toBeTruthy();
    });

    await waitFor(() => {
      const row0 = container.querySelector('[data-index="0"]') as HTMLElement | null;
      const row1 = container.querySelector('[data-index="1"]') as HTMLElement | null;
      expect(row0).not.toBeNull();
      expect(row1).not.toBeNull();
      expect(row0!.style.transform).toBe("translateY(0px)");
      expect(row1!.style.transform).toBe("translateY(172px)");
    });
  });
});
