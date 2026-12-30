import { Check, Copy } from "lucide-react";
import { useEffect, useState } from "react";
import type { JobDetail } from "../../lib/types";

export type HitlJdSubTab = "jd" | "triage";

export interface HitlJdPaneProps {
  detail: JobDetail;
  copiedJd: boolean;
  onCopyJd: () => void;
  style?: React.CSSProperties;
  className?: string;
}

export function HitlJdPane({
  detail,
  copiedJd,
  onCopyJd,
  style,
  className = "",
}: HitlJdPaneProps) {
  const [activeTab, setActiveTab] = useState<HitlJdSubTab>("jd");

  const missingCount = detail.missing_requirements.length;
  const hasTriageContent = Boolean(detail.triage_reasoning || missingCount > 0);

  // If switching to a job without triage data while on the triage tab, fall back to JD
  useEffect(() => {
    if (!hasTriageContent && activeTab === "triage") {
      setActiveTab("jd");
    }
  }, [detail.id, hasTriageContent, activeTab]);

  return (
    <div
      style={style}
      className={`flex min-h-0 min-w-0 flex-col overflow-hidden bg-canvas ${className}`}
    >
      {/* Single unified pane header (matches PdfViewer min-h-9 toolbar) */}
      <div className="flex min-h-9 shrink-0 items-center justify-between gap-2 border-b border-hairline bg-surface-1 px-3 py-1">
        <div
          role="tablist"
          aria-label="Conteúdo da vaga"
          className="inline-flex items-center gap-1"
        >
          <button
            type="button"
            role="tab"
            id="hitl-tab-jd"
            aria-selected={activeTab === "jd"}
            aria-controls="hitl-tabpanel-jd"
            title={`Job Description (${detail.raw_jd_length} caracteres)`}
            onClick={() => setActiveTab("jd")}
            className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
              activeTab === "jd"
                ? "bg-surface-2 text-ink-primary"
                : "text-ink-muted hover:text-ink-primary"
            }`}
          >
            <span>Job Description</span>
          </button>

          <button
            type="button"
            role="tab"
            id="hitl-tab-triage"
            aria-selected={activeTab === "triage"}
            aria-controls="hitl-tabpanel-triage"
            onClick={() => setActiveTab("triage")}
            className={`inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1 text-xs font-medium transition-colors ${
              activeTab === "triage"
                ? "bg-surface-2 text-ink-primary"
                : "text-ink-muted hover:text-ink-primary"
            }`}
          >
            <span>Triagem &amp; Gaps</span>
            {missingCount > 0 && (
              <span className="tabular-nums-mono rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/15 px-1.5 py-0.5 text-[0.625rem] font-medium leading-none text-status-warn-fg">
                {missingCount}
              </span>
            )}
          </button>
        </div>

        {detail.raw_jd && (
          <button
            type="button"
            onClick={onCopyJd}
            className="inline-flex shrink-0 items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2 py-0.5 text-[0.6875rem] text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
          >
            {copiedJd ? (
              <>
                <Check className="h-3 w-3 text-status-ok" />
                <span>Copiado</span>
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" />
                <span>Copiar JD</span>
              </>
            )}
          </button>
        )}
      </div>

      {/* Tab content */}
      {activeTab === "jd" ? (
        <div
          id="hitl-tabpanel-jd"
          role="tabpanel"
          aria-labelledby="hitl-tab-jd"
          className="flex-1 overflow-y-auto p-5"
        >
          {detail.raw_jd ? (
            <div className="editorial-prose whitespace-pre-wrap text-sm text-ink-primary">
              {detail.raw_jd}
            </div>
          ) : (
            <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
              JD indisponível para esta vaga.
            </div>
          )}
        </div>
      ) : (
        <div
          id="hitl-tabpanel-triage"
          role="tabpanel"
          aria-labelledby="hitl-tab-triage"
          className="flex-1 space-y-5 overflow-y-auto p-5"
        >
          {!hasTriageContent ? (
            <div className="rounded-[var(--radius-control)] border border-dashed border-hairline bg-surface-1/40 p-4 text-center text-xs text-ink-muted">
              Nenhum raciocínio de triagem ou requisito ausente registrado para esta vaga.
            </div>
          ) : (
            <>
              {detail.triage_reasoning && (
                <div className="border-b border-hairline pb-4 last:border-b-0 last:pb-0">
                  <h3 className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                    Raciocínio da Triagem
                  </h3>
                  <p className="editorial-prose mt-2 whitespace-pre-wrap text-sm text-ink-primary">
                    {detail.triage_reasoning}
                  </p>
                </div>
              )}

              {missingCount > 0 && (
                <div>
                  <h3 className="text-[0.6875rem] font-medium uppercase tracking-wider text-ink-muted">
                    Requisitos Ausentes ({missingCount})
                  </h3>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {detail.missing_requirements.map((req, idx) => (
                      <span
                        key={`${req}-${idx}`}
                        className="rounded-[var(--radius-control)] border border-status-warn/30 bg-status-warn/12 px-2 py-0.5 text-xs text-status-warn-fg"
                      >
                        {req}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
