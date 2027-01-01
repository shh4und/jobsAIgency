import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bell, Palette, Server, Sliders } from "lucide-react";
import { api } from "@/lib/api";
import { formatTime } from "../lib/dateFormat";
import { pushNotification } from "../lib/notifications";
import { AppearanceSettingsTab } from "../components/AppearanceSettingsTab";
import { NotificationsSettingsTab } from "../components/NotificationsSettingsTab";
import { AccountsStatusTab } from "../components/settings/AccountsStatusTab";
import { EnvSettingsTab } from "../components/settings/EnvSettingsTab";
import {
  buildSettingsDiff,
  parseApiError,
  publicSettingsToDraft,
  type EnvFieldKey,
  type EnvFormDraft,
  type ParsedApiError,
} from "../components/settings/envSchema";
import type {
  AccountsStatus,
  LlmProviderId,
  PublicSettings,
  ServicesHealth,
} from "@/lib/types";

export type SettingsTab = "accounts" | "appearance" | "notifications" | "env";

export interface SettingsPageProps {
  onLaunchBrowser?: (url: string) => Promise<void>;
  onNavigateToProfile?: () => void;
  initialTab?: SettingsTab;
  onDirtyChange?: (dirty: boolean) => void;
  onAgentModeChange?: (agentMode: boolean) => void;
}

