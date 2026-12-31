/**
 * Domain, REST API, WebSocket, and Tauri IPC types for job-agent desktop UI.
 * Mirrors src/config.py, src/db.py, src/server/app.py, src/server/services.py,
 * src/server/runner.py, and src/server/events.py.
 */

// ---------------------------------------------------------------------------
// Core Enums & Constants
// ---------------------------------------------------------------------------

export const JOB_STATUSES = [
  "NEW",
  "EXPIRED",
  "JD_FETCHED",
  "TRIAGED_IN",
  "TRIAGED_OUT",
  "CV_READY",
  "HITL_PENDING",
  "APPLIED",
  "ERROR",
] as const;

export type JobStatus = (typeof JOB_STATUSES)[number];

export const SOURCE_PLATFORMS = [
  "linkedin",
  "glassdoor",
  "indeed",
  "gupy",
  "nerdin",
  "other",
] as const;

export type SourcePlatform = string;

export interface PlatformCount {
  id: SourcePlatform;
  label: string;
  count: number;
}

export interface PlatformsResponse {
  items: PlatformCount[];
}

export const PIPELINE_STEPS = [
  "ingest",
  "fetch-jd",
  "triage",
  "build-cv",
  "pipeline",
  "apply",
] as const;

export type PipelineStep = (typeof PIPELINE_STEPS)[number];

export type AtomicPipelineStep = Exclude<PipelineStep, "pipeline">;

export type TaskRunStatus = "running" | "completed" | "failed" | "cancelled";

// ---------------------------------------------------------------------------
// API Error Envelope
// ---------------------------------------------------------------------------

export interface ApiErrorBody {
  error: string;
  details?: unknown;
  existing_job?: JobDetail;
}

// ---------------------------------------------------------------------------
// Health & Summary
// ---------------------------------------------------------------------------

export interface HealthResponse {
  status: string;
  service: string;
}

export interface PipelineSummary {
  counts: Record<JobStatus, number>;
  total_jobs: number;
  applied_today: number;
  avg_match_score: number | null;
  avg_ats_score: number | null;
  pending_questions?: number;
  platforms?: PlatformCount[];
  max_daily_applications?: number;
}

export interface SummaryResponse extends PipelineSummary {
  max_daily_applications: number;
}

// ---------------------------------------------------------------------------
// Jobs
// ---------------------------------------------------------------------------

export interface PossibleDuplicateRef {
  id: string;
  status: JobStatus;
  title: string | null;
  company: string | null;
}

export interface JobRecord {
  id: string;
  canonical_url: string;
  source_platform: SourcePlatform;
  title: string | null;
  company: string | null;
  status: JobStatus;
  match_score: number | null;
  ats_score: number | null;
  ats_details: Record<string, unknown> | null;
  missing_requirements: string[];
  triage_reasoning: string | null;
  pdf_path: string | null;
  has_pdf: boolean;
  hitl_reason: string | null;
  hitl_url: string | null;
  applied_at: string | null;
  posted_at?: string | null;
  posted_at_source?: string | null;
  expires_at?: string | null;
  duplicate_dismissed?: boolean;
  possible_duplicate_of?: PossibleDuplicateRef | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  raw_jd_length: number;
  raw_jd?: string | null;
}

export type JobItem = JobRecord;

export interface JobDetail extends JobRecord {
  raw_jd: string | null;
}

export type JobSortBy =
  | "updated_at"
  | "created_at"
  | "title"
  | "source_platform"
  | "match_score"
  | "ats_score";

export type SortDir = "desc" | "asc";
export type HasPdfFilter = "all" | "true" | "false";
export type JobTagFilter = "all" | "possible_duplicate";

export interface JobListQuery {
  status?: JobStatus | "ALL";
  platform?: SourcePlatform | "all";
  q?: string;
  has_pdf?: HasPdfFilter;
  tag?: JobTagFilter;
  sort_by?: JobSortBy;
  sort_dir?: SortDir;
  limit?: number;
  offset?: number;
}

