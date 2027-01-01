import { useEffect, useMemo, useRef, useState } from "react";
import {
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Terminal,
  X,
} from "lucide-react";
import {
  buildAgentPrompt,
  type AgentPromptRequest,
} from "../lib/agentPrompts";
import { pushNotification } from "../lib/notifications";

export interface AgentPromptDialogProps {
  request: AgentPromptRequest | null;
  onClose: () => void;
}

/**
 * Diálogo exibido no Modo Coding Agent (LLM_PROVIDER=agent).
 * Em vez de chamar a API OpenRouter, entrega um prompt contextualizado e pronto
 * para copiar e colar em Claude Code, Codex, Antigravity, Cursor ou Copilot.
 */
export function AgentPromptDialog({
  request,
  onClose,
}: AgentPromptDialogProps) {
  const [copied, setCopied] = useState(false);
  const [showCli, setShowCli] = useState(false);
  const [copiedCmdIdx, setCopiedCmdIdx] = useState<number | null>(null);
  const copyButtonRef = useRef<HTMLButtonElement | null>(null);

  const built = useMemo(
    () => (request ? buildAgentPrompt(request) : null),
    [request],
  );

  useEffect(() => {
    setCopied(false);
    setShowCli(false);
    setCopiedCmdIdx(null);
  }, [request]);

  useEffect(() => {
    if (!request) return;
    const focusTimer = window.setTimeout(() => {
      copyButtonRef.current?.focus();
    }, 0);
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [request, onClose]);

  if (!request || !built) return null;

  const handleCopyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(built.prompt);
      setCopied(true);
      pushNotification(
        {
          category: "system",
          kind: "success",
          title: "Prompt copiado",
          body: "Cole no seu Coding Agent (Claude Code, Codex, Antigravity ou Cursor).",
        },
        { durationMs: 3200, recordInHistory: false },
      );
    } catch {
      pushNotification(
        {
          category: "system",
          kind: "error",
          title: "Não foi possível copiar automaticamente",
          body: "Selecione e copie o texto do quadro manualmente.",
        },
        { durationMs: 4500, recordInHistory: false },
      );
    }
  };

  const handleCopyCli = async (cmd: string, idx: number) => {
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedCmdIdx(idx);
      window.setTimeout(() => {
        setCopiedCmdIdx((curr) => (curr === idx ? null : curr));
      }, 1800);
    } catch {
      // noop
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="agent-prompt-dialog-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 shadow-2xl">
        {/* Header */}
        <div className="flex items-start justify-between gap-3 border-b border-hairline px-5 py-4">
          <div className="min-w-0">
            <div className="mb-1 inline-flex items-center gap-1.5 rounded-full border border-accent/35 bg-accent-subtle px-2 py-0.5 text-[0.6875rem] font-semibold text-accent">
              <Bot className="h-3 w-3" />
              <span>Modo Coding Agent</span>
            </div>
            <h2
              id="agent-prompt-dialog-title"
              className="font-sans text-base font-semibold tracking-tight text-ink-primary"
            >
              {built.title}
            </h2>
            {built.subtitle && (
              <p className="mt-0.5 truncate text-xs text-ink-muted">
                {built.subtitle}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar janela de prompt"
            className="rounded-[var(--radius-control)] p-1 text-ink-muted transition hover:bg-surface-2 hover:text-ink-primary"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <p className="text-xs leading-relaxed text-ink-secondary">
            Copie o prompt abaixo e cole no seu agente de código aberto neste
            repositório (<strong>Claude Code</strong>, <strong>Codex</strong>,{" "}
            <strong>Antigravity</strong>, <strong>Cursor</strong> ou{" "}
            <strong>Copilot</strong>). Ele executará a tarefa via{" "}
            <code className="font-mono text-ink-primary">job-agent-tool</code>{" "}
            ou servidor MCP sem consumir créditos OpenRouter.
          </p>

          <pre
            data-testid="agent-prompt-text"
            className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words rounded-[var(--radius-control)] border border-hairline-strong bg-canvas p-3.5 font-mono text-xs leading-relaxed text-ink-primary select-all"
          >
            {built.prompt}
          </pre>

          <p className="rounded-[var(--radius-control)] border border-hairline bg-surface-2/60 px-3 py-2 text-xs text-ink-secondary">
            {built.note}
          </p>

          {built.cliCommands.length > 0 && (
            <div className="rounded-[var(--radius-control)] border border-hairline bg-surface-2/30">
              <button
                type="button"
                onClick={() => setShowCli((v) => !v)}
                aria-expanded={showCli}
                className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-ink-secondary transition hover:text-ink-primary"
              >
                <span className="inline-flex items-center gap-1.5">
                  <Terminal className="h-3.5 w-3.5 text-accent" />
                  <span>Ver comandos CLI equivalentes</span>
                </span>
                {showCli ? (
                  <ChevronDown className="h-3.5 w-3.5" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" />
                )}
              </button>
              {showCli && (
                <div className="space-y-1.5 border-t border-hairline p-3">
                  {built.cliCommands.map((cmd, idx) => (
                    <div
                      key={idx}
                      className="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5"
                    >
                      <code className="min-w-0 flex-1 overflow-x-auto font-mono text-[0.6875rem] text-ink-primary">
                        {cmd}
                      </code>
                      <button
                        type="button"
                        onClick={() => void handleCopyCli(cmd, idx)}
                        aria-label={`Copiar comando ${idx + 1}`}
                        className="shrink-0 rounded p-1 text-ink-muted transition hover:bg-surface-2 hover:text-ink-primary"
                      >
                        {copiedCmdIdx === idx ? (
                          <Check className="h-3.5 w-3.5 text-status-ok" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-hairline bg-surface-1 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition hover:bg-surface-3"
          >
            Fechar
          </button>
          <button
            ref={copyButtonRef}
            type="button"
            onClick={() => void handleCopyPrompt()}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-fg transition hover:opacity-95"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5" />
                <span>Copiado!</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" />
                <span>Copiar prompt</span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