export function SettingsPage({
  onLaunchBrowser,
  onNavigateToProfile,
  initialTab = "accounts",
  onDirtyChange,
  onAgentModeChange,
}: SettingsPageProps) {
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  // --- Aba 1: Contas & Serviços (lazy-loaded) ---
  const [accounts, setAccounts] = useState<AccountsStatus | null>(null);
  const [services, setServices] = useState<ServicesHealth | null>(null);
  const [statusLoading, setStatusLoading] = useState<boolean>(false);
  const [statusError, setStatusError] = useState<ParsedApiError | null>(null);
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null);
  const [launchingPortalId, setLaunchingPortalId] = useState<string | null>(
    null,
  );
  const [switchingProvider, setSwitchingProvider] = useState<boolean>(false);
  const accountsLoadedRef = useRef<boolean>(false);

  // --- Aba 4: Configurações (.env) (lazy-loaded, draft preserved across tabs) ---
  const [envBaseline, setEnvBaseline] = useState<PublicSettings | null>(null);
  const [envDraft, setEnvDraft] = useState<EnvFormDraft | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState<string>("");
  const [envLoading, setEnvLoading] = useState<boolean>(false);
  const [envSaving, setEnvSaving] = useState<boolean>(false);
  const [envError, setEnvError] = useState<ParsedApiError | null>(null);
  const [errorScrollNonce, setErrorScrollNonce] = useState<number>(0);
  const [focusTargetKey, setFocusTargetKey] = useState<EnvFieldKey | null>(
    null,
  );
  const [focusNonce, setFocusNonce] = useState<number>(0);
  const envLoadedRef = useRef<boolean>(false);

  // -------------------------------------------------------------------------
  // Loaders
  // -------------------------------------------------------------------------

  const refreshAccountsAndServices = useCallback(
    async (signal?: AbortSignal, notifyManual = false) => {
      setStatusLoading(true);
      setStatusError(null);
      try {
        const [acc, svc] = await Promise.all([
          api.getAccountsStatus(signal),
          api.getServicesStatus(signal),
        ]);
        if (signal?.aborted) return;
        accountsLoadedRef.current = true;
        setAccounts(acc);
        setServices(svc);
        setLastCheckedAt(formatTime(new Date(), { seconds: true }));
        if (notifyManual) {
          pushNotification(
            {
              category: "system",
              kind: "info",
              title: "Diagnóstico atualizado",
              body: "Status das contas, modo de IA e motor de currículos verificado.",
            },
            { durationMs: 3200, recordInHistory: false },
          );
        }
        onAgentModeChange?.(
          Boolean(acc.agent_mode || acc.llm_provider === "agent"),
        );
      } catch (err) {
        if (signal?.aborted) return;
        const parsed = parseApiError(err);
        setStatusError(parsed);
        if (notifyManual) {
          pushNotification(
            {
              category: "system",
              kind: "error",
              title: "Falha ao verificar contas e serviços",
              body: parsed.message,
            },
            { durationMs: 6000, recordInHistory: false },
          );
        }
      } finally {
        if (!signal?.aborted) {
          setStatusLoading(false);
        }
      }
    },
    [],
  );

  const loadEnvSettings = useCallback(
    async (signal?: AbortSignal, notifyManual = false) => {
      setEnvLoading(true);
      setEnvError(null);
      try {
        const data = await api.getSettings(signal);
        if (signal?.aborted) return;
        envLoadedRef.current = true;
        setEnvBaseline(data);
        setEnvDraft(publicSettingsToDraft(data));
        setApiKeyInput("");
        if (notifyManual) {
          pushNotification(
            {
              category: "system",
              kind: "info",
              title: "Configurações recarregadas",
              body: "Valores sincronizados com o arquivo .env atual.",
            },
            { durationMs: 3200, recordInHistory: false },
          );
        }
      } catch (err) {
        if (signal?.aborted) return;
        const parsed = parseApiError(err);
        setEnvError(parsed);
        setErrorScrollNonce((n) => n + 1);
        if (notifyManual) {
          pushNotification(
            {
              category: "system",
              kind: "error",
              title: "Erro ao recarregar configurações (.env)",
              body: parsed.message,
            },
            { durationMs: 6000, recordInHistory: false },
          );
        }
      } finally {
        if (!signal?.aborted) {
          setEnvLoading(false);
        }
      }
    },
    [],
  );

  // Lazy-load per active tab
  useEffect(() => {
    const controller = new AbortController();
    if (activeTab === "accounts" && !accountsLoadedRef.current) {
      void refreshAccountsAndServices(controller.signal, false);
    } else if (activeTab === "env" && !envLoadedRef.current) {
      void loadEnvSettings(controller.signal, false);
    }
    return () => controller.abort();
  }, [activeTab, refreshAccountsAndServices, loadEnvSettings]);

  // -------------------------------------------------------------------------
  // Aba 1 Actions (Chromium & Deep-link to .env)
  // -------------------------------------------------------------------------

  const handleLaunchPortal = async (
    portalId: string,
    label: string,
    url: string,
  ) => {
    setLaunchingPortalId(portalId);
    try {
      if (onLaunchBrowser) {
        // App.tsx already emits ToastStack notifications for success/error
        await onLaunchBrowser(url);
      } else {
        await api.launchBrowser({ url });
        pushNotification(
          {
            category: "system",
            kind: "info",
            title: `Chromium aberto em ${label}`,
            body: url,
          },
          { durationMs: 4500, recordInHistory: false },
        );
      }
    } catch (err) {
      if (!onLaunchBrowser) {
        const parsed = parseApiError(err);
        pushNotification(
          {
            category: "system",
            kind: "error",
            title: `Erro ao abrir Chromium para ${label}`,
            body: parsed.message,
          },
          { durationMs: 6500, recordInHistory: false },
        );
      }
    } finally {
      setLaunchingPortalId(null);
    }
  };

  const handleJumpToEnvField = useCallback((fieldKey: EnvFieldKey) => {
    setFocusTargetKey(fieldKey);
    setFocusNonce((n) => n + 1);
    setActiveTab("env");
  }, []);

  const handleSwitchProvider = useCallback(
    async (provider: LlmProviderId) => {
      setSwitchingProvider(true);
      try {
        const updated = await api.patchSettings({ LLM_PROVIDER: provider });
        const nextAgentMode = Boolean(
          updated.agent_mode || updated.LLM_PROVIDER === "agent",
        );
        setAccounts((prev) =>
          prev
            ? {
                ...prev,
                llm_provider: provider,
                agent_mode: nextAgentMode,
              }
            : prev,
        );
        if (envLoadedRef.current) {
          setEnvBaseline(updated);
          setEnvDraft((prev) =>
            prev ? { ...prev, LLM_PROVIDER: provider } : publicSettingsToDraft(updated),
          );
        }
        onAgentModeChange?.(nextAgentMode);
        pushNotification(
          {
            category: "system",
            kind: "success",
            title: nextAgentMode
              ? "Modo Coding Agent ativado"
              : "Modo OpenRouter API ativado",
            body: nextAgentMode
              ? "As ações de IA agora exibem prompts prontos para copiar e colar no seu agente de código."
              : "As ações de IA voltaram a executar via API OpenRouter.",
          },
          { durationMs: 4500, recordInHistory: false },
        );
      } catch (err) {
        const parsed = parseApiError(err);
        pushNotification(
          {
            category: "system",
            kind: "error",
            title: "Não foi possível alternar o modo de IA",
            body: parsed.message,
          },
          { durationMs: 6000, recordInHistory: false },
        );
      } finally {
        setSwitchingProvider(false);
      }
    },
    [onAgentModeChange],
  );

  // -------------------------------------------------------------------------
  // Aba 4 (.env) Computed, Dirty Guard & Actions
  // -------------------------------------------------------------------------

  const {
    diff: envDiff,
    changedKeys: envChangedKeys,
    invalidNumbers: envInvalidNumbers,
  } = useMemo(
    () => buildSettingsDiff(envBaseline, envDraft, apiKeyInput),
    [envBaseline, envDraft, apiKeyInput],
  );

  const envDirtyKeys = useMemo(
    () => [...envChangedKeys, ...envInvalidNumbers],
    [envChangedKeys, envInvalidNumbers],
  );

  const envDirtySet = useMemo(() => new Set<string>(envDirtyKeys), [envDirtyKeys]);
  const envIsDirty = envDirtyKeys.length > 0;

  const onDirtyChangeRef = useRef(onDirtyChange);
  onDirtyChangeRef.current = onDirtyChange;

  useEffect(() => {
    onDirtyChangeRef.current?.(envIsDirty);
  }, [envIsDirty]);

  useEffect(() => {
    return () => {
      onDirtyChangeRef.current?.(false);
    };
  }, []);

  const setEnvField = useCallback(
    <K extends keyof EnvFormDraft>(key: K, value: EnvFormDraft[K]) => {
      setEnvDraft((prev) => (prev ? { ...prev, [key]: value } : prev));
      setEnvError((prev) => {
        if (!prev || !prev.fieldErrors[key]) return prev;
        const nextFieldErrors = { ...prev.fieldErrors };
        delete nextFieldErrors[key];
        const remaining = Object.keys(nextFieldErrors);
        if (remaining.length === 0) return null;
        return { ...prev, fieldErrors: nextFieldErrors };
      });
    },
    [],
  );

  const handleChangeApiKey = useCallback((value: string) => {
    setApiKeyInput(value);
    setEnvError((prev) => {
      if (!prev || !prev.fieldErrors.OPENROUTER_API_KEY) return prev;
      const nextFieldErrors = { ...prev.fieldErrors };
      delete nextFieldErrors.OPENROUTER_API_KEY;
      if (Object.keys(nextFieldErrors).length === 0) return null;
      return { ...prev, fieldErrors: nextFieldErrors };
    });
  }, []);

  const handleDiscardEnv = useCallback(() => {
    if (!envBaseline) return;
    setEnvDraft(publicSettingsToDraft(envBaseline));
    setApiKeyInput("");
    setEnvError(null);
    pushNotification(
      {
        category: "system",
        kind: "info",
        title: "Alterações descartadas",
        body: "Os campos do .env voltaram aos últimos valores salvos.",
      },
      { durationMs: 3200, recordInHistory: false },
    );
  }, [envBaseline]);

  const handleSaveEnv = async (e: React.FormEvent) => {
    e.preventDefault();
    setEnvError(null);

    if (envInvalidNumbers.length > 0) {
      const fieldErrors: Partial<Record<EnvFieldKey, string>> = {};
      for (const field of envInvalidNumbers) {
        fieldErrors[field] = "Informe um número válido.";
      }
      const parsed: ParsedApiError = {
        message: "Corrija os campos numéricos inválidos antes de salvar.",
        issues: envInvalidNumbers.map(
          (field) => `${field}: informe um número válido`,
        ),
        fieldErrors,
      };
      setEnvError(parsed);
      setErrorScrollNonce((n) => n + 1);
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Erro de validação no .env",
          body: `${envInvalidNumbers.length} ${
            envInvalidNumbers.length === 1
              ? "campo numérico inválido"
              : "campos numéricos inválidos"
          }.`,
        },
        { durationMs: 5500, recordInHistory: false },
      );
      return;
    }

    if (envChangedKeys.length === 0) {
      return;
    }

    setEnvSaving(true);
    try {
      const updated = await api.patchSettings(envDiff);
      const count = envChangedKeys.length;
      setEnvBaseline(updated);
      setEnvDraft(publicSettingsToDraft(updated));
      setApiKeyInput("");
      onAgentModeChange?.(
        Boolean(updated.agent_mode || updated.LLM_PROVIDER === "agent"),
      );
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Configurações salvas no .env",
          body: `${count} ${
            count === 1 ? "campo atualizado" : "campos atualizados"
          } com sucesso.`,
        },
        { durationMs: 4500, recordInHistory: false },
      );
      if (accountsLoadedRef.current) {
        void refreshAccountsAndServices(undefined, false);
      }
    } catch (err) {
      const parsed = parseApiError(err);
      setEnvError(parsed);
      setErrorScrollNonce((n) => n + 1);
      const issueCount = Object.keys(parsed.fieldErrors).length || parsed.issues.length;
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Falha ao salvar configurações (.env)",
          body:
            issueCount > 0
              ? `${issueCount} ${
                  issueCount === 1
                    ? "erro de validação encontrado"
                    : "erros de validação encontrados"
                }.`
              : parsed.message,
        },
        { durationMs: 6500, recordInHistory: false },
      );
    } finally {
      setEnvSaving(false);
    }
  };

  // -------------------------------------------------------------------------
  // Render
  // -------------------------------------------------------------------------

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas text-ink-primary">
      {/* Typographic 4-Tab Underline Bar (TopBar already renders Configurações H1) */}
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
                data-testid="env-dirty-badge"
                className="inline-flex items-center gap-1 rounded-full bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] font-semibold text-accent"
                title="Alterações não salvas"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-accent" />
                <span className="tabular-nums-mono">{envDirtyKeys.length}</span>
                <span className="hidden sm:inline">Não salvo</span>
              </span>
            )}
          </button>
        </div>
      </div>

      {/* Tab Body (standardized max-w-6xl across all 4 tabs) */}
      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {activeTab === "appearance" && <AppearanceSettingsTab />}

        {activeTab === "notifications" && (
          <div className="mx-auto max-w-6xl [&>div]:max-w-none">
            <NotificationsSettingsTab />
          </div>
        )}

        {activeTab === "accounts" && (
          <AccountsStatusTab
            accounts={accounts}
            services={services}
            loading={statusLoading}
            error={statusError}
            lastCheckedAt={lastCheckedAt}
            launchingPortalId={launchingPortalId}
            switchingProvider={switchingProvider}
            onSwitchProvider={(prov) => void handleSwitchProvider(prov)}
            onRefresh={() => void refreshAccountsAndServices(undefined, true)}
            onDismissError={() => setStatusError(null)}
            onLaunchPortal={(id, label, url) =>
              void handleLaunchPortal(id, label, url)
            }
            onNavigateToProfile={onNavigateToProfile}
            onJumpToEnvField={handleJumpToEnvField}
          />
        )}

        {activeTab === "env" && (
          <EnvSettingsTab
            baseline={envBaseline}
            draft={envDraft}
            apiKeyInput={apiKeyInput}
            loading={envLoading}
            saving={envSaving}
            error={envError}
            errorScrollNonce={errorScrollNonce}
            changedKeys={envDirtyKeys}
            dirtySet={envDirtySet}
            isDirty={envIsDirty}
            focusTargetKey={focusTargetKey}
            focusNonce={focusNonce}
            onChangeField={setEnvField}
            onChangeApiKey={handleChangeApiKey}
            onReload={() => void loadEnvSettings(undefined, true)}
            onDiscard={handleDiscardEnv}
            onDismissError={() => setEnvError(null)}
            onSubmit={(e) => void handleSaveEnv(e)}
          />
        )}
      </div>
    </div>
  );
}
