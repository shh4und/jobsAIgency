import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Chrome,
  Cpu,
  Eye,
  EyeOff,
  FileText,
  KeyRound,
  Mail,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  SlidersHorizontal,
  Terminal,
  X,
} from "lucide-react";
import { Select } from "../Select";
import { StatusPill } from "./AccountsStatusTab";
import { SettingsSwitch } from "./SettingsSwitch";
import {
  ENV_FIELDS,
  ENV_FIELD_BY_KEY,
  ENV_SECTIONS,
  fieldMatchesQuery,
  getDefaultOpenSections,
  normalizeSearchText,
  type EnvFieldKey,
  type EnvFieldMeta,
  type EnvFormDraft,
  type EnvSectionId,
  type ParsedApiError,
} from "./envSchema";
import type { PublicSettings } from "@/lib/types";

const SECTION_ICON: Record<EnvSectionId, typeof Cpu> = {
  llm_providers: Cpu,
  triage_limits: SlidersHorizontal,
  cli_binaries: Terminal,
  browser_apply: Chrome,
  gmail_ingestion: Mail,
  resume_system: FileText,
};

export interface EnvSettingsTabProps {
  baseline: PublicSettings | null;
  draft: EnvFormDraft | null;
  apiKeyInput: string;
  loading: boolean;
  saving: boolean;
  error: ParsedApiError | null;
  errorScrollNonce: number;
  changedKeys: EnvFieldKey[];
  dirtySet: Set<string>;
  isDirty: boolean;
  focusTargetKey: EnvFieldKey | null;
  focusNonce: number;
  onChangeField: <K extends keyof EnvFormDraft>(
    key: K,
    value: EnvFormDraft[K],
  ) => void;
  onChangeApiKey: (value: string) => void;
  onReload: () => void;
  onDiscard: () => void;
  onDismissError: () => void;
  onSubmit: (e: React.FormEvent) => void;
}

