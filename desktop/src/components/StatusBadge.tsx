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
    dotClass: "bg-sky-400",
    badgeClass: "bg-sky-500/12 text-sky-300 border-sky-500/25",
    barClass: "bg-sky-400",
    tileHoverClass: "hover:border-sky-500/40",
  },
  EXPIRED: {
    label: "Expirada",
    shortLabel: "Expirada",
    description: "Vaga indisponível ou encerrada na plataforma",
    dotClass: "bg-slate-500",
    badgeClass: "bg-slate-500/12 text-slate-400 border-slate-500/25",
    barClass: "bg-slate-500",
    tileHoverClass: "hover:border-slate-500/40",
  },
  JD_FETCHED: {
    label: "JD Coletada",
    shortLabel: "JD Coletada",
    description: "Descrição completa coletada, pronta para triagem",
    dotClass: "bg-blue-400",
    badgeClass: "bg-blue-500/12 text-blue-300 border-blue-500/25",
    barClass: "bg-blue-400",
    tileHoverClass: "hover:border-blue-500/40",
  },
  TRIAGED_IN: {
    label: "Aprovada",
    shortLabel: "Aprovada",
    description: "Aprovada na triagem, aguardando geração de CV",
    dotClass: "bg-cyan-400",
    badgeClass: "bg-cyan-500/12 text-cyan-300 border-cyan-500/25",
    barClass: "bg-cyan-400",
    tileHoverClass: "hover:border-cyan-500/40",
  },
  TRIAGED_OUT: {
    label: "Descartada",
    shortLabel: "Descartada",
    description: "Rejeitada na triagem ou descartada manualmente",
    dotClass: "bg-zinc-500",
    badgeClass: "bg-zinc-500/12 text-zinc-400 border-zinc-500/25",
    barClass: "bg-zinc-500",
    tileHoverClass: "hover:border-zinc-500/40",
  },
  CV_READY: {
    label: "CV Pronto",
    shortLabel: "CV Pronto",
    description: "Currículo adaptado gerado e pronto para aplicação",
    dotClass: "bg-violet-400",
    badgeClass: "bg-violet-500/12 text-violet-300 border-violet-500/25",
    barClass: "bg-violet-400",
    tileHoverClass: "hover:border-violet-500/40",
  },
  HITL_PENDING: {
    label: "Revisão HITL",
    shortLabel: "HITL",
    description: "Aguardando intervenção humana para concluir",
    dotClass: "bg-amber-400",
    badgeClass: "bg-amber-500/15 text-amber-300 border-amber-500/35",
    barClass: "bg-amber-400",
    tileHoverClass: "hover:border-amber-500/50",
  },
  APPLIED: {
    label: "Aplicada",
    shortLabel: "Aplicada",
    description: "Candidatura enviada com sucesso",
    dotClass: "bg-emerald-400",
    badgeClass: "bg-emerald-500/12 text-emerald-300 border-emerald-500/30",
    barClass: "bg-emerald-400",
    tileHoverClass: "hover:border-emerald-500/40",
  },
  ERROR: {
    label: "Erro",
    shortLabel: "Erro",
    description: "Falha durante coleta, geração ou aplicação",
    dotClass: "bg-rose-400",
    badgeClass: "bg-rose-500/12 text-rose-300 border-rose-500/30",
    barClass: "bg-rose-400",
    tileHoverClass: "hover:border-rose-500/40",
  },
};

export const PLATFORM_LABELS: Record<SourcePlatform, string> = {
  linkedin: "LinkedIn",
  glassdoor: "Glassdoor",
  indeed: "Indeed",
  gupy: "Gupy",
  nerdin: "Nerdin",
  other: "Outro",
};

interface StatusBadgeProps {
  status: JobStatus;
  size?: "xs" | "sm" | "md";
  showDot?: boolean;
  className?: string;
}

const SIZE_CLASSES: Record<NonNullable<StatusBadgeProps["size"]>, string> = {
  xs: "px-1.5 py-0.5 text-[10px] gap-1",
  sm: "px-2 py-0.5 text-[11px] gap-1.5",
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
      className={`inline-flex items-center rounded-md border font-medium whitespace-nowrap leading-none ${SIZE_CLASSES[size]} ${meta.badgeClass} ${className}`}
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
      className={`inline-flex items-center rounded border border-border bg-elevated/70 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-ink-secondary ${className}`}
    >
      {PLATFORM_LABELS[platform] ?? platform}
    </span>
  );
}
