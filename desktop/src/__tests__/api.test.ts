import { afterEach, describe, expect, it, vi } from "vitest";
import {
  API_BASE_URL,
  ApiError,
  apiRequest,
  fetchJobPdfBlob,
  getJobPdfUrl,
  listJobs,
  patchSettings,
  reexportJobPdf,
  restartService,
  runPipelineStep,
  stopService,
  updateJobStatus,
} from "../lib/api";

function jsonResponse(body: unknown, status = 200, statusText = "OK"): Response {
  return new Response(JSON.stringify(body), {
    status,
    statusText,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("throws ApiError with status and 422 Pydantic validation details", async () => {
    const validationBody = {
      error: "Validation error",
      details: [
        {
          loc: ["body", "TRIAGE_MIN_SCORE"],
          msg: "Input should be less than or equal to 100",
          type: "less_than_equal",
        },
      ],
    };

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        jsonResponse(validationBody, 422, "Unprocessable Entity"),
      );

    let caught: unknown;
    try {
      await patchSettings({ TRIAGE_MIN_SCORE: 999 });
    } catch (err) {
      caught = err;
    }

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`${API_BASE_URL}/api/config/settings`);
    expect(init.method).toBe("PATCH");
    expect(init.body).toBe(JSON.stringify({ TRIAGE_MIN_SCORE: 999 }));

    expect(caught).toBeInstanceOf(ApiError);
    const apiErr = caught as ApiError;
    expect(apiErr.status).toBe(422);
    expect(apiErr.message).toBe("Validation error");
    expect(apiErr.details).toEqual(validationBody.details);
    expect(apiErr.body).toEqual(validationBody);
  });

  it("handles plain-text error responses and 204 empty responses", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response("Backend unavailable", {
          status: 503,
          statusText: "Service Unavailable",
          headers: { "Content-Type": "text/plain" },
        }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(apiRequest("/api/health")).rejects.toMatchObject({
      name: "ApiError",
      status: 503,
      message: "Backend unavailable",
    });

    const empty = await apiRequest<void>("/api/noop", { method: "DELETE" });
    expect(empty).toBeUndefined();
  });

  it("serializes listJobs query parameters and omits empty or undefined fields", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      jsonResponse({ items: [], total: 0, limit: 25, offset: 50 }),
    );

    await listJobs({
      status: "HITL_PENDING",
      platform: "linkedin",
      q: "python backend",
      limit: 25,
      offset: 50,
    });

    const calledUrl = new URL(fetchSpy.mock.calls[0][0] as string);
    expect(calledUrl.pathname).toBe("/api/jobs");
    expect(calledUrl.searchParams.get("status")).toBe("HITL_PENDING");
    expect(calledUrl.searchParams.get("platform")).toBe("linkedin");
    expect(calledUrl.searchParams.get("q")).toBe("python backend");
    expect(calledUrl.searchParams.get("limit")).toBe("25");
    expect(calledUrl.searchParams.get("offset")).toBe("50");

    fetchSpy.mockResolvedValueOnce(
      jsonResponse({ items: [], total: 0, limit: 50, offset: 0 }),
    );

    await listJobs({ q: "", limit: 10 });
    const secondUrl = new URL(fetchSpy.mock.calls[1][0] as string);
    expect(secondUrl.searchParams.has("q")).toBe(false);
    expect(secondUrl.searchParams.has("status")).toBe(false);
    expect(secondUrl.searchParams.get("limit")).toBe("10");
  });

  it("builds encoded getJobPdfUrl for default, custom base URLs, and optional cacheKey", () => {
    expect(getJobPdfUrl("job-123")).toBe(
      `${API_BASE_URL}/api/jobs/job-123/pdf`,
    );
    expect(getJobPdfUrl("id/with spaces?", "http://127.0.0.1:9999/")).toBe(
      "http://127.0.0.1:9999/api/jobs/id%2Fwith%20spaces%3F/pdf",
    );
    expect(getJobPdfUrl("job-123", { cacheKey: "2026-12-12T00:30:00Z" })).toBe(
      `${API_BASE_URL}/api/jobs/job-123/pdf?v=2026-12-12T00%3A30%3A00Z`,
    );
    expect(
      getJobPdfUrl("job-123", {
        baseUrl: "http://127.0.0.1:9999/",
        cacheKey: 42,
      }),
    ).toBe("http://127.0.0.1:9999/api/jobs/job-123/pdf?v=42");
    expect(getJobPdfUrl("job-123", { cacheKey: null })).toBe(
      `${API_BASE_URL}/api/jobs/job-123/pdf`,
    );
    expect(getJobPdfUrl("job-123", { cacheKey: "" })).toBe(
      `${API_BASE_URL}/api/jobs/job-123/pdf`,
    );
  });

  it("fetches PDF blobs with cache no-store and optional cacheKey", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      }),
    );

    const blob = await fetchJobPdfBlob("job-123", undefined, "rev-2");
    expect(blob.size).toBe(4);
    expect(fetchSpy).toHaveBeenCalledWith(
      `${API_BASE_URL}/api/jobs/job-123/pdf?v=rev-2`,
      expect.objectContaining({
        method: "GET",
        cache: "no-store",
        headers: expect.objectContaining({
          Accept: "application/pdf",
          "Cache-Control": "no-cache",
        }),
      }),
    );
  });

  it("sends JSON payloads for updateJobStatus and runPipelineStep", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({ updated: true, job: null }))
      .mockResolvedValueOnce(
        jsonResponse({
          task_id: "t-1",
          step: "triage",
          status: "running",
          started_at: "2026-12-12T00:00:00Z",
          finished_at: null,
          session_id: "s-1",
          params: {},
          report: null,
          error: null,
        }),
      );

    await updateJobStatus("job/1", { status: "APPLIED", notes: "Submitted" });
    expect(fetchSpy.mock.calls[0][0]).toBe(
      `${API_BASE_URL}/api/jobs/job%2F1/status`,
    );
    expect((fetchSpy.mock.calls[0][1] as RequestInit).method).toBe("POST");

    await runPipelineStep({ step: "triage", max_jobs: 5, dry_run: true });
    expect(fetchSpy.mock.calls[1][0]).toBe(`${API_BASE_URL}/api/pipeline/run`);
    expect((fetchSpy.mock.calls[1][1] as RequestInit).body).toBe(
      JSON.stringify({ step: "triage", max_jobs: 5, dry_run: true }),
    );
  });

  it("calls stopService, restartService, and reexportJobPdf with expected paths and payloads", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        jsonResponse({
          ok: true,
          service: "openrouter_proxy",
          stopped: true,
          killed_pids: [1234],
          forced: false,
          message: "Encerrado",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          ok: true,
          service: "resumematcher_frontend",
          stopped: true,
          killed_pids: [2345],
          forced: false,
          started: true,
          pid: 3456,
          message: "Reiniciado",
          command: "npm run dev",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          ok: true,
          job_id: "job/99",
          tailored_resume_id: "rm-99",
          pdf_path: "/tmp/job.pdf",
          bytes: 93100,
          used_backend_pdf: true,
          updated_at: "2026-12-23T05:45:00Z",
        }),
      );

    await stopService("openrouter_proxy", { force: true });
    expect(fetchSpy.mock.calls[0][0]).toBe(`${API_BASE_URL}/api/services/stop`);
    expect((fetchSpy.mock.calls[0][1] as RequestInit).body).toBe(
      JSON.stringify({ service: "openrouter_proxy", force: true }),
    );

    await restartService("resumematcher_frontend");
    expect(fetchSpy.mock.calls[1][0]).toBe(
      `${API_BASE_URL}/api/services/restart`,
    );
    expect((fetchSpy.mock.calls[1][1] as RequestInit).body).toBe(
      JSON.stringify({ service: "resumematcher_frontend", force: false }),
    );

    await reexportJobPdf("job/99");
    expect(fetchSpy.mock.calls[2][0]).toBe(
      `${API_BASE_URL}/api/jobs/job%2F99/pdf/reexport`,
    );
    expect((fetchSpy.mock.calls[2][1] as RequestInit).body).toBe(
      JSON.stringify({ allow_local_fallback: false }),
    );
  });
});
