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
  const [doc, setDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [pageCount, setPageCount] = useState(0);
  const [scale, setScale] = useState(1.2);

  useEffect(() => {
    let cancelled = false;
    const abortController = new AbortController();
    let loadingTask: pdfjsLib.PDFDocumentLoadingTask | null = null;

    if (containerRef.current) {
      containerRef.current.innerHTML = "";
    }
    setDoc(null);
    setPageCount(0);
    setStatus("loading");
    setError(null);

    (async () => {
      try {
        const response = await fetch(url, {
          method: "GET",
          cache: "no-store",
          headers: {
            Accept: "application/pdf",
            "Cache-Control": "no-cache",
            Pragma: "no-cache",
          },
          signal: abortController.signal,
        });
        if (!response.ok) {
          throw new Error(`Falha ao carregar o PDF (HTTP ${response.status}).`);
        }
        const buffer = await response.arrayBuffer();
        if (cancelled) return;

        loadingTask = pdfjsLib.getDocument({ data: new Uint8Array(buffer) });
        const loadedDoc = await loadingTask.promise;
        if (cancelled) {
          void loadingTask.destroy();
          return;
        }
        setPageCount(loadedDoc.numPages);
        setDoc(loadedDoc);
      } catch (err) {
        if (cancelled || (err instanceof Error && err.name === "AbortError")) {
          return;
        }
        setStatus("error");
        setError(err instanceof Error ? err.message : "Falha ao carregar o PDF.");
      }
    })();

    return () => {
      cancelled = true;
      abortController.abort();
      if (loadingTask) {
        void loadingTask.destroy();
      }
      if (containerRef.current) {
        containerRef.current.innerHTML = "";
      }
    };
  }, [url]);

  useEffect(() => {
    const container = containerRef.current;
    if (!doc || !container) return;

    let cancelled = false;
    let activeRenderTask: pdfjsLib.RenderTask | null = null;
    container.innerHTML = "";

    (async () => {
      try {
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
          const renderTask = page.render({
            canvasContext: ctx,
            viewport,
            transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
          });
          activeRenderTask = renderTask;
          await renderTask.promise;
          activeRenderTask = null;
          if (cancelled) return;
        }
        if (!cancelled) setStatus("ready");
      } catch (err) {
        if (
          cancelled ||
          (err instanceof Error && err.name === "RenderingCancelledException")
        ) {
          return;
        }
        setStatus("error");
        setError(err instanceof Error ? err.message : "Falha ao carregar o PDF.");
      }
    })();

    return () => {
      cancelled = true;
      activeRenderTask?.cancel?.();
      container.innerHTML = "";
    };
  }, [doc, scale]);

  return (
    <div
      data-testid="pdf-viewer"
      data-pdf-url={url}
      className={`flex min-h-0 flex-col ${fill ? "flex-1" : ""}`}
    >
      <div className="flex items-center justify-end gap-1.5 border-b border-hairline bg-surface-1 px-3 py-1.5">
        {pageCount > 0 && (
          <span className="tabular-nums-mono mr-auto text-[10.5px] text-ink-meta">
            {pageCount} página{pageCount === 1 ? "" : "s"}
          </span>
        )}
        <button
          type="button"
          onClick={() => setScale((s) => Math.max(0.6, +(s - 0.2).toFixed(1)))}
          className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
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
          className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
          title="Aumentar zoom"
        >
          <Plus className="h-3 w-3" />
        </button>
      </div>
      <div className={`relative overflow-auto bg-surface-2 p-3 ${className}`}>
        {status === "loading" && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 text-xs text-ink-secondary">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            <span>Renderizando PDF...</span>
          </div>
        )}
        {status === "error" && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 p-4 text-xs text-status-err">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        <div ref={containerRef} />
      </div>
    </div>
  );
}
