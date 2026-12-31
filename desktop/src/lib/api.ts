import type {
  AccountsStatus,
  ApiErrorBody,
  BrowserLaunchRequest,
  BrowserLaunchResponse,
  BulkUpdateJobStatusRequest,
  BulkUpdateJobStatusResponse,
  CandidateProfile,
  CostGroupBy,
  CostsSummaryResponse,
  CreateFormQuestionRequest,
  CreateManualJobRequest,
  CreateManualJobResponse,
  DismissDuplicateResponse,
  EditableSettingsPatch,
  ExtractProfileRequest,
  ExtractProfileResponse,
  FormQuestionListQuery,
  FormQuestionListResponse,
  FormQuestionRecord,
  FxRateResponse,
  HealthResponse,
  JobCareerKitResponse,
  JobDetail,
  JobListQuery,
  JobListResponse,
  LlmProvidersStatus,
  LlmUsageEventsResponse,
  MasterResumeDeleteResponse,
  MasterResumeExtractRequest,
  MasterResumeExtractResponse,
  MasterResumeIngestResponse,
  MasterResumePasteRequest,
  MasterResumePreviewHtmlResponse,
  MasterResumePreviewRequest,
  MasterResumeSlot,
  MasterResumeSlotId,
  MasterResumeTranslateRequest,
  MasterResumeTranslateResponse,
  MasterResumeUpdateRequest,
  MasterResumeUpdateResponse,
  MasterResumesListResponse,
  OnboardingModelTask,
  OpenRouterCreditsResponse,
  PipelineCancelResponse,
  PipelineRunRequest,
  PipelineStatusResponse,
  PlatformsResponse,
  PublicSettings,
  RecommendedModelsResponse,
  ReexportJobPdfResponse,
  RestartServiceResponse,
  ServicesHealth,
  SessionDetailResponse,
  SessionListResponse,
  SessionLogsQuery,
  SessionLogsResponse,
  StartServiceResponse,
  StopServiceResponse,
  SummaryResponse,
  TaskRunState,
  UpdateFormQuestionRequest,
  UpdateJobDetailsRequest,
  UpdateJobDetailsResponse,
  UpdateJobStatusRequest,
  UpdateJobStatusResponse,
} from "./types";

const RAW_BASE_URL =
  (import.meta.env?.VITE_API_BASE_URL as string | undefined) ||
  "http://127.0.0.1:8788";

export const API_BASE_URL = RAW_BASE_URL.replace(/\/+$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly details?: unknown;
  readonly body?: ApiErrorBody;

  constructor(message: string, status: number, body?: ApiErrorBody) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = body?.details;
    this.body = body;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  baseUrl?: string;
}

