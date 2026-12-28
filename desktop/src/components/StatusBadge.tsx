import type { JobStatus, SourcePlatform } from "../lib/types";

export interface JobStatusMeta {
  label: string;
  shortLabel: string;
  description: string;
  dotClass: string;
  badgeClass: string;
  barClass: string;
  tileHoverClass: string;
}

export const JOB_STATUS_META: Record<JobStatus, JobStatusMeta> = {
  NEW: {
    label: "Nova",
    shortLabel: "Nova",
    description: "Vaga ingerida aguardando coleta da descrição",
    dotClass: "bg-status-info",
    badgeClass: "bg-status-info/12 text-status-info-fg border-status-info/25",
    barClass: "bg-status-info",
    tileHoverClass: "hover:border-status-info/45",
  },
  EXPIRED: {
    label: "Expirada",
    shortLabel: "Expirada",
    description: "Vaga indisponível ou encerrada na plataforma",
    dotClass: "bg-ink-muted",
    badgeClass: "bg-surface-2 text-ink-secondary border-hairline",
    barClass: "bg-ink-muted",
    tileHoverClass: "hover:border-hairline-strong",
  },
  JD_FETCHED: {
    label: "JD Coletada",
    shortLabel: "JD Coletada",
    description: "Descrição completa coletada, pronta para triagem",
    dotClass: "bg-status-info",
    badgeClass: "bg-status-info/15 text-status-info-fg border-status-info/30",
    barClass: "bg-status-info",
    tileHoverClass: "hover:border-status-info/50",
  },
  TRIAGED_IN: {
    label: "Aprovada",
    shortLabel: "Aprovada",
    description: "Aprovada na triagem, aguardando geração de CV",
    dotClass: "bg-status-ok/85",
    badgeClass: "bg-status-ok/12 text-status-ok-fg border-status-ok/30",
    barClass: "bg-status-ok/85",
    tileHoverClass: "hover:border-status-ok/45",
  },
  TRIAGED_OUT: {
    label: "Descartada",
    shortLabel: "Descartada",
    description: "Rejeitada na triagem ou descartada manualmente",
    dotClass: "bg-ink-muted",
    badgeClass: "bg-surface-2 text-ink-secondary border-hairline",
    barClass: "bg-ink-muted",
    tileHoverClass: "hover:border-hairline-strong",
  },
  CV_READY: {
    label: "CV Pronto",
    shortLabel: "CV Pronto",
    description: "Currículo adaptado gerado e pronto para aplicação",
    dotClass: "bg-accent",
    badgeClass: "bg-accent-subtle text-accent border-accent/30",
    barClass: "bg-accent",
    tileHoverClass: "hover:border-accent/50",
  },
  HITL_PENDING: {
    label: "Revisão HITL",
    shortLabel: "HITL",
    description: "Aguardando intervenção humana para concluir",
    dotClass: "bg-status-warn",
    badgeClass: "bg-status-warn/14 text-status-warn-fg border-status-warn/35",
    barClass: "bg-status-warn",
    tileHoverClass: "hover:border-status-warn/50",
  },
  APPLIED: {
    label: "Aplicada",
    shortLabel: "Aplicada",
    description: "Candidatura enviada com sucesso",
    dotClass: "bg-status-ok",
    badgeClass: "bg-status-ok/14 text-status-ok-fg border-status-ok/35",
    barClass: "bg-status-ok",
    tileHoverClass: "hover:border-status-ok/50",
  },
  ERROR: {
    label: "Erro",
    shortLabel: "Erro",
    description: "Falha durante coleta, geração ou aplicação",
    dotClass: "bg-status-err",
    badgeClass: "bg-status-err/14 text-status-err-fg border-status-err/35",
    barClass: "bg-status-err",
    tileHoverClass: "hover:border-status-err/50",
  },
};

export const KNOWN_PLATFORM_LABELS: Record<string, string> = {
  linkedin: "LinkedIn",
  glassdoor: "Glassdoor",
  indeed: "Indeed",
  gupy: "Gupy",
  nerdin: "Nerdin",
  greenhouse: "Greenhouse",
  workable: "Workable",
  ashby: "Ashby",
  lever: "Lever",
  workday: "Workday",
  bamboohr: "BambooHR",
  smartrecruiters: "SmartRecruiters",
  recruitee: "Recruitee",
  breezy: "Breezy HR",
  geekhunter: "GeekHunter",
  inhire: "InHire",
  solides: "Sólides",
  catho: "Catho",
  infojobs: "InfoJobs",
  jobbol: "Jobbol",
  pandape: "Pandapé",
  workatastartup: "Work at a Startup",
  vagas: "Vagas.com",
  programathor: "ProgramaThor",
  trampos: "Trampos",
  coodesh: "Coodesh",
  revelo: "Revelo",
  remotar: "Remotar",
  kenoby: "Kenoby",
  compleo: "Compleo",
  abler: "Abler",
  quickin: "Quickin",
  empregos: "Empregos.com.br",
  bairesdev: "BairesDev",
  wellfound: "Wellfound",
  github: "GitHub",
  zendesk: "Zendesk",
  starred: "Starred",
  other: "Outro",
};

export const PLATFORM_LABELS = KNOWN_PLATFORM_LABELS;

export function getPlatformLabel(platform: SourcePlatform): string {
  const key = (platform ?? "").trim().toLowerCase();
  if (!key) return "Outro";
  if (KNOWN_PLATFORM_LABELS[key]) return KNOWN_PLATFORM_LABELS[key];
  return key
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

interface StatusBadgeProps {
  status: JobStatus;
  size?: "xs" | "sm" | "md";
  showDot?: boolean;
  className?: string;
}

const SIZE_CLASSES: Record<NonNullable<StatusBadgeProps["size"]>, string> = {
  xs: "px-1.5 py-0.5 text-[0.6875rem] gap-1",
  sm: "px-2 py-0.5 text-xs gap-1.5",
  md: "px-2.5 py-1 text-xs gap-1.5",
};

export function StatusBadge({
  status,
  size = "sm",
  showDot = true,
  className = "",
}: StatusBadgeProps) {
  const meta = JOB_STATUS_META[status];
  return (
    <span
      title={`${meta.label} (${status}) — ${meta.description}`}
      className={`inline-flex items-center rounded-[var(--radius-control)] border font-medium whitespace-nowrap leading-none ${SIZE_CLASSES[size]} ${meta.badgeClass} ${className}`}
    >
      {showDot && (
        <span
          className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`}
          aria-hidden="true"
        />
      )}
      <span>{meta.label}</span>
    </span>
  );
}

interface PlatformBadgeProps {
  platform: SourcePlatform;
  className?: string;
}

export function PlatformBadge({ platform, className = "" }: PlatformBadgeProps) {
  return (
    <span
      className={`inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-1.5 py-0.5 text-[0.6875rem] font-medium uppercase tracking-wider text-ink-secondary ${className}`}
    >
      {getPlatformLabel(platform)}
    </span>
  );
}
