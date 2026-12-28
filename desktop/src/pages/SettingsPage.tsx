import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Bell,
  Check,
  CheckCircle2,
  Chrome,
  Copy,
  Cpu,
  ExternalLink,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Mail,
  Palette,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Sliders,
  Sparkles,
  Square,
  UserCheck,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { AppearanceSettingsTab } from "../components/AppearanceSettingsTab";
import { CopyableText } from "../components/CopyableText";
import { NotificationsSettingsTab } from "../components/NotificationsSettingsTab";
import { Select } from "../components/Select";
import type {
  AccountsStatus,
  EditableSettingsPatch,
  JevTriageMode,
  LocalServiceId,
  OpenRouterReasoningMode,
  PublicSettings,
  ResumeMatcherPromptId,
  ServiceProbe,
  ServicesHealth,
} from "@/lib/types";

export type SettingsTab = "accounts" | "appearance" | "notifications" | "env";

export interface SettingsPageProps {
  onLaunchBrowser?: (url: string) => Promise<void>;
  onNavigateToProfile?: () => void;
  initialTab?: SettingsTab;
}

interface ParsedApiError {
  message: string;
  issues: string[];
}

interface PydanticIssue {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

const PORTALS: ReadonlyArray<{
  id: string;
  label: string;
  subtitle: string;
  url: string;
}> = [
  {
    id: "linkedin",
    label: "LinkedIn",
    subtitle: "linkedin.com/login",
    url: "https://www.linkedin.com/login",
  },
  {
    id: "indeed",
    label: "Indeed",
    subtitle: "br.indeed.com",
    url: "https://br.indeed.com/",
  },
  {
    id: "glassdoor",
    label: "Glassdoor",
    subtitle: "glassdoor.com.br",
    url: "https://www.glassdoor.com.br/",
  },
  {
    id: "gupy",
    label: "Gupy",
    subtitle: "portal.gupy.io",
    url: "https://portal.gupy.io/",
  },
];

function parseApiError(err: unknown): ParsedApiError {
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
        } else {
          issues.push(String(raw));
        }
      }
    } else if (typeof err.details === "string" && err.details.trim()) {
      issues.push(err.details.trim());
    } else if (err.details && typeof err.details === "object") {
      issues.push(JSON.stringify(err.details));
    }
    return {
      message: `${err.message} (HTTP ${err.status})`,
      issues,
    };
  }
  if (err instanceof Error) {
    return { message: err.message, issues: [] };
  }
  return { message: "Erro inesperado ao comunicar com o servidor.", issues: [] };
}

// ---------------------------------------------------------------------------
// Settings (.env) Draft Helpers
// ---------------------------------------------------------------------------

interface EnvFormDraft {
  OPENROUTER_BASE_URL: string;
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
  SCRAPER_MIN_DELAY_SECONDS: string;
  SCRAPER_MAX_DELAY_SECONDS: string;
  SCRAPER_NAV_TIMEOUT_MS: string;
  RESUMEMATCHER_URL: string;
  RESUMEMATCHER_FRONTEND_URL: string;
  RESUMEMATCHER_PROMPT_ID: ResumeMatcherPromptId;
  RESUMEMATCHER_AUTOSTART_FRONTEND: boolean;
  OPENROUTER_PROXY_AUTOSTART: boolean;
  OPENROUTER_PROXY_URL: string;
  OPENROUTER_PROXY_REASONING_MODE: OpenRouterReasoningMode;
  GMAIL_QUERY: string;
  SESSION_LOGS_ENABLED: boolean;
}

