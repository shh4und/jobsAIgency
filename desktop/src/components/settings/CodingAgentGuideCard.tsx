import { useState } from "react";
import {
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Loader2,
  Sparkles,
  Terminal,
} from "lucide-react";
import {
  AGENT_PROMPT_EXAMPLES,
  CLI_QUICKSTART_COMMANDS,
  MCP_CONFIG_SNIPPET,
} from "@/lib/agentPrompts";
import { pushNotification } from "@/lib/notifications";
import type { LlmProviderId } from "@/lib/types";

export interface CodingAgentGuideCardProps {
  agentMode: boolean;
  switchingProvider: boolean;
  onSwitchProvider: (provider: LlmProviderId) => void;
}

export function CodingAgentGuideCard({
  agentMode,
  switchingProvider,
  onSwitchProvider,
}: CodingAgentGuideCardProps) {
  const [guideOpen, setGuideOpen] = useState<boolean>(agentMode);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const handleCopy = async (id: string, text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => {
        setCopiedId((curr) => (curr === id ? null : curr));
      }, 2000);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: `${label} copiado`,
          body: "Pronto para colar no seu Coding Agent ou arquivo de configuração MCP.",
        },
        { durationMs: 3000, recordInHistory: false },
      );
    } catch {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Falha ao copiar para a área de transferência",
        },
        { durationMs: 4000, recordInHistory: false },
      );
    }
  };

  return (
    <div
      data-testid="coding-agent-mode-card"
      className="rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-[var(--radius-control)] bg-accent-subtle text-accent">
              <Bot className="h-3.5 w-3.5" />
            </div>
            <div>
              <h3 className="text-xs font-semibold text-ink-primary">
                Modo de Inteligência Artificial
              </h3>
              <p className="text-xs text-ink-muted">
                Escolha entre chamadas diretas via OpenRouter API ou o Modo
                Coding Agent (sem API key, via MCP / CLI determinístico).
              </p>
            </div>
          </div>
        </div>

        {/* 1-click mode switcher */}
        <div
          role="group"
          aria-label="Selecionar modo de IA"
          className="inline-flex shrink-0 items-center rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 p-0.5"
        >
          <button
            type="button"
            disabled={switchingProvider || !agentMode}
            onClick={() => onSwitchProvider("openrouter")}
            className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition ${
              !agentMode
                ? "bg-surface-1 text-ink-primary shadow-xs"
                : "text-ink-secondary hover:text-ink-primary disabled:opacity-60"
            }`}
          >
            <Sparkles className="h-3 w-3" />
            <span>OpenRouter API</span>
          </button>
          <button
            type="button"
            disabled={switchingProvider || agentMode}
            onClick={() => {
              setGuideOpen(true);
              onSwitchProvider("agent");
            }}
            className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition ${
              agentMode
                ? "bg-accent text-accent-fg shadow-xs"
                : "text-ink-secondary hover:text-ink-primary disabled:opacity-60"
            }`}
          >
            {switchingProvider ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Bot className="h-3 w-3" />
            )}
            <span>Coding Agent</span>
          </button>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2.5 text-xs">
        <span className="text-ink-secondary">
          {agentMode ? (
            <>
              <strong className="text-ink-primary">Ativo:</strong> botões de IA
              abrem prompts prontos para colar no Claude Code, Codex,
              Antigravity ou Cursor. Sua chave OpenRouter (se salva) é
              preservada.
            </>
          ) : (
            <>
              Ative o <strong className="text-ink-primary">Coding Agent</strong>{" "}
              para operar sem chave OpenRouter usando seu agente de código com{" "}
              <code className="font-mono">job-agent-tool</code> /{" "}
              <code className="font-mono">job-agent-mcp</code>.
            </>
          )}
        </span>

        <button
          type="button"
          onClick={() => setGuideOpen((v) => !v)}
          aria-expanded={guideOpen}
          className="inline-flex items-center gap-1 text-xs font-medium text-accent transition hover:underline"
        >
          {guideOpen ? (
            <ChevronDown className="h-3.5 w-3.5" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" />
          )}
          <span>
            {guideOpen
              ? "Ocultar guia & prompts prontos"
              : "Ver guia MCP/CLI & prompts prontos"}
          </span>
        </button>
      </div>

      {guideOpen && (
        <div className="mt-4 space-y-4 border-t border-hairline pt-4">
          {/* Setup Snippets: MCP + CLI */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink-primary">
                  <Bot className="h-3.5 w-3.5 text-accent" />
                  <span>Servidor MCP (job-agent-mcp)</span>
                </span>
                <button
                  type="button"
                  onClick={() =>
                    void handleCopy("mcp-config", MCP_CONFIG_SNIPPET, "Configuração MCP")
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-primary transition hover:bg-surface-3"
                >
                  {copiedId === "mcp-config" ? (
                    <Check className="h-3 w-3 text-status-ok" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  <span>{copiedId === "mcp-config" ? "Copiado" : "Copiar JSON"}</span>
                </button>
              </div>
              <p className="mt-1 text-[0.6875rem] text-ink-muted">
                Adicione ao MCP config do Claude Code, Cursor, Codex ou Antigravity:
              </p>
              <pre className="mt-2 overflow-x-auto rounded border border-hairline bg-surface-1 p-2.5 font-mono text-[0.6875rem] leading-relaxed text-ink-primary">
                {MCP_CONFIG_SNIPPET}
              </pre>
            </div>

            <div className="rounded-[var(--radius-control)] border border-hairline bg-canvas p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink-primary">
                  <Terminal className="h-3.5 w-3.5 text-accent" />
                  <span>CLI Determinístico (job-agent-tool)</span>
                </span>
                <button
                  type="button"
                  onClick={() =>
                    void handleCopy("cli-quick", CLI_QUICKSTART_COMMANDS, "Comandos CLI")
                  }
                  className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2 py-0.5 text-[0.6875rem] font-medium text-ink-primary transition hover:bg-surface-3"
                >
                  {copiedId === "cli-quick" ? (
                    <Check className="h-3 w-3 text-status-ok" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  <span>{copiedId === "cli-quick" ? "Copiado" : "Copiar"}</span>
                </button>
              </div>
              <p className="mt-1 text-[0.6875rem] text-ink-muted">
                Funciona em qualquer terminal de agente mesmo sem configurar MCP:
              </p>
              <pre className="mt-2 overflow-x-auto rounded border border-hairline bg-surface-1 p-2.5 font-mono text-[0.6875rem] leading-relaxed text-ink-primary">
                {CLI_QUICKSTART_COMMANDS}
              </pre>
            </div>
          </div>

          {/* Prompt Cookbook Gallery */}
          <div className="space-y-2">
            <div className="flex items-baseline justify-between gap-2">
              <h4 className="text-xs font-semibold text-ink-primary">
                Exemplos de prompts prontos para copiar e colar
              </h4>
              <span className="text-[0.6875rem] text-ink-muted">
                Abra o repositório no seu agente e cole qualquer prompt abaixo
              </span>
            </div>

            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 lg:grid-cols-3">
              {AGENT_PROMPT_EXAMPLES.map((example) => {
                const isCopied = copiedId === example.id;
                return (
                  <div
                    key={example.id}
                    className="flex flex-col justify-between gap-2.5 rounded-[var(--radius-control)] border border-hairline bg-surface-2/40 p-3"
                  >
                    <div className="space-y-1">
                      <span className="inline-block rounded bg-accent-subtle px-1.5 py-0.5 text-[0.625rem] font-semibold uppercase tracking-wider text-accent">
                        {example.category}
                      </span>
                      <div className="text-xs font-semibold text-ink-primary">
                        {example.title}
                      </div>
                      <p className="text-[0.6875rem] leading-snug text-ink-muted">
                        {example.description}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        void handleCopy(example.id, example.prompt, example.title)
                      }
                      className="inline-flex w-full items-center justify-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-1 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition hover:border-accent/50 hover:bg-surface-2"
                    >
                      {isCopied ? (
                        <>
                          <Check className="h-3.5 w-3.5 text-status-ok" />
                          <span>Prompt copiado!</span>
                        </>
                      ) : (
                        <>
                          <Copy className="h-3.5 w-3.5 text-accent" />
                          <span>Copiar prompt</span>
                        </>
                      )}
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
