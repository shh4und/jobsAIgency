import {
  AlertTriangle,
  FileText,
  Globe,
  Link2,
  Loader2,
  Play,
  Plus,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ApiError, api } from "../lib/api";
import type {
  CreateManualJobResponse,
  JobDetail,
  ManualAutoRunStep,
  ManualJobInitialStatus,
} from "../lib/types";
import { Select } from "./Select";
import { PlatformBadge, StatusBadge } from "./StatusBadge";

type ModalTab = "link" | "link_jd";

const CURATED_HOST_MAP: Array<[string, string]> = [
  ["pandape.infojobs.com.br", "pandape"],
  ["pandape.com", "pandape"],
  ["linkedin.com", "linkedin"],
  ["lnkd.in", "linkedin"],
  ["gupy.io", "gupy"],
  ["nerdin.com.br", "nerdin"],
  ["greenhouse.io", "greenhouse"],
  ["workable.com", "workable"],
  ["ashbyhq.com", "ashby"],
  ["lever.co", "lever"],
  ["myworkdayjobs.com", "workday"],
  ["workday.com", "workday"],
  ["bamboohr.com", "bamboohr"],
  ["smartrecruiters.com", "smartrecruiters"],
  ["recruitee.com", "recruitee"],
  ["breezy.hr", "breezy"],
  ["geekhunter.com.br", "geekhunter"],
  ["inhire.app", "inhire"],
  ["inhire.com.br", "inhire"],
  ["solides.jobs", "solides"],
  ["solides.com.br", "solides"],
  ["catho.com.br", "catho"],
  ["infojobs.com.br", "infojobs"],
  ["jobbol.com.br", "jobbol"],
  ["workatastartup.com", "workatastartup"],
  ["vagas.com.br", "vagas"],
  ["programathor.com.br", "programathor"],
  ["trampos.co", "trampos"],
  ["coodesh.com", "coodesh"],
  ["revelo.com.br", "revelo"],
  ["revelo.com", "revelo"],
  ["remotar.com.br", "remotar"],
  ["kenoby.com", "kenoby"],
  ["compleo.com.br", "compleo"],
  ["abler.com.br", "abler"],
  ["abler.in", "abler"],
  ["quickin.io", "quickin"],
  ["wellfound.com", "wellfound"],
];

const SECOND_LEVEL_TLDS = new Set([
  "com.br",
  "org.br",
  "net.br",
  "gov.br",
  "edu.br",
  "co.uk",
  "org.uk",
  "com.au",
  "com.mx",
  "com.ar",
]);

function hostMatches(host: string, domain: string): boolean {
  return host === domain || host.endsWith(`.${domain}`);
}

export function detectPlatformPreview(rawUrl: string): string | null {
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return null;
  }
  const host = parsed.hostname.toLowerCase();
  if (!host) return null;

  if (/(^|\.)glassdoor\.[a-z.]+$/.test(host)) return "glassdoor";
  if (/(^|\.)indeed\.[a-z.]+$/.test(host)) return "indeed";
  if (parsed.searchParams.has("gh_jid")) return "greenhouse";

  for (const [domain, slug] of CURATED_HOST_MAP) {
    if (hostMatches(host, domain)) return slug;
  }

  if (
    host === "localhost" ||
    /^\d{1,3}(\.\d{1,3}){3}$/.test(host) ||
    !host.includes(".")
  ) {
    return "other";
  }

  const parts = host.split(".").filter(Boolean);
  if (parts.length >= 3) {
    const lastTwo = `${parts[parts.length - 2]}.${parts[parts.length - 1]}`;
    if (SECOND_LEVEL_TLDS.has(lastTwo)) {
      return parts[parts.length - 3] || "other";
    }
  }
  return parts[parts.length - 2] || "other";
}

interface AutoRunOption {
  value: string;
  label: string;
  steps: ManualAutoRunStep[];
}

const LINK_AUTO_RUN_OPTIONS: AutoRunOption[] = [
  { value: "none", label: "Apenas salvar na fila (NEW)", steps: [] },
  { value: "fetch-jd", label: "Salvar e coletar JD (fetch-jd)", steps: ["fetch-jd"] },
  {
    value: "fetch-jd,triage",
    label: "Salvar, coletar JD e triar",
    steps: ["fetch-jd", "triage"],
  },
  {
    value: "fetch-jd,triage,build-cv",
    label: "Salvar, coletar JD, triar e gerar CV",
    steps: ["fetch-jd", "triage", "build-cv"],
  },
];

