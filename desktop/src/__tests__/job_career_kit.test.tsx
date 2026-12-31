import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JobCareerKitPanel } from "../components/JobCareerKitPanel";
import { ToastStack } from "../components/ToastStack";
import { api } from "../lib/api";
import {
  resetNotificationsStoreForTests,
  useNotifications,
} from "../lib/notifications";
import type { JobCareerKitResponse } from "../lib/types";

function ToastHarness() {
  const { toasts } = useNotifications();
  return <ToastStack toasts={toasts} onNavigateAction={vi.fn()} />;
}

function makeKit(
  overrides: Partial<JobCareerKitResponse> = {},
): JobCareerKitResponse {
  return {
    job_id: "job-123",
    has_tailored_resume: true,
    tailored_resume_id: "tr-123",
    language: "pt",
    has_raw_jd: true,
    cover_letter: null,
    cover_letter_word_count: 0,
    cover_letter_model: null,
    cover_letter_updated_at: null,
    interview_prep: null,
    interview_prep_model: null,
    interview_prep_updated_at: null,
    job_title: "Engenheira Backend Python",
    company: "FinScale",
    default_cover_letter_model: "google/gemini-2.5-flash",
    recommended_cover_letter_models: [
      {
        id: "recommended",
        model: "google/gemini-2.5-flash",
        label: "Recomendado",
        tier: "recommended",
        description: "Rápido e natural",
        estimated_cost_usd: 0.002,
        is_default: true,
        supports_json_mode: false,
      },
    ],
    default_interview_prep_model: "google/gemini-2.5-flash",
    recommended_interview_prep_models: [
      {
        id: "recommended",
        model: "google/gemini-2.5-flash",
        label: "Recomendado",
        tier: "recommended",
        description: "JSON confiável",
        estimated_cost_usd: 0.004,
        is_default: true,
        supports_json_mode: true,
      },
    ],
    ...overrides,
  };
}

describe("JobCareerKitPanel (FUT-5)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    resetNotificationsStoreForTests();
  });

  it("shows guidance when the job does not have a tailored resume yet", async () => {
    vi.spyOn(api, "getJobCareerKit").mockResolvedValue(
      makeKit({ has_tailored_resume: false, tailored_resume_id: null }),
    );

    render(<JobCareerKitPanel jobId="job-no-cv" />);

    expect(
      await screen.findByText(/Gere o currículo adaptado desta vaga/i),
    ).toBeTruthy();
  });

  it("generates and saves Cover Letter and generates Interview Prep", async () => {
    vi.spyOn(api, "getJobCareerKit").mockResolvedValue(makeKit());
    const genClSpy = vi
      .spyOn(api, "generateJobCoverLetter")
      .mockResolvedValue(
        makeKit({
          cover_letter: "Olá FinScale,\n\nExperiência sólida em FastAPI.",
          cover_letter_word_count: 6,
          cover_letter_model: "google/gemini-2.5-flash",
          cover_letter_updated_at: "2026-12-29T21:00:00Z",
        }),
      );
    const saveClSpy = vi
      .spyOn(api, "saveJobCoverLetter")
      .mockResolvedValue(
        makeKit({
          cover_letter: "Olá FinScale,\n\nTexto editado manualmente.",
          cover_letter_word_count: 5,
          cover_letter_model: "google/gemini-2.5-flash",
        }),
      );
    const genIpSpy = vi
      .spyOn(api, "generateJobInterviewPrep")
      .mockResolvedValue(
        makeKit({
          interview_prep: {
            role_fit_analysis: ["Forte aderência com FastAPI e PostgreSQL."],
            resume_questions: [
              {
                question: "Como você otimizou a latência p95?",
                focus_area: "Performance",
                suggested_answer_points: ["Explique índices e async."],
              },
            ],
            project_follow_ups: [],
            skill_gaps: [
              {
                skill: "Kubernetes",
                why_it_matters: "Ambiente de containers da vaga.",
                preparation_suggestion: "Revisar Deployments e Probes.",
              },
            ],
            talking_points: ["Resultados mensuráveis em pagamentos."],
          },
          interview_prep_model: "google/gemini-2.5-flash",
          interview_prep_updated_at: "2026-12-29T21:05:00Z",
        }),
      );

    render(
      <JobCareerKitPanel
        jobId="job-123"
        jobTitle="Engenheira Backend Python"
        company="FinScale"
      />,
    );

    const genButton = await screen.findByRole("button", {
      name: /Gerar Carta/i,
    });
    fireEvent.click(genButton);

    await waitFor(() => expect(genClSpy).toHaveBeenCalledTimes(1));
    const textarea = (await screen.findByLabelText(
      /Texto da Carta de Apresentação/i,
    )) as HTMLTextAreaElement;
    expect(textarea.value).toBe(
      "Olá FinScale,\n\nExperiência sólida em FastAPI.",
    );

    // Edit & save cover letter
    fireEvent.change(textarea, {
      target: { value: "Olá FinScale,\n\nTexto editado manualmente." },
    });
    const saveBtn = screen.getByRole("button", {
      name: /Salvar edição/i,
    }) as HTMLButtonElement;
    expect(saveBtn.disabled).toBe(false);
    fireEvent.click(saveBtn);
    await waitFor(() => expect(saveClSpy).toHaveBeenCalledTimes(1));

    // Switch to Interview Prep tab & generate
    fireEvent.click(screen.getByRole("tab", { name: /Interview Prep/i }));
    const genIpBtn = screen.getByRole("button", {
      name: /Gerar Preparação/i,
    });
    fireEvent.click(genIpBtn);

    await waitFor(() => expect(genIpSpy).toHaveBeenCalledTimes(1));
    expect(
      await screen.findByText(/Como você otimizou a latência p95\?/i),
    ).toBeTruthy();
    expect(screen.getByText("Kubernetes")).toBeTruthy();
  });

  it("prefers local Typst PDF renderer when provided for Cover Letter export", async () => {
    vi.spyOn(api, "getJobCareerKit").mockResolvedValue(
      makeKit({
        cover_letter: "Olá FinScale,\n\nCarta pronta para PDF.",
        cover_letter_word_count: 6,
      }),
    );
    const backendPdfSpy = vi.spyOn(api, "exportJobCoverLetterPdf");
    const localPdfSpy = vi
      .fn()
      .mockResolvedValue(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]));

    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-cl-pdf");
    URL.revokeObjectURL = vi.fn();

    try {
      render(
        <>
          <JobCareerKitPanel
            jobId="job-123"
            company="FinScale"
            onRenderCoverLetterPdfLocal={localPdfSpy}
          />
          <ToastHarness />
        </>,
      );

      const pdfBtn = await screen.findByRole("button", { name: /^PDF$/i });
      fireEvent.click(pdfBtn);

      await waitFor(() => expect(localPdfSpy).toHaveBeenCalledTimes(1));
      expect(backendPdfSpy).not.toHaveBeenCalled();
      expect(
        await screen.findByText(/PDF da carta exportado via Typst Rust/i),
      ).toBeTruthy();
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });
});
