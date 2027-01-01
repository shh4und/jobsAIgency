import {
  ChevronDown,
  FileArchive,
  FileText,
  Globe,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

export interface PdfSplitButtonProps {
  hasPdf: boolean;
  showInlinePdf: boolean;
  onToggleInlinePdf: () => void;
  pdfPath: string | null;
  onRevealInFileManager: () => void;
  onOpenInChromium: () => void;
  canReexport: boolean;
  reexporting: boolean;
  onReexportPdf: () => void;
}

/**
 * Compact split button for PDF operations on JobsPage.
 * Primary action toggles inline preview (shortcut `p`); dropdown menu groups
 * secondary PDF actions (reveal in file manager, open in Chromium, re-export).
 */
export function PdfSplitButton({
  hasPdf,
  showInlinePdf,
  onToggleInlinePdf,
  pdfPath,
  onRevealInFileManager,
  onOpenInChromium,
  canReexport,
  reexporting,
  onReexportPdf,
}: PdfSplitButtonProps) {
  const [open, setOpen] = useState(false);
  const [rect, setRect] = useState<{
    left: number;
    top: number;
    above: boolean;
  } | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const spaceBelow = window.innerHeight - r.bottom - 8;
    const above = spaceBelow < 160 && r.top > spaceBelow;
    const menuWidth = 236;
    const clampedLeft = Math.max(
      8,
      Math.min(r.right - menuWidth, window.innerWidth - menuWidth - 8),
    );
    setRect({
      left: clampedLeft,
      top: above ? r.top - 4 : r.bottom + 4,
      above,
    });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onDocPointer(e: MouseEvent) {
      const target = e.target as Node;
      if (
        triggerRef.current?.contains(target) ||
        menuRef.current?.contains(target)
      ) {
        return;
      }
      setOpen(false);
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    function onScrollOrResize() {
      setOpen(false);
    }
    document.addEventListener("mousedown", onDocPointer);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      document.removeEventListener("mousedown", onDocPointer);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open]);

  if (!hasPdf && !canReexport) {
    return null;
  }

  return (
    <div className="inline-flex items-stretch">
      {hasPdf ? (
        <button
          type="button"
          title="Alternar preview do PDF (atalho: p)"
          onClick={onToggleInlinePdf}
          className={`inline-flex items-center gap-1.5 rounded-l-[var(--radius-control)] border px-3 py-1.5 text-xs font-medium transition-colors ${
            showInlinePdf
              ? "border-accent/55 bg-accent-subtle text-accent"
              : "border-hairline-strong bg-surface-2 text-ink-primary hover:bg-surface-3"
          }`}
        >
          <FileText className="h-3.5 w-3.5" />
          <span>{showInlinePdf ? "Ocultar PDF" : "Preview PDF"}</span>
        </button>
      ) : (
        <button
          type="button"
          disabled={reexporting}
          onClick={onReexportPdf}
          title="Re-renderiza o PDF a partir do currículo adaptado salvo, sem re-executar o LLM"
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3 disabled:opacity-50"
        >
          {reexporting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
          ) : (
            <RefreshCw className="h-3.5 w-3.5 text-accent" />
          )}
          <span>{reexporting ? "Re-exportando..." : "Re-exportar PDF"}</span>
        </button>
      )}

      {hasPdf && (
        <button
          ref={triggerRef}
          type="button"
          aria-label="Mais ações do PDF"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={`inline-flex items-center justify-center rounded-r-[var(--radius-control)] border border-l-0 px-2 text-ink-secondary transition-colors ${
            open || showInlinePdf
              ? "border-accent/55 bg-accent-subtle text-accent"
              : "border-hairline-strong bg-surface-2 hover:bg-surface-3 hover:text-ink-primary"
          }`}
        >
          <ChevronDown
            className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`}
          />
        </button>
      )}

      {open &&
        rect &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            aria-label="Ações secundárias do PDF"
            style={{
              position: "fixed",
              left: rect.left,
              top: rect.top,
              width: 236,
              transform: rect.above ? "translateY(-100%)" : undefined,
            }}
            className="z-[1000] rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 py-1 text-xs text-ink-primary shadow-xl shadow-black/25"
          >
            <button
              type="button"
              role="menuitem"
              disabled={!pdfPath}
              onClick={() => {
                setOpen(false);
                onRevealInFileManager();
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-secondary transition-colors hover:bg-surface-3 hover:text-ink-primary disabled:cursor-not-allowed disabled:opacity-45"
            >
              <FileArchive className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
              <span>PDF no Gerenciador de Arquivos</span>
            </button>

            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onOpenInChromium();
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-secondary transition-colors hover:bg-surface-3 hover:text-ink-primary"
            >
              <Globe className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
              <span>Abrir PDF no Chromium</span>
            </button>

            {canReexport && (
              <>
                <div className="my-1 border-t border-hairline" />
                <button
                  type="button"
                  role="menuitem"
                  disabled={reexporting}
                  onClick={() => {
                    setOpen(false);
                    onReexportPdf();
                  }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-secondary transition-colors hover:bg-surface-3 hover:text-ink-primary disabled:opacity-50"
                >
                  {reexporting ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5 shrink-0 text-accent" />
                  )}
                  <span>
                    {reexporting ? "Re-exportando..." : "Re-exportar PDF"}
                  </span>
                </button>
              </>
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