const JD_FETCHED_AUTO_RUN_OPTIONS: AutoRunOption[] = [
  { value: "none", label: "Apenas salvar (JD Coletada)", steps: [] },
  { value: "triage", label: "Salvar e triar (triage)", steps: ["triage"] },
  {
    value: "triage,build-cv",
    label: "Salvar, triar e gerar CV",
    steps: ["triage", "build-cv"],
  },
];

const TRIAGED_IN_AUTO_RUN_OPTIONS: AutoRunOption[] = [
  { value: "none", label: "Apenas salvar (Aprovada)", steps: [] },
  {
    value: "build-cv",
    label: "Salvar e gerar currículo (build-cv)",
    steps: ["build-cv"],
  },
];

export interface AddJobModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (response: CreateManualJobResponse) => void;
  onOpenExisting: (job: JobDetail) => void;
}

export function AddJobModal({
  open,
  onClose,
  onCreated,
  onOpenExisting,
}: AddJobModalProps) {
  const [tab, setTab] = useState<ModalTab>("link");
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [rawJd, setRawJd] = useState("");
  const [jdStatus, setJdStatus] = useState<"JD_FETCHED" | "TRIAGED_IN">(
    "JD_FETCHED",
  );
  const [resolveRedirects, setResolveRedirects] = useState(false);
  const [autoRunPreset, setAutoRunPreset] = useState("none");

  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [conflictJob, setConflictJob] = useState<JobDetail | null>(null);

  useEffect(() => {
    if (!open) return;
    setTab("link");
    setUrl("");
    setTitle("");
    setCompany("");
    setExpiresAt("");
    setRawJd("");
    setJdStatus("JD_FETCHED");
    setResolveRedirects(false);
    setAutoRunPreset("none");
    setSubmitting(false);
    setErrorMsg(null);
    setConflictJob(null);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !submitting) {
        onClose();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, onClose]);

  const autoRunOptions = useMemo(() => {
    if (tab === "link") return LINK_AUTO_RUN_OPTIONS;
    return jdStatus === "TRIAGED_IN"
      ? TRIAGED_IN_AUTO_RUN_OPTIONS
      : JD_FETCHED_AUTO_RUN_OPTIONS;
  }, [tab, jdStatus]);

  useEffect(() => {
    if (!autoRunOptions.some((opt) => opt.value === autoRunPreset)) {
      setAutoRunPreset("none");
    }
  }, [autoRunOptions, autoRunPreset]);

  const detectedPlatform = useMemo(() => detectPlatformPreview(url), [url]);

  if (!open) return null;

  const trimmedUrl = url.trim();
  const trimmedJd = rawJd.trim();
  const trimmedTitle = title.trim();
  const requiresTitle = tab === "link_jd" && jdStatus === "TRIAGED_IN";

  async function submitJob(overwriteExisting: boolean) {
    setErrorMsg(null);
    if (!overwriteExisting) {
      setConflictJob(null);
    }

    if (!trimmedUrl) {
      setErrorMsg("Informe a URL da vaga.");
      return;
    }
    if (tab === "link_jd" && !trimmedJd) {
      setErrorMsg("Cole a descrição completa da vaga.");
      return;
    }
    if (requiresTitle && !trimmedTitle) {
      setErrorMsg("Informe o título da vaga para cadastrar diretamente como Aprovada.");
      return;
    }

    const selectedAutoRun =
      autoRunOptions.find((opt) => opt.value === autoRunPreset)?.steps ?? [];
    const initialStatus: ManualJobInitialStatus =
      tab === "link" ? "NEW" : jdStatus;

    setSubmitting(true);
    try {
      const response = await api.createManualJob({
        url: trimmedUrl,
        raw_jd: tab === "link_jd" ? trimmedJd : undefined,
        title: trimmedTitle || undefined,
        company: company.trim() || undefined,
        initial_status: initialStatus,
        expires_at: expiresAt.trim() || undefined,
        resolve_redirects: tab === "link" ? resolveRedirects : false,
        overwrite_existing: overwriteExisting,
        auto_run_steps: selectedAutoRun.length > 0 ? selectedAutoRun : undefined,
      });
      onCreated(response);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const existing = err.body?.existing_job ?? null;
        if (existing) {
          setConflictJob(existing);
        }
        setErrorMsg(err.message);
      } else if (err instanceof ApiError) {
        setErrorMsg(err.message);
      } else {
        setErrorMsg("Não foi possível cadastrar a vaga.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="add-job-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-hairline px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Plus className="h-4 w-4 text-accent" />
            <h2
              id="add-job-modal-title"
              className="text-sm font-semibold text-ink-primary"
            >
              Adicionar vaga manualmente
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            aria-label="Fechar modal"
            className="rounded-[var(--radius-control)] p-1 text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode Tabs */}
        <div
          role="tablist"
          aria-label="Modo de cadastro manual"
          className="flex items-center gap-4 border-b border-hairline bg-surface-2/40 px-5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={tab === "link"}
            onClick={() => {
              setTab("link");
              setErrorMsg(null);
              setConflictJob(null);
            }}
            className={`inline-flex items-center gap-1.5 border-b-2 py-2.5 text-xs font-medium transition-colors ${
              tab === "link"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Link2 className="h-3.5 w-3.5" />
            <span>Por Link</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "link_jd"}
            onClick={() => {
              setTab("link_jd");
              setErrorMsg(null);
              setConflictJob(null);
            }}
            className={`inline-flex items-center gap-1.5 border-b-2 py-2.5 text-xs font-medium transition-colors ${
              tab === "link_jd"
                ? "border-accent text-ink-primary"
                : "border-transparent text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <FileText className="h-3.5 w-3.5" />
            <span>Link + Descrição</span>
          </button>
        </div>

        {/* Form Body */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submitJob(false);
          }}
          className="flex min-h-0 flex-1 flex-col overflow-y-auto px-5 py-4"
        >
          <div className="space-y-3.5">
            {/* URL field with instant platform detection */}
            <div>
              <div className="mb-1 flex items-center justify-between gap-2">
                <label
                  htmlFor="manual-job-url"
                  className="text-xs font-medium text-ink-secondary"
                >
                  URL da vaga <span className="text-status-err">*</span>
                </label>
                {detectedPlatform && (
                  <span className="inline-flex items-center gap-1.5 text-[0.6875rem] text-ink-muted">
                    <Globe className="h-3 w-3" />
                    <span>Plataforma detectada:</span>
                    <PlatformBadge platform={detectedPlatform} />
                  </span>
                )}
              </div>
              <input
                id="manual-job-url"
                type="url"
                value={url}
                onChange={(e) => {
                  setUrl(e.target.value);
                  setConflictJob(null);
                }}
                placeholder="https://www.linkedin.com/jobs/view/... ou link do ATS"
                required
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            {/* Optional metadata */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="manual-job-title"
                  className="mb-1 block text-xs font-medium text-ink-secondary"
                >
                  Título da vaga{" "}
                  {requiresTitle ? (
                    <span className="text-status-err">*</span>
                  ) : (
                    <span className="text-ink-muted">(opcional)</span>
                  )}
                </label>
                <input
                  id="manual-job-title"
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Ex.: Desenvolvedor Backend Python Pleno"
                  required={requiresTitle}
                  className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="manual-job-company"
                  className="mb-1 block text-xs font-medium text-ink-secondary"
                >
                  Empresa <span className="text-ink-muted">(opcional)</span>
                </label>
                <input
                  id="manual-job-company"
                  type="text"
                  value={company}
                  onChange={(e) => setCompany(e.target.value)}
                  placeholder="Ex.: Acme Corp"
                  className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            {/* Link + Description fields */}
            {tab === "link_jd" && (
              <>
                <div>
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <label
                      htmlFor="manual-job-jd"
                      className="text-xs font-medium text-ink-secondary"
                    >
                      Descrição da vaga (JD){" "}
                      <span className="text-status-err">*</span>
                    </label>
                    <span className="tabular-nums-mono text-[0.6875rem] text-ink-muted">
                      {trimmedJd.length.toLocaleString("pt-BR")} caracteres
                    </span>
                  </div>
                  <textarea
                    id="manual-job-jd"
                    rows={7}
                    value={rawJd}
                    onChange={(e) => setRawJd(e.target.value)}
                    placeholder="Cole aqui a descrição completa, requisitos, stack e benefícios da vaga..."
                    required
                    className="w-full resize-y rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2 text-xs leading-relaxed text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="manual-job-initial-status"
                      className="mb-1 block text-xs font-medium text-ink-secondary"
                    >
                      Status inicial
                    </label>
                    <Select
                      id="manual-job-initial-status"
                      value={jdStatus}
                      onChange={(e) =>
                        setJdStatus(
                          e.target.value as "JD_FETCHED" | "TRIAGED_IN",
                        )
                      }
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    >
                      <option value="JD_FETCHED">
                        JD Coletada (enviar para triagem)
                      </option>
                      <option value="TRIAGED_IN">
                        Aprovada direto (pular triagem)
                      </option>
                    </Select>
                  </div>

                  <div>
                    <label
                      htmlFor="manual-job-expires"
                      className="mb-1 block text-xs font-medium text-ink-secondary"
                    >
                      Prazo de candidatura{" "}
                      <span className="text-ink-muted">(opcional)</span>
                    </label>
                    <input
                      id="manual-job-expires"
                      type="date"
                      value={expiresAt}
                      onChange={(e) => setExpiresAt(e.target.value)}
                      className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                    />
                  </div>
                </div>
              </>
            )}

            {/* Link-only extra options */}
            {tab === "link" && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="flex cursor-pointer items-center gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 px-3 py-2 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={resolveRedirects}
                    onChange={(e) => setResolveRedirects(e.target.checked)}
                    className="h-3.5 w-3.5 accent-accent"
                  />
                  <span>Resolver redirecionamentos (links encurtados)</span>
                </label>

                <div>
                  <label
                    htmlFor="manual-job-expires-link"
                    className="mb-1 block text-xs font-medium text-ink-secondary"
                  >
                    Prazo de candidatura{" "}
                    <span className="text-ink-muted">(opcional)</span>
                  </label>
                  <input
                    id="manual-job-expires-link"
                    type="date"
                    value={expiresAt}
                    onChange={(e) => setExpiresAt(e.target.value)}
                    className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
                  />
                </div>
              </div>
            )}

            {/* Post-creation pipeline step */}
            <div className="rounded-[var(--radius-control)] border border-hairline bg-surface-2/40 p-3">
              <label
                htmlFor="manual-job-autorun"
                className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-ink-secondary"
              >
                <Play className="h-3.5 w-3.5 text-accent" />
                <span>Ação pós-cadastro</span>
              </label>
              <Select
                id="manual-job-autorun"
                value={autoRunPreset}
                onChange={(e) => setAutoRunPreset(e.target.value)}
                className="w-full rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary focus:border-accent focus:outline-none"
              >
                {autoRunOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            {/* 409 Conflict inline box */}
            {conflictJob && (
              <div className="rounded-[var(--radius-card)] border border-status-warn/40 bg-status-warn/10 p-3 text-xs">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
                  <div className="min-w-0 flex-1 space-y-2">
                    <p className="font-medium text-ink-primary">
                      {errorMsg ?? "Esta vaga já existe no banco."}
                    </p>
                    <div className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <StatusBadge status={conflictJob.status} size="xs" />
                        <PlatformBadge platform={conflictJob.source_platform} />
                      </div>
                      <p className="mt-1 truncate font-medium text-ink-primary">
                        {conflictJob.title || conflictJob.canonical_url}
                      </p>
                      {conflictJob.company && (
                        <p className="truncate text-[0.6875rem] text-ink-secondary">
                          {conflictJob.company}
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          onOpenExisting(conflictJob);
                          onClose();
                        }}
                        className="rounded-[var(--radius-control)] border border-hairline bg-surface-1 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:bg-surface-2"
                      >
                        Abrir vaga existente
                      </button>
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={() => void submitJob(true)}
                        className="rounded-[var(--radius-control)] border border-status-warn/50 bg-status-warn/20 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:bg-status-warn/30 disabled:opacity-50"
                      >
                        Sobrescrever com estes dados
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Generic validation/error banner */}
            {errorMsg && !conflictJob && (
              <div className="rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/10 px-3 py-2 text-xs text-status-err">
                {errorMsg}
              </div>
            )}
          </div>

          {/* Footer actions */}
          <div className="mt-5 flex items-center justify-end gap-2 border-t border-hairline pt-3.5">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary disabled:opacity-50"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-medium text-accent-contrast transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Plus className="h-3.5 w-3.5" />
              )}
              <span>
                {submitting ? "Salvando..." : "Salvar vaga"}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
