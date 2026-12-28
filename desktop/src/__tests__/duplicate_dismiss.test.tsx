import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DuplicateBadge } from "../components/DuplicateBadge";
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
    CV_READY: 1,
    HITL_PENDING: 1,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 2,
  applied_today: 0,
  avg_match_score: 85,
  avg_ats_score: 80,
  max_daily_applications: 10,
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F2 — DuplicateBadge dismissible alert", () => {
  it("DuplicateBadge triggers onDismiss and stops click propagation", () => {
    const onParentClick = vi.fn();
    const onDismiss = vi.fn();

    render(
      <div onClick={onParentClick}>
        <DuplicateBadge
          duplicate={{
            id: "job-b",
            status: "CV_READY",
            title: "Backend Engineer",
            company: "Acme",
          }}
          onDismiss={onDismiss}
        />
      </div>,
    );

    const dismissBtn = screen.getByRole("button", {
      name: "Dispensar alerta de duplicata",
    });
    fireEvent.click(dismissBtn);

    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(onParentClick).not.toHaveBeenCalled();
  });

  it("JobsPage dismisses duplicate badge and clears paired job returned by API", async () => {
    const jobA: JobRecord = {
      id: "a".repeat(64),
      canonical_url: "https://www.linkedin.com/jobs/view/111",
      source_platform: "linkedin",
      title: "Backend Engineer",
      company: "Acme Corp",
      status: "HITL_PENDING",
      match_score: 86,
      ats_score: 81,
      ats_details: null,
      missing_requirements: [],
      triage_reasoning: null,
      pdf_path: null,
      has_pdf: false,
      hitl_reason: "Pergunta aberta",
      hitl_url: null,
      applied_at: null,
      duplicate_dismissed: false,
      possible_duplicate_of: {
        id: "b".repeat(64),
        status: "CV_READY",
        title: "Backend Engineer",
        company: "Acme Corp",
      },
      last_error: null,
      created_at: "2026-12-26T10:00:00Z",
      updated_at: "2026-12-26T10:00:00Z",
      raw_jd_length: 120,
    };

    const jobB: JobRecord = {
      ...jobA,
      id: "b".repeat(64),
      canonical_url: "https://www.glassdoor.com.br/job-listing/222",
      source_platform: "glassdoor",
      status: "CV_READY",
      hitl_reason: null,
      possible_duplicate_of: {
        id: jobA.id,
        status: "HITL_PENDING",
        title: "Backend Engineer",
        company: "Acme Corp",
      },
    };

    const detailA: JobDetail = { ...jobA, raw_jd: "Python FastAPI" };
    const dismissedDetailA: JobDetail = {
      ...detailA,
      duplicate_dismissed: true,
      possible_duplicate_of: null,
    };

    const dismissCalls: Array<{ url: string; method?: string }> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/dismiss-duplicate")) {
        dismissCalls.push({ url, method: init?.method });
        return jsonResponse({
          job: dismissedDetailA,
          cleared_job_ids: [jobA.id, jobB.id],
        });
      }
      if (url.includes(`/api/jobs/${jobA.id}`)) {
        return jsonResponse(detailA);
      }
      if (url.includes("/api/jobs")) {
        return jsonResponse({
          items: [jobA, jobB],
          total: 2,
          limit: 200,
          offset: 0,
        });
      }
      return jsonResponse({});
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
      expect(
        screen.getAllByRole("button", { name: "Dispensar alerta de duplicata" })
          .length,
      ).toBeGreaterThanOrEqual(2);
    });

    const dismissButtons = screen.getAllByRole("button", {
      name: "Dispensar alerta de duplicata",
    });
    fireEvent.click(dismissButtons[0]);

    await waitFor(() => {
      expect(dismissCalls).toHaveLength(1);
      expect(dismissCalls[0].method).toBe("POST");
      expect(
        screen.queryAllByRole("button", {
          name: "Dispensar alerta de duplicata",
        }),
      ).toHaveLength(0);
    });
  });
});