export function EnvSettingsTab({
  baseline,
  draft,
  apiKeyInput,
  loading,
  saving,
  error,
  errorScrollNonce,
  changedKeys,
  dirtySet,
  isDirty,
  focusTargetKey,
  focusNonce,
  onChangeField,
  onChangeApiKey,
  onReload,
  onDiscard,
  onDismissError,
  onSubmit,
}: EnvSettingsTabProps) {
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [openSections, setOpenSections] = useState<
    Record<EnvSectionId, boolean>
  >(() => getDefaultOpenSections());
  const [showApiKey, setShowApiKey] = useState<boolean>(false);
  const [highlightedKey, setHighlightedKey] = useState<EnvFieldKey | null>(
    null,
  );
  const [confirmReloadOpen, setConfirmReloadOpen] = useState<boolean>(false);
  const [confirmDiscardOpen, setConfirmDiscardOpen] = useState<boolean>(false);

  const errorBannerRef = useRef<HTMLDivElement | null>(null);
  const highlightTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!isDirty) {
      setConfirmReloadOpen(false);
      setConfirmDiscardOpen(false);
    }
  }, [isDirty]);

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current !== null) {
        clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  const normalizedQuery = useMemo(
    () => normalizeSearchText(searchQuery),
    [searchQuery],
  );
  const isSearching = normalizedQuery.length > 0;

  const groupedSections = useMemo(() => {
    return ENV_SECTIONS.map((section) => {
      const allFields = ENV_FIELDS.filter((f) => f.section === section.id);
      const visibleFields = isSearching
        ? allFields.filter((f) =>
            fieldMatchesQuery(f, section, normalizedQuery),
          )
        : allFields;
      const dirtyCount = allFields.reduce(
        (acc, f) => acc + (dirtySet.has(f.key) ? 1 : 0),
        0,
      );
      const errorCount = error
        ? allFields.reduce(
            (acc, f) => acc + (error.fieldErrors[f.key] ? 1 : 0),
            0,
          )
        : 0;
      return {
        section,
        allFields,
        visibleFields,
        dirtyCount,
        errorCount,
      };
    });
  }, [dirtySet, error, isSearching, normalizedQuery]);

  const visibleSections = useMemo(
    () =>
      isSearching
        ? groupedSections.filter((g) => g.visibleFields.length > 0)
        : groupedSections,
    [groupedSections, isSearching],
  );

  const totalMatches = useMemo(
    () =>
      visibleSections.reduce((acc, g) => acc + g.visibleFields.length, 0),
    [visibleSections],
  );

  const allExpanded = useMemo(
    () => ENV_SECTIONS.every((s) => openSections[s.id]),
    [openSections],
  );

  const allCollapsed = useMemo(
    () => ENV_SECTIONS.every((s) => !openSections[s.id]),
    [openSections],
  );

  const scrollAndHighlightField = useCallback((fieldKey: EnvFieldKey) => {
    const meta = ENV_FIELD_BY_KEY[fieldKey];
    if (!meta) return;

    setSearchQuery("");
    setOpenSections((prev) => ({
      ...prev,
      [meta.section]: true,
    }));
    setHighlightedKey(fieldKey);
    if (highlightTimerRef.current !== null) {
      clearTimeout(highlightTimerRef.current);
    }
    highlightTimerRef.current = setTimeout(() => {
      setHighlightedKey((current) => (current === fieldKey ? null : current));
    }, 2600);

    const runScroll = () => {
      const container = document.getElementById(`env-field-${fieldKey}`);
      if (container && typeof container.scrollIntoView === "function") {
        container.scrollIntoView({ behavior: "smooth", block: "center" });
      }
      const input = document.getElementById(`env-input-${fieldKey}`);
      if (input && typeof (input as HTMLElement).focus === "function") {
        (input as HTMLElement).focus();
      }
    };

    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => {
        runScroll();
      });
    } else {
      runScroll();
    }
  }, []);

  // Jump/focus triggered from Accounts & Services CTA
  useEffect(() => {
    if (!focusTargetKey || focusNonce === 0 || !draft) return;
    scrollAndHighlightField(focusTargetKey);
  }, [focusTargetKey, focusNonce, draft, scrollAndHighlightField]);

  const errorFieldKeys = useMemo(
    () => (error ? (Object.keys(error.fieldErrors) as EnvFieldKey[]) : []),
    [error],
  );

  // Auto-expand errored sections & scroll to first errored field on 422 / validation error
  useEffect(() => {
    if (!error || errorScrollNonce === 0) return;

    if (errorFieldKeys.length > 0) {
      setSearchQuery("");
      setOpenSections((prev) => {
        const next = { ...prev };
        for (const key of errorFieldKeys) {
          const meta = ENV_FIELD_BY_KEY[key];
          if (meta) next[meta.section] = true;
        }
        return next;
      });
      const firstKey = errorFieldKeys[0];
      const runScroll = () => {
        const container = document.getElementById(`env-field-${firstKey}`);
        if (container && typeof container.scrollIntoView === "function") {
          container.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        const input = document.getElementById(`env-input-${firstKey}`);
        if (input && typeof (input as HTMLElement).focus === "function") {
          (input as HTMLElement).focus();
        }
      };
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(runScroll);
      } else {
        runScroll();
      }
      return;
    }

    if (
      errorBannerRef.current &&
      typeof errorBannerRef.current.scrollIntoView === "function"
    ) {
      errorBannerRef.current.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
    }
  }, [error, errorFieldKeys, errorScrollNonce]);

  const toggleSection = (id: EnvSectionId) => {
    setOpenSections((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const expandAll = () => {
    const next = {} as Record<EnvSectionId, boolean>;
    for (const s of ENV_SECTIONS) next[s.id] = true;
    setOpenSections(next);
  };

  const collapseAll = () => {
    const next = {} as Record<EnvSectionId, boolean>;
    for (const s of ENV_SECTIONS) next[s.id] = false;
    setOpenSections(next);
  };

  const inputBaseClass = (dirty?: boolean, hasError?: boolean) =>
    `w-full rounded-[var(--radius-control)] border px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted transition focus:border-accent focus:outline-none ${
      hasError
        ? "border-status-err bg-status-err/10 focus:border-status-err"
        : dirty
          ? "border-accent/60 bg-accent-subtle"
          : "border-hairline bg-canvas"
    }`;

  const renderField = (field: EnvFieldMeta) => {
    if (!draft || !baseline) return null;

    const isFieldDirty = dirtySet.has(field.key);
    const fieldError = error?.fieldErrors[field.key];
    const isHighlighted = highlightedKey === field.key;
    const inputId = `env-input-${field.key}`;
    const wrapperClass = `${field.colSpan2 ? "md:col-span-2" : ""} rounded-[var(--radius-control)] transition ${
      isHighlighted ? "p-2 -m-2 bg-accent-subtle ring-2 ring-accent/60" : ""
    }`;

    if (field.type === "toggle") {
      const boolKey = field.key as keyof EnvFormDraft;
      return (
        <div
          key={field.key}
          id={`env-field-${field.key}`}
          data-env-key={field.key}
          className={field.colSpan2 ? "md:col-span-2" : ""}
        >
          <SettingsSwitch
            id={inputId}
            checked={Boolean(draft[boolKey])}
            onChange={(next) =>
              onChangeField(boolKey, next as EnvFormDraft[typeof boolKey])
            }
            label={field.label}
            envVar={field.key}
            description={field.description}
            dirty={isFieldDirty}
            highlighted={isHighlighted}
            error={fieldError}
          />
        </div>
      );
    }

    if (field.type === "secret") {
      return (
        <div
          key={field.key}
          id={`env-field-${field.key}`}
          data-env-key={field.key}
          className={wrapperClass}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label
              htmlFor={inputId}
              className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs font-medium text-ink-primary"
            >
              <span className="inline-flex items-center gap-1.5">
                <KeyRound className="h-3.5 w-3.5 text-status-warn" />
                <span>{field.label}</span>
              </span>
              <span className="font-mono text-[0.6875rem] font-normal text-ink-muted">
                {field.key}
              </span>
              {isFieldDirty && (
                <span className="rounded-[var(--radius-control)] bg-accent-subtle px-1.5 py-0.5 text-[0.6875rem] text-accent">
                  Nova chave será salva
                </span>
              )}
            </label>
            <StatusPill
              ok={baseline.has_openrouter_key}
              okLabel={baseline.openrouter_api_key_masked || "Configurada"}
              failLabel="Não configurada"
            />
          </div>
          <div className="relative mt-1.5">
            <input
              id={inputId}
              type={showApiKey ? "text" : "password"}
              value={apiKeyInput}
              onChange={(e) => onChangeApiKey(e.target.value)}
              autoComplete="new-password"
              aria-invalid={Boolean(fieldError)}
              placeholder={
                baseline.has_openrouter_key
                  ? `${baseline.openrouter_api_key_masked || "••••••••"} (deixe vazio para manter a atual)`
                  : field.placeholder
              }
              className={`pr-9 font-mono ${inputBaseClass(isFieldDirty, Boolean(fieldError))}`}
            />
            <button
              type="button"
              onClick={() => setShowApiKey((v) => !v)}
              className="absolute top-1/2 right-2.5 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
              aria-label={showApiKey ? "Ocultar chave" : "Mostrar chave"}
            >
              {showApiKey ? (
                <EyeOff className="h-3.5 w-3.5" />
              ) : (
                <Eye className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
          <p className="mt-1 text-[0.6875rem] text-ink-muted">{field.description}</p>
          {fieldError && (
            <p className="mt-1 text-[0.6875rem] font-medium text-status-err">
              {fieldError}
            </p>
          )}
        </div>
      );
    }

    const draftKey = field.key as keyof EnvFormDraft;
    const rawValue = String(draft[draftKey] ?? "");

    return (
      <div
        key={field.key}
        id={`env-field-${field.key}`}
        data-env-key={field.key}
        className={wrapperClass}
      >
        <label
          htmlFor={inputId}
          className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 text-xs font-medium text-ink-primary"
        >
          <span className="inline-flex items-center gap-1.5">
            <span>{field.label}</span>
            {isFieldDirty && (
              <span
                className="h-1.5 w-1.5 rounded-full bg-accent"
                title="Alterado"
              />
            )}
          </span>
          <span className="font-mono text-[0.6875rem] font-normal text-ink-muted">
            {field.key}
          </span>
        </label>

        {field.type === "select" ? (
          <Select
            id={inputId}
            value={rawValue}
            aria-invalid={Boolean(fieldError)}
            onChange={(e) =>
              onChangeField(
                draftKey,
                e.target.value as EnvFormDraft[typeof draftKey],
              )
            }
            className={`mt-1.5 ${inputBaseClass(isFieldDirty, Boolean(fieldError))}`}
          >
            {(field.options ?? []).map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>
        ) : field.type === "number" ? (
          <input
            id={inputId}
            type="number"
            min={field.min}
            max={field.max}
            step={field.step}
            value={rawValue}
            aria-invalid={Boolean(fieldError)}
            onChange={(e) =>
              onChangeField(
                draftKey,
                e.target.value as EnvFormDraft[typeof draftKey],
              )
            }
            className={`mt-1.5 tabular-nums-mono ${inputBaseClass(isFieldDirty, Boolean(fieldError))}`}
          />
        ) : (
          <input
            id={inputId}
            type="text"
            value={rawValue}
            placeholder={field.placeholder}
            aria-invalid={Boolean(fieldError)}
            onChange={(e) =>
              onChangeField(
                draftKey,
                e.target.value as EnvFormDraft[typeof draftKey],
              )
            }
            className={`mt-1.5 ${field.monoInput ? "font-mono" : ""} ${inputBaseClass(isFieldDirty, Boolean(fieldError))}`}
          />
        )}

        <p className="mt-1 text-[0.6875rem] text-ink-muted">{field.description}</p>
        {fieldError && (
          <p className="mt-1 text-[0.6875rem] font-medium text-status-err">
            {fieldError}
          </p>
        )}
      </div>
    );
  };

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      className="mx-auto max-w-6xl space-y-5 pb-6"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
            Configurações de Ambiente (.env)
          </h2>
          <p className="editorial-byline mt-0.5 text-xs">
            Gerencie provedores de IA, limites do pipeline, navegador, e-mail e
            geração de PDF. Apenas os campos alterados são validados e salvos.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {confirmReloadOpen ? (
            <div
              role="alertdialog"
              aria-label="Confirmar recarga do .env"
              className="flex flex-wrap items-center gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/12 px-2.5 py-1.5 text-xs"
            >
              <span className="text-ink-primary">
                Descartar {changedKeys.length}{" "}
                {changedKeys.length === 1 ? "alteração" : "alterações"} e
                recarregar?
              </span>
              <button
                type="button"
                onClick={() => {
                  setConfirmReloadOpen(false);
                  onReload();
                }}
                className="rounded-[var(--radius-control)] bg-status-warn px-2 py-0.5 text-[0.6875rem] font-semibold text-canvas transition hover:opacity-90"
              >
                Confirmar recarga
              </button>
              <button
                type="button"
                onClick={() => setConfirmReloadOpen(false)}
                className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:text-ink-primary"
              >
                Cancelar
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                if (isDirty) {
                  setConfirmReloadOpen(true);
                } else {
                  onReload();
                }
              }}
              disabled={loading || saving}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              />
              <span>Recarregar</span>
            </button>
          )}
        </div>
      </div>

      {/* Quick Search & Expand/Collapse Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-3">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            aria-label="Buscar configuração no .env"
            placeholder="Buscar por nome em português, descrição ou variável ENV_VAR..."
            className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas py-1.5 pr-8 pl-8 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
          />
          {isSearching && (
            <button
              type="button"
              onClick={() => setSearchQuery("")}
              aria-label="Limpar busca"
              className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-ink-muted hover:text-ink-primary"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isSearching && (
            <span className="tabular-nums-mono text-xs text-ink-muted">
              {totalMatches}{" "}
              {totalMatches === 1 ? "campo encontrado" : "campos encontrados"}
            </span>
          )}
          <button
            type="button"
            onClick={expandAll}
            disabled={isSearching || allExpanded}
            className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:text-ink-primary disabled:opacity-40"
          >
            Expandir tudo
          </button>
          <button
            type="button"
            onClick={collapseAll}
            disabled={isSearching || allCollapsed}
            className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-hairline-strong hover:text-ink-primary disabled:opacity-40"
          >
            Recolher tudo
          </button>
        </div>
      </div>

      {/* Generic Error Banner (only when there are non-field errors or failed initial load) */}
      {error && errorFieldKeys.length === 0 && (
        <div
          ref={errorBannerRef}
          role="alert"
          className="rounded-[var(--radius-card)] border border-status-err/40 bg-status-err/10 p-3 text-xs text-status-err"
        >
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

      {/* Body */}
      {loading && !draft ? (
        <div className="space-y-4">
          {Array.from({ length: 3 }).map((_, idx) => (
            <div
              key={idx}
              className="h-44 animate-pulse rounded-[var(--radius-card)] border border-hairline bg-surface-1"
            />
          ))}
        </div>
      ) : (
        draft &&
        baseline && (
          <>
            {isSearching && visibleSections.length === 0 ? (
              <div className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-8 text-center">
                <p className="text-sm font-semibold text-ink-primary">
                  Nenhuma configuração encontrada para &ldquo;{searchQuery.trim()}
                  &rdquo;
                </p>
                <p className="mt-1 text-xs text-ink-muted">
                  Tente buscar por outro termo em português ou pelo nome exato
                  da variável (ex.: <code>TRIAGE_MODEL</code>,{" "}
                  <code>GMAIL_QUERY</code>, <code>AGY_CLI_BIN</code>).
                </p>
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="mt-3 inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3"
                >
                  <X className="h-3.5 w-3.5" />
                  <span>Limpar busca</span>
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                {visibleSections.map(
                  ({
                    section,
                    allFields,
                    visibleFields,
                    dirtyCount,
                    errorCount,
                  }) => {
                    const isOpen = isSearching || openSections[section.id];
                    const Icon = SECTION_ICON[section.id];

                    return (
                      <section
                        key={section.id}
                        data-section-id={section.id}
                        className="rounded-[var(--radius-card)] border border-hairline bg-surface-1"
                      >
                        <button
                          type="button"
                          aria-expanded={isOpen}
                          aria-controls={`env-section-body-${section.id}`}
                          onClick={() => toggleSection(section.id)}
                          className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-surface-2/60"
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            {isOpen ? (
                              <ChevronDown className="h-4 w-4 shrink-0 text-ink-muted" />
                            ) : (
                              <ChevronRight className="h-4 w-4 shrink-0 text-ink-muted" />
                            )}
                            <Icon className="h-4 w-4 shrink-0 text-accent" />
                            <div className="min-w-0">
                              <div className="text-xs font-semibold uppercase tracking-wider text-ink-primary">
                                {section.title}
                              </div>
                              <p className="truncate text-[0.6875rem] text-ink-muted">
                                {section.subtitle}
                              </p>
                            </div>
                          </div>

                          <div className="flex shrink-0 items-center gap-2">
                            {errorCount > 0 && (
                              <span className="tabular-nums-mono rounded-full border border-status-err/40 bg-status-err/15 px-2 py-0.5 text-[0.6875rem] font-semibold text-status-err">
                                {errorCount}{" "}
                                {errorCount === 1 ? "erro" : "erros"}
                              </span>
                            )}
                            {dirtyCount > 0 && (
                              <span className="tabular-nums-mono rounded-full bg-accent-subtle px-2 py-0.5 text-[0.6875rem] font-semibold text-accent">
                                {dirtyCount}{" "}
                                {dirtyCount === 1 ? "alterado" : "alterados"}
                              </span>
                            )}
                            <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-canvas px-1.5 py-0.5 text-[0.6875rem] text-ink-muted">
                              {isSearching
                                ? `${visibleFields.length}/${allFields.length}`
                                : `${allFields.length} ${
                                    allFields.length === 1 ? "campo" : "campos"
                                  }`}
                            </span>
                          </div>
                        </button>

                        {isOpen && (
                          <div
                            id={`env-section-body-${section.id}`}
                            className="grid grid-cols-1 gap-4 border-t border-hairline p-4 md:grid-cols-2"
                          >
                            {visibleFields.map((field) => renderField(field))}
                          </div>
                        )}
                      </section>
                    );
                  },
                )}
              </div>
            )}

            {/* Sticky Footer with Validation Summary & Discard Guard */}
            <div className="sticky bottom-0 z-10 space-y-2.5 rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 px-4 py-3 shadow-lg">
              {error && (
                <div
                  role="alert"
                  data-testid="env-sticky-error-summary"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/12 px-3 py-2 text-xs"
                >
                  <div className="flex min-w-0 items-center gap-2 text-status-err">
                    <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                    <span className="font-semibold text-ink-primary">
                      {errorFieldKeys.length > 0
                        ? `${errorFieldKeys.length} ${
                            errorFieldKeys.length === 1
                              ? "campo com erro de validação"
                              : "campos com erros de validação"
                          }`
                        : error.message}
                    </span>
                    {error.issues.length > 0 && (
                      <span className="hidden truncate font-mono text-[0.6875rem] text-status-err sm:inline">
                        — {error.issues[0]}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    {errorFieldKeys.length > 0 && (
                      <button
                        type="button"
                        onClick={() => scrollAndHighlightField(errorFieldKeys[0])}
                        className="rounded-[var(--radius-control)] border border-status-err/40 bg-surface-1 px-2 py-0.5 text-[0.6875rem] font-medium text-status-err transition hover:bg-status-err/15"
                      >
                        Ir para o erro
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={onDismissError}
                      aria-label="Fechar resumo de erro"
                      className="text-status-err hover:text-ink-primary"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="text-xs text-ink-secondary">
                  {isDirty ? (
                    <span>
                      <strong className="text-accent">
                        {changedKeys.length}
                      </strong>{" "}
                      {changedKeys.length === 1
                        ? "alteração pendente"
                        : "alterações pendentes"}{" "}
                      <span className="hidden font-mono text-[0.6875rem] text-ink-muted sm:inline">
                        ({changedKeys.join(", ")})
                      </span>
                    </span>
                  ) : (
                    <span>Nenhuma alteração pendente no .env.</span>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {confirmDiscardOpen ? (
                    <div
                      role="alertdialog"
                      aria-label="Confirmar descarte das alterações do .env"
                      className="flex items-center gap-2 rounded-[var(--radius-control)] border border-status-warn/45 bg-status-warn/12 px-2.5 py-1 text-xs"
                    >
                      <span className="text-ink-primary">
                        Descartar alterações?
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setConfirmDiscardOpen(false);
                          onDiscard();
                        }}
                        className="rounded-[var(--radius-control)] bg-status-warn px-2 py-0.5 text-[0.6875rem] font-semibold text-canvas hover:opacity-90"
                      >
                        Confirmar descarte
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDiscardOpen(false)}
                        className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2 py-0.5 text-[0.6875rem] text-ink-secondary hover:text-ink-primary"
                      >
                        Cancelar
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDiscardOpen(true)}
                      disabled={!isDirty || saving}
                      className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>Descartar</span>
                    </button>
                  )}

                  <button
                    type="submit"
                    disabled={!isDirty || saving}
                    className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-ink-primary px-3.5 py-1.5 text-xs font-semibold text-canvas transition hover:bg-ink-primary/90 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {saving ? (
                      <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    <span>{saving ? "Salvando..." : "Salvar no .env"}</span>
                  </button>
                </div>
              </div>
            </div>
          </>
        )
      )}
    </form>
  );
}
