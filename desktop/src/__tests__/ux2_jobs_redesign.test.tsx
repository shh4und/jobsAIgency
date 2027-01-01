import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import { resetNotificationsStoreForTests } from "../lib/notifications";
import type {
  JobCareerKitResponse,
  JobDetail,
  JobRecord,
  SummaryResponse,
} from "../lib/types";
import { JobsPage } from "../pages/JobsPage";

function makeJob(id: string, title: string, company: string): JobRecord {
  return {
    id,
    canonical_url: `https://example.com/jobs/${id}`,
    source_platform: "linkedin",
    title,
    company,
    status: "CV_READY",
    match_score: 88,
    ats_score: 91,
    ats_details: null,
    missing_requirements: [],
    triage_reasoning: `Reasoning for ${title}`,
    pdf_path: `data/cvs/${id}.pdf`,
    has_pdf: true,
    hitl_reason: null,
    hitl_url: null,
    applied_at: null,
    last_error: null,
    created_at: "2026-12-30T10:00:00Z",
    updated_at: "2026-12-31T10:00:00Z",
    raw_jd_length: 120,
  };
}

function makeKit(jobId: string): JobCareerKitResponse {
  return {
    job_id: jobId,
    has_tailored_resume: true,
    tailored_resume_id: `tr-${jobId}`,
    language: "pt",
    has_raw_jd: true,
    cover_letter: "Olá equipe,\n\nCarta inicial salva.",
    cover_letter_word_count: 5,
    cover_letter_model: "google/gemini-2.5-flash",
    cover_letter_updated_at: "2026-12-31T11:00:00Z",
    interview_prep: {
      role_fit_analysis: ["Forte aderência técnica."],
      resume_questions: [
        {
          question: "Como escalou a API?",
          focus_area: "Arquitetura",
          suggested_answer_points: ["Cache e filas"],
        },
      ],
      project_follow_ups: [],
      skill_gaps: [],
      talking_points: ["Entrega consistente"],
    },
    interview_prep_model: "google/gemini-2.5-flash",
    interview_prep_updated_at: "2026-12-31T11:05:00Z",
    job_title: "Backend Engineer",
    company: "Acme",
    default_cover_letter_model: "google/gemini-2.5-flash",
    recommended_cover_letter_models: [
      {
        id: "rec",
        model: "google/gemini-2.5-flash",
        label: "Recomendado",
        tier: "recommended",
        description: "Rápido",
        estimated_cost_usd: 0.002,
        is_default: true,
        supports_json_mode: false,
      },
    ],
    default_interview_prep_model: "google/gemini-2.5-flash",
    recommended_interview_prep_models: [
      {
        id: "rec",
        model: "google/gemini-2.5-flash",
        label: "Recomendado",
        tier: "recommended",
        description: "JSON",
        estimated_cost_usd: 0.004,
        is_default: true,
        supports_json_mode: true,
      },
    ],
  };
}

const SUMMARY: SummaryResponse = {
  counts: {
    NEW: 0,
    EXPIRED: 0,
    JD_FETCHED: 0,
    TRIAGED_IN: 0,
    TRIAGED_OUT: 0,
    CV_READY: 2,
    HITL_PENDING: 0,
    APPLIED: 0,
    ERROR: 0,
  },
  total_jobs: 2,
  applied_today: 0,
  avg_match_score: 88,
  avg_ats_score: 91,
  max_daily_applications: 10,
};

