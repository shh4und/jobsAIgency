import { AlertTriangle, CheckCircle2, Info, ShieldAlert, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { LiveLogDrawer, type LiveLogEntry } from "./components/LiveLogDrawer";
import { Sidebar, type NavView } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { ApiError, api } from "./lib/api";
import { useAppearance } from "./lib/appearance";
import {
  getBackendStatus,
  isTauri,
  notifyDesktop,
  restartBackend,
} from "./lib/tauri";
import type {
  BackendSidecarStatus,
  JobStatus,
  PipelineRunRequest,
  PipelineStatusResponse,
  PipelineSummary,
  ServerEvent,
  SummaryResponse,
  WsIncomingMessage,
} from "./lib/types";
import {
  createEventStream,
  type EventStreamClient,
  type WsConnectionState,
} from "./lib/ws";
import { CostsPage } from "./pages/CostsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { HitlReviewPage } from "./pages/HitlReviewPage";
import { JobsPage } from "./pages/JobsPage";
import { ProfilePage } from "./pages/ProfilePage";
import { QuestionsPage } from "./pages/QuestionsPage";
import { SessionsPage } from "./pages/SessionsPage";
import { SettingsPage, type SettingsTab } from "./pages/SettingsPage";

const LOG_BUFFER_LIMIT = 500;
const DEFAULT_BROWSER_URL = "https://www.linkedin.com/jobs/";

interface ToastBanner {
  id: number;
  kind: "info" | "success" | "warning" | "error";
  title: string;
  body?: string;
  actionLabel?: string;
  onAction?: () => void;
}

function mergeSummary(
  prev: SummaryResponse | null,
  incoming: PipelineSummary,
): SummaryResponse {
  return {
    counts: incoming.counts,
    total_jobs: incoming.total_jobs,
    applied_today: incoming.applied_today,
    avg_match_score: incoming.avg_match_score,
    avg_ats_score: incoming.avg_ats_score,
    pending_questions:
      incoming.pending_questions ?? prev?.pending_questions ?? 0,
    max_daily_applications:
      incoming.max_daily_applications ?? prev?.max_daily_applications ?? 0,
  };
}

function serverEventToLogEntry(
  event: ServerEvent,
  nextId: () => number,
): LiveLogEntry | null {
  switch (event.type) {
    case "log":
      return {
        id: nextId(),
        ts: event.payload.ts || event.ts,
        level: event.payload.level || "INFO",
        logger: event.payload.logger || "backend",
        message: event.payload.message || "",
        extras: event.payload.extras,
        exc_info: event.payload.exc_info,
      };
    case "task_started":
      return {
        id: nextId(),
        ts: event.ts,
        level: "INFO",
        logger: "pipeline",
        message: `Etapa "${event.payload.step}" iniciada (task ${event.payload.task_id})`,
      };
    case "task_finished":
      return {
        id: nextId(),
        ts: event.ts,
        level: "INFO",
        logger: "pipeline",
        message: `Etapa "${event.payload.step}" concluída com sucesso.`,
        extras: event.payload.report ?? undefined,
      };
    case "task_failed":
      return {
        id: nextId(),
        ts: event.ts,
        level: "ERROR",
        logger: "pipeline",
        message: `Etapa "${event.payload.step}" falhou: ${event.payload.error ?? "erro desconhecido"}`,
      };
    case "task_cancelled":
      return {
        id: nextId(),
        ts: event.ts,
        level: "WARNING",
        logger: "pipeline",
        message: `Etapa "${event.payload.step}" cancelada.`,
      };
    case "hitl_pending":
      return {
        id: nextId(),
        ts: event.ts,
        level: "WARNING",
        logger: "hitl",
        message: `Revisão HITL necessária: ${event.payload.title || "Vaga"} (${event.payload.company || "Empresa"}) — ${event.payload.hitl_reason || "verifique o formulário"}`,
      };
    case "db_updated":
      return null;
  }
}

export default function App() {
  const inTauri = isTauri();

  const [activeView, setActiveView] = useState<NavView>("dashboard");
  const [jobsInitialStatus, setJobsInitialStatus] = useState<JobStatus | "ALL">(
    "ALL",
  );
  const [settingsInitialTab, setSettingsInitialTab] =
    useState<SettingsTab>("accounts");
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(
    null,
  );

  const [wsState, setWsState] = useState<WsConnectionState>("disconnected");
  const [summary, setSummary] = useState<SummaryResponse | null>(null);
  const [pipeline, setPipeline] = useState<PipelineStatusResponse | null>(null);
  const [loadingInitial, setLoadingInitial] = useState(true);
  const [logs, setLogs] = useState<LiveLogEntry[]>([]);
  const [logDrawerOpen, setLogDrawerOpen] = useState(false);

  const [sidecarStatus, setSidecarStatus] =
    useState<BackendSidecarStatus | null>(null);
  const [restartingBackend, setRestartingBackend] = useState(false);
  const [launchingBrowser, setLaunchingBrowser] = useState(false);
  const [runningQuickPipeline, setRunningQuickPipeline] = useState(false);
  const [cancellingPipeline, setCancellingPipeline] = useState(false);

  const [refreshSignal, setRefreshSignal] = useState(0);
  const [toast, setToast] = useState<ToastBanner | null>(null);

  const logIdRef = useRef(1);
  const toastIdRef = useRef(1);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const streamRef = useRef<EventStreamClient | null>(null);

  const nextLogId = useCallback(() => {
    const id = logIdRef.current;
    logIdRef.current += 1;
    return id;
  }, []);

  const showToast = useCallback(
    (banner: Omit<ToastBanner, "id">, durationMs = 5500) => {
      if (toastTimerRef.current !== null) {
        clearTimeout(toastTimerRef.current);
      }
      const id = toastIdRef.current;
      toastIdRef.current += 1;
      setToast({ ...banner, id });
      toastTimerRef.current = setTimeout(() => {
        setToast((current) => (current?.id === id ? null : current));
      }, durationMs);
    },
    [],
  );

  const appendLogs = useCallback((entries: LiveLogEntry[]) => {
    if (entries.length === 0) return;
    setLogs((prev) => {
      const next = [...prev, ...entries];
      if (next.length > LOG_BUFFER_LIMIT) {
        return next.slice(next.length - LOG_BUFFER_LIMIT);
      }
      return next;
    });
  }, []);

  const refreshCoreData = useCallback(async () => {
    const [summaryResult, pipelineResult] = await Promise.allSettled([
      api.getSummary(),
      api.getPipelineStatus(),
    ]);
    if (summaryResult.status === "fulfilled") {
      setSummary(summaryResult.value);
    }
    if (pipelineResult.status === "fulfilled") {
      setPipeline(pipelineResult.value);
    }
    if (inTauri) {
      const status = await getBackendStatus().catch(() => null);
      if (status) setSidecarStatus(status);
    }
    setLoadingInitial(false);
  }, [inTauri]);

  const handleSummaryChanged = useCallback(() => {
    void api
      .getSummary()
      .then((res) => setSummary(res))
      .catch(() => {});
    setRefreshSignal((n) => n + 1);
  }, []);

  // Initial load + WebSocket event stream subscription
  useEffect(() => {
    void refreshCoreData();

    const stream = createEventStream({ history: 150 });
    streamRef.current = stream;

    const unsubState = stream.onStateChange((nextState) => {
      setWsState(nextState);
      if (nextState === "connected") {
        void refreshCoreData();
      } else if (inTauri) {
        void getBackendStatus()
          .then((st) => {
            if (st) setSidecarStatus(st);
          })
          .catch(() => {});
      }
    });

    const unsubMessage = stream.onMessage((message: WsIncomingMessage) => {
      if (message.type === "pong") return;

      if (message.type === "hello") {
        setSummary((prev) => mergeSummary(prev, message.payload.summary));
        setPipeline(message.payload.pipeline);
        setLoadingInitial(false);

        if (message.payload.summary.max_daily_applications === undefined) {
          void api
            .getSummary()
            .then((full) => setSummary(full))
            .catch(() => {});
        }

        const initialEntries: LiveLogEntry[] = [];
        for (const ev of message.payload.recent_events ?? []) {
          const converted = serverEventToLogEntry(ev, nextLogId);
          if (converted) initialEntries.push(converted);
        }
        if (initialEntries.length > 0) {
          setLogs(initialEntries.slice(-LOG_BUFFER_LIMIT));
        }
        return;
      }

      const logEntry = serverEventToLogEntry(message, nextLogId);
      if (logEntry) {
        appendLogs([logEntry]);
      }

      switch (message.type) {
        case "db_updated": {
          setSummary((prev) => mergeSummary(prev, message.payload.summary));
          setRefreshSignal((n) => n + 1);
          break;
        }
        case "task_started": {
          setPipeline((prev) => ({
            running: true,
            active: message.payload,
            recent: prev?.recent ?? [],
          }));
          if (message.payload.session_id) {
            setSelectedSessionId(message.payload.session_id);
          }
          break;
        }
        case "task_finished": {
          setSummary((prev) => mergeSummary(prev, message.payload.summary));
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          showToast({
            kind: "success",
            title: `Etapa "${message.payload.step}" concluída`,
          });
          break;
        }
        case "task_failed": {
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          showToast({
            kind: "error",
            title: `Falha na etapa "${message.payload.step}"`,
            body: message.payload.error ?? undefined,
          });
          break;
        }
        case "task_cancelled": {
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          showToast({
            kind: "warning",
            title: `Etapa "${message.payload.step}" cancelada`,
          });
          break;
        }
        case "hitl_pending": {
          const title = message.payload.title || "Vaga sem título";
          const company = message.payload.company || "Empresa não informada";
          const reason =
            message.payload.hitl_reason || "Intervenção humana necessária.";

          void notifyDesktop(
            `Job Agent · Revisão HITL`,
            `${title} (${company}) — ${reason}`,
          ).catch(() => {});

          showToast(
            {
              kind: "warning",
              title: `Revisão HITL: ${title}`,
              body: `${company} — ${reason}`,
              actionLabel: "Revisar agora",
              onAction: () => setActiveView("hitl"),
            },
            9000,
          );

          void api
            .getSummary()
            .then((res) => setSummary(res))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          break;
        }
        case "log":
          break;
      }
    });

    stream.connect();

    return () => {
      unsubState();
      unsubMessage();
      stream.disconnect();
      streamRef.current = null;
      if (toastTimerRef.current !== null) {
        clearTimeout(toastTimerRef.current);
      }
    };
  }, [appendLogs, inTauri, nextLogId, refreshCoreData, showToast]);

  const handleLaunchBrowser = useCallback(
    async (url?: string) => {
      setLaunchingBrowser(true);
      try {
        const targetUrl = url?.trim() || DEFAULT_BROWSER_URL;
        await api.launchBrowser({ url: targetUrl });
        showToast({
          kind: "info",
          title: "Chromium iniciado",
          body: targetUrl,
        });
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Não foi possível abrir o Chromium.";
        showToast({
          kind: "error",
          title: "Erro ao abrir Chromium",
          body: msg,
        });
        throw err;
      } finally {
        setLaunchingBrowser(false);
      }
    },
    [showToast],
  );

  const handleRunStep = useCallback(
    async (request: PipelineRunRequest) => {
      const task = await api.runPipelineStep(request);
      setPipeline((prev) => ({
        running: true,
        active: task,
        recent: prev?.recent ?? [],
      }));
      if (task.session_id) {
        setSelectedSessionId(task.session_id);
      }
      const isSeq = Array.isArray(request.steps) && request.steps.length > 1;
      const stepLabel = isSeq
        ? request.steps!.join(" → ")
        : (request.step ?? task.step);
      showToast({
        kind: "info",
        title: isSeq
          ? `Sequência "${stepLabel}" iniciada`
          : `Etapa "${stepLabel}" iniciada`,
      });
    },
    [showToast],
  );

  const handleQuickRunPipeline = useCallback(async () => {
    setRunningQuickPipeline(true);
    try {
      await handleRunStep({ step: "pipeline" });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Não foi possível iniciar o pipeline.";
      showToast({ kind: "error", title: "Erro ao iniciar pipeline", body: msg });
    } finally {
      setRunningQuickPipeline(false);
    }
  }, [handleRunStep, showToast]);

  const handleCancelPipeline = useCallback(async () => {
    setCancellingPipeline(true);
    try {
      const res = await api.cancelPipeline();
      if (res.cancelled) {
        showToast({
          kind: "warning",
          title: "Cancelamento solicitado ao backend",
        });
      } else {
        showToast({
          kind: "info",
          title: res.reason || "Nenhuma execução ativa para cancelar",
        });
      }
      const st = await api.getPipelineStatus().catch(() => null);
      if (st) setPipeline(st);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Erro ao cancelar execução.";
      showToast({ kind: "error", title: "Erro ao cancelar", body: msg });
    } finally {
      setCancellingPipeline(false);
    }
  }, [showToast]);

  const handleRestartBackend = useCallback(async () => {
    setRestartingBackend(true);
    try {
      if (inTauri) {
        await restartBackend();
      }
      streamRef.current?.disconnect();
      streamRef.current?.connect();
      await refreshCoreData();
      showToast({
        kind: "info",
        title: inTauri
          ? "Sidecar do backend reiniciado"
          : "Tentando reconectar ao backend",
      });
    } catch (err) {
      showToast({
        kind: "error",
        title: "Falha ao reiniciar backend",
        body: err instanceof Error ? err.message : undefined,
      });
    } finally {
      setRestartingBackend(false);
    }
  }, [inTauri, refreshCoreData, showToast]);

  const handleRunApplyRetryHitl = useCallback(
    async (jobId: string) => {
      await handleRunStep({
        step: "apply",
        retry_hitl: true,
        job_id: jobId,
      });
    },
    [handleRunStep],
  );

  const handleNavigateToJobs = useCallback((status: JobStatus | "ALL" = "ALL") => {
    setJobsInitialStatus(status);
    setActiveView("jobs");
  }, []);

  const handleNavigateToSession = useCallback((sessionId: string) => {
    setSelectedSessionId(sessionId);
    setActiveView("sessions");
  }, []);

  const handleNavigateToSettings = useCallback(
    (tab: SettingsTab = "accounts") => {
      setSettingsInitialTab(tab);
      setActiveView("settings");
    },
    [],
  );

  const { prefs: appearance, toggleSidebar } = useAppearance();

  // Global keyboard shortcuts: Ctrl+` toggles LiveLogDrawer, Ctrl+B toggles Sidebar
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey && !e.shiftKey && !e.altKey && (e.key === "`" || e.code === "Backquote")) {
        e.preventDefault();
        setLogDrawerOpen((open) => !open);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "b") {
        e.preventDefault();
        toggleSidebar();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [toggleSidebar]);

  const hitlCount = summary?.counts.HITL_PENDING ?? 0;
  const pendingQuestionsCount = summary?.pending_questions ?? 0;
  const totalJobs = summary?.total_jobs ?? 0;
  const effectiveSessionId =
    selectedSessionId ?? pipeline?.active?.session_id ?? null;

  return (
    <div className="surface-grain flex h-full w-full overflow-hidden bg-canvas text-ink-primary">
      <Sidebar
        activeView={activeView}
        onSelectView={setActiveView}
        hitlCount={hitlCount}
        pendingQuestionsCount={pendingQuestionsCount}
        totalJobs={totalJobs}
        wsState={wsState}
        sidecarStatus={sidecarStatus}
        inTauri={inTauri}
        restartingBackend={restartingBackend}
        pipelineRunning={Boolean(pipeline?.running)}
        launchingBrowser={launchingBrowser}
        collapsed={appearance.sidebarCollapsed}
        onToggleCollapsed={toggleSidebar}
        onRestartBackend={() => void handleRestartBackend()}
        onLaunchChromium={() => void handleLaunchBrowser().catch(() => {})}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopBar
          activeView={activeView}
          pipeline={pipeline}
          wsState={wsState}
          launchingBrowser={launchingBrowser}
          runningQuickPipeline={runningQuickPipeline}
          cancellingPipeline={cancellingPipeline}
          onRunPipeline={() => void handleQuickRunPipeline()}
          onCancelPipeline={() => void handleCancelPipeline()}
          onLaunchChromium={() => void handleLaunchBrowser().catch(() => {})}
          onOpenSession={handleNavigateToSession}
        />

        {/* Main view viewport */}
        <main className="relative min-h-0 flex-1 overflow-hidden">
          {activeView === "dashboard" && (
            <DashboardPage
              summary={summary}
              pipeline={pipeline}
              loading={loadingInitial}
              onNavigateToJobs={handleNavigateToJobs}
              onNavigateToHitl={() => setActiveView("hitl")}
              onNavigateToSession={handleNavigateToSession}
              onRunStep={handleRunStep}
              onCancelPipeline={handleCancelPipeline}
              onRefresh={refreshCoreData}
            />
          )}

          {activeView === "jobs" && (
            <JobsPage
              initialStatus={jobsInitialStatus}
              summary={summary}
              refreshSignal={refreshSignal}
              onLaunchBrowser={(url) => handleLaunchBrowser(url)}
              onSummaryChanged={handleSummaryChanged}
              onRunStep={handleRunStep}
              onNavigateToSettings={handleNavigateToSettings}
            />
          )}

          {activeView === "hitl" && (
            <HitlReviewPage
              refreshSignal={refreshSignal}
              pipelineRunning={Boolean(pipeline?.running)}
              onLaunchBrowser={(url) => handleLaunchBrowser(url)}
              onRunApplyRetryHitl={handleRunApplyRetryHitl}
              onSummaryChanged={handleSummaryChanged}
            />
          )}

          {activeView === "questions" && (
            <QuestionsPage
              refreshSignal={refreshSignal}
              onSummaryChanged={handleSummaryChanged}
            />
          )}

          {activeView === "sessions" && (
            <SessionsPage activeSessionId={effectiveSessionId} />
          )}

          {activeView === "costs" && (
            <CostsPage
              refreshSignal={refreshSignal}
              onNavigateToSession={handleNavigateToSession}
            />
          )}

          {activeView === "profile" && <ProfilePage />}

          {activeView === "settings" && (
            <SettingsPage
              initialTab={settingsInitialTab}
              onLaunchBrowser={(url: string) => handleLaunchBrowser(url)}
              onNavigateToProfile={() => setActiveView("profile")}
            />
          )}

          {/* Floating Toast */}
          {toast && (
            <div
              role="status"
              className={`panel-elevated absolute bottom-4 right-4 z-30 flex max-w-sm items-start gap-2.5 rounded-[var(--radius-card)] p-3.5 shadow-xl shadow-black/25 ${
                toast.kind === "error"
                  ? "border-status-err/45"
                  : toast.kind === "warning"
                    ? "border-status-warn/45"
                    : toast.kind === "success"
                      ? "border-status-ok/45"
                      : "border-hairline-strong"
              }`}
            >
              {toast.kind === "error" ? (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-status-err" />
              ) : toast.kind === "warning" ? (
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-status-warn" />
              ) : toast.kind === "success" ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-status-ok" />
              ) : (
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
              )}

              <div className="min-w-0 flex-1 text-xs">
                <div className="font-medium text-ink-primary">{toast.title}</div>
                {toast.body && (
                  <p className="mt-0.5 line-clamp-2 text-xs text-ink-secondary">
                    {toast.body}
                  </p>
                )}
                {toast.actionLabel && toast.onAction && (
                  <button
                    type="button"
                    onClick={() => {
                      toast.onAction?.();
                      setToast(null);
                    }}
                    className="mt-2 rounded-[var(--radius-control)] border border-status-warn/40 bg-status-warn/15 px-2 py-0.5 text-xs font-medium text-status-warn-fg hover:bg-status-warn/25"
                  >
                    {toast.actionLabel}
                  </button>
                )}
              </div>

              <button
                type="button"
                onClick={() => setToast(null)}
                aria-label="Fechar notificação"
                className="shrink-0 text-ink-muted hover:text-ink-primary"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </main>

        <LiveLogDrawer
          logs={logs}
          isOpen={logDrawerOpen}
          onToggle={() => setLogDrawerOpen((open) => !open)}
          onClear={() => setLogs([])}
          wsState={wsState}
        />
      </div>
    </div>
  );
}
