import {
  Globe,
  Loader2,
  Play,
  Square,
  TerminalSquare,
} from "lucide-react";
import type { PipelineStatusResponse } from "../lib/types";
import type { WsConnectionState } from "../lib/ws";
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
  settings: {
    title: "Configurações",
    subtitle: "Contas, saúde dos serviços, variáveis .env e perfil.json",
  },
};

export interface TopBarProps {
  activeView: NavView;
  pipeline: PipelineStatusResponse | null;
  wsState: WsConnectionState;
  launchingBrowser: boolean;
  runningQuickPipeline: boolean;
  cancellingPipeline: boolean;
  onRunPipeline: () => void;
  onCancelPipeline: () => void;
  onLaunchChromium: () => void;
  onOpenSession?: (sessionId: string) => void;
}

export function TopBar({
  activeView,
  pipeline,
  wsState,
  launchingBrowser,
  runningQuickPipeline,
  cancellingPipeline,
  onRunPipeline,
  onCancelPipeline,
  onLaunchChromium,
  onOpenSession,
}: TopBarProps) {
  const viewInfo = VIEW_META[activeView];
  const isRunning = Boolean(pipeline?.running && pipeline.active);
  const activeTask = pipeline?.active ?? null;

  return (
    <header className="flex h-13 shrink-0 items-center justify-between gap-4 border-b border-border bg-surface/95 px-4">
      {/* Left: View title */}
      <div className="min-w-0">
        <h1 className="truncate text-sm font-semibold tracking-tight text-ink">
          {viewInfo.title}
        </h1>
        <p className="hidden truncate text-[11px] text-ink-muted sm:block">
          {viewInfo.subtitle}
        </p>
      </div>

      {/* Right: Pipeline controls & Chromium */}
      <div className="flex shrink-0 items-center gap-2">
        {isRunning && activeTask ? (
          <div className="flex items-center gap-2 rounded-lg border border-blue-500/30 bg-blue-500/10 px-2.5 py-1.5">
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent-blue" />
            <div className="flex items-center gap-1.5 text-xs">
              <span className="text-ink-secondary">Rodando</span>
              <span className="tabular-nums-mono font-semibold text-blue-300">
                {activeTask.step}
              </span>
            </div>

            {activeTask.session_id && onOpenSession && (
              <button
                type="button"
                onClick={() => onOpenSession(activeTask.session_id!)}
                title={`Abrir sessão ${activeTask.session_id}`}
                className="hidden items-center gap-1 rounded border border-blue-400/25 bg-base/60 px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary transition-colors hover:text-ink md:inline-flex"
              >
                <TerminalSquare className="h-3 w-3" />
                <span>{activeTask.session_id.slice(0, 12)}</span>
              </button>
            )}

            <button
              type="button"
              disabled={cancellingPipeline}
              onClick={onCancelPipeline}
              className="ml-1 inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[11px] font-medium text-rose-300 transition-colors hover:bg-rose-500/25 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Square className="h-2.5 w-2.5 fill-current" />
              <span>{cancellingPipeline ? "Cancelando..." : "Cancelar"}</span>
            </button>
          </div>
        ) : (
          <button
            type="button"
            disabled={wsState === "disconnected" || runningQuickPipeline}
            onClick={onRunPipeline}
            className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-accent-blue px-3 py-1.5 text-xs font-medium text-white shadow-xs transition-colors hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {runningQuickPipeline ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5 fill-current" />
            )}
            <span>Rodar Pipeline</span>
          </button>
        )}

        <button
          type="button"
          disabled={launchingBrowser}
          onClick={onLaunchChromium}
          title="Abre o Chromium persistente em uma janela normal"
          className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:bg-hover disabled:cursor-not-allowed disabled:opacity-60"
        >
          {launchingBrowser ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-accent-cyan" />
          ) : (
            <Globe className="h-3.5 w-3.5 text-accent-cyan" />
          )}
          <span>Abrir Chromium</span>
        </button>
      </div>
    </header>
  );
}
