import { ApiError } from "@/lib/api";
import type {
  EditableSettingsPatch,
  JevTriageMode,
  LlmProviderId,
  OpenRouterReasoningMode,
  PdfEngineMode,
  PublicSettings,
  ResumeMatcherPromptId,
  StageLlmProviderOverride,
} from "@/lib/types";

// ---------------------------------------------------------------------------
// Draft & Field Types
// ---------------------------------------------------------------------------

export interface EnvFormDraft {
  OPENROUTER_BASE_URL: string;
  LLM_PROVIDER: LlmProviderId;
  TRIAGE_PROVIDER: StageLlmProviderOverride;
  TAILORING_PROVIDER: StageLlmProviderOverride;
  MASTER_CV_PROVIDER: StageLlmProviderOverride;
  ONBOARDING_PROVIDER: StageLlmProviderOverride;
  CAREER_KIT_PROVIDER: StageLlmProviderOverride;
  APPLY_PROVIDER: StageLlmProviderOverride;
  CLI_LLM_CONCURRENCY: string;
  CLI_TRIAGE_CONCURRENCY: string;
  CLI_LLM_TIMEOUT_SECONDS: string;
  AGY_CLI_BIN: string;
  CLAUDE_CLI_BIN: string;
  CODEX_CLI_BIN: string;
  OPENCODE_CLI_BIN: string;
  AGY_CLI_MODEL: string;
  CLAUDE_CLI_MODEL: string;
  CODEX_CLI_MODEL: string;
  OPENCODE_CLI_MODEL: string;
  TRIAGE_MODEL: string;
  BROWSER_AGENT_MODEL: string;
  BROWSER_AGENT_MODE: string;
  TRIAGE_CONCURRENCY: string;
  TRIAGE_MIN_SCORE: string;
  TRIAGE_MAX_REQUIRED_YEARS: string;
  MAX_DAILY_APPLICATIONS: string;
  JEV_ENABLED: boolean;
  JEV_MODEL: string;
  JEV_TRIAGE_MODE: JevTriageMode;
  JEV_PREFILTER_MIN_SCORE: string;
  JEV_CONCURRENCY: string;
  JEV_BROWSER_GUARD_ENABLED: boolean;
  CHROMIUM_USER_DATA_DIR: string;
  CHROMIUM_EXECUTABLE_PATH: string;
  BROWSER_CDP_URL: string;
  HEADLESS: boolean;
  SCRAPER_MIN_DELAY_SECONDS: string;
  SCRAPER_MAX_DELAY_SECONDS: string;
  SCRAPER_NAV_TIMEOUT_MS: string;
  TAILORING_MODEL: string;
  TAILORING_PROMPT_ID: ResumeMatcherPromptId;
  TAILORING_REASONING_MODE: OpenRouterReasoningMode;
  PDF_ENGINE: PdfEngineMode;
  GMAIL_QUERY: string;
  SESSION_LOGS_ENABLED: boolean;
}

export type EnvFieldKey = keyof EnvFormDraft | "OPENROUTER_API_KEY";

export type EnvSectionId =
  | "llm_providers"
  | "cli_binaries"
  | "triage_limits"
  | "browser_apply"
  | "gmail_ingestion"
  | "resume_system";

export interface EnvFieldOption {
  value: string;
  label: string;
}

export interface EnvFieldMeta {
  key: EnvFieldKey;
  section: EnvSectionId;
  label: string;
  description: string;
  type: "secret" | "text" | "number" | "select" | "toggle";
  monoInput?: boolean;
  placeholder?: string;
  min?: number;
  max?: number;
  step?: number | string;
  options?: ReadonlyArray<EnvFieldOption>;
  colSpan2?: boolean;
  keywords?: ReadonlyArray<string>;
}

export interface EnvSectionMeta {
  id: EnvSectionId;
  title: string;
  subtitle: string;
  defaultOpen: boolean;
}

// ---------------------------------------------------------------------------
// Constants & Options
// ---------------------------------------------------------------------------

export const NUMERIC_ENV_KEYS = new Set<keyof EnvFormDraft>([
  "CLI_LLM_CONCURRENCY",
  "CLI_TRIAGE_CONCURRENCY",
  "CLI_LLM_TIMEOUT_SECONDS",
  "TRIAGE_CONCURRENCY",
  "TRIAGE_MIN_SCORE",
  "TRIAGE_MAX_REQUIRED_YEARS",
  "MAX_DAILY_APPLICATIONS",
  "JEV_PREFILTER_MIN_SCORE",
  "JEV_CONCURRENCY",
  "SCRAPER_MIN_DELAY_SECONDS",
  "SCRAPER_MAX_DELAY_SECONDS",
  "SCRAPER_NAV_TIMEOUT_MS",
]);

