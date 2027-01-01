import { Bot, Loader2, Square, TerminalSquare } from "lucide-react";
import type { NotificationActionTarget } from "../lib/notifications";
import type { PipelineStatusResponse } from "../lib/types";
import { NotificationCenter } from "./NotificationCenter";
import { getReportStepLabel } from "./SessionReportView";
import type { NavView } from "./Sidebar";

const VIEW_META: Record<NavView, { title: string; subtitle: string }> = {
  dashboard: {
    title: "Dashboard",
    subtitle: "Visão geral do funil, métricas diárias e execução de etapas",
  },
  jobs: {
    title: "Vagas",
    subtitle: "Catálogo completo com filtros, triagem, JD e currículo",
  },
  hitl: {
    title: "Revisão HITL",
    subtitle: "Fila de intervenção humana com JD e PDF lado a lado",
  },
  questions: {
    title: "Perguntas / Q&A",
    subtitle: "Memória de perguntas abertas recorrentes para o agente reutilizar",
  },
  sessions: {
    title: "Sessões & Logs",
    subtitle: "Histórico de execuções, logs JSONL e artefatos de páginas",
  },
  costs: {
    title: "Custos & Créditos",
    subtitle: "Consumo de LLM por etapa, modelo e período + saldo OpenRouter",
  },
  "master-resumes": {
    title: "Currículos Master",
    subtitle: "Slots base PT-BR e EN — upload, colagem ou tradução entre idiomas",
  },
  profile: {
    title: "Perfil",
    subtitle: "Dados do candidato, stack, experiências, diversidade e regras (data/perfil.json)",
  },
  settings: {
    title: "Configurações",
    subtitle: "Contas, aparência, saúde dos serviços e variáveis .env",
  },
};

export interface TopBarProps {
  activeView: NavView;
  pipeline: PipelineStatusResponse | null;
  cancellingPipeline: boolean;
  agentMode?: boolean;
  onCancelPipeline: () => void;
  onOpenSession?: (sessionId: string) => void;
  onNavigateNotificationAction?: (action: NotificationActionTarget) => void;
  onOpenNotificationSettings?: () => void;
  onOpenAgentSettings?: () => void;
}

export function TopBar({
  activeView,
  pipeline,
  cancellingPipeline,
  agentMode = false,
  onCancelPipeline,
  onOpenSession,
  onNavigateNotificationAction,
  onOpenNotificationSettings,
  onOpenAgentSettings,
}: TopBarProps) {
  const viewInfo = VIEW_META[activeView];
  const isRunning = Boolean(pipeline?.running && pipeline.active);
  const activeTask = pipeline?.active ?? null;

  return (
    <header className="flex min-h-16 shrink-0 items-center justify-between gap-4 border-b border-hairline bg-canvas/95 px-6 py-2">
      {/* Left: Editorial View title */}
      <div className="min-w-0">
        <h1 className="editorial-headline truncate text-[1.625rem] text-ink-primary lg:text-[1.875rem]">
          {viewInfo.title}
        </h1>
        <p className="editorial-byline mt-0.5 hidden truncate text-[0.8125rem] leading-snug sm:block">
          {viewInfo.subtitle}
        </p>
      </div>

      {/* Right: Coding Agent mode pill + Active run indicator (global Cancel) + Alert Center */}
      <div className="flex shrink-0 items-center gap-2">
        {agentMode && (
          <button
            type="button"
            onClick={onOpenAgentSettings}
            title="Modo Coding Agent ativo (sem API key) — clique para ver o guia MCP/CLI e prompts prontos"
            data-testid="topbar-agent-mode-pill"
            className="inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent-subtle px-2.5 py-1 text-xs font-medium text-accent transition hover:border-accent/70"
          >
            <Bot className="h-3.5 w-3.5 shrink-0" />
            <span className="hidden sm:inline">Coding Agent</span>
          </button>
        )}

        {isRunning && activeTask ? (
          <div className="flex items-center gap-2.5 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2.5 py-1.5">
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
            <div className="flex items-center gap-1.5 text-xs">
              <span className="text-ink-secondary">Rodando</span>
              <span className="font-medium text-ink-primary">
                {getReportStepLabel(activeTask.step)}
              </span>
            </div>

            {activeTask.session_id && onOpenSession && (
              <button
                type="button"
                onClick={() => onOpenSession(activeTask.session_id!)}
                title={`Abrir sessão ${activeTask.session_id}`}
                className="hidden items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-canvas/70 px-1.5 py-0.5 font-mono text-[0.6875rem] text-ink-secondary transition-colors hover:text-ink-primary md:inline-flex"
              >
                <TerminalSquare className="h-3 w-3" />
                <span>{activeTask.session_id.slice(0, 12)}</span>
              </button>
            )}

            <button
              type="button"
              disabled={cancellingPipeline}
              onClick={onCancelPipeline}
              className="ml-0.5 inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-status-err/40 bg-status-err/15 px-2 py-0.5 text-xs font-medium text-status-err-fg transition-colors hover:bg-status-err/25 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Square className="h-2.5 w-2.5 fill-current" />
              <span>{cancellingPipeline ? "Cancelando..." : "Cancelar"}</span>
            </button>
          </div>
        ) : null}

        <NotificationCenter
          onNavigateAction={onNavigateNotificationAction}
          onOpenSettings={onOpenNotificationSettings}
        />
      </div>
    </header>
  );
}
