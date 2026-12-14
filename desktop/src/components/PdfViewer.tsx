import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Minus, Plus } from "lucide-react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfViewerProps {
  /** URL of the PDF (served by the local backend). */
  url: string;
  /** Tailwind classes for the scrollable container (height, etc.). */
  className?: string;
  /** Stretch to fill a flex-column parent. */
  fill?: boolean;
}

/**
 * Renders a PDF with pdf.js onto canvases.
 *
 * The system WebView (WebKitGTK on Linux) has no built-in PDF viewer, so an
 * `<iframe src="*.pdf">` stays blank; rendering via pdf.js works everywhere.
 */
export function PdfViewer({ url, className = "h-[560px]", fill = false }: PdfViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [pageCount, setPageCount] = useState(0);
  const [scale, setScale] = useState(1.2);

  useEffect(() => {
    let cancelled = false;
    const container = containerRef.current;
    if (!container) return;
    setStatus("loading");
    setError(null);

    const task = pdfjsLib.getDocument({ url });
    (async () => {
      try {
        const doc = await task.promise;
        if (cancelled) return;
        setPageCount(doc.numPages);
        container.innerHTML = "";
        const ratio = window.devicePixelRatio || 1;
        for (let n = 1; n <= doc.numPages; n += 1) {
          const page = await doc.getPage(n);
          if (cancelled) return;
          const viewport = page.getViewport({ scale });
          const canvas = document.createElement("canvas");
          canvas.width = Math.floor(viewport.width * ratio);
          canvas.height = Math.floor(viewport.height * ratio);
          canvas.style.width = `${Math.floor(viewport.width)}px`;
          canvas.style.height = `${Math.floor(viewport.height)}px`;
          canvas.className = "mx-auto mb-3 block rounded shadow-lg bg-white";
          container.appendChild(canvas);
          const ctx = canvas.getContext("2d");
          if (!ctx) continue;
          await page.render({
            canvasContext: ctx,
            viewport,
            transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
          }).promise;
        }
        if (!cancelled) setStatus("ready");
      } catch (err) {
        if (cancelled) return;
        setStatus("error");
        setError(err instanceof Error ? err.message : "Falha ao carregar o PDF.");
      }
    })();

    return () => {
      cancelled = true;
      void task.destroy();
    };
  }, [url, scale]);

  return (
    <div
      data-testid="pdf-viewer"
      data-pdf-url={url}
      className={`flex min-h-0 flex-col ${fill ? "flex-1" : ""}`}
    >
      <div className="flex items-center justify-end gap-1.5 border-b border-border bg-base/60 px-3 py-1.5">
        {pageCount > 0 && (
          <span className="tabular-nums-mono mr-auto text-[10.5px] text-ink-muted">
            {pageCount} página{pageCount === 1 ? "" : "s"}
          </span>
        )}
        <button
          type="button"
          onClick={() => setScale((s) => Math.max(0.6, +(s - 0.2).toFixed(1)))}
          className="rounded border border-border bg-elevated p-1 text-ink-secondary hover:bg-hover hover:text-ink"
          title="Diminuir zoom"
        >
          <Minus className="h-3 w-3" />
        </button>
        <span className="tabular-nums-mono w-10 text-center text-[10.5px] text-ink-secondary">
          {Math.round(scale * 100)}%
        </span>
        <button
          type="button"
          onClick={() => setScale((s) => Math.min(3, +(s + 0.2).toFixed(1)))}
          className="rounded border border-border bg-elevated p-1 text-ink-secondary hover:bg-hover hover:text-ink"
          title="Aumentar zoom"
        >
          <Plus className="h-3 w-3" />
        </button>
      </div>
      <div className={`relative overflow-auto bg-[#2a3142] p-3 ${className}`}>
        {status === "loading" && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 text-xs text-ink-secondary">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>Renderizando PDF...</span>
          </div>
        )}
        {status === "error" && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 p-4 text-xs text-rose-300">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        <div ref={containerRef} />
      </div>
    </div>
  );
}