export const LLM_PROVIDER_OPTIONS: ReadonlyArray<{
  value: LlmProviderId;
  label: string;
}> = [
  { value: "openrouter", label: "OpenRouter API (padrão)" },
  { value: "agy_cli", label: "Antigravity CLI (agy — sem custo de API)" },
  { value: "claude_cli", label: "Claude Code CLI (claude — sem custo de API)" },
  { value: "codex_cli", label: "Codex CLI (codex — sem custo de API)" },
  { value: "opencode_cli", label: "OpenCode CLI (opencode — sem custo de API)" },
];

const STAGE_OVERRIDE_OPTIONS: ReadonlyArray<EnvFieldOption> = [
  { value: "", label: "Herdar provedor padrão global" },
  ...LLM_PROVIDER_OPTIONS,
];

export const STAGE_PROVIDER_LABEL: Record<string, string> = {
  triage: "Triagem",
  "build-cv": "Build CV",
  "master-cv": "Master CV",
  "onboarding-profile": "Onboarding Perfil",
  "onboarding-questions": "Onboarding Q&A",
  "cover-letter": "Cover Letter",
  "interview-prep": "Interview Prep",
  apply: "Apply (Navegador)",
};

export const CLI_PROVIDER_BIN_KEY: Record<string, EnvFieldKey> = {
  agy_cli: "AGY_CLI_BIN",
  claude_cli: "CLAUDE_CLI_BIN",
  codex_cli: "CODEX_CLI_BIN",
  opencode_cli: "OPENCODE_CLI_BIN",
};

// ---------------------------------------------------------------------------
// Sections & Field Definitions (45 editable .env fields)
// ---------------------------------------------------------------------------

export const ENV_SECTIONS: ReadonlyArray<EnvSectionMeta> = [
  {
    id: "llm_providers",
    title: "Modelos & Provedores LLM",
    subtitle:
      "Chave da API OpenRouter, provedor global, roteamento por etapa e modelos de IA.",
    defaultOpen: true,
  },
  {
    id: "triage_limits",
    title: "Limites, Triagem & Pipeline",
    subtitle:
      "Notas de corte, teto diário de candidaturas e pré-triagem rápida TypeSafe Jev.",
    defaultOpen: true,
  },
  {
    id: "cli_binaries",
    title: "CLIs Locais & Binários",
    subtitle:
      "Concorrência, tempo limite, caminhos de executáveis e modelos opcionais dos CLIs locais.",
    defaultOpen: false,
  },
  {
    id: "browser_apply",
    title: "Navegador & Automação Apply",
    subtitle:
      "Perfil persistente do Chromium, conexão CDP, atrasos do scraper e agente de formulários.",
    defaultOpen: false,
  },
  {
    id: "gmail_ingestion",
    title: "Gmail & Ingestão",
    subtitle:
      "Consulta de busca para localizar alertas de vagas na caixa de entrada do Gmail.",
    defaultOpen: false,
  },
  {
    id: "resume_system",
    title: "Caminhos, PDF & Sistema",
    subtitle:
      "Motor de renderização de PDF, intensidade de adaptação do currículo e gravação de logs.",
    defaultOpen: false,
  },
];