const NUMERIC_ENV_KEYS = new Set<keyof EnvFormDraft>([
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

function publicSettingsToDraft(s: PublicSettings): EnvFormDraft {
  return {
    OPENROUTER_BASE_URL: s.OPENROUTER_BASE_URL,
    TRIAGE_MODEL: s.TRIAGE_MODEL,
    BROWSER_AGENT_MODEL: s.BROWSER_AGENT_MODEL,
    BROWSER_AGENT_MODE: s.BROWSER_AGENT_MODE,
    TRIAGE_CONCURRENCY: String(s.TRIAGE_CONCURRENCY),
    TRIAGE_MIN_SCORE: String(s.TRIAGE_MIN_SCORE),
    TRIAGE_MAX_REQUIRED_YEARS: String(s.TRIAGE_MAX_REQUIRED_YEARS),
    MAX_DAILY_APPLICATIONS: String(s.MAX_DAILY_APPLICATIONS),
    JEV_ENABLED: s.JEV_ENABLED,
    JEV_MODEL: s.JEV_MODEL,
    JEV_TRIAGE_MODE: s.JEV_TRIAGE_MODE,
    JEV_PREFILTER_MIN_SCORE: String(s.JEV_PREFILTER_MIN_SCORE),
    JEV_CONCURRENCY: String(s.JEV_CONCURRENCY),
    JEV_BROWSER_GUARD_ENABLED: s.JEV_BROWSER_GUARD_ENABLED,
    CHROMIUM_USER_DATA_DIR: s.CHROMIUM_USER_DATA_DIR,
    CHROMIUM_EXECUTABLE_PATH: s.CHROMIUM_EXECUTABLE_PATH,
    BROWSER_CDP_URL: s.BROWSER_CDP_URL,
    SCRAPER_MIN_DELAY_SECONDS: String(s.SCRAPER_MIN_DELAY_SECONDS),
    SCRAPER_MAX_DELAY_SECONDS: String(s.SCRAPER_MAX_DELAY_SECONDS),
    SCRAPER_NAV_TIMEOUT_MS: String(s.SCRAPER_NAV_TIMEOUT_MS),
    RESUMEMATCHER_URL: s.RESUMEMATCHER_URL,
    RESUMEMATCHER_FRONTEND_URL: s.RESUMEMATCHER_FRONTEND_URL,
    RESUMEMATCHER_PROMPT_ID: s.RESUMEMATCHER_PROMPT_ID,
    RESUMEMATCHER_AUTOSTART_FRONTEND: s.RESUMEMATCHER_AUTOSTART_FRONTEND,
    OPENROUTER_PROXY_AUTOSTART: s.OPENROUTER_PROXY_AUTOSTART,
    OPENROUTER_PROXY_URL: s.OPENROUTER_PROXY_URL,
    OPENROUTER_PROXY_REASONING_MODE: s.OPENROUTER_PROXY_REASONING_MODE,
    GMAIL_QUERY: s.GMAIL_QUERY,
    SESSION_LOGS_ENABLED: s.SESSION_LOGS_ENABLED,
  };
}

function buildSettingsDiff(
  baseline: PublicSettings | null,
  draft: EnvFormDraft | null,
  apiKeyInput: string,
): { diff: EditableSettingsPatch; changedKeys: string[]; invalidNumbers: string[] } {
  const diff: EditableSettingsPatch = {};
  const changedKeys: string[] = [];
  const invalidNumbers: string[] = [];
  if (!baseline || !draft) {
    return { diff, changedKeys, invalidNumbers };
  }

  const trimmedKey = apiKeyInput.trim();
  if (trimmedKey.length > 0) {
    diff.OPENROUTER_API_KEY = trimmedKey;
    changedKeys.push("OPENROUTER_API_KEY");
  }

  const keys = Object.keys(draft) as Array<keyof EnvFormDraft>;
  for (const key of keys) {
    const baseVal = baseline[key];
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
// Small UI Building Blocks
// ---------------------------------------------------------------------------

function StatusPill({
  ok,
  okLabel,
  failLabel,
  warn,
}: {
  ok: boolean;
  okLabel: string;
  failLabel: string;
  warn?: boolean;
}) {
  if (ok) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-status-ok/35 bg-status-ok/15 px-2 py-0.5 text-xs font-medium text-status-ok">
        <span className="h-1.5 w-1.5 rounded-full bg-status-ok" />
        {okLabel}
      </span>
    );
  }
  if (warn) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-status-warn/35 bg-status-warn/15 px-2 py-0.5 text-xs font-medium text-status-warn">
        <span className="h-1.5 w-1.5 rounded-full bg-status-warn" />
        {failLabel}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-status-err/35 bg-status-err/15 px-2 py-0.5 text-xs font-medium text-status-err">
      <span className="h-1.5 w-1.5 rounded-full bg-status-err" />
      {failLabel}
    </span>
  );
}

function ToggleSwitch({
  checked,
  onChange,
  label,
  description,
  dirty,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
  dirty?: boolean;
}) {
  return (
    <div
      className={`flex items-center justify-between gap-3 rounded-[var(--radius-control)] border px-3 py-2.5 transition ${
        dirty
          ? "border-accent/55 bg-accent-subtle"
          : "border-hairline bg-canvas"
      }`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-xs font-medium text-ink-primary">
          <span>{label}</span>
          {dirty && (
            <span
              className="h-1.5 w-1.5 rounded-full bg-accent"
              title="Alterado"
            />
          )}
        </div>
        {description && (
          <p className="mt-0.5 text-xs text-ink-muted">{description}</p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition ${
          checked
            ? "border-accent bg-accent"
            : "border-hairline-strong bg-surface-2"
        }`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 transform rounded-full shadow-xs transition ${
            checked
              ? "translate-x-4 bg-canvas"
              : "translate-x-0.5 bg-ink-primary"
          }`}
        />
      </button>
    </div>
  );
}

function ErrorAlert({
  error,
  onDismiss,
}: {
  error: ParsedApiError;
  onDismiss?: () => void;
}) {
  return (
    <div className="rounded-[var(--radius-card)] border border-status-err/40 bg-status-err/10 p-3 text-xs text-status-err">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
          <div className="min-w-0">
            <p className="font-semibold text-ink-primary">{error.message}</p>
            {error.issues.length > 0 && (
              <ul className="mt-1.5 list-disc space-y-1 pl-4 font-mono text-xs text-status-err">
                {error.issues.map((issue, idx) => (
                  <li key={idx} className="break-words">
                    {issue}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="text-status-err hover:text-ink-primary"
            aria-label="Fechar alerta"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

function SuccessAlert({
  message,
  onDismiss,
}: {
  message: string;
  onDismiss?: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2 rounded-[var(--radius-card)] border border-status-ok/40 bg-status-ok/12 px-3 py-2 text-xs text-status-ok">
      <div className="flex items-center gap-2">
        <CheckCircle2 className="h-4 w-4 shrink-0 text-status-ok" />
        <span>{message}</span>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="text-status-ok hover:text-ink-primary"
          aria-label="Fechar aviso"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

interface ServiceActionFeedback {
  ok: boolean;
  message: string;
  command?: string;
}

function ServiceHealthCard({
  title,
  portHint,
  startCommand,
  probe,
  checking,
  starting,
  stopping,
  restarting,
  feedback,
  onTest,
  onStart,
  onStop,
  onRestart,
}: {
  title: string;
  portHint: string;
  startCommand: string;
  probe?: ServiceProbe;
  checking: boolean;
  starting: boolean;
  stopping: boolean;
  restarting: boolean;
  feedback?: ServiceActionFeedback | null;
  onTest: () => void;
  onStart: () => void;
  onStop: () => void;
  onRestart: () => void;
}) {
  const [copiedCmd, setCopiedCmd] = useState(false);
  const healthy = probe?.healthy ?? false;
  const processResponding = Boolean(
    probe && (healthy || probe.status_code !== undefined),
  );
  const busy = checking || starting || stopping || restarting;

  async function handleCopyCmd() {
    try {
      await navigator.clipboard.writeText(startCommand);
      setCopiedCmd(true);
      setTimeout(() => setCopiedCmd(false), 1600);
    } catch {
      // ignore clipboard errors
    }
  }

  return (
    <div className="flex flex-col bg-surface-1 p-3.5">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <Server className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
            <h4 className="truncate text-xs font-semibold text-ink-primary">
              {title}
            </h4>
          </div>
          <p className="tabular-nums-mono mt-0.5 text-xs text-ink-muted">
            {portHint}
          </p>
        </div>
        {probe ? (
          <StatusPill ok={healthy} okLabel="Online" failLabel="Offline" />
        ) : (
          <span className="rounded-full border border-hairline bg-surface-2 px-2 py-0.5 text-xs text-ink-muted">
            Verificando...
          </span>
        )}
      </div>

      {probe && (
        <div className="mt-3 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
          <CopyableText value={probe.url} variant="inline" className="-ml-1.5" />
          {probe.status_code !== undefined ? (
            <div
              className={`tabular-nums-mono flex items-center gap-1 ${
                healthy ? "text-status-ok" : "text-status-err"
              }`}
            >
              {healthy ? (
                <CheckCircle2 className="h-3 w-3" />
              ) : (
                <XCircle className="h-3 w-3" />
              )}
              <span>HTTP {probe.status_code}</span>
            </div>
          ) : probe.error ? (
            <div className="break-words font-mono text-[0.6875rem] text-status-err">
              {probe.error}
            </div>
          ) : null}
        </div>
      )}

      {feedback && (
        <div
          className={`mt-2.5 space-y-1.5 rounded-[var(--radius-control)] border px-2.5 py-2 text-xs ${
            feedback.ok
              ? "border-status-ok/35 bg-status-ok/10 text-status-ok"
              : "border-status-err/35 bg-status-err/10 text-status-err"
          }`}
        >
          <p className="break-words">{feedback.message}</p>
          {!feedback.ok && feedback.command && (
            <CopyableText value={feedback.command} label="cmd" />
          )}
        </div>
      )}

      <div className="mt-auto flex flex-wrap items-center justify-end gap-1.5 pt-3">
        <button
          type="button"
          onClick={onTest}
          disabled={busy}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${checking ? "animate-spin" : ""}`} />
          <span>Testar</span>
        </button>
        {probe && !healthy && (
          <>
            <button
              type="button"
              onClick={() => void handleCopyCmd()}
              title={`Copiar comando de inicialização: ${startCommand}`}
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-1 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
            >
              {copiedCmd ? (
                <>
                  <Check className="h-3 w-3 text-status-ok" />
                  <span className="text-status-ok">Copiado</span>
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" />
                  <span>Copiar cmd</span>
                </>
              )}
            </button>
            <button
              type="button"
              onClick={onStart}
              disabled={busy}
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2.5 py-1 text-xs font-medium text-accent transition hover:border-accent hover:bg-accent hover:text-canvas disabled:opacity-50"
            >
              {starting ? (
                <RefreshCw className="h-3 w-3 animate-spin" />
              ) : (
                <Play className="h-3 w-3" />
              )}
              <span>{starting ? "Iniciando..." : "Iniciar"}</span>
            </button>
          </>
        )}
        {processResponding && (
          <>
            <button
              type="button"
              onClick={onRestart}
              disabled={busy}
              title="Encerrar processo atual e iniciar novamente"
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-accent/40 bg-accent-subtle px-2 py-1 text-xs font-medium text-accent transition hover:border-accent hover:bg-accent hover:text-canvas disabled:opacity-50"
            >
              <RotateCcw
                className={`h-3 w-3 ${restarting ? "animate-spin" : ""}`}
              />
              <span>{restarting ? "Reiniciando..." : "Reiniciar"}</span>
            </button>
            <button
              type="button"
              onClick={onStop}
              disabled={busy}
              title="Encerrar processo deste serviço (SIGTERM/SIGKILL)"
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/10 px-2 py-1 text-xs font-medium text-status-err transition hover:border-status-err hover:bg-status-err hover:text-canvas disabled:opacity-50"
            >
              {stopping ? (
                <RefreshCw className="h-3 w-3 animate-spin" />
              ) : (
                <Square className="h-3 w-3" />
              )}
              <span>{stopping ? "Parando..." : "Parar"}</span>
            </button>
          </>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main Component
// ---------------------------------------------------------------------------

export function SettingsPage({
  onLaunchBrowser,
  onNavigateToProfile,
  initialTab = "accounts",
}: SettingsPageProps) {
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  // --- Aba 1: Contas & Serviços ---
  const [accounts, setAccounts] = useState<AccountsStatus | null>(null);
  const [services, setServices] = useState<ServicesHealth | null>(null);
  const [statusLoading, setStatusLoading] = useState<boolean>(true);
  const [statusError, setStatusError] = useState<ParsedApiError | null>(null);
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null);
  const [launchingPortalId, setLaunchingPortalId] = useState<string | null>(null);
  const [launchFeedback, setLaunchFeedback] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);
  const [testingServiceId, setTestingServiceId] = useState<LocalServiceId | null>(null);
  const [startingServiceId, setStartingServiceId] = useState<LocalServiceId | null>(null);
  const [stoppingServiceId, setStoppingServiceId] = useState<LocalServiceId | null>(null);
  const [restartingServiceId, setRestartingServiceId] = useState<LocalServiceId | null>(null);
  const [serviceFeedback, setServiceFeedback] = useState<
    Partial<Record<LocalServiceId, ServiceActionFeedback>>
  >({});

  // --- Aba 2: Configurações (.env) ---
  const [envBaseline, setEnvBaseline] = useState<PublicSettings | null>(null);
  const [envDraft, setEnvDraft] = useState<EnvFormDraft | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState<string>("");
  const [showApiKey, setShowApiKey] = useState<boolean>(false);
  const [envLoading, setEnvLoading] = useState<boolean>(true);
  const [envSaving, setEnvSaving] = useState<boolean>(false);
  const [envError, setEnvError] = useState<ParsedApiError | null>(null);
  const [envSuccess, setEnvSuccess] = useState<string | null>(null);

  // -------------------------------------------------------------------------
  // Loaders
  // -------------------------------------------------------------------------

  const refreshAccountsAndServices = useCallback(async (signal?: AbortSignal) => {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const [acc, svc] = await Promise.all([
        api.getAccountsStatus(signal),
        api.getServicesStatus(signal),
      ]);
      if (signal?.aborted) return;
      setAccounts(acc);
      setServices(svc);
      setLastCheckedAt(
        new Date().toLocaleTimeString("pt-BR", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      );
    } catch (err) {
      if (signal?.aborted) return;
      setStatusError(parseApiError(err));
    } finally {
      if (!signal?.aborted) {
        setStatusLoading(false);
      }
    }
  }, []);

  const loadEnvSettings = useCallback(async (signal?: AbortSignal) => {
    setEnvLoading(true);
    setEnvError(null);
    try {
      const data = await api.getSettings(signal);
      if (signal?.aborted) return;
      setEnvBaseline(data);
      setEnvDraft(publicSettingsToDraft(data));
      setApiKeyInput("");
    } catch (err) {
      if (signal?.aborted) return;
      setEnvError(parseApiError(err));
    } finally {
      if (!signal?.aborted) {
        setEnvLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refreshAccountsAndServices(controller.signal);
    void loadEnvSettings(controller.signal);
    return () => controller.abort();
  }, [refreshAccountsAndServices, loadEnvSettings]);

  // -------------------------------------------------------------------------
  // Aba 1 Actions
  // -------------------------------------------------------------------------

  const handleTestService = async (serviceId: LocalServiceId) => {
    setTestingServiceId(serviceId);
    try {
      const svc = await api.getServicesStatus();
      setServices(svc);
      setLastCheckedAt(
        new Date().toLocaleTimeString("pt-BR", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      );
      const key =
        serviceId === "resume_matcher" ? "resumematcher_backend" : serviceId;
      if (key in svc && svc[key as keyof ServicesHealth]?.healthy) {
        setServiceFeedback((prev) => {
          const next = { ...prev };
          delete next[serviceId];
          return next;
        });
      }
    } catch (err) {
      const parsed = parseApiError(err);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: { ok: false, message: parsed.message },
      }));
    } finally {
      setTestingServiceId(null);
    }
  };

  const handleStartService = async (
    serviceId: LocalServiceId,
    fallbackCommand: string,
  ) => {
    setStartingServiceId(serviceId);
    setServiceFeedback((prev) => {
      const next = { ...prev };
      delete next[serviceId];
      return next;
    });
    try {
      const res = await api.startService(serviceId);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: res.ok,
          message: res.message,
          command: res.command || fallbackCommand,
        },
      }));
      if (res.ok) {
        window.setTimeout(() => {
          void handleTestService(serviceId);
        }, 1800);
      }
    } catch (err) {
      const parsed = parseApiError(err);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: false,
          message: parsed.message,
          command: fallbackCommand,
        },
      }));
    } finally {
      setStartingServiceId(null);
    }
  };

  const handleStopService = async (serviceId: LocalServiceId) => {
    setStoppingServiceId(serviceId);
    setServiceFeedback((prev) => {
      const next = { ...prev };
      delete next[serviceId];
      return next;
    });
    try {
      const res = await api.stopService(serviceId);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: res.ok,
          message: res.message,
        },
      }));
      window.setTimeout(() => {
        void handleTestService(serviceId);
      }, 600);
    } catch (err) {
      const parsed = parseApiError(err);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: false,
          message: parsed.message,
        },
      }));
    } finally {
      setStoppingServiceId(null);
    }
  };

  const handleRestartService = async (
    serviceId: LocalServiceId,
    fallbackCommand: string,
  ) => {
    setRestartingServiceId(serviceId);
    setServiceFeedback((prev) => {
      const next = { ...prev };
      delete next[serviceId];
      return next;
    });
    try {
      const res = await api.restartService(serviceId);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: res.ok,
          message: res.message,
          command: res.command || fallbackCommand,
        },
      }));
      if (res.ok) {
        window.setTimeout(() => {
          void handleTestService(serviceId);
        }, 2000);
      }
    } catch (err) {
      const parsed = parseApiError(err);
      setServiceFeedback((prev) => ({
        ...prev,
        [serviceId]: {
          ok: false,
          message: parsed.message,
          command: fallbackCommand,
        },
      }));
    } finally {
      setRestartingServiceId(null);
    }
  };

  const handleLaunchPortal = async (portalId: string, label: string, url: string) => {
    setLaunchingPortalId(portalId);
    setLaunchFeedback(null);
    try {
      if (onLaunchBrowser) {
        await onLaunchBrowser(url);
      } else {
        await api.launchBrowser({ url });
      }
      setLaunchFeedback({
        type: "success",
        text: `Chromium persistente aberto em ${label} (${url}). Faça login uma vez para salvar a sessão.`,
      });
    } catch (err) {
      const parsed = parseApiError(err);
      setLaunchFeedback({
        type: "error",
        text: `Não foi possível abrir o Chromium para ${label}: ${parsed.message}`,
      });
    } finally {
      setLaunchingPortalId(null);
    }
  };

  // -------------------------------------------------------------------------
  // Aba 2 (.env) Computed & Actions
  // -------------------------------------------------------------------------

  const {
    diff: envDiff,
    changedKeys: envChangedKeys,
    invalidNumbers: envInvalidNumbers,
  } = useMemo(
    () => buildSettingsDiff(envBaseline, envDraft, apiKeyInput),
    [envBaseline, envDraft, apiKeyInput],
  );

  const envDirtySet = useMemo(() => new Set(envChangedKeys), [envChangedKeys]);
  const envIsDirty = envChangedKeys.length > 0;

  const setEnvField = <K extends keyof EnvFormDraft>(
    key: K,
    value: EnvFormDraft[K],
  ) => {
    setEnvSuccess(null);
    setEnvDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  const handleDiscardEnv = () => {
    if (!envBaseline) return;
    setEnvDraft(publicSettingsToDraft(envBaseline));
    setApiKeyInput("");
    setEnvError(null);
    setEnvSuccess(null);
  };

  const handleSaveEnv = async (e: React.FormEvent) => {
    e.preventDefault();
    setEnvError(null);
    setEnvSuccess(null);

    if (envInvalidNumbers.length > 0) {
      setEnvError({
        message: "Corrija os campos numéricos inválidos antes de salvar.",
        issues: envInvalidNumbers.map(
          (field) => `${field}: informe um número válido`,
        ),
      });
      return;
    }

    if (!envIsDirty) {
      return;
    }

    setEnvSaving(true);
    try {
      const updated = await api.patchSettings(envDiff);
      setEnvBaseline(updated);
      setEnvDraft(publicSettingsToDraft(updated));
      setApiKeyInput("");
      setEnvSuccess(
        `Configurações salvas no .env (${envChangedKeys.length} ${
          envChangedKeys.length === 1 ? "campo atualizado" : "campos atualizados"
        }).`,
      );
      void refreshAccountsAndServices();
    } catch (err) {
      setEnvError(parseApiError(err));
    } finally {
      setEnvSaving(false);
    }
  };

  // -------------------------------------------------------------------------
  // Render
  // -------------------------------------------------------------------------

  const inputBaseClass = (dirty?: boolean) =>
    `w-full rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted transition focus:border-accent focus:outline-none ${
      dirty
        ? "border-accent/60 bg-accent-subtle"
        : "border-hairline bg-canvas"
    }`;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      {/* Typographic 3-Tab Underline Bar (TopBar already renders Configurações H1) */}
      <div className="shrink-0 border-b border-hairline bg-surface-1 px-5">
        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => setActiveTab("accounts")}
            className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              activeTab === "accounts"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Server className="h-3.5 w-3.5" />
            <span>Contas &amp; Serviços</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("appearance")}
            className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              activeTab === "appearance"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Palette className="h-3.5 w-3.5" />
            <span>Aparência</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("notifications")}
            className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              activeTab === "notifications"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Bell className="h-3.5 w-3.5" />
            <span>Notificações</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("env")}
            className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-xs font-medium transition ${
              activeTab === "env"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Sliders className="h-3.5 w-3.5" />
            <span>Configurações (.env)</span>
            {envIsDirty && (
              <span
                className="tabular-nums-mono rounded-full bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] font-semibold text-accent"
                title="Alterações não salvas"
              >
                {envChangedKeys.length}
              </span>
            )}
          </button>
        </div>
      </div>

      {/* Tab Body */}
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {/* ================================================================= */}
        {/* ABA: APARÊNCIA                                                    */}
        {/* ================================================================= */}
        {activeTab === "appearance" && <AppearanceSettingsTab />}

        {/* ================================================================= */}
        {/* ABA: NOTIFICAÇÕES                                                 */}
        {/* ================================================================= */}
        {activeTab === "notifications" && <NotificationsSettingsTab />}

        {/* ================================================================= */}
        {/* ABA 1: CONTAS & SERVIÇOS                                          */}
        {/* ================================================================= */}
        {activeTab === "accounts" && (
          <div className="mx-auto max-w-6xl space-y-5">
            {/* Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
                  Status das Contas &amp; Integrações
                </h2>
                <p className="editorial-byline mt-0.5 text-xs">
                  Diagnóstico de credenciais, perfil local, Chromium persistente
                  e serviços auxiliares.
                </p>
              </div>
              <div className="flex items-center gap-3">
                {lastCheckedAt && (
                  <span className="tabular-nums-mono text-xs text-ink-muted">
                    Verificado às {lastCheckedAt}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => void refreshAccountsAndServices()}
                  disabled={statusLoading}
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${statusLoading ? "animate-spin" : ""}`}
                  />
                  <span>Verificar agora</span>
                </button>
              </div>
            </div>

            {statusError && (
              <ErrorAlert
                error={statusError}
                onDismiss={() => setStatusError(null)}
              />
            )}

            {/* Anchored 2x2 Editorial Accounts Grid (compact vertical density) */}
            <div className="grid grid-cols-1 gap-px border border-hairline bg-hairline md:grid-cols-2">
              {/* OpenRouter */}
              <div className="bg-surface-1 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] bg-accent-subtle text-accent">
                      <Sparkles className="h-3.5 w-3.5" />
                    </div>
                    <div>
                      <h3 className="text-xs font-semibold text-ink-primary">
                        OpenRouter &amp; Modelos
                      </h3>
                      <p className="text-xs text-ink-muted">
                        Triagem LLM, browser-use e Jev System 1
                      </p>
                    </div>
                  </div>
                  {accounts ? (
                    <StatusPill
                      ok={accounts.openrouter.configured}
                      okLabel="Chave ativa"
                      failLabel="Sem API key"
                    />
                  ) : (
                    <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
                  )}
                </div>

                {accounts && (
                  <dl className="mt-2.5 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-ink-muted">Triagem</dt>
                      <dd className="tabular-nums-mono truncate text-ink-primary">
                        {accounts.openrouter.triage_model}
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-ink-muted">Browser Agent</dt>
                      <dd className="tabular-nums-mono truncate text-ink-primary">
                        {accounts.openrouter.browser_model}
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-ink-muted">TypeSafe Jev</dt>
                      <dd>
                        <StatusPill
                          ok={accounts.openrouter.jev_enabled}
                          okLabel="Habilitado"
                          failLabel="Desativado"
                          warn
                        />
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">Base URL</dt>
                      <dd className="min-w-0 max-w-[75%]">
                        <CopyableText
                          value={accounts.openrouter.base_url}
                          variant="inline"
                        />
                      </dd>
                    </div>
                  </dl>
                )}
              </div>

              {/* Gmail OAuth2 */}
              <div className="bg-surface-1 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] bg-status-info/15 text-status-info">
                      <Mail className="h-3.5 w-3.5" />
                    </div>
                    <div>
                      <h3 className="text-xs font-semibold text-ink-primary">
                        Gmail OAuth2
                      </h3>
                      <p className="text-xs text-ink-muted">
                        Ingestão de alertas de vagas por e-mail
                      </p>
                    </div>
                  </div>
                  {accounts ? (
                    <StatusPill
                      ok={
                        accounts.gmail.credentials_present &&
                        accounts.gmail.token_present
                      }
                      okLabel="Autenticado"
                      failLabel={
                        accounts.gmail.credentials_present
                          ? "Sem token.json"
                          : "Sem credentials.json"
                      }
                      warn={accounts.gmail.credentials_present}
                    />
                  ) : (
                    <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
                  )}
                </div>

                {accounts && (
                  <dl className="mt-2.5 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">credentials.json</dt>
                      <dd className="flex min-w-0 items-center gap-1.5">
                        <CopyableText
                          value={accounts.gmail.credentials_path}
                          variant="inline"
                          className="max-w-[180px]"
                        />
                        <StatusPill
                          ok={accounts.gmail.credentials_present}
                          okLabel="Presente"
                          failLabel="Ausente"
                        />
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">token.json</dt>
                      <dd className="flex min-w-0 items-center gap-1.5">
                        <CopyableText
                          value={accounts.gmail.token_path}
                          variant="inline"
                          className="max-w-[180px]"
                        />
                        <StatusPill
                          ok={accounts.gmail.token_present}
                          okLabel="Presente"
                          failLabel="Ausente"
                          warn
                        />
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">GMAIL_QUERY</dt>
                      <dd className="min-w-0 max-w-[75%]">
                        <CopyableText value={accounts.gmail.query} variant="inline" />
                      </dd>
                    </div>
                  </dl>
                )}
              </div>

              {/* Perfil do Candidato */}
              <div className="bg-surface-1 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] bg-status-ok/15 text-status-ok">
                      <UserCheck className="h-3.5 w-3.5" />
                    </div>
                    <div>
                      <h3 className="text-xs font-semibold text-ink-primary">
                        Perfil do Candidato
                      </h3>
                      <p className="text-xs text-ink-muted">
                        Schema v2 anti-alucinação (perfil.json)
                      </p>
                    </div>
                  </div>
                  {accounts ? (
                    <StatusPill
                      ok={accounts.profile.exists && accounts.profile.valid}
                      okLabel="Válido"
                      failLabel={
                        accounts.profile.exists ? "Inválido" : "Não encontrado"
                      }
                    />
                  ) : (
                    <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
                  )}
                </div>

                {accounts && (
                  <div className="mt-2.5 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="shrink-0 text-ink-muted">Arquivo</span>
                      <div className="min-w-0 max-w-[75%]">
                        <CopyableText value={accounts.profile.path} variant="inline" />
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-ink-muted">Existência / Validação</span>
                      <span className="text-ink-primary">
                        {accounts.profile.exists ? "Existe" : "Ausente"} •{" "}
                        {accounts.profile.valid ? "Válido" : "Inválido"}
                      </span>
                    </div>
                    {accounts.profile.error && (
                      <div className="rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 p-2 font-mono text-xs break-words text-status-err">
                        {accounts.profile.error}
                      </div>
                    )}
                    {onNavigateToProfile && (
                      <div className="pt-0.5">
                        <button
                          type="button"
                          onClick={onNavigateToProfile}
                          className="text-xs font-medium text-accent hover:underline"
                        >
                          Abrir editor de perfil →
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Chromium Persistente */}
              <div className="bg-surface-1 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] bg-status-info/15 text-status-info">
                      <Chrome className="h-3.5 w-3.5" />
                    </div>
                    <div>
                      <h3 className="text-xs font-semibold text-ink-primary">
                        Chromium Persistente
                      </h3>
                      <p className="text-xs text-ink-muted">
                        Sessões autenticadas e scraping Playwright
                      </p>
                    </div>
                  </div>
                  {accounts ? (
                    <StatusPill
                      ok={accounts.browser.executable_exists}
                      okLabel="Binário OK"
                      failLabel="Binário não encontrado"
                    />
                  ) : (
                    <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
                  )}
                </div>

                {accounts && (
                  <dl className="mt-2.5 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">user_data_dir</dt>
                      <dd className="min-w-0 max-w-[72%]">
                        <CopyableText
                          value={accounts.browser.user_data_dir}
                          variant="inline"
                        />
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">Executável</dt>
                      <dd className="min-w-0 max-w-[72%]">
                        {accounts.browser.executable_path ? (
                          <CopyableText
                            value={accounts.browser.executable_path}
                            variant="inline"
                          />
                        ) : (
                          <span className="tabular-nums-mono text-xs text-ink-muted">
                            Não definido
                          </span>
                        )}
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="shrink-0 text-ink-muted">CDP URL</dt>
                      <dd className="tabular-nums-mono truncate text-xs text-ink-secondary">
                        {accounts.browser.cdp_url || "— (lançamento direto)"}
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-ink-muted">Modo Headless</dt>
                      <dd>
                        <StatusPill
                          ok={!accounts.browser.headless}
                          okLabel="Visível (recomendado)"
                          failLabel="Headless ativo"
                          warn
                        />
                      </dd>
                    </div>
                  </dl>
                )}
              </div>
            </div>

            {/* Services Health Grid */}
            <div className="editorial-rule space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
                  Saúde dos Serviços Locais
                </h3>
                <span className="text-xs text-ink-muted">
                  Probes HTTP diretos (timeout 1,5s)
                </span>
              </div>
              <div className="grid grid-cols-1 gap-px border border-hairline bg-hairline md:grid-cols-3">
                <ServiceHealthCard
                  title="Proxy OpenRouter"
                  portHint="Porta padrão :8787"
                  startCommand="python scripts/openrouter_nothink_proxy.py --host 127.0.0.1 --port 8787"
                  probe={services?.openrouter_proxy}
                  checking={
                    statusLoading || testingServiceId === "openrouter_proxy"
                  }
                  starting={startingServiceId === "openrouter_proxy"}
                  stopping={stoppingServiceId === "openrouter_proxy"}
                  restarting={restartingServiceId === "openrouter_proxy"}
                  feedback={serviceFeedback.openrouter_proxy}
                  onTest={() => void handleTestService("openrouter_proxy")}
                  onStart={() =>
                    void handleStartService(
                      "openrouter_proxy",
                      "python scripts/openrouter_nothink_proxy.py --host 127.0.0.1 --port 8787",
                    )
                  }
                  onStop={() => void handleStopService("openrouter_proxy")}
                  onRestart={() =>
                    void handleRestartService(
                      "openrouter_proxy",
                      "python scripts/openrouter_nothink_proxy.py --host 127.0.0.1 --port 8787",
                    )
                  }
                />
                <ServiceHealthCard
                  title="Resume-Matcher Backend"
                  portHint="Porta padrão :8000"
                  startCommand="cd ../Resume-Matcher/apps/backend && uv run app"
                  probe={services?.resumematcher_backend}
                  checking={
                    statusLoading ||
                    testingServiceId === "resumematcher_backend"
                  }
                  starting={startingServiceId === "resumematcher_backend"}
                  stopping={stoppingServiceId === "resumematcher_backend"}
                  restarting={restartingServiceId === "resumematcher_backend"}
                  feedback={serviceFeedback.resumematcher_backend}
                  onTest={() => void handleTestService("resumematcher_backend")}
                  onStart={() =>
                    void handleStartService(
                      "resumematcher_backend",
                      "cd ../Resume-Matcher/apps/backend && uv run app",
                    )
                  }
                  onStop={() => void handleStopService("resumematcher_backend")}
                  onRestart={() =>
                    void handleRestartService(
                      "resumematcher_backend",
                      "cd ../Resume-Matcher/apps/backend && uv run app",
                    )
                  }
                />
                <ServiceHealthCard
                  title="Resume-Matcher Frontend"
                  portHint="Porta padrão :3000"
                  startCommand="cd ../Resume-Matcher/apps/frontend && npm run dev"
                  probe={services?.resumematcher_frontend}
                  checking={
                    statusLoading ||
                    testingServiceId === "resumematcher_frontend"
                  }
                  starting={startingServiceId === "resumematcher_frontend"}
                  stopping={stoppingServiceId === "resumematcher_frontend"}
                  restarting={restartingServiceId === "resumematcher_frontend"}
                  feedback={serviceFeedback.resumematcher_frontend}
                  onTest={() =>
                    void handleTestService("resumematcher_frontend")
                  }
                  onStart={() =>
                    void handleStartService(
                      "resumematcher_frontend",
                      "cd ../Resume-Matcher/apps/frontend && npm run dev",
                    )
                  }
                  onStop={() => void handleStopService("resumematcher_frontend")}
                  onRestart={() =>
                    void handleRestartService(
                      "resumematcher_frontend",
                      "cd ../Resume-Matcher/apps/frontend && npm run dev",
                    )
                  }
                />
              </div>
            </div>

            {/* Quick Portal Login Buttons */}
            <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="flex items-center gap-2 text-xs font-semibold text-ink-primary">
                    <Globe className="h-4 w-4 text-accent" />
                    <span>Login nos Portais (Chromium)</span>
                  </h3>
                  <p className="mt-1 text-xs text-ink-muted">
                    Abra o navegador com o perfil persistente para autenticar-se
                    uma única vez nos portais de vagas (cookies e sessões ficam
                    salvos no <code>user_data_dir</code>).
                  </p>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                {PORTALS.map((portal) => {
                  const busy = launchingPortalId === portal.id;
                  return (
                    <button
                      key={portal.id}
                      type="button"
                      disabled={launchingPortalId !== null}
                      onClick={() =>
                        void handleLaunchPortal(
                          portal.id,
                          portal.label,
                          portal.url,
                        )
                      }
                      className="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-2.5 text-left transition hover:border-accent/50 hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-ink-primary">
                          {portal.label}
                        </div>
                        <div className="tabular-nums-mono truncate text-[0.6875rem] text-ink-muted">
                          {portal.subtitle}
                        </div>
                      </div>
                      {busy ? (
                        <RefreshCw className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                      ) : (
                        <ExternalLink className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
                      )}
                    </button>
                  );
                })}
              </div>

              {launchFeedback && (
                <div className="mt-3">
                  {launchFeedback.type === "success" ? (
                    <SuccessAlert
                      message={launchFeedback.text}
                      onDismiss={() => setLaunchFeedback(null)}
                    />
                  ) : (
                    <ErrorAlert
                      error={{ message: launchFeedback.text, issues: [] }}
                      onDismiss={() => setLaunchFeedback(null)}
                    />
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {/* ================================================================= */}
        {/* ABA 2: CONFIGURAÇÕES (.env)                                       */}
        {/* ================================================================= */}
        {activeTab === "env" && (
          <form
            onSubmit={(e) => void handleSaveEnv(e)}
            className="mx-auto max-w-5xl space-y-5 pb-6"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-ink-primary">
                  Variáveis de Ambiente (<code>.env</code>)
                </h2>
                <p className="text-xs text-ink-muted">
                  Apenas campos modificados são enviados via{" "}
                  <code>PATCH /api/config/settings</code> e validados pelo
                  Pydantic antes de persistir.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadEnvSettings()}
                disabled={envLoading || envSaving}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${envLoading ? "animate-spin" : ""}`}
                />
                <span>Recarregar</span>
              </button>
            </div>

            {envError && (
              <ErrorAlert
                error={envError}
                onDismiss={() => setEnvError(null)}
              />
            )}
            {envSuccess && (
              <SuccessAlert
                message={envSuccess}
                onDismiss={() => setEnvSuccess(null)}
              />
            )}

            {envLoading && !envDraft ? (
              <div className="space-y-4">
                {Array.from({ length: 3 }).map((_, idx) => (
                  <div
                    key={idx}
                    className="h-44 animate-pulse rounded-[var(--radius-card)] border border-hairline bg-surface-1"
                  />
                ))}
              </div>
            ) : (
              envDraft &&
              envBaseline && (
                <>
                  {/* Section 1: LLM & Triagem */}
                  <section className="editorial-rule bg-surface-1/60 px-4 pb-4">
                    <div className="mb-4 flex items-center gap-2 border-b border-hairline pb-2.5">
                      <Cpu className="h-4 w-4 text-accent" />
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        LLM &amp; Triagem
                      </h3>
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      {/* OPENROUTER_API_KEY */}
                      <div className="md:col-span-2">
                        <div className="flex items-center justify-between gap-2">
                          <label className="flex items-center gap-1.5 text-xs font-medium text-ink-secondary">
                            <KeyRound className="h-3.5 w-3.5 text-status-warn" />
                            <span>OPENROUTER_API_KEY</span>
                            {envDirtySet.has("OPENROUTER_API_KEY") && (
                              <span className="rounded-[var(--radius-control)] bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] text-accent">
                                Nova chave será salva
                              </span>
                            )}
                          </label>
                          <StatusPill
                            ok={envBaseline.has_openrouter_key}
                            okLabel={
                              envBaseline.openrouter_api_key_masked ||
                              "Configurada"
                            }
                            failLabel="Não configurada"
                          />
                        </div>
                        <div className="relative mt-1.5">
                          <input
                            type={showApiKey ? "text" : "password"}
                            value={apiKeyInput}
                            onChange={(e) => {
                              setApiKeyInput(e.target.value);
                              setEnvSuccess(null);
                            }}
                            autoComplete="new-password"
                            placeholder={
                              envBaseline.has_openrouter_key
                                ? `${envBaseline.openrouter_api_key_masked || "••••••••"} (deixe vazio para manter a atual)`
                                : "sk-or-v1-..."
                            }
                            className={`pr-9 font-mono ${inputBaseClass(envDirtySet.has("OPENROUTER_API_KEY"))}`}
                          />
                          <button
                            type="button"
                            onClick={() => setShowApiKey((v) => !v)}
                            className="absolute top-1/2 right-2.5 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                            aria-label={
                              showApiKey ? "Ocultar chave" : "Mostrar chave"
                            }
                          >
                            {showApiKey ? (
                              <EyeOff className="h-3.5 w-3.5" />
                            ) : (
                              <Eye className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </div>
                        <p className="mt-1 text-xs text-ink-muted">
                          Por segurança, a chave atual nunca é reenviada. Só é
                          atualizada no <code>.env</code> se você digitar um novo
                          valor acima.
                        </p>
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          TRIAGE_MODEL
                        </label>
                        <input
                          type="text"
                          value={envDraft.TRIAGE_MODEL}
                          onChange={(e) =>
                            setEnvField("TRIAGE_MODEL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("TRIAGE_MODEL"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          BROWSER_AGENT_MODEL
                        </label>
                        <input
                          type="text"
                          value={envDraft.BROWSER_AGENT_MODEL}
                          onChange={(e) =>
                            setEnvField("BROWSER_AGENT_MODEL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("BROWSER_AGENT_MODEL"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          BROWSER_AGENT_MODE
                        </label>
                        <input
                          type="text"
                          value={envDraft.BROWSER_AGENT_MODE}
                          onChange={(e) =>
                            setEnvField("BROWSER_AGENT_MODE", e.target.value)
                          }
                          placeholder="ultrafast"
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("BROWSER_AGENT_MODE"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          TRIAGE_MIN_SCORE (0–100)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          step="0.5"
                          value={envDraft.TRIAGE_MIN_SCORE}
                          onChange={(e) =>
                            setEnvField("TRIAGE_MIN_SCORE", e.target.value)
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("TRIAGE_MIN_SCORE"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          TRIAGE_MAX_REQUIRED_YEARS (0–30)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={30}
                          step={1}
                          value={envDraft.TRIAGE_MAX_REQUIRED_YEARS}
                          onChange={(e) =>
                            setEnvField(
                              "TRIAGE_MAX_REQUIRED_YEARS",
                              e.target.value,
                            )
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("TRIAGE_MAX_REQUIRED_YEARS"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          TRIAGE_CONCURRENCY (1–32)
                        </label>
                        <input
                          type="number"
                          min={1}
                          max={32}
                          step={1}
                          value={envDraft.TRIAGE_CONCURRENCY}
                          onChange={(e) =>
                            setEnvField("TRIAGE_CONCURRENCY", e.target.value)
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("TRIAGE_CONCURRENCY"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          MAX_DAILY_APPLICATIONS (1–500)
                        </label>
                        <input
                          type="number"
                          min={1}
                          max={500}
                          step={1}
                          value={envDraft.MAX_DAILY_APPLICATIONS}
                          onChange={(e) =>
                            setEnvField("MAX_DAILY_APPLICATIONS", e.target.value)
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("MAX_DAILY_APPLICATIONS"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          JEV_TRIAGE_MODE
                        </label>
                        <Select
                          value={envDraft.JEV_TRIAGE_MODE}
                          onChange={(e) =>
                            setEnvField(
                              "JEV_TRIAGE_MODE",
                              e.target.value as JevTriageMode,
                            )
                          }
                          className={`mt-1.5 ${inputBaseClass(envDirtySet.has("JEV_TRIAGE_MODE"))}`}
                        >
                          <option value="pre_filter">
                            pre_filter (pré-filtro rápido + LLM)
                          </option>
                          <option value="only">only (apenas Jev)</option>
                        </Select>
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          JEV_PREFILTER_MIN_SCORE (0.0–1.0)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={1}
                          step="0.05"
                          value={envDraft.JEV_PREFILTER_MIN_SCORE}
                          onChange={(e) =>
                            setEnvField(
                              "JEV_PREFILTER_MIN_SCORE",
                              e.target.value,
                            )
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("JEV_PREFILTER_MIN_SCORE"))}`}
                        />
                      </div>

                      <ToggleSwitch
                        checked={envDraft.JEV_ENABLED}
                        onChange={(v) => setEnvField("JEV_ENABLED", v)}
                        label="JEV_ENABLED"
                        description="Ativa TypeSafe Jev (System 1) para pré-triagem ultrarrápida."
                        dirty={envDirtySet.has("JEV_ENABLED")}
                      />

                      <ToggleSwitch
                        checked={envDraft.JEV_BROWSER_GUARD_ENABLED}
                        onChange={(v) =>
                          setEnvField("JEV_BROWSER_GUARD_ENABLED", v)
                        }
                        label="JEV_BROWSER_GUARD_ENABLED"
                        description="Guarda de segurança Jev antes de ações críticas no navegador."
                        dirty={envDirtySet.has("JEV_BROWSER_GUARD_ENABLED")}
                      />
                    </div>
                  </section>

                  {/* Section 2: Navegador & Scraping */}
                  <section className="editorial-rule bg-surface-1/60 px-4 pb-4">
                    <div className="mb-4 flex items-center gap-2 border-b border-hairline pb-2.5">
                      <Chrome className="h-4 w-4 text-status-info" />
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        Navegador &amp; Scraping
                      </h3>
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          CHROMIUM_USER_DATA_DIR
                        </label>
                        <input
                          type="text"
                          value={envDraft.CHROMIUM_USER_DATA_DIR}
                          onChange={(e) =>
                            setEnvField("CHROMIUM_USER_DATA_DIR", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("CHROMIUM_USER_DATA_DIR"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          CHROMIUM_EXECUTABLE_PATH
                        </label>
                        <input
                          type="text"
                          value={envDraft.CHROMIUM_EXECUTABLE_PATH}
                          onChange={(e) =>
                            setEnvField(
                              "CHROMIUM_EXECUTABLE_PATH",
                              e.target.value,
                            )
                          }
                          placeholder="/usr/bin/chromium"
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("CHROMIUM_EXECUTABLE_PATH"))}`}
                        />
                      </div>

                      <div className="md:col-span-2">
                        <label className="block text-xs font-medium text-ink-secondary">
                          BROWSER_CDP_URL
                        </label>
                        <input
                          type="text"
                          value={envDraft.BROWSER_CDP_URL}
                          onChange={(e) =>
                            setEnvField("BROWSER_CDP_URL", e.target.value)
                          }
                          placeholder="http://127.0.0.1:9222 (opcional)"
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("BROWSER_CDP_URL"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          SCRAPER_MIN_DELAY_SECONDS (0–60)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={60}
                          step="0.5"
                          value={envDraft.SCRAPER_MIN_DELAY_SECONDS}
                          onChange={(e) =>
                            setEnvField(
                              "SCRAPER_MIN_DELAY_SECONDS",
                              e.target.value,
                            )
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("SCRAPER_MIN_DELAY_SECONDS"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          SCRAPER_MAX_DELAY_SECONDS (0–120)
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={120}
                          step="0.5"
                          value={envDraft.SCRAPER_MAX_DELAY_SECONDS}
                          onChange={(e) =>
                            setEnvField(
                              "SCRAPER_MAX_DELAY_SECONDS",
                              e.target.value,
                            )
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("SCRAPER_MAX_DELAY_SECONDS"))}`}
                        />
                      </div>
                    </div>
                  </section>

                  {/* Section 3: Resume-Matcher, Proxy & Gmail */}
                  <section className="editorial-rule bg-surface-1/60 px-4 pb-4">
                    <div className="mb-4 flex items-center gap-2 border-b border-hairline pb-2.5">
                      <Server className="h-4 w-4 text-status-ok" />
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
                        Resume-Matcher, Proxy &amp; Gmail
                      </h3>
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                      <div className="md:col-span-2">
                        <label className="block text-xs font-medium text-ink-secondary">
                          GMAIL_QUERY
                        </label>
                        <input
                          type="text"
                          value={envDraft.GMAIL_QUERY}
                          onChange={(e) =>
                            setEnvField("GMAIL_QUERY", e.target.value)
                          }
                          placeholder="label:vagas is:unread"
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("GMAIL_QUERY"))}`}
                        />
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          RESUMEMATCHER_PROMPT_ID
                        </label>
                        <Select
                          value={envDraft.RESUMEMATCHER_PROMPT_ID}
                          onChange={(e) =>
                            setEnvField(
                              "RESUMEMATCHER_PROMPT_ID",
                              e.target.value as ResumeMatcherPromptId,
                            )
                          }
                          className={`mt-1.5 ${inputBaseClass(envDirtySet.has("RESUMEMATCHER_PROMPT_ID"))}`}
                        >
                          <option value="nudge">nudge (ajustes leves)</option>
                          <option value="keywords">
                            keywords (foco em palavras-chave)
                          </option>
                          <option value="full">full (adaptação completa)</option>
                          <option value="heavy">heavy (reescrita profunda)</option>
                        </Select>
                      </div>

                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          OPENROUTER_PROXY_REASONING_MODE
                        </label>
                        <Select
                          value={envDraft.OPENROUTER_PROXY_REASONING_MODE}
                          onChange={(e) =>
                            setEnvField(
                              "OPENROUTER_PROXY_REASONING_MODE",
                              e.target.value as OpenRouterReasoningMode,
                            )
                          }
                          className={`mt-1.5 ${inputBaseClass(envDirtySet.has("OPENROUTER_PROXY_REASONING_MODE"))}`}
                        >
                          <option value="enabled_false">enabled_false</option>
                          <option value="effort_none">effort_none</option>
                        </Select>
                      </div>

                      <ToggleSwitch
                        checked={envDraft.RESUMEMATCHER_AUTOSTART_FRONTEND}
                        onChange={(v) =>
                          setEnvField("RESUMEMATCHER_AUTOSTART_FRONTEND", v)
                        }
                        label="RESUMEMATCHER_AUTOSTART_FRONTEND"
                        description="Inicia o frontend Next.js (:3000) automaticamente para renderizar PDFs."
                        dirty={envDirtySet.has(
                          "RESUMEMATCHER_AUTOSTART_FRONTEND",
                        )}
                      />

                      <ToggleSwitch
                        checked={envDraft.OPENROUTER_PROXY_AUTOSTART}
                        onChange={(v) =>
                          setEnvField("OPENROUTER_PROXY_AUTOSTART", v)
                        }
                        label="OPENROUTER_PROXY_AUTOSTART"
                        description="Inicia o proxy no-think (:8787) automaticamente antes do Resume-Matcher."
                        dirty={envDirtySet.has("OPENROUTER_PROXY_AUTOSTART")}
                      />

                      <div className="md:col-span-2">
                        <ToggleSwitch
                          checked={envDraft.SESSION_LOGS_ENABLED}
                          onChange={(v) =>
                            setEnvField("SESSION_LOGS_ENABLED", v)
                          }
                          label="SESSION_LOGS_ENABLED"
                          description="Grava logs estruturados (session.jsonl) e artefatos em data/logs/sessions/."
                          dirty={envDirtySet.has("SESSION_LOGS_ENABLED")}
                        />
                      </div>
                    </div>
                  </section>

                  {/* Collapsible Advanced Endpoints & Timeouts */}
                  <details className="rounded-[var(--radius-card)] border border-hairline bg-surface-1">
                    <summary className="cursor-pointer select-none px-4 py-3 text-xs font-semibold text-ink-secondary hover:text-ink-primary">
                      Endpoints &amp; Parâmetros Avançados (URLs locais, Jev model, timeouts)
                    </summary>
                    <div className="grid grid-cols-1 gap-4 border-t border-hairline p-4 md:grid-cols-2">
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          OPENROUTER_BASE_URL
                        </label>
                        <input
                          type="text"
                          value={envDraft.OPENROUTER_BASE_URL}
                          onChange={(e) =>
                            setEnvField("OPENROUTER_BASE_URL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("OPENROUTER_BASE_URL"))}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          JEV_MODEL
                        </label>
                        <input
                          type="text"
                          value={envDraft.JEV_MODEL}
                          onChange={(e) =>
                            setEnvField("JEV_MODEL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("JEV_MODEL"))}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          JEV_CONCURRENCY (1–64)
                        </label>
                        <input
                          type="number"
                          min={1}
                          max={64}
                          value={envDraft.JEV_CONCURRENCY}
                          onChange={(e) =>
                            setEnvField("JEV_CONCURRENCY", e.target.value)
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("JEV_CONCURRENCY"))}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          SCRAPER_NAV_TIMEOUT_MS
                        </label>
                        <input
                          type="number"
                          min={5000}
                          max={180000}
                          step={1000}
                          value={envDraft.SCRAPER_NAV_TIMEOUT_MS}
                          onChange={(e) =>
                            setEnvField("SCRAPER_NAV_TIMEOUT_MS", e.target.value)
                          }
                          className={`mt-1.5 tabular-nums-mono ${inputBaseClass(envDirtySet.has("SCRAPER_NAV_TIMEOUT_MS"))}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          OPENROUTER_PROXY_URL
                        </label>
                        <input
                          type="text"
                          value={envDraft.OPENROUTER_PROXY_URL}
                          onChange={(e) =>
                            setEnvField("OPENROUTER_PROXY_URL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("OPENROUTER_PROXY_URL"))}`}
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-ink-secondary">
                          RESUMEMATCHER_URL
                        </label>
                        <input
                          type="text"
                          value={envDraft.RESUMEMATCHER_URL}
                          onChange={(e) =>
                            setEnvField("RESUMEMATCHER_URL", e.target.value)
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("RESUMEMATCHER_URL"))}`}
                        />
                      </div>
                      <div className="md:col-span-2">
                        <label className="block text-xs font-medium text-ink-secondary">
                          RESUMEMATCHER_FRONTEND_URL
                        </label>
                        <input
                          type="text"
                          value={envDraft.RESUMEMATCHER_FRONTEND_URL}
                          onChange={(e) =>
                            setEnvField(
                              "RESUMEMATCHER_FRONTEND_URL",
                              e.target.value,
                            )
                          }
                          className={`mt-1.5 font-mono ${inputBaseClass(envDirtySet.has("RESUMEMATCHER_FRONTEND_URL"))}`}
                        />
                      </div>
                    </div>
                  </details>

                  {/* Sticky Action Bar */}
                  <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 px-4 py-3 shadow-lg">
                    <div className="text-xs text-ink-secondary">
                      {envIsDirty ? (
                        <span>
                          <strong className="text-accent">
                            {envChangedKeys.length}
                          </strong>{" "}
                          {envChangedKeys.length === 1
                            ? "alteração pendente"
                            : "alterações pendentes"}{" "}
                          <span className="hidden font-mono text-xs text-ink-muted sm:inline">
                            ({envChangedKeys.join(", ")})
                          </span>
                        </span>
                      ) : (
                        <span>Nenhuma alteração pendente no .env.</span>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={handleDiscardEnv}
                        disabled={!envIsDirty || envSaving}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        <span>Descartar</span>
                      </button>

                      <button
                        type="submit"
                        disabled={!envIsDirty || envSaving}
                        className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                      >
                        {envSaving ? (
                          <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Save className="h-3.5 w-3.5" />
                        )}
                        <span>
                          {envSaving ? "Salvando..." : "Salvar no .env"}
                        </span>
                      </button>
                    </div>
                  </div>
                </>
              )
            )}
          </form>
        )}
      </div>
    </div>
  );
}
