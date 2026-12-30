import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Loader2, Maximize2, Minus, Plus } from "lucide-react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const MIN_FIT_SCALE = 0.5;
const MAX_FIT_SCALE = 2.5;
const MIN_MANUAL_SCALE = 0.5;
const MAX_MANUAL_SCALE = 3.0;
const HORIZONTAL_PADDING_PX = 24;

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export type PdfZoomMode = "fit-width" | "custom";

interface PdfViewerProps {
  /** URL of the PDF (served by the local backend). */
  url?: string;
  /** Optional in-memory PDF bytes (used for live unsaved previews). */
  pdfBytes?: Uint8Array | null;
  /** Tailwind classes for the scrollable container (height, etc.). */
  className?: string;
  /** Stretch to fill a flex-column parent. */
  fill?: boolean;
  /** Optional leading content rendered inside the unified top toolbar (left side). */
  headerLeading?: ReactNode;
  /** Optional trailing controls rendered inside the unified top toolbar (right of zoom). */
  headerTrailing?: ReactNode;
}

/**
 * Renders a PDF with pdf.js onto canvases.
 *
 * Defaults to automatic `fit-width` scaling observed via ResizeObserver so the
 * resume never clips horizontally inside split-pane workspaces.
 */
export function PdfViewer({
  url,
  pdfBytes,
  className = "h-[560px]",
  fill = false,
  headerLeading,
  headerTrailing,
}: PdfViewerProps) {
  const scrollHostRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const loadSeqRef = useRef(0);
  const renderSeqRef = useRef(0);
  const hasRenderedRef = useRef(false);
  const committedTaskRef = useRef<pdfjsLib.PDFDocumentLoadingTask | null>(null);
  const pendingDestroyTasksRef = useRef<pdfjsLib.PDFDocumentLoadingTask[]>([]);
  const [doc, setDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [hasRendered, setHasRendered] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pageCount, setPageCount] = useState(0);
  const [basePageWidth, setBasePageWidth] = useState<number | null>(null);
  const [containerWidth, setContainerWidth] = useState<number>(0);
  const [zoomMode, setZoomMode] = useState<PdfZoomMode>("fit-width");
  const [customScale, setCustomScale] = useState(1.0);

  // Destroy any committed or superseded pdf.js loading tasks on unmount
  useEffect(() => {
    return () => {
      const committed = committedTaskRef.current;
      committedTaskRef.current = null;
      if (committed) {
        void committed.destroy();
      }
      const queued = pendingDestroyTasksRef.current.splice(0);
      for (const task of queued) {
        void task.destroy();
      }
    };
  }, []);

  // Observe available viewport width for automatic fit-width calculation
  useEffect(() => {
    const host = scrollHostRef.current;
    if (!host) return;

    const updateWidth = (width: number) => {
      const rounded = Math.floor(width);
      setContainerWidth((prev) => (Math.abs(prev - rounded) >= 2 ? rounded : prev));
    };

    updateWidth(host.clientWidth);

    if (typeof ResizeObserver === "undefined") {
      return;
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const measured =
        entry.contentRect?.width && entry.contentRect.width > 0
          ? entry.contentRect.width
          : host.clientWidth;
      updateWidth(measured);
    });
    observer.observe(host);

    return () => observer.disconnect();
  }, []);

  // Load PDF document & measure natural width of first page at scale=1.
  // Keeps previously rendered canvases visible until the new document finishes
  // painting off-screen (double-buffering) so live edits never flash blank.
  useEffect(() => {
    const seq = ++loadSeqRef.current;
    let cancelled = false;
    let committed = false;
    const abortController = new AbortController();
    let loadingTask: pdfjsLib.PDFDocumentLoadingTask | null = null;

    if ((!pdfBytes || pdfBytes.byteLength === 0) && !url) {
      if (containerRef.current) {
        containerRef.current.replaceChildren();
      }
      const committedTask = committedTaskRef.current;
      committedTaskRef.current = null;
      if (committedTask) {
        void committedTask.destroy();
      }
      hasRenderedRef.current = false;
      setHasRendered(false);
      setDoc(null);
      setPageCount(0);
      setBasePageWidth(null);
      setStatus("loading");
      setError(null);
      return;
    }

    if (!hasRenderedRef.current) {
      setStatus("loading");
    }
    setError(null);

    (async () => {
      try {
        let dataBytes: Uint8Array;
        if (pdfBytes && pdfBytes.byteLength > 0) {
          dataBytes = pdfBytes.slice();
        } else if (url) {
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
          if (cancelled || seq !== loadSeqRef.current) return;
          dataBytes = new Uint8Array(buffer);
        } else {
          return;
        }

        loadingTask = pdfjsLib.getDocument({ data: dataBytes });
        const loadedDoc = await loadingTask.promise;
        if (cancelled || seq !== loadSeqRef.current) {
          void loadingTask.destroy();
          return;
        }

        let naturalWidth: number | null = null;
        if (loadedDoc.numPages > 0) {
          const firstPage = await loadedDoc.getPage(1);
          if (cancelled || seq !== loadSeqRef.current) {
            void loadingTask.destroy();
            return;
          }
          const baseVp = firstPage.getViewport({ scale: 1 });
          if (baseVp && Number.isFinite(baseVp.width) && baseVp.width > 0) {
            naturalWidth = baseVp.width;
          }
        }

        if (cancelled || seq !== loadSeqRef.current) {
          void loadingTask.destroy();
          return;
        }

        committed = true;
        const prevTask = committedTaskRef.current;
        committedTaskRef.current = loadingTask;
        if (prevTask && prevTask !== loadingTask) {
          pendingDestroyTasksRef.current.push(prevTask);
        }

        setBasePageWidth(naturalWidth);
        setPageCount(loadedDoc.numPages);
        setDoc(loadedDoc);
      } catch (err) {
        if (
          cancelled ||
          seq !== loadSeqRef.current ||
          (err instanceof Error && err.name === "AbortError")
        ) {
          return;
        }
        setStatus("error");
        setError(err instanceof Error ? err.message : "Falha ao carregar o PDF.");
      }
    })();

    return () => {
      cancelled = true;
      abortController.abort();
      if (loadingTask && !committed) {
        void loadingTask.destroy();
      }
    };
  }, [url, pdfBytes]);

  const effectiveScale = useMemo(() => {
    if (zoomMode === "custom") {
      return customScale;
    }
    if (!basePageWidth || containerWidth <= HORIZONTAL_PADDING_PX) {
      return 1.0;
    }
    const rawFit = (containerWidth - HORIZONTAL_PADDING_PX) / basePageWidth;
    return Number(clamp(rawFit, MIN_FIT_SCALE, MAX_FIT_SCALE).toFixed(2));
  }, [zoomMode, customScale, basePageWidth, containerWidth]);

  useEffect(() => {
    const container = containerRef.current;
    if (!doc || !container) return;

    const rSeq = ++renderSeqRef.current;
    let cancelled = false;
    let activeRenderTask: pdfjsLib.RenderTask | null = null;

    (async () => {
      try {
        const ratio = window.devicePixelRatio || 1;
        const nextCanvases: HTMLCanvasElement[] = [];

        for (let n = 1; n <= doc.numPages; n += 1) {
          const page = await doc.getPage(n);
          if (cancelled || rSeq !== renderSeqRef.current) return;
          const viewport = page.getViewport({ scale: effectiveScale });
          const canvas = document.createElement("canvas");
          canvas.width = Math.floor(viewport.width * ratio);
          canvas.height = Math.floor(viewport.height * ratio);
          canvas.style.width = `${Math.floor(viewport.width)}px`;
          canvas.style.height = `${Math.floor(viewport.height)}px`;
          canvas.className = "mx-auto mb-3 block rounded-[1px] shadow-md bg-white";
          nextCanvases.push(canvas);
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
          if (cancelled || rSeq !== renderSeqRef.current) return;
        }

        if (cancelled || rSeq !== renderSeqRef.current) return;

        // Atomic swap: replace displayed canvases only after all off-screen
        // pages finish painting, preserving the current scroll offset.
        const host = scrollHostRef.current;
        const prevScrollTop = host?.scrollTop ?? 0;
        const prevScrollLeft = host?.scrollLeft ?? 0;

        container.replaceChildren(...nextCanvases);

        if (host && hasRenderedRef.current) {
          const maxScrollTop = Math.max(0, host.scrollHeight - host.clientHeight);
          host.scrollTop = Math.min(prevScrollTop, maxScrollTop);
          host.scrollLeft = prevScrollLeft;
        }

        hasRenderedRef.current = true;
        setHasRendered(true);
        setStatus("ready");
        setError(null);

        const superseded = pendingDestroyTasksRef.current.splice(0);
        for (const task of superseded) {
          void task.destroy();
        }
      } catch (err) {
        if (
          cancelled ||
          rSeq !== renderSeqRef.current ||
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
    };
  }, [doc, effectiveScale]);

  function handleStepZoom(delta: number) {
    const base = zoomMode === "fit-width" ? effectiveScale : customScale;
    const next = Number(
      clamp(base + delta, MIN_MANUAL_SCALE, MAX_MANUAL_SCALE).toFixed(2),
    );
    setZoomMode("custom");
    setCustomScale(next);
  }

  function handleFitWidth() {
    setZoomMode("fit-width");
  }

  return (
    <div
      data-testid="pdf-viewer"
      data-pdf-url={url ?? "inline-bytes"}
      data-zoom-mode={zoomMode}
      data-scale={effectiveScale.toFixed(2)}
      className={`flex min-h-0 flex-col ${fill ? "flex-1" : ""}`}
    >
      <div className="flex min-h-9 shrink-0 items-center justify-end gap-1.5 border-b border-hairline bg-surface-1 px-3 py-1.5">
        {headerLeading ? (
          <div className="mr-auto flex min-w-0 items-center gap-2">
            {headerLeading}
            {pageCount > 0 && (
              <span className="tabular-nums-mono shrink-0 text-[0.6875rem] text-ink-meta">
                {pageCount} página{pageCount === 1 ? "" : "s"}
              </span>
            )}
          </div>
        ) : (
          pageCount > 0 && (
            <span className="tabular-nums-mono mr-auto text-[0.6875rem] text-ink-meta">
              {pageCount} página{pageCount === 1 ? "" : "s"}
            </span>
          )
        )}
        <button
          type="button"
          onClick={handleFitWidth}
          aria-pressed={zoomMode === "fit-width"}
          title="Ajustar à largura disponível"
          className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] border px-2 py-0.5 text-[0.6875rem] font-medium transition-colors ${
            zoomMode === "fit-width"
              ? "border-accent/50 bg-accent-subtle text-accent"
              : "border-hairline bg-surface-2 text-ink-secondary hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
          }`}
        >
          <Maximize2 className="h-2.5 w-2.5" />
          <span>Ajustar</span>
        </button>
        <button
          type="button"
          onClick={() => handleStepZoom(-0.15)}
          aria-label="Diminuir zoom"
          className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
          title="Diminuir zoom"
        >
          <Minus className="h-3 w-3" />
        </button>
        <span className="tabular-nums-mono w-10 text-center text-[0.6875rem] text-ink-secondary">
          {Math.round(effectiveScale * 100)}%
        </span>
        <button
          type="button"
          onClick={() => handleStepZoom(0.15)}
          aria-label="Aumentar zoom"
          className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-3 hover:text-ink-primary"
          title="Aumentar zoom"
        >
          <Plus className="h-3 w-3" />
        </button>
        {headerTrailing}
      </div>
      <div
        ref={scrollHostRef}
        className={`relative overflow-auto bg-surface-2 p-3 ${className}`}
      >
        {status === "loading" && !hasRendered && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 text-xs text-ink-secondary">
            <Loader2 className="h-4 w-4 animate-spin text-accent" />
            <span>Renderizando PDF...</span>
          </div>
        )}
        {status === "error" && (
          <div className="absolute inset-0 flex items-center justify-center gap-2 bg-surface-2/90 p-4 text-xs text-status-err backdrop-blur-[1px]">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}
        <div ref={containerRef} />
      </div>
    </div>
  );
}