export const ENV_FIELDS: ReadonlyArray<EnvFieldMeta> = [
  // ---- 1. Modelos & Provedores LLM ----
  {
    key: "OPENROUTER_API_KEY",
    section: "llm_providers",
    label: "Chave da API OpenRouter",
    description:
      "Por segurança, a chave atual nunca é reenviada. Preencha apenas para substituir a chave salva; opcional no modo 100% CLI.",
    type: "secret",
    colSpan2: true,
    placeholder: "sk-or-v1-...",
    keywords: ["api", "key", "chave", "token", "segredo", "openrouter"],
  },
  {
    key: "LLM_PROVIDER",
    section: "llm_providers",
    label: "Provedor LLM padrão global",
    description:
      "Selecione um CLI local para operar em modo 100% CLI sem precisar de chave OpenRouter.",
    type: "select",
    options: LLM_PROVIDER_OPTIONS,
    keywords: ["provider", "provedor", "cli", "openrouter", "global"],
  },
  {
    key: "TRIAGE_MODEL",
    section: "llm_providers",
    label: "Modelo de triagem",
    description:
      "Modelo de linguagem usado para avaliar compatibilidade entre perfil e vaga.",
    type: "text",
    monoInput: true,
    placeholder: "deepseek/deepseek-v4.1-flash-1214",
    keywords: ["triagem", "modelo", "llm", "match"],
  },
  {
    key: "TAILORING_MODEL",
    section: "llm_providers",
    label: "Modelo de adaptação de currículo",
    description:
      "Modelo usado na etapa Build CV para gerar currículos sob medida.",
    type: "text",
    monoInput: true,
    placeholder: "anthropic/claude-haiku-5.5",
    keywords: ["curriculo", "cv", "tailoring", "build-cv"],
  },
  {
    key: "BROWSER_AGENT_MODEL",
    section: "llm_providers",
    label: "Modelo do agente de navegador",
    description:
      "Modelo com suporte a ferramentas usado pelo agente ao preencher candidaturas.",
    type: "text",
    monoInput: true,
    placeholder: "mistralai/mistral-5-flash",
    keywords: ["browser", "apply", "agente", "visao", "navegador"],
  },
  {
    key: "TRIAGE_PROVIDER",
    section: "llm_providers",
    label: "Provedor específico da triagem",
    description: "Sobrescreve o provedor global apenas na etapa de triagem.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "triagem", "provedor", "cli"],
  },
  {
    key: "TAILORING_PROVIDER",
    section: "llm_providers",
    label: "Provedor específico do Build CV",
    description: "Sobrescreve o provedor global apenas na adaptação de currículos.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "build-cv", "curriculo", "provedor"],
  },
  {
    key: "MASTER_CV_PROVIDER",
    section: "llm_providers",
    label: "Provedor do currículo master",
    description:
      "Sobrescreve o provedor global na extração e atualização de currículos master.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "master", "curriculo", "provedor"],
  },
  {
    key: "ONBOARDING_PROVIDER",
    section: "llm_providers",
    label: "Provedor do onboarding de perfil",
    description:
      "Sobrescreve o provedor global na geração assistida de perfil e perguntas Q&A.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "onboarding", "perfil", "provedor"],
  },
  {
    key: "CAREER_KIT_PROVIDER",
    section: "llm_providers",
    label: "Provedor do kit de carreira",
    description:
      "Sobrescreve o provedor global para geração de Cover Letter e Interview Prep.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "cover letter", "entrevista", "career kit"],
  },
  {
    key: "APPLY_PROVIDER",
    section: "llm_providers",
    label: "Provedor específico do Apply (navegador)",
    description:
      "Sobrescreve o provedor global na etapa de candidaturas automatizadas (browser-use). Suporta CLIs locais com sessão stream-json persistente e todos os guardrails.",
    type: "select",
    options: STAGE_OVERRIDE_OPTIONS,
    keywords: ["override", "apply", "navegador", "browser-use", "candidatura", "cli"],
  },
  {
    key: "OPENROUTER_BASE_URL",
    section: "llm_providers",
    label: "URL base da API OpenRouter",
    description:
      "Endpoint compatível com OpenAI utilizado nas requisições HTTP da OpenRouter.",
    type: "text",
    monoInput: true,
    placeholder: "https://openrouter.ai/api/v1",
    keywords: ["endpoint", "url", "proxy", "openrouter"],
  },

  // ---- 2. Limites, Triagem & Pipeline ----
  {
    key: "TRIAGE_MIN_SCORE",
    section: "triage_limits",
    label: "Nota mínima de aprovação na triagem (0–100)",
    description:
      "Pontuação mínima de aderência exigida para aprovar uma vaga automaticamente.",
    type: "number",
    min: 0,
    max: 100,
    step: "0.5",
    keywords: ["nota", "score", "corte", "triagem", "aprovacao"],
  },
  {
    key: "TRIAGE_MAX_REQUIRED_YEARS",
    section: "triage_limits",
    label: "Máximo de anos de experiência exigidos (0–30)",
    description:
      "Descarta vagas que solicitem experiência superior a este limite.",
    type: "number",
    min: 0,
    max: 30,
    step: 1,
    keywords: ["anos", "experiencia", "senioridade", "triagem"],
  },
  {
    key: "MAX_DAILY_APPLICATIONS",
    section: "triage_limits",
    label: "Limite diário de candidaturas (1–500)",
    description:
      "Quantidade máxima de candidaturas enviadas automaticamente em um mesmo dia.",
    type: "number",
    min: 1,
    max: 500,
    step: 1,
    keywords: ["limite", "diario", "candidaturas", "apply"],
  },
  {
    key: "TRIAGE_CONCURRENCY",
    section: "triage_limits",
    label: "Concorrência da triagem via API (1–32)",
    description:
      "Número de vagas avaliadas em paralelo quando a triagem usa OpenRouter.",
    type: "number",
    min: 1,
    max: 32,
    step: 1,
    keywords: ["paralelismo", "concorrencia", "velocidade", "triagem"],
  },
  {
    key: "JEV_ENABLED",
    section: "triage_limits",
    label: "Pré-triagem rápida TypeSafe Jev",
    description:
      "Ativa o classificador rápido Jev (System 1) para filtrar vagas antes do LLM principal.",
    type: "toggle",
    keywords: ["jev", "system 1", "pre-filtro", "rapido"],
  },
  {
    key: "JEV_BROWSER_GUARD_ENABLED",
    section: "triage_limits",
    label: "Guarda de segurança Jev no navegador",
    description:
      "Verifica ações críticas do agente de navegador antes de executá-las.",
    type: "toggle",
    keywords: ["jev", "guarda", "seguranca", "navegador"],
  },
  {
    key: "JEV_TRIAGE_MODE",
    section: "triage_limits",
    label: "Modo de operação do Jev na triagem",
    description:
      "Define se o Jev atua como pré-filtro antes do LLM ou sozinho.",
    type: "select",
    options: [
      { value: "pre_filter", label: "Pré-filtro rápido + LLM (pre_filter)" },
      { value: "only", label: "Apenas Jev sem LLM secundário (only)" },
    ],
    keywords: ["jev", "modo", "triagem"],
  },
  {
    key: "JEV_PREFILTER_MIN_SCORE",
    section: "triage_limits",
    label: "Nota mínima do pré-filtro Jev (0.0–1.0)",
    description:
      "Limiar mínimo de confiança para encaminhar a vaga do Jev ao LLM.",
    type: "number",
    min: 0,
    max: 1,
    step: "0.05",
    keywords: ["jev", "score", "limiar", "pre-filtro"],
  },
  {
    key: "JEV_MODEL",
    section: "triage_limits",
    label: "Modelo do TypeSafe Jev",
    description: "Identificador do modelo de decisão usado pelo TypeSafe Jev.",
    type: "text",
    monoInput: true,
    placeholder: "~typesafe/jev-latest",
    keywords: ["jev", "modelo"],
  },
  {
    key: "JEV_CONCURRENCY",
    section: "triage_limits",
    label: "Concorrência do pré-filtro Jev (1–64)",
    description: "Quantidade de decisões Jev processadas simultaneamente.",
    type: "number",
    min: 1,
    max: 64,
    step: 1,
    keywords: ["jev", "concorrencia", "paralelismo"],
  },

  // ---- 3. CLIs Locais & Binários (recolhida por padrão) ----
  {
    key: "CLI_TRIAGE_CONCURRENCY",
    section: "cli_binaries",
    label: "Concorrência CLI na triagem (1–4)",
    description:
      "Limite conservador de chamadas simultâneas de triagem em provedores CLI.",
    type: "number",
    min: 1,
    max: 4,
    step: 1,
    keywords: ["cli", "triagem", "concorrencia", "paralelismo"],
  },
  {
    key: "CLI_LLM_CONCURRENCY",
    section: "cli_binaries",
    label: "Concorrência geral dos CLIs (1–8)",
    description:
      "Limite máximo de subprocessos CLI ativos simultaneamente nas demais etapas.",
    type: "number",
    min: 1,
    max: 8,
    step: 1,
    keywords: ["cli", "concorrencia", "processos"],
  },
  {
    key: "CLI_LLM_TIMEOUT_SECONDS",
    section: "cli_binaries",
    label: "Tempo limite por chamada CLI (segundos)",
    description:
      "Tempo máximo de espera por resposta antes de encerrar um comando CLI.",
    type: "number",
    min: 10,
    max: 900,
    step: 10,
    keywords: ["cli", "timeout", "tempo limite"],
  },
  {
    key: "AGY_CLI_BIN",
    section: "cli_binaries",
    label: "Caminho do binário Antigravity CLI",
    description:
      "Caminho explícito para o executável agy. Deixe vazio para detecção automática no PATH.",
    type: "text",
    monoInput: true,
    placeholder: "/home/usuario/.local/bin/agy",
    keywords: ["agy", "antigravity", "binario", "executavel", "caminho", "cli"],
  },
  {
    key: "CLAUDE_CLI_BIN",
    section: "cli_binaries",
    label: "Caminho do binário Claude Code CLI",
    description:
      "Caminho explícito para o executável claude. Deixe vazio para detecção automática no PATH.",
    type: "text",
    monoInput: true,
    placeholder: "/usr/local/bin/claude",
    keywords: ["claude", "binario", "executavel", "caminho", "cli"],
  },
  {
    key: "CODEX_CLI_BIN",
    section: "cli_binaries",
    label: "Caminho do binário Codex CLI",
    description:
      "Caminho explícito para o executável codex. Deixe vazio para detecção automática no PATH.",
    type: "text",
    monoInput: true,
    placeholder: "/usr/local/bin/codex",
    keywords: ["codex", "binario", "executavel", "caminho", "cli"],
  },
  {
    key: "OPENCODE_CLI_BIN",
    section: "cli_binaries",
    label: "Caminho do binário OpenCode CLI",
    description:
      "Caminho explícito para o executável opencode. Deixe vazio para detecção automática no PATH.",
    type: "text",
    monoInput: true,
    placeholder: "/usr/local/bin/opencode",
    keywords: ["opencode", "binario", "executavel", "caminho", "cli"],
  },
  {
    key: "AGY_CLI_MODEL",
    section: "cli_binaries",
    label: "Modelo opcional do Antigravity CLI",
    description:
      "Modelo específico passado ao agy (deixe vazio para usar o padrão do CLI).",
    type: "text",
    monoInput: true,
    placeholder: "padrão do agy",
    keywords: ["agy", "antigravity", "modelo", "cli"],
  },
  {
    key: "CLAUDE_CLI_MODEL",
    section: "cli_binaries",
    label: "Modelo opcional do Claude Code CLI",
    description:
      "Modelo específico passado ao claude (ex.: sonnet, haiku ou vazio para padrão).",
    type: "text",
    monoInput: true,
    placeholder: "sonnet / haiku / padrão",
    keywords: ["claude", "modelo", "haiku", "sonnet", "cli"],
  },
  {
    key: "CODEX_CLI_MODEL",
    section: "cli_binaries",
    label: "Modelo opcional do Codex CLI",
    description:
      "Modelo específico passado ao codex (deixe vazio para usar o padrão do CLI).",
    type: "text",
    monoInput: true,
    placeholder: "padrão do codex",
    keywords: ["codex", "modelo", "cli"],
  },
  {
    key: "OPENCODE_CLI_MODEL",
    section: "cli_binaries",
    label: "Modelo opcional do OpenCode CLI",
    description:
      "Modelo no formato provider/model passado ao opencode.",
    type: "text",
    monoInput: true,
    placeholder: "provider/model",
    keywords: ["opencode", "modelo", "cli"],
  },

  // ---- 4. Navegador & Automação Apply ----
  {
    key: "CHROMIUM_USER_DATA_DIR",
    section: "browser_apply",
    label: "Diretório de perfil persistente do Chromium",
    description:
      "Pasta local onde ficam salvos cookies e sessões de login nos portais de vagas.",
    type: "text",
    monoInput: true,
    placeholder: "data/chromium-profile",
    keywords: ["chromium", "chrome", "perfil", "cookies", "sessao", "caminho"],
  },
  {
    key: "CHROMIUM_EXECUTABLE_PATH",
    section: "browser_apply",
    label: "Caminho do executável do Chromium",
    description:
      "Binário do navegador usado pelo Playwright e pela automação de candidaturas.",
    type: "text",
    monoInput: true,
    placeholder: "/usr/bin/chromium",
    keywords: ["chromium", "chrome", "executavel", "binario", "navegador"],
  },
  {
    key: "BROWSER_CDP_URL",
    section: "browser_apply",
    label: "Endereço CDP do navegador (opcional)",
    description:
      "Permite conectar a um Chromium já em execução com porta de depuração remota.",
    type: "text",
    monoInput: true,
    colSpan2: true,
    placeholder: "http://127.0.0.1:9222 (opcional)",
    keywords: ["cdp", "devtools", "porta", "remoto", "navegador"],
  },
  {
    key: "BROWSER_AGENT_MODE",
    section: "browser_apply",
    label: "Modo do agente de navegador",
    description:
      "Perfil de estratégia e velocidade do agente ao interagir com formulários.",
    type: "text",
    monoInput: true,
    placeholder: "ultrafast",
    keywords: ["agente", "modo", "apply", "velocidade"],
  },
  {
    key: "HEADLESS",
    section: "browser_apply",
    label: "Executar navegador em modo invisível (headless)",
    description:
      "Oculta a janela do Chromium durante scraping/apply. Manter desativado reduz bloqueios anti-bot.",
    type: "toggle",
    keywords: ["headless", "invisivel", "visivel", "chromium", "navegador"],
  },
  {
    key: "SCRAPER_MIN_DELAY_SECONDS",
    section: "browser_apply",
    label: "Atraso mínimo do scraper (0–60s)",
    description:
      "Intervalo mínimo de espera entre navegações para evitar bloqueios por taxa.",
    type: "number",
    min: 0,
    max: 60,
    step: "0.5",
    keywords: ["scraper", "delay", "atraso", "pausa", "segundos"],
  },
  {
    key: "SCRAPER_MAX_DELAY_SECONDS",
    section: "browser_apply",
    label: "Atraso máximo do scraper (0–120s)",
    description:
      "Intervalo máximo aleatório entre navegações durante a coleta de JDs.",
    type: "number",
    min: 0,
    max: 120,
    step: "0.5",
    keywords: ["scraper", "delay", "atraso", "pausa", "segundos"],
  },
  {
    key: "SCRAPER_NAV_TIMEOUT_MS",
    section: "browser_apply",
    label: "Tempo limite de navegação do scraper (ms)",
    description:
      "Tempo máximo de espera pelo carregamento de uma página de vaga.",
    type: "number",
    min: 5000,
    max: 180000,
    step: 1000,
    keywords: ["scraper", "timeout", "navegacao", "ms"],
  },

  // ---- 5. Gmail & Ingestão ----
  {
    key: "GMAIL_QUERY",
    section: "gmail_ingestion",
    label: "Filtro de busca de e-mails no Gmail",
    description:
      "Consulta usada na ingestão para selecionar alertas de vagas na sua caixa de entrada.",
    type: "text",
    monoInput: true,
    colSpan2: true,
    placeholder: "label:vagas is:unread",
    keywords: ["gmail", "email", "ingestao", "query", "filtro", "alerta"],
  },

  // ---- 6. Caminhos, PDF & Sistema ----
  {
    key: "PDF_ENGINE",
    section: "resume_system",
    label: "Motor de geração de PDF",
    description:
      "Seleciona o renderizador usado na exportação de currículos e cartas.",
    type: "select",
    options: [
      { value: "auto", label: "Automático (Typst Rust ~20ms → fallback Playwright)" },
      { value: "typst", label: "Typst Rust embutido (sem Chromium)" },
      { value: "playwright", label: "Playwright (Chromium headless HTML/CSS)" },
    ],
    keywords: ["pdf", "typst", "playwright", "motor", "renderizador"],
  },
  {
    key: "TAILORING_PROMPT_ID",
    section: "resume_system",
    label: "Intensidade da adaptação de currículo",
    description:
      "Controla o grau de reescrita aplicado ao currículo master para cada vaga.",
    type: "select",
    options: [
      { value: "nudge", label: "Ajustes leves (nudge)" },
      { value: "keywords", label: "Foco em palavras-chave (keywords)" },
      { value: "full", label: "Adaptação completa (full)" },
      { value: "heavy", label: "Reescrita profunda (heavy)" },
    ],
    keywords: ["curriculo", "prompt", "tailoring", "reescrita"],
  },
  {
    key: "TAILORING_REASONING_MODE",
    section: "resume_system",
    label: "Modo de raciocínio na adaptação de CV",
    description:
      "Define o parâmetro de reasoning enviado à OpenRouter durante a geração do CV.",
    type: "select",
    options: [
      { value: "effort_none", label: "Sem esforço de raciocínio (effort_none)" },
      { value: "enabled_false", label: "Raciocínio desativado (enabled_false)" },
      { value: "off", label: "Não enviar parâmetro (off)" },
    ],
    keywords: ["reasoning", "raciocinio", "openrouter", "cv"],
  },
  {
    key: "SESSION_LOGS_ENABLED",
    section: "resume_system",
    label: "Gravar logs estruturados de sessão",
    description:
      "Registra eventos (session.jsonl) e artefatos de depuração em data/logs/sessions/.",
    type: "toggle",
    colSpan2: true,
    keywords: ["logs", "sessao", "jsonl", "auditoria", "depuracao"],
  },
];

