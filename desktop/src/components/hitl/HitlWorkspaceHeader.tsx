import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Copy,
  ExternalLink,
  FileText,
  Globe,
  Loader2,
  MoreHorizontal,
  PanelLeftOpen,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { HitlOrigin } from "../../lib/hitlParser";
import type { JobDetail } from "../../lib/types";
import { DuplicateBadge } from "../DuplicateBadge";
import { PlatformBadge, StatusBadge } from "../StatusBadge";
import { HitlDecisionPopover } from "./HitlDecisionPopover";

export type HitlWorkspaceMode = "split" | "jd" | "pdf";

type ActiveOverlay = "applied" | "approve" | "discard" | "chromium" | "more" | null;

export interface HitlWorkspaceHeaderProps {
  detail: JobDetail;
  hitlOrigin: HitlOrigin;
  queueCollapsed: boolean;
  onExpandQueue: () => void;
  currentIndex: number;
  queueLength: number;
  onSelectPrev: () => void;
  onSelectNext: () => void;
  workspaceMode: HitlWorkspaceMode;
  onWorkspaceModeChange: (mode: HitlWorkspaceMode) => void;
  busyAction: "applied" | "approve" | "discard" | "retry" | "browser" | null;
  pipelineRunning: boolean;
  reexportingPdf: boolean;
  canReexportPdf: boolean;
  dismissingDuplicate: boolean;
  onDismissDuplicate: () => void;
  onOpenChromium: (urlOverride?: string) => void;
  onConfirmApplied: (notes?: string) => Promise<void>;
  onConfirmApprove: (notes?: string) => Promise<void>;
  onConfirmDiscard: (notes?: string) => Promise<void>;
  onRetryHitl: () => void;
  onReexportPdf: () => void;
  onOpenPdfInChromium: () => void;
  onCopyJd: () => void;
  onCopyPdfPath: () => void;
  copiedJd: boolean;
  onOverlayOpenChange?: (open: boolean) => void;
}

