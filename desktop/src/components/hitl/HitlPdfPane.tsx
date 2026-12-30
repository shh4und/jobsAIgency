import { FileText, RefreshCw } from "lucide-react";
import type { JobDetail } from "../../lib/types";
import { PdfViewer } from "../PdfViewer";

export interface HitlPdfPaneProps {
  detail: JobDetail;
  pdfUrl: string;
  canReexportPdf: boolean;
  reexportingPdf: boolean;
  onReexportPdf: () => void;
}

export function HitlPdfPane({
  detail,
  pdfUrl,
  canReexportPdf,
  reexportingPdf,
  onReexportPdf,
}: HitlPdfPaneProps) {
  const headerLeading = (
    <div
      title={detail.pdf_path ?? `curriculo_${detail.id}.pdf`}
      className="flex min-w-0 items-center gap-1.5"
    >
      <FileText className="h-3.5 w-3.5 shrink-0 text-accent" />
      <span className="truncate text-xs font-medium text-ink-primary">
        Currículo PDF
      </span>
    </div>
  );

  if (!detail.has_pdf) {
    return (
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-surface-1/30">
        <div className="flex min-h-9 shrink-0 items-center justify-between border-b border-hairline bg-surface-1 px-3 py-1.5">
          {headerLeading}
        </div>
        <div className="flex flex-1 flex-col items-center justify-center p-6 text-center">
          <FileText className="h-7 w-7 text-ink-muted" />
          <p className="mt-2 text-xs font-medium text-ink-secondary">
            Nenhum PDF gerado para esta vaga
          </p>
          <p className="mt-1 max-w-xs text-xs text-ink-muted">
            Execute a etapa <code className="text-ink-primary">build-cv</code>{" "}
            para gerar o currículo adaptado antes de aplicar.
          </p>
          {canReexportPdf && (
            <button
              type="button"
              disabled={reexportingPdf}
              onClick={onReexportPdf}
              className="mt-3 inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 text-accent ${
                  reexportingPdf ? "animate-spin" : ""
                }`}
              />
              <span>
                {reexportingPdf ? "Re-exportando..." : "Re-exportar PDF"}
              </span>
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
      <PdfViewer
        key={detail.id}
        url={pdfUrl}
        className="min-h-0 flex-1"
        fill
        headerLeading={headerLeading}
      />
    </div>
  );
}