export interface JobListResponse {
  items: JobRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface UpdateJobStatusRequest {
  status: JobStatus;
  notes?: string;
}

export interface UpdateJobStatusResponse {
  updated: boolean;
  job: JobDetail | null;
}

export interface BulkJobStatusFilters {
  status?: JobStatus | "ALL";
  platform?: SourcePlatform | "all";
  q?: string;
  has_pdf?: HasPdfFilter;
  tag?: JobTagFilter;
}

export interface BulkUpdateJobStatusRequest {
  status: JobStatus;
  notes?: string;
  job_ids?: string[];
  select_all_matching?: boolean;
  filters?: BulkJobStatusFilters;
  exclude_ids?: string[];
}

export interface BulkStatusFailure {
  id: string;
  title: string | null;
  reason: string;
}

export interface BulkUpdateJobStatusResponse {
  status: JobStatus;
  requested_count: number;
  updated_count: number;
  failed_count: number;
  updated_ids: string[];
  failed: BulkStatusFailure[];
}

export interface UpdateJobDetailsRequest {
  title?: string;
  company?: string | null;
}

export interface UpdateJobDetailsResponse {
  updated: boolean;
  job: JobDetail | null;
}

export interface DismissDuplicateResponse {
  job: JobDetail;
  cleared_job_ids: string[];
}

export type ManualJobInitialStatus = "NEW" | "JD_FETCHED" | "TRIAGED_IN";
export type ManualAutoRunStep = "fetch-jd" | "triage" | "build-cv";

export interface CreateManualJobRequest {
  url: string;
  raw_jd?: string | null;
  title?: string | null;
  company?: string | null;
  initial_status?: ManualJobInitialStatus;
  expires_at?: string | null;
  resolve_redirects?: boolean;
  overwrite_existing?: boolean;
  auto_run_steps?: ManualAutoRunStep[];
}

export interface CreateManualJobResponse {
  created: boolean;
  overwritten: boolean;
  job: JobDetail;
  task?: TaskRunState | null;
  pipeline_warning?: string | null;
}

// ---------------------------------------------------------------------------
// Pipeline Execution
// ---------------------------------------------------------------------------

export interface TaskRunState {
  task_id: string;
  step: PipelineStep | string;
  steps?: string[];
  status: TaskRunStatus;
  started_at: string;
  finished_at: string | null;
  session_id: string | null;
  params: Record<string, unknown>;
  report: Record<string, unknown> | null;
  error: string | null;
}

export interface PipelineStatusResponse {
  running: boolean;
  active: TaskRunState | null;
  recent: TaskRunState[];
}

export interface PipelineRunParams {
  max_emails?: number | null;
  max_jobs?: number | null;
  concurrency?: number | null;
  mark_as_read?: boolean;
  headless?: boolean | null;
  job_id?: string | null;
  dry_run?: boolean;
  auto_submit?: boolean;
  retry_hitl?: boolean;
  retry_errors?: boolean;
}

export interface PipelineRunRequest extends PipelineRunParams {
  step?: PipelineStep;
  steps?: AtomicPipelineStep[];
}

export interface PipelineCancelResponse {
  cancelled: boolean;
  reason?: string;
  active?: TaskRunState | null;
}

// ---------------------------------------------------------------------------
// Sessions & Artifacts
// ---------------------------------------------------------------------------

export type SessionReportStatus =
  | "finished"
  | "completed"
  | "failed"
  | "cancelled"
  | "running"
  | (string & {});

export type SessionSummaryMetrics = Record<string, number | string>;

export interface SessionReportDocument {
  task_id: string | null;
  session_id: string | null;
  step: string;
  steps: string[];
  status: SessionReportStatus;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  params: Record<string, unknown>;
  report: Record<string, unknown> | null;
  error: string | null;
}

export type SessionLogLevelFilter =
  | "INFO+"
  | "ALL"
  | "DEBUG"
  | "INFO"
  | "WARNING"
  | "ERROR";

export interface SessionLogsQuery {
  limit?: number;
  offset?: number;
  level?: SessionLogLevelFilter | string | null;
  q?: string | null;
  hide_transport_noise?: boolean;
}

export interface SessionLogLevelCounts {
  "INFO+": number;
  ALL: number;
  DEBUG: number;
  INFO: number;
  WARNING: number;
  ERROR: number;
}

export interface SessionLogsResponse {
  session_id: string;
  total: number;
  unfiltered_total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  filtered_noise_count?: number;
  level_counts?: SessionLogLevelCounts;
  entries: SessionLogEntry[];
}

export interface SessionSummary {
  session_id: string;
  has_jsonl: boolean;
  line_count: number;
  size_bytes: number;
  artifacts_count: number;
  modified_at: number;
  cost_usd?: number | null;
  has_report?: boolean;
  step?: string | null;
  steps?: string[];
  status?: SessionReportStatus | null;
  duration_seconds?: number | null;
  summary_metrics?: SessionSummaryMetrics;
}

export interface SessionListResponse {
  items: SessionSummary[];
}

export interface SessionLogEntry {
  ts?: string;
  level?: string;
  logger?: string;
  message?: string;
  event?: string;
  raw?: unknown;
  [key: string]: unknown;
}

export interface SessionDetailResponse {
  session_id: string;
  has_report?: boolean;
  report?: SessionReportDocument | null;
  total_lines: number;
  total?: number;
  unfiltered_total?: number;
  offset: number;
  limit: number;
  has_more?: boolean;
  filtered_noise_count?: number;
  level_counts?: SessionLogLevelCounts;
  entries: SessionLogEntry[];
  artifacts: string[];
}

// ---------------------------------------------------------------------------
// Candidate Profile (mirrors src/config.py CandidateProfile v2)
// ---------------------------------------------------------------------------

export type SkillLevel = "beginner" | "basic" | "intermediate" | "advanced" | "expert";
export type SeniorityLevel =
  | "intern"
  | "junior"
  | "mid"
  | "senior"
  | "staff"
  | "principal"
  | "lead";
export type LanguageProficiency =
  | "beginner"
  | "basic"
  | "intermediate"
  | "advanced"
  | "fluent"
  | "native";
export type SalaryPeriod = "monthly" | "yearly" | "hourly";
export type ContractType = "CLT" | "PJ" | "contractor" | "internship" | "other";
export type WorkModel = "remote" | "hybrid" | "onsite";
export type UnknownAnswerPolicy = "leave_blank_and_flag_hitl" | "abort_application";

export const PCD_TYPES = [
  "fisica",
  "auditiva",
  "visual",
  "intelectual",
  "psicossocial",
  "tea",
  "multipla",
  "reabilitado_inss",
] as const;

export type PcdType = (typeof PCD_TYPES)[number];

export type BiologicalSex =
  | "feminino"
  | "masculino"
  | "intersexo"
  | "prefer_not_to_say";

export type GenderIdentity =
  | "mulher_cis"
  | "mulher_trans"
  | "homem_cis"
  | "homem_trans"
  | "nao_binario"
  | "outro"
  | "prefer_not_to_say";

export type SexualOrientation =
  | "heterossexual"
  | "homossexual"
  | "bissexual"
  | "pansexual"
  | "assexual"
  | "outro"
  | "prefer_not_to_say";

export type RaceEthnicity =
  | "branca"
  | "preta"
  | "parda"
  | "amarela"
  | "indigena"
  | "prefer_not_to_say";

export interface DiversityInfo {
  is_pcd: boolean;
  pcd_types: (PcdType | (string & {}))[];
  pcd_has_medical_report?: boolean | null;
  biological_sex?: BiologicalSex | null;
  gender_identity?: GenderIdentity | null;
  sexual_orientation?: SexualOrientation | null;
  race_ethnicity?: RaceEthnicity | null;
}

export interface PersonalInfo {
  full_name: string;
  preferred_name?: string | null;
  email: string;
  phone: string;
  date_of_birth?: string | null;
  nationality?: string | null;
  pronouns?: string | null;
  cpf?: string | null;
  national_id?: string | null;
  city: string;
  state: string;
  country: string;
  zip_code: string;
}

export interface ProfessionalLinks {
  github?: string | null;
  linkedin?: string | null;
  portfolio?: string | null;
  other: Record<string, string>;
}

export interface SkillItem {
  name: string;
  years_of_experience: number;
  level: SkillLevel;
  last_used_year?: number | null;
  professional: boolean;
}

export interface TechStack {
  primary_role: string;
  seniority: SeniorityLevel;
  total_years_of_experience: number;
  skills: SkillItem[];
  familiar_concepts?: string[];
  certifications: string[];
}

export interface ExperienceItem {
  role: string;
  company: string;
  employment_type?: string | null;
  location?: string | null;
  start_date: string;
  end_date?: string | null;
  current: boolean;
  highlights: string[];
}

export interface EducationItem {
  institution: string;
  degree: string;
  field_of_study: string;
  start_date: string;
  end_date?: string | null;
  status?: string | null;
  focus_areas: string[];
  gpa_local?: number | null;
  gpa_local_scale?: number | null;
  gpa_us?: number | null;
}

export interface ProjectItem {
  name: string;
  role?: string | null;
  url?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  current: boolean;
  highlights: string[];
}

export interface LanguageSkill {
  language: string;
  proficiency: LanguageProficiency;
}

export interface SalaryExpectation {
  currency: string;
  period: SalaryPeriod;
  contract_types: ContractType[];
  minimum?: number | null;
  target?: number | null;
  pj_minimum?: number | null;
  pj_target?: number | null;
  has_active_cnpj?: boolean | null;
  has_pj_experience?: boolean | null;
  negotiable: boolean;
  usd_minimum?: number | null;
  usd_target?: number | null;
  usd_period?: SalaryPeriod;
  usd_brl_rate?: number | null;
  eur_minimum?: number | null;
  eur_target?: number | null;
  eur_period?: SalaryPeriod;
  eur_brl_rate?: number | null;
  accept_min_offer_above?: number | null;
  last_remuneration?: number | null;
  last_benefits?: string | null;
  prefer_not_disclose_last_salary?: boolean;
  max_salary_multiplier_hitl?: number | null;
}

export interface WorkAuthorization {
  country: string;
  authorized: boolean;
  requires_sponsorship: boolean;
}

export interface LocationPreferences {
  current_location: string;
  work_models: WorkModel[];
  hybrid_cities?: string[];
  onsite_cities?: string[];
  willing_to_relocate: boolean;
  willing_to_travel?: boolean | "occasional";
  require_explicit_work_model_for_remote?: boolean;
  relocation_targets: string[];
  accepted_timezones: string[];
  work_authorization: WorkAuthorization[];
  notice_period_days?: number | null;
  available_from?: string | null;
}

export interface StrictConstraints {
  unknown_answer_policy: UnknownAnswerPolicy;
  never_claim_skills: string[];
  require_human_review_for: string[];
  forbidden_actions: string[];
  fixed_answers: Record<string, string>;
  rules: string[];
}

export interface CandidateProfile {
  schema_version: number;
  target_seniority: string[];
  personal: PersonalInfo;
  links: ProfessionalLinks;
  tech_stack: TechStack;
  experience: ExperienceItem[];
  education: EducationItem[];
  projects: ProjectItem[];
  languages: LanguageSkill[];
  salary: SalaryExpectation;
  location: LocationPreferences;
  diversity?: DiversityInfo;
  summary?: string | null;
  open_questions?: Record<string, string>;
  strict_constraints: StrictConstraints;
}

// ---------------------------------------------------------------------------
// Settings (.env)
// ---------------------------------------------------------------------------

export type JevTriageMode = "pre_filter" | "only";
export type ResumeMatcherPromptId = "nudge" | "keywords" | "full" | "heavy";
export type OpenRouterReasoningMode = "enabled_false" | "effort_none" | "off";
export type PdfEngineMode = "auto" | "typst" | "playwright";
export type LlmProviderId =
  | "openrouter"
  | "agy_cli"
  | "claude_cli"
  | "codex_cli"
  | "opencode_cli";
export type StageLlmProviderOverride = "" | LlmProviderId;

export interface CliProviderProbe {
  provider: Exclude<LlmProviderId, "openrouter">;
  cli_name: string;
  label: string;
  available: boolean;
  binary_path: string | null;
  configured_model: string | null;
  cost_usd: number;
}

export interface StageLlmRouteStatus {
  provider: LlmProviderId;
  model: string;
  is_cli: boolean;
  ready: boolean;
}

export interface LlmProvidersStatus {
  mode: "openrouter" | "hybrid" | "cli_only";
  global_provider: LlmProviderId;
  has_openrouter_key: boolean;
  cli_only_no_openrouter_key: boolean;
  installed_count: number;
  cli_triage_concurrency: number;
  cli_llm_concurrency: number;
  providers: Record<string, CliProviderProbe>;
  stages: Record<string, StageLlmRouteStatus>;
}

export interface PublicSettings {
  has_openrouter_key: boolean;
  openrouter_api_key_masked: string;
  OPENROUTER_BASE_URL: string;
  LLM_PROVIDER?: LlmProviderId;
  TRIAGE_PROVIDER?: StageLlmProviderOverride;
  TAILORING_PROVIDER?: StageLlmProviderOverride;
  MASTER_CV_PROVIDER?: StageLlmProviderOverride;
  ONBOARDING_PROVIDER?: StageLlmProviderOverride;
  CAREER_KIT_PROVIDER?: StageLlmProviderOverride;
  APPLY_PROVIDER?: StageLlmProviderOverride;
  CLI_LLM_CONCURRENCY?: number;
  CLI_TRIAGE_CONCURRENCY?: number;
  CLI_LLM_TIMEOUT_SECONDS?: number;
  AGY_CLI_BIN?: string;
  CLAUDE_CLI_BIN?: string;
  CODEX_CLI_BIN?: string;
  OPENCODE_CLI_BIN?: string;
  AGY_CLI_MODEL?: string;
  CLAUDE_CLI_MODEL?: string;
  CODEX_CLI_MODEL?: string;
  OPENCODE_CLI_MODEL?: string;
  TRIAGE_MODEL: string;
  BROWSER_AGENT_MODEL: string;
  BROWSER_AGENT_MODE: string;
  TRIAGE_CONCURRENCY: number;
  TRIAGE_MIN_SCORE: number;
  TRIAGE_MAX_REQUIRED_YEARS: number;
  MAX_DAILY_APPLICATIONS: number;
  JEV_ENABLED: boolean;
  JEV_MODEL: string;
  JEV_TRIAGE_MODE: JevTriageMode;
  JEV_PREFILTER_MIN_SCORE: number;
  JEV_CONCURRENCY: number;
  JEV_BROWSER_GUARD_ENABLED: boolean;
  CHROMIUM_USER_DATA_DIR: string;
  CHROMIUM_EXECUTABLE_PATH: string;
  BROWSER_CDP_URL: string;
  HEADLESS: boolean;
  SCRAPER_MIN_DELAY_SECONDS: number;
  SCRAPER_MAX_DELAY_SECONDS: number;
  SCRAPER_NAV_TIMEOUT_MS: number;
  TAILORING_MODEL: string;
  TAILORING_PROMPT_ID: ResumeMatcherPromptId;
  TAILORING_REASONING_MODE: OpenRouterReasoningMode;
  PDF_ENGINE: PdfEngineMode;
  GMAIL_QUERY: string;
  SESSION_LOGS_ENABLED: boolean;
}

export type EditableSettingsPatch = Partial<
  Omit<PublicSettings, "has_openrouter_key" | "openrouter_api_key_masked"> & {
    OPENROUTER_API_KEY: string | null;
  }
>;

// ---------------------------------------------------------------------------
// Accounts, Services Health & Browser Launch
// ---------------------------------------------------------------------------

export interface AccountsStatus {
  openrouter: {
    configured: boolean;
    base_url: string;
    triage_model: string;
    browser_model: string;
    jev_enabled: boolean;
  };
  llm_providers?: LlmProvidersStatus;
  gmail: {
    credentials_present: boolean;
    token_present: boolean;
    credentials_path: string;
    token_path: string;
    query: string;
  };
  profile: {
    exists: boolean;
    valid: boolean;
    error: string | null;
    path: string;
  };
  browser: {
    user_data_dir: string;
    user_data_exists: boolean;
    executable_path: string | null;
    executable_exists: boolean;
    cdp_url: string | null;
    headless: boolean;
  };
}

export interface ServiceProbe {
  url: string;
  healthy: boolean;
  status_code?: number;
  error?: string;
}

export interface NativeResumeEngineProbe extends ServiceProbe {
  mode?: string;
  renderer?: string;
  pdf_engine?: PdfEngineMode | string;
  typst_available?: boolean;
  typst_bin?: string | null;
  master_slots?: string[];
  tailored_count?: number;
}

export interface ServicesHealth {
  native_resume_engine: NativeResumeEngineProbe;
}

export type LocalServiceId = "ollama";

export interface StartServiceResponse {
  ok: boolean;
  service: string;
  started: boolean;
  pid: number | null;
  message: string;
  command: string;
}

export interface StopServiceResponse {
  ok: boolean;
  service: string;
  stopped: boolean;
  killed_pids: number[];
  forced: boolean;
  message: string;
}

export interface RestartServiceResponse {
  ok: boolean;
  service: string;
  stopped: boolean;
  killed_pids: number[];
  forced: boolean;
  started: boolean;
  pid: number | null;
  message: string;
  command: string;
}

export interface ReexportJobPdfResponse {
  ok: boolean;
  job_id: string;
  tailored_resume_id: string;
  pdf_path: string;
  bytes: number;
  used_backend_pdf: boolean;
  updated_at: string | null;
}

export interface BrowserLaunchRequest {
  url?: string;
  cdp_port?: number | null;
}

export interface BrowserLaunchResponse {
  launched: boolean;
  pid: number;
  url: string;
}

// ---------------------------------------------------------------------------
// Open Questions Memory (form_questions)
// ---------------------------------------------------------------------------

export const FORM_QUESTION_STATUSES = [
  "PENDING",
  "ANSWERED",
  "IGNORED",
] as const;

export type FormQuestionStatus = (typeof FORM_QUESTION_STATUSES)[number];

export interface FormQuestionRecord {
  id: string;
  normalized_question: string;
  question_text: string;
  answer: string | null;
  category: string | null;
  language: string | null;
  status: FormQuestionStatus;
  times_seen: number;
  last_job_id: string | null;
  last_company: string | null;
  first_seen_at: string;
  last_seen_at: string;
  answered_at: string | null;
  updated_at: string;
}

export interface FormQuestionListQuery {
  status?: FormQuestionStatus | "ALL";
  q?: string;
  category?: string;
  limit?: number;
  offset?: number;
}

export interface FormQuestionListResponse {
  items: FormQuestionRecord[];
  total: number;
  limit: number;
  offset: number;
  counts: Record<FormQuestionStatus, number>;
}

export interface CreateFormQuestionRequest {
  question_text: string;
  answer?: string | null;
  category?: string | null;
  language?: string | null;
  status?: FormQuestionStatus;
}

export interface UpdateFormQuestionRequest {
  question_text?: string;
  answer?: string | null;
  category?: string | null;
  language?: string | null;
  status?: FormQuestionStatus;
}

// ---------------------------------------------------------------------------
// LLM Costs & OpenRouter Usage
// ---------------------------------------------------------------------------

export type CostGroupBy = "day" | "week" | "month";

export interface CostBreakdownItem {
  stage?: string;
  model?: string;
  cost_usd: number;
  calls: number;
  input_tokens: number;
  output_tokens: number;
}

export interface CostSeriesPoint {
  bucket: string;
  cost_usd: number;
  calls: number;
}

export interface CostsSummaryResponse {
  total_usd: number;
  today_usd: number;
  week_usd: number;
  month_usd: number;
  total_calls: number;
  total_input_tokens: number;
  total_output_tokens: number;
  by_stage: CostBreakdownItem[];
  by_model: CostBreakdownItem[];
  series: CostSeriesPoint[];
  available_models: string[];
  available_stages: string[];
}

export interface LlmUsageEventItem {
  id: number;
  ts: string;
  session_id: string | null;
  stage: string;
  event_name: string;
  job_id: string | null;
  model: string | null;
  provider: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  cost_usd: number;
  latency_ms: number | null;
  source_key: string | null;
}

export interface LlmUsageEventsResponse {
  items: LlmUsageEventItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface OpenRouterCreditsResponse {
  configured: boolean;
  available: boolean;
  total_credits?: number | null;
  total_usage?: number | null;
  remaining_credits?: number | null;
  limit?: number | null;
  limit_remaining?: number | null;
  usage_daily?: number | null;
  usage_weekly?: number | null;
  usage_monthly?: number | null;
  is_free_tier?: boolean | null;
  error?: string | null;
}

export interface FxRateResponse {
  pair: string;
  rate: number | null;
  rate_date: string | null;
  source: string | null;
  fetched_at: string | null;
  stale: boolean;
  iof_pct: number;
}

// ---------------------------------------------------------------------------
// WebSocket Events (/ws/events)
// ---------------------------------------------------------------------------

export interface LogEventPayload {
  ts: string;
  level: string;
  logger: string;
  message: string;
  extras: Record<string, unknown>;
  exc_info?: string;
}

export interface HitlPendingPayload {
  job_id: string;
  title: string | null;
  company: string | null;
  source_platform?: SourcePlatform;
  hitl_reason: string | null;
  hitl_url: string;
}

export interface QuestionPendingPayload {
  count: number;
  question_ids: string[];
  latest_question?: string | null;
  last_company?: string | null;
  job_id?: string | null;
}

export interface DailyLimitReachedPayload {
  applied_today: number;
  max_daily_applications: number;
}

export interface ExpiringJobItem {
  id: string;
  title: string | null;
  company: string | null;
  status: JobStatus;
  source_platform: SourcePlatform;
  expires_at: string;
  hours_remaining: number;
}

// ---------------------------------------------------------------------------
// Master Resumes (FUT-2 — Slots PT-BR e EN)
// ---------------------------------------------------------------------------

export type MasterResumeSlotId = "pt" | "en";
export type MasterResumeSlotStatus =
  | "empty"
  | "raw_only"
  | "needs_review"
  | "ready";
export type MasterResumeDetectedLanguage = "pt" | "en" | "unknown";

export type ResumeSectionType =
  | "personalInfo"
  | "text"
  | "itemList"
  | "stringList";

export type ResumeDescriptionStyle = "bullet" | "plain";

export interface ResumePersonalInfo {
  name: string;
  title: string;
  email: string;
  phone: string;
  location: string;
  website?: string | null;
  linkedin?: string | null;
  github?: string | null;
}

export interface ResumeExperienceItem {
  id: number;
  title: string;
  company: string;
  location?: string | null;
  years: string;
  description: string[];
  descriptionStyles?: ResumeDescriptionStyle[];
  condensed?: boolean;
}

export interface ResumeEducationItem {
  id: number;
  institution: string;
  degree: string;
  years: string;
  description?: string | null;
}

export interface ResumeProjectItem {
  id: number;
  name: string;
  role: string;
  years: string;
  github?: string | null;
  website?: string | null;
  description: string[];
  descriptionStyles?: ResumeDescriptionStyle[];
}

export interface ResumeAdditionalInfo {
  technicalSkills: string[];
  languages: string[];
  certificationsTraining: string[];
  awards: string[];
}

export interface ResumeSectionMeta {
  id: string;
  key: string;
  displayName: string;
  sectionType: ResumeSectionType;
  isDefault: boolean;
  isVisible: boolean;
  order: number;
}

export interface ResumeCustomSectionItem {
  id: number;
  title: string;
  subtitle?: string | null;
  location?: string | null;
  years: string;
  description: string[];
  descriptionStyles?: ResumeDescriptionStyle[];
}

export interface ResumeCustomSection {
  sectionType: ResumeSectionType;
  items?: ResumeCustomSectionItem[] | null;
  strings?: string[] | null;
  text?: string | null;
}

export interface ResumeDataModel {
  personalInfo: ResumePersonalInfo;
  summary: string;
  workExperience: ResumeExperienceItem[];
  education: ResumeEducationItem[];
  personalProjects: ResumeProjectItem[];
  additional: ResumeAdditionalInfo;
  sectionMeta: ResumeSectionMeta[];
  customSections: Record<string, ResumeCustomSection>;
}

export type ResumeFontFamily = "serif" | "sans-serif" | "mono";
export type ResumeAccentColor = "blue" | "green" | "orange" | "red" | "neutral";
export type ResumeLinkStyle = "chip" | "url" | "text";
export type ResumeListStyleMode = "comma" | "pills";

export interface ResumeTemplateSettings {
  template: string;
  pageSize: "A4" | "LETTER";
  margins: {
    top: number;
    bottom: number;
    left: number;
    right: number;
  };
  spacing: {
    section: number;
    item: number;
    lineHeight: number;
  };
  fontSize: {
    base: number;
    headerScale: number;
    headerFont: ResumeFontFamily;
    bodyFont: ResumeFontFamily;
  };
  compactMode: boolean;
  showContactIcons: boolean;
  accentColor: ResumeAccentColor;
  linkStyle: ResumeLinkStyle;
  listStyle: {
    skills: ResumeListStyleMode;
    languages: ResumeListStyleMode;
    certifications: ResumeListStyleMode;
    awards: ResumeListStyleMode;
  };
  photoSide: "left" | "right";
}

export interface TemplatePreset {
  id: string;
  label: string;
  description: string;
  is_default: boolean;
  settings: ResumeTemplateSettings;
}

export type OnboardingModelTask =
  | "resume_extraction"
  | "resume_translation"
  | "profile_extraction"
  | "question_drafting"
  | "cover_letter"
  | "interview_prep";

export type RecommendedModelTier =
  | "recommended"
  | "balanced"
  | "high_precision"
  | "configured"
  | "economic"
  | "cli_subscription";

export interface RecommendedModelPreset {
  id: string;
  model: string;
  label: string;
  tier: RecommendedModelTier;
  description: string;
  estimated_cost_usd: number | null;
  is_default: boolean;
  supports_json_mode: boolean;
  provider?: LlmProviderId;
}

export interface RecommendedModelsResponse {
  task: OnboardingModelTask;
  active_provider?: LlmProviderId;
  default_model: string;
  models: RecommendedModelPreset[];
}

export interface MasterResumeStructuredSummary {
  name: string | null;
  headline: string | null;
  has_summary?: boolean;
  experience_count: number;
  education_count: number;
  projects_count: number;
  skills_count: number;
  languages_count?: number;
  certifications_count?: number;
}

export interface MasterResumeSlot {
  slot: MasterResumeSlotId;
  language: string;
  label: string;
  description: string;
  status: MasterResumeSlotStatus;
  is_reviewed?: boolean;
  title: string | null;
  source_filename: string | null;
  has_raw_text: boolean;
  raw_text_length: number;
  raw_text_preview: string;
  has_structured_data: boolean;
  structured_summary: MasterResumeStructuredSummary | null;
  content_hash: string | null;
  legacy_resume_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  can_translate_from_other: boolean;
  other_slot: MasterResumeSlotId;
  raw_text?: string;
  structured_data?: Record<string, unknown> | null;
  template_settings?: ResumeTemplateSettings | Record<string, unknown> | null;
}

export interface MasterResumesLimits {
  allowed_extensions: string[];
  max_upload_bytes: number;
  max_text_chars: number;
  min_text_chars: number;
}

export interface MasterResumesListResponse {
  slots: MasterResumeSlot[];
  ready_count: number;
  needs_review_count?: number;
  limits: MasterResumesLimits;
  default_translation_model: string;
  default_extraction_model?: string;
  recommended_extraction_models?: RecommendedModelPreset[];
  template_presets?: TemplatePreset[];
  default_template_settings?: ResumeTemplateSettings;
}

export interface MasterResumeIngestionMeta {
  raw_text: string;
  source_type: "upload" | "paste";
  source_filename: string | null;
  file_extension: string | null;
  byte_size: number;
  char_count: number;
  word_count: number;
  page_count: number | null;
  detected_language: MasterResumeDetectedLanguage;
  content_hash: string;
  warnings: string[];
}

export interface MasterResumeIngestResponse {
  slot: MasterResumeSlot;
  ingestion: MasterResumeIngestionMeta;
}

export interface MasterResumePasteRequest {
  text: string;
  title?: string;
  source_filename?: string;
}

export interface MasterResumeExtractRequest {
  model?: string;
  reasoning_mode?: OpenRouterReasoningMode;
}

export interface MasterResumeExtractionGrounding {
  strict_checks_passed: boolean;
  stripped_ungrounded_contacts: string[];
  ungrounded_dates: string[];
  ungrounded_entities: string[];
  removed_ungrounded_skills: string[];
}

export interface MasterResumeExtractResponse {
  slot: MasterResumeSlot;
  extraction: {
    slot: MasterResumeSlotId;
    model: string;
    warnings: string[];
    grounding: MasterResumeExtractionGrounding;
    summary: MasterResumeStructuredSummary | null;
    llm_usage: Array<Record<string, unknown>>;
  };
}

export interface MasterResumeTranslateRequest {
  model?: string;
  reasoning_mode?: OpenRouterReasoningMode;
}

export interface MasterResumeTranslateResponse {
  slot: MasterResumeSlot;
  translation: {
    source_slot: MasterResumeSlotId;
    target_slot: MasterResumeSlotId;
    model: string;
    warnings: string[];
    llm_usage: Array<Record<string, unknown>>;
  };
}

export interface MasterResumeDeleteResponse {
  deleted: boolean;
  slot: MasterResumeSlot;
}

export interface MasterResumeUpdateRequest {
  title?: string;
  structured_data?: ResumeDataModel | Record<string, unknown>;
  template_settings?: ResumeTemplateSettings | Record<string, unknown>;
  mark_ready?: boolean;
}

export interface MasterResumeUpdateResponse {
  saved: boolean;
  slot: MasterResumeSlot;
}

export interface MasterResumePreviewRequest {
  structured_data?: ResumeDataModel | Record<string, unknown>;
  template_settings?: ResumeTemplateSettings | Record<string, unknown>;
}

export interface MasterResumePreviewHtmlResponse {
  slot: MasterResumeSlotId;
  html: string;
  template_settings: ResumeTemplateSettings;
}

// ---------------------------------------------------------------------------
// Onboarding — Profile Generation (FUT-3)
// ---------------------------------------------------------------------------

export interface ProfileExtractionSourceUsed {
  kind: "primary_resume" | "context_document" | "context_text" | string;
  label: string;
  char_count: number;
  has_structured_data?: boolean;
  page_count?: number | null;
}

export interface ProfileGroundingReport {
  strict_checks_passed: boolean;
  stripped_ungrounded_fields: string[];
  placeholder_fields_cleared: string[];
  ungrounded_skills_removed: string[];
}

export interface EssentialFieldCheck {
  id: string;
  group: string;
  label: string;
  ok: boolean;
  message?: string | null;
}

export interface ExtractProfileRequest {
  master_slot?: MasterResumeSlotId | null;
  resume_file?: File | null;
  resume_text?: string | null;
  context_files?: File[];
  context_text?: string | null;
  model?: string | null;
}

export interface OnboardingLlmUsageRecord {
  operation?: string;
  model?: string;
  provider?: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  cached_tokens?: number | null;
  reasoning_tokens?: number | null;
  cost_usd?: number | null;
  latency_ms?: number | null;
  generation_id?: string | null;
}

export interface ExtractProfileResponse {
  draft_profile: CandidateProfile;
  missing_essential_fields: string[];
  essential_checks: EssentialFieldCheck[];
  warnings: string[];
  grounding: ProfileGroundingReport;
  sources_used: ProfileExtractionSourceUsed[];
  model: string;
  llm_usage: OnboardingLlmUsageRecord[];
  limits?: {
    max_context_documents: number;
    max_context_text_chars: number;
    max_file_bytes: number;
  };
}

export interface ExpiringJobsAlertPayload {
  count: number;
  within_hours: number;
  jobs: ExpiringJobItem[];
}

export interface DbUpdatedPayload {
  job_id?: string;
  status?: JobStatus | string;
  summary?: PipelineSummary | null;
}

export interface TaskFinishedPayload extends TaskRunState {
  summary: PipelineSummary;
  duration_seconds?: number;
  new_hitl_count?: number;
  new_questions_count?: number;
}

export interface TaskFailedPayload extends TaskRunState {
  duration_seconds?: number;
}

export type ServerEvent =
  | { type: "log"; ts: string; payload: LogEventPayload }
  | { type: "task_started"; ts: string; payload: TaskRunState }
  | { type: "task_finished"; ts: string; payload: TaskFinishedPayload }
  | { type: "task_failed"; ts: string; payload: TaskFailedPayload }
  | { type: "task_cancelled"; ts: string; payload: TaskRunState }
  | { type: "hitl_pending"; ts: string; payload: HitlPendingPayload }
  | { type: "question_pending"; ts: string; payload: QuestionPendingPayload }
  | { type: "daily_limit_reached"; ts: string; payload: DailyLimitReachedPayload }
  | { type: "expiring_jobs_alert"; ts: string; payload: ExpiringJobsAlertPayload }
  | { type: "db_updated"; ts: string; payload: DbUpdatedPayload };

export interface HelloPayload {
  summary: PipelineSummary;
  pipeline: PipelineStatusResponse;
  recent_events: ServerEvent[];
  expiring_jobs?: ExpiringJobItem[];
}

export type WsIncomingMessage =
  | { type: "hello"; payload: HelloPayload }
  | { type: "pong" }
  | ServerEvent;

// ---------------------------------------------------------------------------
// Tauri IPC Models
// ---------------------------------------------------------------------------

export interface BackendSidecarStatus {
  running: boolean;
  managed: boolean;
  url: string;
  pid: number | null;
}

export interface TypstPdfStatus {
  available: boolean;
  engine: string;
  version: string;
  font_count: number;
}

// ---------------------------------------------------------------------------
// Cover Letter & Interview Prep (FUT-5)
// ---------------------------------------------------------------------------

export interface InterviewPrepQuestion {
  question: string;
  focus_area?: string | null;
  suggested_answer_points: string[];
}

export interface InterviewPrepSkillGap {
  skill: string;
  why_it_matters: string;
  preparation_suggestion: string;
}

export interface InterviewPrepData {
  role_fit_analysis: string[];
  resume_questions: InterviewPrepQuestion[];
  project_follow_ups: InterviewPrepQuestion[];
  skill_gaps: InterviewPrepSkillGap[];
  talking_points: string[];
}

export interface JobCareerKitResponse {
  job_id: string;
  has_tailored_resume: boolean;
  tailored_resume_id: string | null;
  language: MasterResumeSlotId;
  has_raw_jd: boolean;
  cover_letter: string | null;
  cover_letter_word_count: number;
  cover_letter_model: string | null;
  cover_letter_updated_at: string | null;
  interview_prep: InterviewPrepData | null;
  interview_prep_model: string | null;
  interview_prep_updated_at: string | null;
  personal_info?: Partial<ResumePersonalInfo>;
  template_settings?: ResumeTemplateSettings;
  job_title?: string;
  company?: string;
  default_cover_letter_model: string;
  recommended_cover_letter_models: RecommendedModelPreset[];
  default_interview_prep_model: string;
  recommended_interview_prep_models: RecommendedModelPreset[];
  usage?: OnboardingLlmUsageRecord[];
}