export function HitlWorkspaceHeader({
  detail,
  hitlOrigin,
  queueCollapsed,
  onExpandQueue,
  currentIndex,
  queueLength,
  onSelectPrev,
  onSelectNext,
  workspaceMode,
  onWorkspaceModeChange,
  busyAction,
  pipelineRunning,
  reexportingPdf,
  canReexportPdf,
  dismissingDuplicate,
  onDismissDuplicate,
  onOpenChromium,
  onConfirmApplied,
  onConfirmApprove,
  onConfirmDiscard,
  onRetryHitl,
  onReexportPdf,
  onOpenPdfInChromium,
  onCopyJd,
  onCopyPdfPath,
  copiedJd,
  onOverlayOpenChange,
}: HitlWorkspaceHeaderProps) {
  const [activeOverlay, setActiveOverlay] = useState<ActiveOverlay>(null);
  const [menuPos, setMenuPos] = useState<{ left: number; top: number } | null>(
    null,
  );

  const chromiumMenuTriggerRef = useRef<HTMLButtonElement | null>(null);
  const moreMenuTriggerRef = useRef<HTMLButtonElement | null>(null);
  const menuPanelRef = useRef<HTMLDivElement | null>(null);

  const hasDistinctCanonicalUrl = Boolean(
    detail.hitl_url && detail.hitl_url !== detail.canonical_url,
  );

  // Reset overlays when switching jobs
  useEffect(() => {
    setActiveOverlay(null);
  }, [detail.id]);

  useEffect(() => {
    onOverlayOpenChange?.(activeOverlay !== null);
  }, [activeOverlay, onOverlayOpenChange]);

  // Position portal dropdown for "chromium" or "more" menus
  useLayoutEffect(() => {
    if (activeOverlay !== "chromium" && activeOverlay !== "more") {
      setMenuPos(null);
      return;
    }
    const trigger =
      activeOverlay === "chromium"
        ? chromiumMenuTriggerRef.current
        : moreMenuTriggerRef.current;
    if (!trigger) return;
    const r = trigger.getBoundingClientRect();
    const width = activeOverlay === "chromium" ? 228 : 236;
    const left = Math.max(
      8,
      Math.min(r.right - width, window.innerWidth - width - 8),
    );
    setMenuPos({ left, top: r.bottom + 6 });
  }, [activeOverlay]);

  useEffect(() => {
    if (activeOverlay !== "chromium" && activeOverlay !== "more") return;

    function onMouseDown(e: MouseEvent) {
      const target = e.target as Node;
      if (
        chromiumMenuTriggerRef.current?.contains(target) ||
        moreMenuTriggerRef.current?.contains(target) ||
        menuPanelRef.current?.contains(target)
      ) {
        return;
      }
      setActiveOverlay(null);
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.stopPropagation();
        const prev = activeOverlay;
        setActiveOverlay(null);
        if (prev === "chromium") chromiumMenuTriggerRef.current?.focus();
        if (prev === "more") moreMenuTriggerRef.current?.focus();
      }
    }

    function onResize() {
      setActiveOverlay(null);
    }

    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onResize);
    };
  }, [activeOverlay]);

  const hasSecondaryActions = Boolean(
    canReexportPdf || detail.has_pdf || detail.raw_jd,
  );

  return (
    <div className="shrink-0 space-y-2 border-b border-hairline bg-surface-1/80 px-4 py-2.5">
      {/* Row 1: Queue toggle/stepper + compact Job Title + Workspace Mode Switcher */}
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {queueCollapsed && (
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                onClick={onExpandQueue}
                aria-label="Expandir fila"
                title="Expandir fila (atalho: [)"
                className="inline-flex items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-2 p-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:text-ink-primary"
              >
                <PanelLeftOpen className="h-3.5 w-3.5" />
              </button>

              {queueLength > 0 && (
                <div className="inline-flex items-center rounded-[var(--radius-control)] border border-hairline bg-canvas text-xs">
                  <button
                    type="button"
                    disabled={currentIndex <= 0}
                    onClick={onSelectPrev}
                    aria-label="Vaga anterior"
                    title="Vaga anterior (atalho: k)"
                    className="p-1 text-ink-secondary transition-colors hover:text-ink-primary disabled:opacity-35"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </button>
                  <span className="tabular-nums-mono px-1 text-[0.6875rem] text-ink-secondary">
                    {currentIndex >= 0 ? currentIndex + 1 : 0}/{queueLength}
                  </span>
                  <button
                    type="button"
                    disabled={currentIndex < 0 || currentIndex >= queueLength - 1}
                    onClick={onSelectNext}
                    aria-label="Próxima vaga"
                    title="Próxima vaga (atalho: j)"
                    className="p-1 text-ink-secondary transition-colors hover:text-ink-primary disabled:opacity-35"
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
            </div>
          )}

          <h2
            title={`${detail.title || "Vaga sem título"} — ${detail.company || "Empresa não informada"}`}
            className="editorial-headline min-w-0 flex-1 truncate text-lg leading-snug text-ink-primary lg:text-xl"
          >
            {detail.title || "Vaga sem título"}{" "}
            <span className="editorial-byline text-sm font-normal lg:text-base">
              — {detail.company || "Empresa não informada"}
            </span>
          </h2>
        </div>

        {/* Workspace layout mode switcher — only shown when a PDF exists to compare */}
        {detail.has_pdf && (
          <div
            role="group"
            aria-label="Modo de visualização do workspace"
            className="inline-flex shrink-0 items-center rounded-[var(--radius-control)] border border-hairline bg-canvas p-0.5 text-xs"
          >
            {(
              [
                {
                  id: "split",
                  label: "Lado a lado",
                  title: "Lado a lado (atalho: 1)",
                  icon: Columns2,
                },
                {
                  id: "jd",
                  label: "JD",
                  title: "Apenas JD / Triagem (atalho: 2)",
                  icon: null,
                },
                {
                  id: "pdf",
                  label: "PDF",
                  title: "Apenas Currículo PDF (atalho: 3)",
                  icon: null,
                },
              ] as const
            ).map((mode) => {
              const active = workspaceMode === mode.id;
              const Icon = mode.icon;
              return (
                <button
                  key={mode.id}
                  type="button"
                  aria-pressed={active}
                  title={mode.title}
                  onClick={() => onWorkspaceModeChange(mode.id)}
                  className={`inline-flex items-center gap-1 rounded-[var(--radius-control)] px-2 py-0.5 font-medium transition-colors ${
                    active
                      ? "bg-surface-2 text-ink-primary"
                      : "text-ink-muted hover:text-ink-primary"
                  }`}
                >
                  {Icon && <Icon className="h-3 w-3" />}
                  <span>{mode.label}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Row 2: Metadata badges + Focused Decision & Browser Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={detail.status} size="xs" />
          <PlatformBadge platform={detail.source_platform} />
          {detail.match_score !== null && (
            <span className="tabular-nums-mono whitespace-nowrap text-xs text-ink-secondary">
              Match {detail.match_score}
            </span>
          )}
          {detail.ats_score !== null && (
            <span className="tabular-nums-mono whitespace-nowrap text-xs text-ink-secondary">
              · ATS {detail.ats_score}
            </span>
          )}
          {detail.possible_duplicate_of && (
            <DuplicateBadge
              duplicate={detail.possible_duplicate_of}
              size="xs"
              dismissing={dismissingDuplicate}
              onDismiss={onDismissDuplicate}
            />
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {/* Primary Chromium launch (split button if hitl_url !== canonical_url) */}
          <div className="inline-flex items-stretch">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => onOpenChromium()}
              title={
                hasDistinctCanonicalUrl
                  ? `Abre URL HITL (atalho: o): ${detail.hitl_url}`
                  : `Abre vaga no Chromium (atalho: o): ${detail.canonical_url}`
              }
              className={`inline-flex items-center gap-1.5 bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas transition-opacity hover:opacity-90 disabled:opacity-50 ${
                hasDistinctCanonicalUrl
                  ? "rounded-l-[var(--radius-control)]"
                  : "rounded-[var(--radius-control)]"
              }`}
            >
              {busyAction === "browser" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Globe className="h-3.5 w-3.5" />
              )}
              <span>Abrir Chromium</span>
            </button>
            {hasDistinctCanonicalUrl && (
              <button
                ref={chromiumMenuTriggerRef}
                type="button"
                disabled={busyAction !== null}
                aria-label="Outras opções do Chromium"
                aria-haspopup="menu"
                aria-expanded={activeOverlay === "chromium"}
                onClick={() =>
                  setActiveOverlay((prev) =>
                    prev === "chromium" ? null : "chromium",
                  )
                }
                className="inline-flex items-center justify-center rounded-r-[var(--radius-control)] border-l border-canvas/20 bg-ink-primary px-1.5 py-1.5 text-canvas transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                <ChevronDown className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {hitlOrigin === "apply" ? (
            <>
              {/* Confirmar envio (application attempts only) */}
              <HitlDecisionPopover
                variant="applied"
                open={activeOverlay === "applied"}
                onOpenChange={(next) =>
                  setActiveOverlay(next ? "applied" : null)
                }
                disabled={busyAction !== null}
                busy={busyAction === "applied"}
                onConfirm={onConfirmApplied}
              />

              {/* Retentar agente (application attempts only, kept visible directly in header) */}
              <button
                type="button"
                disabled={busyAction !== null || pipelineRunning}
                onClick={onRetryHitl}
                title={
                  pipelineRunning
                    ? "Aguarde a execução atual do pipeline terminar"
                    : "Executar apply --retry-hitl para esta vaga"
                }
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busyAction === "retry" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5 text-accent" />
                )}
                <span>Retentar agente</span>
              </button>
            </>
          ) : (
            /* Aprovada (triage HITL: JD_FETCHED -> TRIAGED_IN) */
            <HitlDecisionPopover
              variant="approve"
              open={activeOverlay === "approve"}
              onOpenChange={(next) =>
                setActiveOverlay(next ? "approve" : null)
              }
              disabled={busyAction !== null}
              busy={busyAction === "approve"}
              onConfirm={onConfirmApprove}
            />
          )}

          {/* Descartar (with mini-popover for optional note) */}
          <HitlDecisionPopover
            variant="discard"
            open={activeOverlay === "discard"}
            onOpenChange={(next) => setActiveOverlay(next ? "discard" : null)}
            disabled={busyAction !== null}
            busy={busyAction === "discard"}
            onConfirm={onConfirmDiscard}
          />

          {/* Secondary / Maintenance actions menu (•••) */}
          {hasSecondaryActions && (
            <button
              ref={moreMenuTriggerRef}
              type="button"
              aria-label="Mais ações"
              aria-haspopup="menu"
              aria-expanded={activeOverlay === "more"}
              title="Mais ações (PDF, JD)"
              onClick={() =>
                setActiveOverlay((prev) => (prev === "more" ? null : "more"))
              }
              className={`inline-flex items-center justify-center rounded-[var(--radius-control)] border p-1.5 transition-colors ${
                activeOverlay === "more"
                  ? "border-accent/55 bg-accent-subtle text-accent"
                  : "border-hairline bg-surface-2 text-ink-secondary hover:border-hairline-strong hover:text-ink-primary"
              }`}
            >
              <MoreHorizontal className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Portal menu for Chromium split button */}
      {activeOverlay === "chromium" &&
        menuPos &&
        createPortal(
          <div
            ref={menuPanelRef}
            role="menu"
            aria-label="Opções do Chromium"
            style={{
              position: "fixed",
              left: menuPos.left,
              top: menuPos.top,
              width: 228,
            }}
            className="z-[920] rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 py-1 text-xs shadow-xl shadow-black/30"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setActiveOverlay(null);
                onOpenChromium(detail.canonical_url);
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-primary transition-colors hover:bg-surface-2"
            >
              <ExternalLink className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
              <span className="truncate">Abrir link original da vaga</span>
            </button>
          </div>,
          document.body,
        )}

      {/* Portal menu for More Actions (•••) */}
      {activeOverlay === "more" &&
        menuPos &&
        createPortal(
          <div
            ref={menuPanelRef}
            role="menu"
            aria-label="Mais ações da vaga"
            style={{
              position: "fixed",
              left: menuPos.left,
              top: menuPos.top,
              width: 236,
            }}
            className="z-[920] rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 py-1 text-xs shadow-xl shadow-black/30"
          >
            {canReexportPdf && (
              <button
                type="button"
                role="menuitem"
                disabled={reexportingPdf}
                onClick={() => {
                  setActiveOverlay(null);
                  onReexportPdf();
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-primary transition-colors hover:bg-surface-2 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 shrink-0 text-accent ${
                    reexportingPdf ? "animate-spin" : ""
                  }`}
                />
                <span>
                  {reexportingPdf ? "Re-exportando PDF..." : "Re-exportar PDF"}
                </span>
              </button>
            )}

            {detail.has_pdf && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setActiveOverlay(null);
                  onOpenPdfInChromium();
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-primary transition-colors hover:bg-surface-2"
              >
                <Globe className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
                <span>Abrir PDF no Chromium</span>
              </button>
            )}

            {detail.raw_jd && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setActiveOverlay(null);
                  onCopyJd();
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-primary transition-colors hover:bg-surface-2"
              >
                {copiedJd ? (
                  <Check className="h-3.5 w-3.5 shrink-0 text-status-ok" />
                ) : (
                  <Copy className="h-3.5 w-3.5 shrink-0 text-ink-secondary" />
                )}
                <span>{copiedJd ? "JD copiada" : "Copiar JD"}</span>
              </button>
            )}

            {detail.has_pdf && (
              <>
                <div className="my-1 border-t border-hairline" />
                <button
                  type="button"
                  role="menuitem"
                  title={detail.pdf_path ?? `curriculo_${detail.id}.pdf`}
                  onClick={() => {
                    setActiveOverlay(null);
                    onCopyPdfPath();
                  }}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-ink-muted transition-colors hover:bg-surface-2 hover:text-ink-primary"
                >
                  <FileText className="h-3.5 w-3.5 shrink-0" />
                  <span className="truncate font-mono text-[0.6875rem]">
                    {detail.pdf_path ?? `curriculo_${detail.id}.pdf`}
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