function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>,
  baseUrl: string = API_BASE_URL,
): string {
  const normalizedBase = baseUrl.replace(/\/+$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = new URL(`${normalizedBase}${normalizedPath}`);
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== "") {
        url.searchParams.set(key, String(value));
      }
    }
  }
  return url.toString();
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  const fallback = `HTTP ${response.status} ${response.statusText}`.trim();
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      const body = (await response.json()) as ApiErrorBody;
      const message =
        typeof body?.error === "string" && body.error.trim()
          ? body.error
          : fallback;
      return new ApiError(message, response.status, body);
    } catch {
      return new ApiError(fallback, response.status);
    }
  }
  try {
    const text = (await response.text()).trim();
    return new ApiError(text || fallback, response.status);
  } catch {
    return new ApiError(fallback, response.status);
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
  query?: Record<string, string | number | boolean | null | undefined>,
): Promise<T> {
  const { method = "GET", body, signal, headers, baseUrl } = options;
  const requestHeaders: Record<string, string> = {
    Accept: "application/json",
    ...headers,
  };
  let serializedBody: string | undefined;
  if (body !== undefined) {
    requestHeaders["Content-Type"] = "application/json";
    serializedBody = JSON.stringify(body);
  }

  const response = await fetch(buildUrl(path, query, baseUrl), {
    method,
    headers: requestHeaders,
    body: serializedBody,
    signal,
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

// ---------------------------------------------------------------------------
// Health & Summary
// ---------------------------------------------------------------------------

export function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiRequest<HealthResponse>("/api/health", { signal });
}

export function getSummary(signal?: AbortSignal): Promise<SummaryResponse> {
  return apiRequest<SummaryResponse>("/api/summary", { signal });
}

export function getPlatforms(
  signal?: AbortSignal,
): Promise<PlatformsResponse> {
  return apiRequest<PlatformsResponse>("/api/platforms", { signal });
}

// ---------------------------------------------------------------------------
// Jobs
// ---------------------------------------------------------------------------

export function listJobs(
  query: JobListQuery = {},
  signal?: AbortSignal,
): Promise<JobListResponse> {
  return apiRequest<JobListResponse>(
    "/api/jobs",
    { signal },
    {
      status: query.status,
      platform: query.platform,
      q: query.q,
      has_pdf:
        query.has_pdf && query.has_pdf !== "all" ? query.has_pdf : undefined,
      tag: query.tag && query.tag !== "all" ? query.tag : undefined,
      sort_by: query.sort_by,
      sort_dir: query.sort_dir,
      limit: query.limit,
      offset: query.offset,
    },
  );
}

export function getJobDetail(
  jobId: string,
  signal?: AbortSignal,
): Promise<JobDetail> {
  return apiRequest<JobDetail>(`/api/jobs/${encodeURIComponent(jobId)}`, {
    signal,
  });
}

export function createManualJob(
  payload: CreateManualJobRequest,
  signal?: AbortSignal,
): Promise<CreateManualJobResponse> {
  return apiRequest<CreateManualJobResponse>("/api/jobs", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateJobStatus(
  jobId: string,
  payload: UpdateJobStatusRequest,
  signal?: AbortSignal,
): Promise<UpdateJobStatusResponse> {
  return apiRequest<UpdateJobStatusResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/status`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export function bulkUpdateJobStatus(
  payload: BulkUpdateJobStatusRequest,
  signal?: AbortSignal,
): Promise<BulkUpdateJobStatusResponse> {
  return apiRequest<BulkUpdateJobStatusResponse>("/api/jobs/bulk-status", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateJobDetails(
  jobId: string,
  payload: UpdateJobDetailsRequest,
  signal?: AbortSignal,
): Promise<UpdateJobDetailsResponse> {
  return apiRequest<UpdateJobDetailsResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    },
  );
}

export function dismissJobDuplicate(
  jobId: string,
  dismissed = true,
  signal?: AbortSignal,
): Promise<DismissDuplicateResponse> {
  return apiRequest<DismissDuplicateResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/dismiss-duplicate`,
    {
      method: "POST",
      body: { dismissed },
      signal,
    },
  );
}

export interface JobPdfUrlOptions {
  baseUrl?: string;
  cacheKey?: string | number | null;
}

export function getJobPdfUrl(
  jobId: string,
  baseUrlOrOptions: string | JobPdfUrlOptions = API_BASE_URL,
  cacheKey?: string | number | null,
): string {
  const baseUrl =
    typeof baseUrlOrOptions === "string"
      ? baseUrlOrOptions
      : (baseUrlOrOptions.baseUrl ?? API_BASE_URL);
  const version =
    typeof baseUrlOrOptions === "string"
      ? cacheKey
      : (baseUrlOrOptions.cacheKey ?? cacheKey);

  return buildUrl(
    `/api/jobs/${encodeURIComponent(jobId)}/pdf`,
    version !== undefined && version !== null && version !== ""
      ? { v: version }
      : undefined,
    baseUrl,
  );
}

export async function fetchJobPdfBlob(
  jobId: string,
  signal?: AbortSignal,
  cacheKey?: string | number | null,
): Promise<Blob> {
  const response = await fetch(getJobPdfUrl(jobId, { cacheKey }), {
    method: "GET",
    cache: "no-store",
    headers: {
      Accept: "application/pdf",
      "Cache-Control": "no-cache",
      Pragma: "no-cache",
    },
    signal,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return response.blob();
}

export function reexportJobPdf(
  jobId: string,
  options: { allowLocalFallback?: boolean } = {},
  signal?: AbortSignal,
): Promise<ReexportJobPdfResponse> {
  return apiRequest<ReexportJobPdfResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/pdf/reexport`,
    {
      method: "POST",
      body: {
        allow_local_fallback: Boolean(options.allowLocalFallback),
      },
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// Pipeline
// ---------------------------------------------------------------------------

export function getPipelineStatus(
  signal?: AbortSignal,
): Promise<PipelineStatusResponse> {
  return apiRequest<PipelineStatusResponse>("/api/pipeline/status", { signal });
}

export function runPipelineStep(
  request: PipelineRunRequest,
  signal?: AbortSignal,
): Promise<TaskRunState> {
  return apiRequest<TaskRunState>("/api/pipeline/run", {
    method: "POST",
    body: request,
    signal,
  });
}

export function cancelPipeline(
  signal?: AbortSignal,
): Promise<PipelineCancelResponse> {
  return apiRequest<PipelineCancelResponse>("/api/pipeline/cancel", {
    method: "POST",
    signal,
  });
}

// ---------------------------------------------------------------------------
// Sessions & Artifacts
// ---------------------------------------------------------------------------

export function listSessions(
  limit?: number,
  signal?: AbortSignal,
): Promise<SessionListResponse> {
  return apiRequest<SessionListResponse>("/api/sessions", { signal }, { limit });
}

export function getSessionDetail(
  sessionId: string,
  options: SessionLogsQuery = {},
  signal?: AbortSignal,
): Promise<SessionDetailResponse> {
  return apiRequest<SessionDetailResponse>(
    `/api/sessions/${encodeURIComponent(sessionId)}`,
    { signal },
    {
      limit: options.limit,
      offset: options.offset,
      level: options.level && options.level !== "ALL" ? options.level : undefined,
      q: options.q?.trim() || undefined,
      hide_transport_noise:
        options.hide_transport_noise !== undefined
          ? options.hide_transport_noise
          : undefined,
    },
  );
}

export function getSessionLogs(
  sessionId: string,
  options: SessionLogsQuery = {},
  signal?: AbortSignal,
): Promise<SessionLogsResponse> {
  return apiRequest<SessionLogsResponse>(
    `/api/sessions/${encodeURIComponent(sessionId)}/logs`,
    { signal },
    {
      limit: options.limit,
      offset: options.offset,
      level: options.level && options.level !== "ALL" ? options.level : undefined,
      q: options.q?.trim() || undefined,
      hide_transport_noise:
        options.hide_transport_noise !== undefined
          ? options.hide_transport_noise
          : undefined,
    },
  );
}

export function getSessionArtifact<T = unknown>(
  sessionId: string,
  artifactName: string,
  signal?: AbortSignal,
): Promise<T> {
  return apiRequest<T>(
    `/api/sessions/${encodeURIComponent(sessionId)}/artifacts/${encodeURIComponent(artifactName)}`,
    { signal },
  );
}

// ---------------------------------------------------------------------------
// Config: Profile & Settings
// ---------------------------------------------------------------------------

export function getProfile(signal?: AbortSignal): Promise<CandidateProfile> {
  return apiRequest<CandidateProfile>("/api/config/profile", { signal });
}

export function saveProfile(
  profile: CandidateProfile,
  signal?: AbortSignal,
): Promise<CandidateProfile> {
  return apiRequest<CandidateProfile>("/api/config/profile", {
    method: "PUT",
    body: profile,
    signal,
  });
}

// ---------------------------------------------------------------------------
// Master Resumes (FUT-2 — Slots PT-BR e EN)
// ---------------------------------------------------------------------------

export function getRecommendedModels(
  task: OnboardingModelTask = "resume_extraction",
  signal?: AbortSignal,
): Promise<RecommendedModelsResponse> {
  return apiRequest<RecommendedModelsResponse>(
    "/api/onboarding/recommended-models",
    { signal },
    { task },
  );
}

export async function extractOnboardingProfile(
  payload: ExtractProfileRequest,
  signal?: AbortSignal,
): Promise<ExtractProfileResponse> {
  const form = new FormData();
  if (payload.master_slot) {
    form.append("master_slot", payload.master_slot);
  }
  if (payload.resume_file) {
    form.append("resume_file", payload.resume_file, payload.resume_file.name);
  }
  if (payload.resume_text && payload.resume_text.trim()) {
    form.append("resume_text", payload.resume_text);
  }
  for (const file of payload.context_files ?? []) {
    form.append("context_files", file, file.name);
  }
  if (payload.context_text && payload.context_text.trim()) {
    form.append("context_text", payload.context_text);
  }
  if (payload.model && payload.model.trim()) {
    form.append("model", payload.model.trim());
  }

  const response = await fetch(buildUrl("/api/onboarding/extract-profile"), {
    method: "POST",
    body: form,
    signal,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as ExtractProfileResponse;
}

export function listMasterResumes(
  signal?: AbortSignal,
): Promise<MasterResumesListResponse> {
  return apiRequest<MasterResumesListResponse>("/api/master-resumes", {
    signal,
  });
}

export function getMasterResume(
  slot: MasterResumeSlotId,
  signal?: AbortSignal,
): Promise<MasterResumeSlot> {
  return apiRequest<MasterResumeSlot>(
    `/api/master-resumes/${encodeURIComponent(slot)}`,
    { signal },
  );
}

export async function uploadMasterResume(
  slot: MasterResumeSlotId,
  file: File,
  options: { title?: string; signal?: AbortSignal } = {},
): Promise<MasterResumeIngestResponse> {
  const form = new FormData();
  form.append("file", file, file.name);
  if (options.title && options.title.trim()) {
    form.append("title", options.title.trim());
  }
  const response = await fetch(
    buildUrl(`/api/master-resumes/${encodeURIComponent(slot)}/upload`),
    {
      method: "POST",
      body: form,
      signal: options.signal,
    },
  );
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as MasterResumeIngestResponse;
}

export function pasteMasterResume(
  slot: MasterResumeSlotId,
  payload: MasterResumePasteRequest,
  signal?: AbortSignal,
): Promise<MasterResumeIngestResponse> {
  return apiRequest<MasterResumeIngestResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}/paste`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export function extractMasterResume(
  slot: MasterResumeSlotId,
  payload: MasterResumeExtractRequest = {},
  signal?: AbortSignal,
): Promise<MasterResumeExtractResponse> {
  return apiRequest<MasterResumeExtractResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}/extract`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export function translateMasterResume(
  slot: MasterResumeSlotId,
  payload: MasterResumeTranslateRequest = {},
  signal?: AbortSignal,
): Promise<MasterResumeTranslateResponse> {
  return apiRequest<MasterResumeTranslateResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}/translate`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export function deleteMasterResume(
  slot: MasterResumeSlotId,
  signal?: AbortSignal,
): Promise<MasterResumeDeleteResponse> {
  return apiRequest<MasterResumeDeleteResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}`,
    {
      method: "DELETE",
      signal,
    },
  );
}

export function updateMasterResume(
  slot: MasterResumeSlotId,
  payload: MasterResumeUpdateRequest,
  signal?: AbortSignal,
): Promise<MasterResumeUpdateResponse> {
  return apiRequest<MasterResumeUpdateResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}`,
    {
      method: "PUT",
      body: payload,
      signal,
    },
  );
}

export function previewMasterResumeHtml(
  slot: MasterResumeSlotId,
  payload: MasterResumePreviewRequest = {},
  signal?: AbortSignal,
): Promise<MasterResumePreviewHtmlResponse> {
  return apiRequest<MasterResumePreviewHtmlResponse>(
    `/api/master-resumes/${encodeURIComponent(slot)}/preview-html`,
    {
      method: "POST",
      body: payload,
      signal,
    },
  );
}

export async function previewMasterResumePdf(
  slot: MasterResumeSlotId,
  payload: MasterResumePreviewRequest = {},
  signal?: AbortSignal,
): Promise<Uint8Array> {
  const response = await fetch(
    buildUrl(`/api/master-resumes/${encodeURIComponent(slot)}/preview-pdf`),
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/pdf",
      },
      body: JSON.stringify(payload),
      cache: "no-store",
      signal,
    },
  );
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  const buffer = await response.arrayBuffer();
  return new Uint8Array(buffer);
}

export function getMasterResumePdfUrl(
  slot: MasterResumeSlotId,
  cacheBust?: string | number,
): string {
  return buildUrl(
    `/api/master-resumes/${encodeURIComponent(slot)}/pdf`,
    cacheBust !== undefined ? { v: String(cacheBust) } : undefined,
  );
}

export function getSettings(signal?: AbortSignal): Promise<PublicSettings> {
  return apiRequest<PublicSettings>("/api/config/settings", { signal });
}

export function patchSettings(
  patch: EditableSettingsPatch,
  signal?: AbortSignal,
): Promise<PublicSettings> {
  return apiRequest<PublicSettings>("/api/config/settings", {
    method: "PATCH",
    body: patch,
    signal,
  });
}

// ---------------------------------------------------------------------------
// Accounts, Services Health & Browser Launch
// ---------------------------------------------------------------------------

export function getAccountsStatus(
  signal?: AbortSignal,
): Promise<AccountsStatus> {
  return apiRequest<AccountsStatus>("/api/accounts/status", { signal });
}

export function getLlmProvidersStatus(
  signal?: AbortSignal,
): Promise<LlmProvidersStatus> {
  return apiRequest<LlmProvidersStatus>("/api/llm/providers", { signal });
}

export function getServicesStatus(
  signal?: AbortSignal,
): Promise<ServicesHealth> {
  return apiRequest<ServicesHealth>("/api/services/status", { signal });
}

export function startService(
  service: string,
  signal?: AbortSignal,
): Promise<StartServiceResponse> {
  return apiRequest<StartServiceResponse>("/api/services/start", {
    method: "POST",
    body: { service },
    signal,
  });
}

export function stopService(
  service: string,
  options: { force?: boolean } = {},
  signal?: AbortSignal,
): Promise<StopServiceResponse> {
  return apiRequest<StopServiceResponse>("/api/services/stop", {
    method: "POST",
    body: { service, force: Boolean(options.force) },
    signal,
  });
}

export function restartService(
  service: string,
  options: { force?: boolean } = {},
  signal?: AbortSignal,
): Promise<RestartServiceResponse> {
  return apiRequest<RestartServiceResponse>("/api/services/restart", {
    method: "POST",
    body: { service, force: Boolean(options.force) },
    signal,
  });
}

export function launchBrowser(
  request: BrowserLaunchRequest = {},
  signal?: AbortSignal,
): Promise<BrowserLaunchResponse> {
  return apiRequest<BrowserLaunchResponse>("/api/browser/launch", {
    method: "POST",
    body: request,
    signal,
  });
}

// ---------------------------------------------------------------------------
// Open Questions Memory (form_questions)
// ---------------------------------------------------------------------------

export function listQuestions(
  query: FormQuestionListQuery = {},
  signal?: AbortSignal,
): Promise<FormQuestionListResponse> {
  return apiRequest<FormQuestionListResponse>(
    "/api/questions",
    { signal },
    {
      status: query.status && query.status !== "ALL" ? query.status : undefined,
      q: query.q,
      category: query.category,
      limit: query.limit,
      offset: query.offset,
    },
  );
}

export function createQuestion(
  payload: CreateFormQuestionRequest,
  signal?: AbortSignal,
): Promise<FormQuestionRecord> {
  return apiRequest<FormQuestionRecord>("/api/questions", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateQuestion(
  questionId: string,
  payload: UpdateFormQuestionRequest,
  signal?: AbortSignal,
): Promise<FormQuestionRecord> {
  return apiRequest<FormQuestionRecord>(
    `/api/questions/${encodeURIComponent(questionId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    },
  );
}

export function deleteQuestion(
  questionId: string,
  signal?: AbortSignal,
): Promise<{ deleted: boolean; id: string }> {
  return apiRequest<{ deleted: boolean; id: string }>(
    `/api/questions/${encodeURIComponent(questionId)}`,
    {
      method: "DELETE",
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// LLM Costs & OpenRouter Credits
// ---------------------------------------------------------------------------

export interface CostsSummaryQuery {
  date_from?: string;
  date_to?: string;
  model?: string;
  stage?: string;
  group_by?: CostGroupBy;
}

export interface CostEventsQuery {
  date_from?: string;
  date_to?: string;
  model?: string;
  stage?: string;
  session_id?: string;
  limit?: number;
  offset?: number;
}

export interface CostsBackfillResponse {
  sessions_scanned: number;
  events_found: number;
  inserted: number;
  skipped: number;
}

export function getCostsSummary(
  params: CostsSummaryQuery = {},
  signal?: AbortSignal,
): Promise<CostsSummaryResponse> {
  return apiRequest<CostsSummaryResponse>(
    "/api/costs/summary",
    { signal },
    {
      date_from: params.date_from,
      date_to: params.date_to,
      model: params.model && params.model !== "all" ? params.model : undefined,
      stage: params.stage && params.stage !== "all" ? params.stage : undefined,
      group_by: params.group_by,
    },
  );
}

export function listCostEvents(
  params: CostEventsQuery = {},
  signal?: AbortSignal,
): Promise<LlmUsageEventsResponse> {
  return apiRequest<LlmUsageEventsResponse>(
    "/api/costs/events",
    { signal },
    {
      date_from: params.date_from,
      date_to: params.date_to,
      model: params.model && params.model !== "all" ? params.model : undefined,
      stage: params.stage && params.stage !== "all" ? params.stage : undefined,
      session_id: params.session_id,
      limit: params.limit,
      offset: params.offset,
    },
  );
}

export function backfillCosts(
  signal?: AbortSignal,
): Promise<CostsBackfillResponse> {
  return apiRequest<CostsBackfillResponse>("/api/costs/backfill", {
    method: "POST",
    signal,
  });
}

export function getOpenRouterCredits(
  signal?: AbortSignal,
): Promise<OpenRouterCreditsResponse> {
  return apiRequest<OpenRouterCreditsResponse>("/api/costs/openrouter-credits", {
    signal,
  });
}

export function getFxRate(signal?: AbortSignal): Promise<FxRateResponse> {
  return apiRequest<FxRateResponse>("/api/costs/fx-rate", {
    signal,
  });
}

// ---------------------------------------------------------------------------
// Cover Letter & Interview Prep (FUT-5)
// ---------------------------------------------------------------------------

export function getJobCareerKit(
  jobId: string,
  signal?: AbortSignal,
): Promise<JobCareerKitResponse> {
  return apiRequest<JobCareerKitResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/career-kit`,
    { signal },
  );
}

export function generateJobCoverLetter(
  jobId: string,
  body: {
    model?: string;
    language?: "pt" | "en";
    custom_instructions?: string;
  } = {},
): Promise<JobCareerKitResponse> {
  return apiRequest<JobCareerKitResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/cover-letter/generate`,
    {
      method: "POST",
      body,
    },
  );
}

export function saveJobCoverLetter(
  jobId: string,
  coverLetter: string,
): Promise<JobCareerKitResponse> {
  return apiRequest<JobCareerKitResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/cover-letter`,
    {
      method: "PUT",
      body: { cover_letter: coverLetter },
    },
  );
}

export async function exportJobCoverLetterPdf(
  jobId: string,
  coverLetter?: string,
): Promise<Uint8Array> {
  const res = await fetch(
    buildUrl(`/api/jobs/${encodeURIComponent(jobId)}/cover-letter/pdf`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        coverLetter !== undefined ? { cover_letter: coverLetter } : {},
      ),
    },
  );
  if (!res.ok) {
    let message = `Falha ao exportar PDF (${res.status})`;
    try {
      const errData = (await res.json()) as { error?: string };
      if (errData?.error) message = errData.error;
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(message, res.status);
  }
  const buf = await res.arrayBuffer();
  return new Uint8Array(buf);
}

export function generateJobInterviewPrep(
  jobId: string,
  body: {
    model?: string;
    language?: "pt" | "en";
  } = {},
): Promise<JobCareerKitResponse> {
  return apiRequest<JobCareerKitResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/interview-prep/generate`,
    {
      method: "POST",
      body,
    },
  );
}

export const api = {
  baseUrl: API_BASE_URL,
  getHealth,
  getSummary,
  getPlatforms,
  listJobs,
  getJobDetail,
  createManualJob,
  updateJobDetails,
  updateJobStatus,
  bulkUpdateJobStatus,
  dismissJobDuplicate,
  getJobPdfUrl,
  fetchJobPdfBlob,
  reexportJobPdf,
  getJobCareerKit,
  generateJobCoverLetter,
  saveJobCoverLetter,
  exportJobCoverLetterPdf,
  generateJobInterviewPrep,
  getPipelineStatus,
  runPipelineStep,
  cancelPipeline,
  listSessions,
  getSessionDetail,
  getSessionLogs,
  getSessionArtifact,
  getProfile,
  saveProfile,
  getRecommendedModels,
  extractOnboardingProfile,
  listMasterResumes,
  getMasterResume,
  uploadMasterResume,
  pasteMasterResume,
  extractMasterResume,
  translateMasterResume,
  updateMasterResume,
  previewMasterResumeHtml,
  previewMasterResumePdf,
  getMasterResumePdfUrl,
  deleteMasterResume,
  getSettings,
  patchSettings,
  getAccountsStatus,
  getLlmProvidersStatus,
  getServicesStatus,
  startService,
  stopService,
  restartService,
  launchBrowser,
  listQuestions,
  createQuestion,
  updateQuestion,
  deleteQuestion,
  getCostsSummary,
  listCostEvents,
  backfillCosts,
  getOpenRouterCredits,
  getFxRate,
} as const;
