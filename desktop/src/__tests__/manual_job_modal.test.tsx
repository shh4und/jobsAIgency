import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { detectPlatformPreview } from "../components/AddJobModal";
import { JobsPage } from "../pages/JobsPage";
import type { JobDetail, SummaryResponse } from "../lib/types";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SUMMARY: SummaryResponse = {
  counts: {
    NEW: 1,
    EXPIRED: 0,
    JD_FETCHED: 0,
    TRIAGED_IN: 0,
    TRIAGED_OUT: 0,
    CV_READY: 0,
    HITL_PENDING: 0,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 1,
  applied_today: 0,
  avg_match_score: null,
  avg_ats_score: null,
  max_daily_applications: 10,
};

function makeJobDetail(overrides: Partial<JobDetail> = {}): JobDetail {
  return {
    id: "f".repeat(64),
    canonical_url: "https://apply.workable.com/acme/j/123",
    source_platform: "workable",
    title: "Backend Python Engineer",
    company: "Acme Labs",
    status: "NEW",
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
    duplicate_dismissed: false,
    possible_duplicate_of: null,
    last_error: null,
    created_at: "2026-12-28T12:00:00Z",
    updated_at: "2026-12-28T12:00:00Z",
    raw_jd_length: 0,
    raw_jd: null,
    ...overrides,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F10 — Manual Job Creation Modal", () => {
  it("detects platform preview from URL", () => {
    expect(detectPlatformPreview("https://apply.workable.com/acme/j/123")).toBe("workable");
    expect(detectPlatformPreview("https://www.linkedin.com/jobs/view/999")).toBe("linkedin");
    expect(detectPlatformPreview("https://acme.com/careers?gh_jid=42")).toBe("greenhouse");
    expect(detectPlatformPreview("https://vagas.nubank.com.br/backend")).toBe("nubank");
    expect(detectPlatformPreview("invalid")).toBeNull();
  });

  it("creates a job by link + description with char counter and calls POST /api/jobs", async () => {
    const createdJob = makeJobDetail({
      status: "TRIAGED_IN",
      raw_jd: "Descrição completa da vaga backend Python.",
      raw_jd_length: 42,
    });
    const postPayloads: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.includes("/api/jobs") && method === "POST") {
        postPayloads.push(JSON.parse(String(init?.body ?? "{}")));
        return jsonResponse({
          created: true,
          overwritten: false,
          job: createdJob,
        }, 201);
      }
      if (url.includes(`/api/jobs/${createdJob.id}`)) {
        return jsonResponse(createdJob);
      }
      return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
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

    fireEvent.click(screen.getByRole("button", { name: /Adicionar vaga/i }));
    expect(screen.getByRole("dialog")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: /Link \+ Descrição/i }));

    fireEvent.change(screen.getByLabelText(/URL da vaga/i), {
      target: { value: "https://apply.workable.com/acme/j/123" },
    });
    expect(screen.getByText("Workable")).toBeTruthy();

    fireEvent.change(screen.getByLabelText(/Título da vaga/i), {
      target: { value: "Backend Python Engineer" },
    });
    fireEvent.change(screen.getByLabelText(/Descrição da vaga/i), {
      target: { value: "Descrição completa da vaga backend Python." },
    });
    expect(screen.getByText(/42 caracteres/i)).toBeTruthy();

    fireEvent.click(screen.getByLabelText(/Status inicial/i));
    fireEvent.click(
      screen.getByRole("option", { name: /Aprovada direto/i }),
    );

    fireEvent.click(screen.getByRole("button", { name: /Salvar vaga/i }));

    await waitFor(() => {
      expect(postPayloads).toHaveLength(1);
    });
    expect(postPayloads[0]).toMatchObject({
      url: "https://apply.workable.com/acme/j/123",
      title: "Backend Python Engineer",
      raw_jd: "Descrição completa da vaga backend Python.",
      initial_status: "TRIAGED_IN",
      overwrite_existing: false,
    });
    expect(onSummaryChanged).toHaveBeenCalled();
  });

  it("handles 409 conflict inline with overwrite option", async () => {
    const existingJob = makeJobDetail({ title: "Vaga Existente" });
    const overwrittenJob = makeJobDetail({ title: "Vaga Atualizada" });
    let postCall = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.includes("/api/jobs") && method === "POST") {
        postCall += 1;
        if (postCall === 1) {
          return jsonResponse(
            {
              error: "Já existe uma vaga cadastrada com esta URL canônica.",
              existing_job: existingJob,
            },
            409,
          );
        }
        return jsonResponse({
          created: false,
          overwritten: true,
          job: overwrittenJob,
        });
      }
      if (url.includes(`/api/jobs/${overwrittenJob.id}`)) {
        return jsonResponse(overwrittenJob);
      }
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

    fireEvent.click(screen.getByRole("button", { name: /Adicionar vaga/i }));
    fireEvent.change(screen.getByLabelText(/URL da vaga/i), {
      target: { value: "https://apply.workable.com/acme/j/123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Salvar vaga/i }));

    await waitFor(() => {
      expect(screen.getByText("Vaga Existente")).toBeTruthy();
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Sobrescrever com estes dados/i }),
    );

    await waitFor(() => {
      expect(postCall).toBe(2);
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});