describe("UX-2 — JobsPage & JobCareerKitPanel redesign", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetNotificationsStoreForTests();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("lazy-loads CareerKit only when opening Cover Letter / Interview Prep, protects isClDirty on job switch and regenerate, and collapses accordions", async () => {
    const job1 = makeJob("job-1", "Senior Python Dev", "Alpha Corp");
    const job2 = makeJob("job-2", "Staff Go Dev", "Beta Inc");

    vi.spyOn(api, "listJobs").mockResolvedValue({
      items: [job1, job2],
      total: 2,
      limit: 200,
      offset: 0,
    });
    vi.spyOn(api, "getJobDetail").mockImplementation(async (id) => {
      const base = id === "job-1" ? job1 : job2;
      return { ...base, raw_jd: `Full JD for ${base.title}` } as JobDetail;
    });
    const kitSpy = vi
      .spyOn(api, "getJobCareerKit")
      .mockImplementation(async (id) => makeKit(id));
    const genClSpy = vi
      .spyOn(api, "generateJobCoverLetter")
      .mockResolvedValue(makeKit("job-1"));

    render(
      <JobsPage
        summary={SUMMARY}
        refreshSignal={0}
        onLaunchBrowser={vi.fn(async () => {})}
        onSummaryChanged={vi.fn()}
        onRunStep={vi.fn(async () => {})}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Full JD for Senior Python Dev")).toBeTruthy();
    });

    // Lazy-load check: navigating with j/k on overview does NOT call getJobCareerKit
    expect(kitSpy).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => {
      expect(screen.getByText("Full JD for Staff Go Dev")).toBeTruthy();
    });
    expect(kitSpy).not.toHaveBeenCalled();

    // Go back to job-1 and open Cover Letter sub-tab
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => {
      expect(screen.getByText("Full JD for Senior Python Dev")).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("tab", { name: /Cover Letter/i }));
    await waitFor(() => {
      expect(kitSpy).toHaveBeenCalledTimes(1);
      expect(kitSpy).toHaveBeenCalledWith("job-1", expect.any(AbortSignal));
    });

    // Generation options are tucked inside popover
    expect(screen.queryByLabelText("Modelo LLM para Cover Letter")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Opções de geração/i }));
    expect(screen.getByLabelText("Modelo LLM para Cover Letter")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });

    // Edit Cover Letter -> dirty guard protects Regenerar Carta
    const textarea = await screen.findByLabelText(
      /Texto da Carta de Apresentação/i,
    );
    fireEvent.change(textarea, {
      target: { value: "Rascunho modificado manualmente pelo usuário" },
    });

    fireEvent.click(screen.getByRole("button", { name: /Regenerar Carta/i }));
    expect(genClSpy).not.toHaveBeenCalled();
    expect(
      screen.getByRole("alertdialog", { name: /Confirmar descarte da carta/i }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Cancelar$/i }));

    // Dirty guard also protects switching to another job
    fireEvent.click(screen.getByRole("button", { name: /Staff Go Dev/i }));
    expect(
      screen.getByRole("alertdialog", {
        name: /Confirmar descarte da Cover Letter/i,
      }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Continuar editando/i }));
    expect(
      screen.queryByRole("alertdialog", {
        name: /Confirmar descarte da Cover Letter/i,
      }),
    ).toBeNull();

    // Switching to Interview Prep tab on the SAME job reuses loaded kit without extra fetch
    fireEvent.click(screen.getByRole("tab", { name: /Interview Prep/i }));
    expect(kitSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Como escalou a API\?/i)).toBeTruthy();

    // Recolher tudo / Expandir tudo toggles all Interview Prep accordions
    fireEvent.click(screen.getByRole("button", { name: /Recolher tudo/i }));
    expect(screen.queryByText(/Como escalou a API\?/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Expandir tudo/i }));
    expect(screen.getByText(/Como escalou a API\?/i)).toBeTruthy();

    // Confirming job switch discards dirty draft and loads job-2
    fireEvent.click(screen.getByRole("button", { name: /Staff Go Dev/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Descartar e trocar/i }),
    );
    await waitFor(() => {
      expect(screen.getByText("Full JD for Staff Go Dev")).toBeTruthy();
    });
  });

  it("supports collapsible master list (`[`), Esc to clear bulk selection, and keeps checkboxes outside role='button'", async () => {
    const job1 = makeJob("job-1", "Senior Python Dev", "Alpha Corp");
    const job2 = makeJob("job-2", "Staff Go Dev", "Beta Inc");

    vi.spyOn(api, "listJobs").mockResolvedValue({
      items: [job1, job2],
      total: 2,
      limit: 200,
      offset: 0,
    });
    vi.spyOn(api, "getJobDetail").mockResolvedValue({
      ...job1,
      raw_jd: "JD text",
    } as JobDetail);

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
        screen.getByLabelText("Selecionar vaga Senior Python Dev"),
      ).toBeTruthy();
    });

    // Checkbox must NOT be nested inside an element with role="button" or <button>
    const checkbox = screen.getByLabelText("Selecionar vaga Senior Python Dev");
    expect(checkbox.closest('[role="button"]')).toBeNull();
    expect(checkbox.closest("button")).toBeNull();

    // Selecting a job and pressing Esc clears bulk selection
    fireEvent.click(checkbox);
    expect(screen.getByText("1 vaga selecionada")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("1 vaga selecionada")).toBeNull();

    // Pressing `[` collapses the master list and shows micro-navigator in inspector header
    fireEvent.keyDown(window, { key: "[" });
    expect(screen.queryByLabelText("Selecionar carregadas")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Expandir lista de vagas" }),
    ).toBeTruthy();
    expect(screen.getByText("1/2")).toBeTruthy();

    // Pressing `[` again restores the list
    fireEvent.keyDown(window, { key: "[" });
    expect(screen.getByLabelText("Selecionar carregadas")).toBeTruthy();
  });
});
