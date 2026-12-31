import {
  AlertCircle,
  ArrowRight,
  Chrome,
  ExternalLink,
  Globe,
  Mail,
  RefreshCw,
  Server,
  Sparkles,
  Terminal,
  UserCheck,
  X,
} from "lucide-react";
import { CopyableText } from "../CopyableText";
import {
  CLI_PROVIDER_BIN_KEY,
  STAGE_PROVIDER_LABEL,
  type EnvFieldKey,
  type ParsedApiError,
} from "./envSchema";
import type { AccountsStatus, ServicesHealth } from "@/lib/types";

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

export function StatusPill({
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

function EnvActionLink({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1 text-xs font-medium text-accent transition hover:underline"
    >
      <span>{label}</span>
      <ArrowRight className="h-3 w-3" />
    </button>
  );
}

export interface AccountsStatusTabProps {
  accounts: AccountsStatus | null;
  services: ServicesHealth | null;
  loading: boolean;
  error: ParsedApiError | null;
  lastCheckedAt: string | null;
  launchingPortalId: string | null;
  onRefresh: () => void;
  onDismissError: () => void;
  onLaunchPortal: (portalId: string, label: string, url: string) => void;
  onNavigateToProfile?: () => void;
  onJumpToEnvField: (fieldKey: EnvFieldKey) => void;
}

export function AccountsStatusTab({
  accounts,
  services,
  loading,
  error,
  lastCheckedAt,
  launchingPortalId,
  onRefresh,
  onDismissError,
  onLaunchPortal,
  onNavigateToProfile,
  onJumpToEnvField,
}: AccountsStatusTabProps) {
  const openrouter = accounts?.openrouter;
  const gmail = accounts?.gmail;
  const profile = accounts?.profile;
  const browser = accounts?.browser;
  const llmProviders = accounts?.llm_providers;

  const hasUnreadyStage = llmProviders
    ? Object.values(llmProviders.stages).some((route) => !route.ready)
    : false;
  const resumeEngine = services?.native_resume_engine;
  const resumeNeedsConfig = Boolean(
    resumeEngine && (!resumeEngine.healthy || resumeEngine.typst_available === false),
  );

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
            Status das Contas &amp; Integrações
          </h2>
          <p className="editorial-byline mt-0.5 text-xs">
            Diagnóstico de credenciais, perfil local, Chromium persistente e
            serviços auxiliares.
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
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            />
            <span>Verificar agora</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-[var(--radius-card)] border border-status-err/40 bg-status-err/10 p-3 text-xs text-status-err">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
              <div className="min-w-0">
                <p className="font-semibold text-ink-primary">
                  {error.message}
                </p>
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
            <button
              type="button"
              onClick={onDismissError}
              className="text-status-err hover:text-ink-primary"
              aria-label="Fechar alerta"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Anchored 2x2 Editorial Accounts Grid */}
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
            {openrouter ? (
              <StatusPill
                ok={openrouter.configured}
                okLabel="Chave ativa"
                failLabel={
                  llmProviders?.mode === "cli_only"
                    ? "Opcional (modo CLI)"
                    : "Sem API key"
                }
                warn={llmProviders?.mode === "cli_only"}
              />
            ) : (
              <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
            )}
          </div>

          {openrouter && (
            <div className="mt-2.5 space-y-2 border-t border-hairline pt-2.5 text-xs">
              <dl className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-ink-muted">Triagem</dt>
                  <dd className="tabular-nums-mono truncate text-ink-primary">
                    {openrouter.triage_model}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-ink-muted">Browser Agent</dt>
                  <dd className="tabular-nums-mono truncate text-ink-primary">
                    {openrouter.browser_model}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-ink-muted">TypeSafe Jev</dt>
                  <dd>
                    <StatusPill
                      ok={openrouter.jev_enabled}
                      okLabel="Habilitado"
                      failLabel="Desativado"
                      warn
                    />
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">Base URL</dt>
                  <dd className="min-w-0 max-w-[75%]">
                    <CopyableText value={openrouter.base_url} variant="inline" />
                  </dd>
                </div>
              </dl>

              {!openrouter.configured && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2">
                  <span className="text-[0.6875rem] text-ink-muted">
                    {llmProviders?.mode === "cli_only"
                      ? "Adicione uma chave se quiser usar OpenRouter em alguma etapa."
                      : "Informe sua chave para ativar chamadas via OpenRouter."}
                  </span>
                  <EnvActionLink
                    label="Configurar chave no .env"
                    onClick={() => onJumpToEnvField("OPENROUTER_API_KEY")}
                  />
                </div>
              )}
            </div>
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
            {gmail ? (
              <StatusPill
                ok={gmail.credentials_present && gmail.token_present}
                okLabel="Autenticado"
                failLabel={
                  gmail.credentials_present
                    ? "Sem token.json"
                    : "Sem credentials.json"
                }
                warn={gmail.credentials_present}
              />
            ) : (
              <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
            )}
          </div>

          {gmail && (
            <div className="mt-2.5 space-y-2 border-t border-hairline pt-2.5 text-xs">
              <dl className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">credentials.json</dt>
                  <dd className="flex min-w-0 items-center gap-1.5">
                    <CopyableText
                      value={gmail.credentials_path}
                      variant="inline"
                      className="max-w-[180px]"
                    />
                    <StatusPill
                      ok={gmail.credentials_present}
                      okLabel="Presente"
                      failLabel="Ausente"
                    />
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">token.json</dt>
                  <dd className="flex min-w-0 items-center gap-1.5">
                    <CopyableText
                      value={gmail.token_path}
                      variant="inline"
                      className="max-w-[180px]"
                    />
                    <StatusPill
                      ok={gmail.token_present}
                      okLabel="Presente"
                      failLabel="Ausente"
                      warn
                    />
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">Filtro de busca</dt>
                  <dd className="min-w-0 max-w-[75%]">
                    <CopyableText value={gmail.query} variant="inline" />
                  </dd>
                </div>
              </dl>

              {(!gmail.credentials_present || !gmail.token_present) && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2">
                  <span className="text-[0.6875rem] text-ink-muted">
                    {gmail.credentials_present
                      ? "Execute a etapa de ingestão para autenticar o OAuth2."
                      : "Adicione credentials.json na raiz e revise o filtro de e-mails."}
                  </span>
                  <EnvActionLink
                    label="Configurar Gmail no .env"
                    onClick={() => onJumpToEnvField("GMAIL_QUERY")}
                  />
                </div>
              )}
            </div>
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
            {profile ? (
              <StatusPill
                ok={profile.exists && profile.valid}
                okLabel="Válido"
                failLabel={profile.exists ? "Inválido" : "Não encontrado"}
              />
            ) : (
              <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
            )}
          </div>

          {profile && (
            <div className="mt-2.5 space-y-1.5 border-t border-hairline pt-2.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="shrink-0 text-ink-muted">Arquivo</span>
                <div className="min-w-0 max-w-[75%]">
                  <CopyableText value={profile.path} variant="inline" />
                </div>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-ink-muted">Existência / Validação</span>
                <span className="text-ink-primary">
                  {profile.exists ? "Existe" : "Ausente"} •{" "}
                  {profile.valid ? "Válido" : "Inválido"}
                </span>
              </div>
              {profile.error && (
                <div className="rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 p-2 font-mono text-xs break-words text-status-err">
                  {profile.error}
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
            {browser ? (
              <StatusPill
                ok={browser.executable_exists}
                okLabel="Binário OK"
                failLabel="Binário não encontrado"
              />
            ) : (
              <span className="h-5 w-20 animate-pulse rounded-full bg-surface-2" />
            )}
          </div>

          {browser && (
            <div className="mt-2.5 space-y-2 border-t border-hairline pt-2.5 text-xs">
              <dl className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">Diretório de perfil</dt>
                  <dd className="min-w-0 max-w-[72%]">
                    <CopyableText value={browser.user_data_dir} variant="inline" />
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="shrink-0 text-ink-muted">Executável</dt>
                  <dd className="min-w-0 max-w-[72%]">
                    {browser.executable_path ? (
                      <CopyableText
                        value={browser.executable_path}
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
                    {browser.cdp_url || "— (lançamento direto)"}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-ink-muted">Modo Headless</dt>
                  <dd>
                    <StatusPill
                      ok={!browser.headless}
                      okLabel="Visível (recomendado)"
                      failLabel="Headless ativo"
                      warn
                    />
                  </dd>
                </div>
              </dl>

              {(!browser.executable_exists ||
                !browser.user_data_exists ||
                browser.headless) && (
                <div className="flex flex-wrap items-center justify-end gap-3 border-t border-hairline pt-2">
                  {!browser.executable_exists && (
                    <EnvActionLink
                      label="Configurar executável no .env"
                      onClick={() => onJumpToEnvField("CHROMIUM_EXECUTABLE_PATH")}
                    />
                  )}
                  {browser.executable_exists && !browser.user_data_exists && (
                    <EnvActionLink
                      label="Configurar diretório no .env"
                      onClick={() => onJumpToEnvField("CHROMIUM_USER_DATA_DIR")}
                    />
                  )}
                  {browser.headless && (
                    <EnvActionLink
                      label="Ajustar headless no .env"
                      onClick={() => onJumpToEnvField("HEADLESS")}
                    />
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* CLI LLM Providers Status */}
      {llmProviders && (
        <div className="editorial-rule space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
                Provedores LLM via CLI Local
              </h3>
              <p className="text-xs text-ink-muted">
                Alternativa sem custo de API OpenRouter (<code>$0.00</code> em{" "}
                <code>llm_usage_events</code>) para todas as etapas do pipeline
                (texto → JSON e Apply no navegador).
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              {(llmProviders.installed_count === 0 || hasUnreadyStage) && (
                <EnvActionLink
                  label="Configurar provedores no .env"
                  onClick={() => onJumpToEnvField("LLM_PROVIDER")}
                />
              )}
              <StatusPill
                ok={llmProviders.installed_count > 0}
                okLabel={
                  llmProviders.mode === "cli_only"
                    ? "Modo 100% CLI ativo"
                    : llmProviders.mode === "hybrid"
                      ? "Modo Híbrido (API + CLI)"
                      : `${llmProviders.installed_count} CLI(s) detectado(s)`
                }
                failLabel="Nenhum CLI no PATH"
                warn
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            {Object.values(llmProviders.providers).map((prov) => {
              const binKey = CLI_PROVIDER_BIN_KEY[prov.provider];
              return (
                <div
                  key={prov.provider}
                  className="flex flex-col justify-between rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-3"
                >
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <Terminal className="h-3.5 w-3.5 shrink-0 text-accent" />
                        <span className="truncate text-xs font-semibold text-ink-primary">
                          {prov.label}
                        </span>
                      </div>
                      <StatusPill
                        ok={prov.available}
                        okLabel="Instalado"
                        failLabel="Ausente"
                        warn
                      />
                    </div>
                    <div className="mt-2 space-y-1 border-t border-hairline pt-2 text-[0.6875rem] text-ink-muted">
                      <div className="truncate font-mono">
                        {prov.binary_path ?? `${prov.cli_name} não encontrado`}
                      </div>
                      <div>
                        Modelo:{" "}
                        <span className="font-mono text-ink-secondary">
                          {prov.configured_model || "padrão do CLI"}
                        </span>
                      </div>
                    </div>
                  </div>

                  {!prov.available && binKey && (
                    <div className="mt-2 border-t border-hairline pt-2">
                      <EnvActionLink
                        label="Definir binário no .env"
                        onClick={() => onJumpToEnvField(binKey)}
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-ink-primary">
                Roteamento ativo por etapa (padrão global:{" "}
                <code>{llmProviders.global_provider}</code>)
              </span>
              <span className="tabular-nums-mono text-ink-muted">
                Concorrência CLI triagem: {llmProviders.cli_triage_concurrency}
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(llmProviders.stages).map(([stageId, route]) => (
                <span
                  key={stageId}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[0.6875rem] ${
                    route.ready
                      ? "border-hairline bg-canvas text-ink-secondary"
                      : "border-status-warn/40 bg-status-warn/10 text-status-warn"
                  }`}
                >
                  <span className="font-medium text-ink-primary">
                    {STAGE_PROVIDER_LABEL[stageId] ?? stageId}:
                  </span>
                  <span className="font-mono">{route.provider}</span>
                </span>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Native Resume Engine Status */}
      <div className="editorial-rule space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
            Motor Nativo de Currículos
          </h3>
          <span className="text-xs text-ink-muted">
            Embutido no backend (sem processos externos)
          </span>
        </div>
        <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Server className="h-4 w-4 text-accent" />
              <span className="text-xs font-semibold text-ink-primary">
                Tailoring OpenRouter Direto + PDF{" "}
                {resumeEngine?.typst_available
                  ? "Typst Rust (instantâneo)"
                  : "Playwright"}{" "}
                (swiss-single)
              </span>
            </div>
            <div className="flex items-center gap-3">
              {resumeNeedsConfig && (
                <EnvActionLink
                  label="Configurar motor PDF no .env"
                  onClick={() => onJumpToEnvField("PDF_ENGINE")}
                />
              )}
              <StatusPill
                ok={resumeEngine?.healthy ?? true}
                okLabel="Ativo in-process"
                failLabel="Indisponível"
              />
            </div>
          </div>
          <dl className="mt-3 grid grid-cols-1 gap-2 border-t border-hairline pt-3 text-xs sm:grid-cols-3">
            <div>
              <dt className="text-ink-muted">Master CVs em jobs.db</dt>
              <dd className="tabular-nums-mono mt-0.5 text-ink-primary">
                {resumeEngine?.master_slots?.length
                  ? resumeEngine.master_slots
                      .map((s) => s.toUpperCase())
                      .join(", ")
                  : "Nenhum importado"}
              </dd>
            </div>
            <div>
              <dt className="text-ink-muted">CVs adaptados salvos</dt>
              <dd className="tabular-nums-mono mt-0.5 text-ink-primary">
                {resumeEngine?.tailored_count ?? 0}
              </dd>
            </div>
            <div>
              <dt className="text-ink-muted">Renderizador PDF</dt>
              <dd className="font-mono mt-0.5 text-ink-secondary">
                {resumeEngine?.renderer ?? "playwright_swiss_single"}
              </dd>
            </div>
          </dl>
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
              Abra o navegador com o perfil persistente para autenticar-se uma
              única vez nos portais de vagas (cookies e sessões ficam salvos no{" "}
              <code>user_data_dir</code>).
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
                  onLaunchPortal(portal.id, portal.label, portal.url)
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
      </div>
    </div>
  );
}