export const ENV_FIELD_BY_KEY: Record<EnvFieldKey, EnvFieldMeta> =
  ENV_FIELDS.reduce(
    (acc, field) => {
      acc[field.key] = field;
      return acc;
    },
    {} as Record<EnvFieldKey, EnvFieldMeta>,
  );

export const ALL_ENV_FIELD_KEYS = new Set<string>(
  ENV_FIELDS.map((field) => field.key),
);

export function getDefaultOpenSections(): Record<EnvSectionId, boolean> {
  return ENV_SECTIONS.reduce(
    (acc, sec) => {
      acc[sec.id] = sec.defaultOpen;
      return acc;
    },
    {} as Record<EnvSectionId, boolean>,
  );
}

// ---------------------------------------------------------------------------
// Normalization & Search Matching
// ---------------------------------------------------------------------------

export function normalizeSearchText(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

export function fieldMatchesQuery(
  field: EnvFieldMeta,
  section: EnvSectionMeta,
  normalizedQuery: string,
): boolean {
  if (!normalizedQuery) return true;
  const tokens = normalizedQuery.split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return true;

  const haystack = normalizeSearchText(
    [
      field.label,
      field.key,
      field.description,
      section.title,
      ...(field.keywords ?? []),
    ].join(" "),
  );

  return tokens.every((token) => haystack.includes(token));
}

// ---------------------------------------------------------------------------
// Draft & Diff Helpers
// ---------------------------------------------------------------------------

export function publicSettingsToDraft(s: Partial<PublicSettings>): EnvFormDraft {
  return {
    OPENROUTER_BASE_URL: s.OPENROUTER_BASE_URL ?? "https://openrouter.ai/api/v1",
    LLM_PROVIDER: s.LLM_PROVIDER ?? "openrouter",
    TRIAGE_PROVIDER: s.TRIAGE_PROVIDER ?? "",
    TAILORING_PROVIDER: s.TAILORING_PROVIDER ?? "",
    MASTER_CV_PROVIDER: s.MASTER_CV_PROVIDER ?? "",
    ONBOARDING_PROVIDER: s.ONBOARDING_PROVIDER ?? "",
    CAREER_KIT_PROVIDER: s.CAREER_KIT_PROVIDER ?? "",
    APPLY_PROVIDER: s.APPLY_PROVIDER ?? "",
    CLI_LLM_CONCURRENCY: String(s.CLI_LLM_CONCURRENCY ?? 2),
    CLI_TRIAGE_CONCURRENCY: String(s.CLI_TRIAGE_CONCURRENCY ?? 2),
    CLI_LLM_TIMEOUT_SECONDS: String(s.CLI_LLM_TIMEOUT_SECONDS ?? 180),
    AGY_CLI_BIN: s.AGY_CLI_BIN ?? "",
    CLAUDE_CLI_BIN: s.CLAUDE_CLI_BIN ?? "",
    CODEX_CLI_BIN: s.CODEX_CLI_BIN ?? "",
    OPENCODE_CLI_BIN: s.OPENCODE_CLI_BIN ?? "",
    AGY_CLI_MODEL: s.AGY_CLI_MODEL ?? "",
    CLAUDE_CLI_MODEL: s.CLAUDE_CLI_MODEL ?? "",
    CODEX_CLI_MODEL: s.CODEX_CLI_MODEL ?? "",
    OPENCODE_CLI_MODEL: s.OPENCODE_CLI_MODEL ?? "",
    TRIAGE_MODEL: s.TRIAGE_MODEL ?? "",
    BROWSER_AGENT_MODEL: s.BROWSER_AGENT_MODEL ?? "",
    BROWSER_AGENT_MODE: s.BROWSER_AGENT_MODE ?? "",
    TRIAGE_CONCURRENCY: String(s.TRIAGE_CONCURRENCY ?? 4),
    TRIAGE_MIN_SCORE: String(s.TRIAGE_MIN_SCORE ?? 65),
    TRIAGE_MAX_REQUIRED_YEARS: String(s.TRIAGE_MAX_REQUIRED_YEARS ?? 4),
    MAX_DAILY_APPLICATIONS: String(s.MAX_DAILY_APPLICATIONS ?? 10),
    JEV_ENABLED: Boolean(s.JEV_ENABLED ?? true),
    JEV_MODEL: s.JEV_MODEL ?? "",
    JEV_TRIAGE_MODE: s.JEV_TRIAGE_MODE ?? "pre_filter",
    JEV_PREFILTER_MIN_SCORE: String(s.JEV_PREFILTER_MIN_SCORE ?? 0.35),
    JEV_CONCURRENCY: String(s.JEV_CONCURRENCY ?? 8),
    JEV_BROWSER_GUARD_ENABLED: Boolean(s.JEV_BROWSER_GUARD_ENABLED ?? true),
    CHROMIUM_USER_DATA_DIR: s.CHROMIUM_USER_DATA_DIR ?? "",
    CHROMIUM_EXECUTABLE_PATH: s.CHROMIUM_EXECUTABLE_PATH ?? "",
    BROWSER_CDP_URL: s.BROWSER_CDP_URL ?? "",
    HEADLESS: Boolean(s.HEADLESS ?? false),
    SCRAPER_MIN_DELAY_SECONDS: String(s.SCRAPER_MIN_DELAY_SECONDS ?? 3),
    SCRAPER_MAX_DELAY_SECONDS: String(s.SCRAPER_MAX_DELAY_SECONDS ?? 8),
    SCRAPER_NAV_TIMEOUT_MS: String(s.SCRAPER_NAV_TIMEOUT_MS ?? 45000),
    TAILORING_MODEL: s.TAILORING_MODEL ?? "",
    TAILORING_PROMPT_ID: s.TAILORING_PROMPT_ID ?? "nudge",
    TAILORING_REASONING_MODE: s.TAILORING_REASONING_MODE ?? "effort_none",
    PDF_ENGINE: s.PDF_ENGINE ?? "auto",
    GMAIL_QUERY: s.GMAIL_QUERY ?? "",
    SESSION_LOGS_ENABLED: Boolean(s.SESSION_LOGS_ENABLED ?? true),
  };
}

export function buildSettingsDiff(
  baseline: PublicSettings | null,
  draft: EnvFormDraft | null,
  apiKeyInput: string,
): {
  diff: EditableSettingsPatch;
  changedKeys: EnvFieldKey[];
  invalidNumbers: EnvFieldKey[];
} {
  const diff: EditableSettingsPatch = {};
  const changedKeys: EnvFieldKey[] = [];
  const invalidNumbers: EnvFieldKey[] = [];
  if (!baseline || !draft) {
    return { diff, changedKeys, invalidNumbers };
  }

  const trimmedKey = apiKeyInput.trim();
  if (trimmedKey.length > 0) {
    diff.OPENROUTER_API_KEY = trimmedKey;
    changedKeys.push("OPENROUTER_API_KEY");
  }

  const baseDraft = publicSettingsToDraft(baseline);
  const keys = Object.keys(draft) as Array<keyof EnvFormDraft>;
  for (const key of keys) {
    const baseVal = baseDraft[key];
    const nextVal = draft[key];

    if (NUMERIC_ENV_KEYS.has(key)) {
      const rawStr = String(nextVal).trim();
      if (rawStr === "" || Number.isNaN(Number(rawStr))) {
        invalidNumbers.push(key);
        continue;
      }
      const parsedNum = Number(rawStr);
      if (parsedNum !== Number(baseVal)) {
        (diff as Record<string, unknown>)[key] = parsedNum;
        changedKeys.push(key);
      }
    } else if (nextVal !== baseVal) {
      (diff as Record<string, unknown>)[key] = nextVal;
      changedKeys.push(key);
    }
  }

  return { diff, changedKeys, invalidNumbers };
}

// ---------------------------------------------------------------------------
// API & Pydantic Validation Error Parsing
// ---------------------------------------------------------------------------

export interface ParsedApiError {
  message: string;
  issues: string[];
  fieldErrors: Partial<Record<EnvFieldKey, string>>;
}

interface PydanticIssue {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

function matchEnvFieldFromLoc(
  loc: Array<string | number> | undefined,
): EnvFieldKey | null {
  if (!Array.isArray(loc)) return null;
  for (let i = loc.length - 1; i >= 0; i -= 1) {
    const seg = String(loc[i]);
    if (ALL_ENV_FIELD_KEYS.has(seg)) {
      return seg as EnvFieldKey;
    }
  }
  return null;
}

function matchEnvFieldFromText(text: string): EnvFieldKey | null {
  const match = text.match(/\b([A-Z][A-Z0-9_]{2,})\b/);
  if (match && ALL_ENV_FIELD_KEYS.has(match[1])) {
    return match[1] as EnvFieldKey;
  }
  return null;
}

export function parseApiError(err: unknown): ParsedApiError {
  const fieldErrors: Partial<Record<EnvFieldKey, string>> = {};

  if (err instanceof ApiError) {
    const issues: string[] = [];
    if (Array.isArray(err.details)) {
      for (const raw of err.details) {
        if (raw && typeof raw === "object") {
          const item = raw as PydanticIssue;
          const loc = Array.isArray(item.loc)
            ? item.loc.map(String).join(".")
            : "";
          const msg = item.msg ?? JSON.stringify(raw);
          issues.push(loc ? `${loc}: ${msg}` : msg);

          const matchedKey =
            matchEnvFieldFromLoc(item.loc) ?? matchEnvFieldFromText(msg);
          if (matchedKey && !fieldErrors[matchedKey]) {
            fieldErrors[matchedKey] = msg;
          }
        } else {
          const text = String(raw);
          issues.push(text);
          const matchedKey = matchEnvFieldFromText(text);
          if (matchedKey && !fieldErrors[matchedKey]) {
            fieldErrors[matchedKey] = text;
          }
        }
      }
    } else if (typeof err.details === "string" && err.details.trim()) {
      const text = err.details.trim();
      issues.push(text);
      const matchedKey = matchEnvFieldFromText(text);
      if (matchedKey) {
        fieldErrors[matchedKey] = text;
      }
    } else if (err.details && typeof err.details === "object") {
      const text = JSON.stringify(err.details);
      issues.push(text);
    }

    return {
      message: `${err.message} (HTTP ${err.status})`,
      issues,
      fieldErrors,
    };
  }

  if (err instanceof Error) {
    return { message: err.message, issues: [], fieldErrors };
  }

  return {
    message: "Erro inesperado ao comunicar com o servidor.",
    issues: [],
    fieldErrors,
  };
}
