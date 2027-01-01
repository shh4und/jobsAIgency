import { useCallback, useEffect, useRef, useState } from "react";
import { AgentPromptDialog } from "./components/AgentPromptDialog";
import { LiveLogDrawer, type LiveLogEntry } from "./components/LiveLogDrawer";
import { Sidebar, type NavView } from "./components/Sidebar";
import { ToastStack } from "./components/ToastStack";
import { TopBar } from "./components/TopBar";
import {
  hasAiPipelineStep,
  type AgentPromptRequest,
} from "./lib/agentPrompts";
import { ApiError, api } from "./lib/api";
import { useAppearance } from "./lib/appearance";
import {
  pushNotification,
  useNotifications,
  type NotificationActionTarget,
} from "./lib/notifications";
import {
  getBackendStatus,
  isTauri,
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
import { MasterResumesPage } from "./pages/MasterResumesPage";
import { ProfilePage } from "./pages/ProfilePage";
import { QuestionsPage } from "./pages/QuestionsPage";
import { SessionsPage } from "./pages/SessionsPage";
import { SettingsPage, type SettingsTab } from "./pages/SettingsPage";

const LOG_BUFFER_LIMIT = 500;
const DEFAULT_BROWSER_URL = "https://www.linkedin.com/jobs/";

function mergeSummary(
  prev: SummaryResponse | null,
  incoming: PipelineSummary | null | undefined,
): SummaryResponse | null {
  if (!incoming || typeof incoming !== "object" || !incoming.counts) {
    return prev;
  }
  return {
    counts: incoming.counts,
    total_jobs: incoming.total_jobs,
    applied_today: incoming.applied_today,
    avg_match_score: incoming.avg_match_score,
    avg_ats_score: incoming.avg_ats_score,
    pending_questions:
      incoming.pending_questions ?? prev?.pending_questions ?? 0,
    platforms: incoming.platforms ?? prev?.platforms,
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
    case "question_pending":
      return {
        id: nextId(),
        ts: event.ts,
        level: "INFO",
        logger: "questions",
        message: `${event.payload.count} nova(s) pergunta(s) aberta(s) aguardando resposta.${event.payload.latest_question ? ` Ex.: ${event.payload.latest_question}` : ""}`,
      };
    case "daily_limit_reached":
      return {
        id: nextId(),
        ts: event.ts,
        level: "WARNING",
        logger: "apply",
        message: `Limite diário atingido: ${event.payload.applied_today}/${event.payload.max_daily_applications} candidaturas enviadas hoje.`,
      };
    case "expiring_jobs_alert":
      return {
        id: nextId(),
        ts: event.ts,
        level: "WARNING",
        logger: "jobs",
        message: `${event.payload.count} vaga(s) em CV Pronto/HITL expiram nas próximas ${event.payload.within_hours}h.`,
      };
    case "db_updated":
    case "settings_updated":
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
  const [cancellingPipeline, setCancellingPipeline] = useState(false);

  const [refreshSignal, setRefreshSignal] = useState(0);
  const [agentMode, setAgentMode] = useState(false);
  const [agentPromptRequest, setAgentPromptRequest] =
    useState<AgentPromptRequest | null>(null);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [profileDirty, setProfileDirty] = useState(false);
  const [pendingNav, setPendingNav] = useState<{
    sourceLabel: string;
    onConfirm: () => void;
  } | null>(null);
  const { toasts } = useNotifications();

  const logIdRef = useRef(1);
  const lastExpiringSignatureRef = useRef<string | null>(null);
  const streamRef = useRef<EventStreamClient | null>(null);

  const nextLogId = useCallback(() => {
    const id = logIdRef.current;
    logIdRef.current += 1;
    return id;
  }, []);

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
    const [summaryResult, pipelineResult, settingsResult] =
      await Promise.allSettled([
        api.getSummary(),
        api.getPipelineStatus(),
        typeof api.getSettings === "function"
          ? api.getSettings()
          : Promise.resolve(null),
      ]);
    if (summaryResult.status === "fulfilled") {
      setSummary(summaryResult.value);
    }
    if (pipelineResult.status === "fulfilled") {
      setPipeline(pipelineResult.value);
    }
    if (settingsResult.status === "fulfilled" && settingsResult.value) {
      setAgentMode(
        Boolean(
          settingsResult.value.agent_mode ||
            settingsResult.value.LLM_PROVIDER === "agent",
        ),
      );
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
        if (typeof message.payload.agent_mode === "boolean") {
          setAgentMode(message.payload.agent_mode);
        }
        setLoadingInitial(false);

        if (message.payload.summary?.max_daily_applications === undefined) {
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

        const expiring = message.payload.expiring_jobs ?? [];
        if (expiring.length > 0) {
          const sig = expiring
            .map((j) => `${j.id}:${j.expires_at}`)
            .sort()
            .join("|");
          if (sig !== lastExpiringSignatureRef.current) {
            lastExpiringSignatureRef.current = sig;
            const first = expiring[0];
            pushNotification(
              {
                category: "expiring_jobs_alert",
                kind: "warning",
                title: `${expiring.length} ${expiring.length === 1 ? "vaga expira" : "vagas expiram"} em breve (≤ 48h)`,
                body: first
                  ? `${first.title || "Vaga"}${first.company ? ` (${first.company})` : ""} · vence em ${first.hours_remaining}h`
                  : undefined,
                action: {
                  label: "Ver vagas prontas",
                  view: "jobs",
                  jobStatus: first?.status === "HITL_PENDING" ? "HITL_PENDING" : "CV_READY",
                },
              },
              { durationMs: 8500, desktop: true },
            );
          }
        }
        return;
      }

      const logEntry = serverEventToLogEntry(message, nextLogId);
      if (logEntry) {
        appendLogs([logEntry]);
      }

      switch (message.type) {
        case "db_updated": {
          if (message.payload?.summary) {
            setSummary((prev) => mergeSummary(prev, message.payload.summary));
          }
          setRefreshSignal((n) => n + 1);
          break;
        }
        case "settings_updated": {
          if (typeof message.payload?.agent_mode === "boolean") {
            setAgentMode(message.payload.agent_mode);
          } else if (message.payload?.LLM_PROVIDER) {
            setAgentMode(message.payload.LLM_PROVIDER === "agent");
          }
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
          if (message.payload?.summary) {
            setSummary((prev) => mergeSummary(prev, message.payload.summary));
          }
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          const duration =
            typeof message.payload.duration_seconds === "number"
              ? `Concluída em ${message.payload.duration_seconds.toFixed(1)}s.`
              : undefined;
          pushNotification(
            {
              category: "task_finished",
              kind: "success",
              title: `Etapa "${message.payload.step}" concluída`,
              body: duration,
              action: message.payload.session_id
                ? {
                    label: "Ver sessão",
                    view: "sessions",
                    sessionId: message.payload.session_id,
                  }
                : undefined,
            },
            { durationMs: 6000, desktop: true },
          );
          break;
        }
        case "task_failed": {
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          pushNotification(
            {
              category: "task_failed",
              kind: "error",
              title: `Falha na etapa "${message.payload.step}"`,
              body: message.payload.error ?? undefined,
              action: message.payload.session_id
                ? {
                    label: "Abrir logs",
                    view: "sessions",
                    sessionId: message.payload.session_id,
                  }
                : undefined,
            },
            { durationMs: 9000, desktop: true },
          );
          break;
        }
        case "task_cancelled": {
          void api
            .getPipelineStatus()
            .then((st) => setPipeline(st))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          pushNotification(
            {
              category: "system",
              kind: "warning",
              title: `Etapa "${message.payload.step}" cancelada`,
            },
            { durationMs: 5500 },
          );
          break;
        }
        case "hitl_pending": {
          const title = message.payload.title || "Vaga sem título";
          const company = message.payload.company || "Empresa não informada";
          const reason =
            message.payload.hitl_reason || "Intervenção humana necessária.";

          pushNotification(
            {
              category: "hitl_pending",
              kind: "warning",
              title: `Revisão HITL: ${title}`,
              body: `${company} — ${reason}`,
              action: {
                label: "Revisar agora",
                view: "hitl",
              },
            },
            { durationMs: 9500, desktop: true },
          );

          void api
            .getSummary()
            .then((res) => setSummary(res))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          break;
        }
        case "question_pending": {
          const count = message.payload.count || 1;
          pushNotification(
            {
              category: "question_pending",
              kind: "info",
              title: `${count} ${count === 1 ? "nova pergunta pendente" : "novas perguntas pendentes"}`,
              body: message.payload.latest_question
                ? `${message.payload.last_company ? `${message.payload.last_company}: ` : ""}${message.payload.latest_question}`
                : "Responda na central Q&A para o agente reutilizar automaticamente.",
              action: {
                label: "Responder Q&A",
                view: "questions",
              },
            },
            { durationMs: 8000, desktop: true },
          );
          void api
            .getSummary()
            .then((res) => setSummary(res))
            .catch(() => {});
          setRefreshSignal((n) => n + 1);
          break;
        }
        case "daily_limit_reached": {
          pushNotification(
            {
              category: "daily_limit_reached",
              kind: "warning",
              title: "Limite diário de aplicações atingido",
              body: `${message.payload.applied_today}/${message.payload.max_daily_applications} candidaturas registradas hoje.`,
              action: {
                label: "Ver Dashboard",
                view: "dashboard",
              },
            },
            { durationMs: 9000, desktop: true },
          );
          break;
        }
        case "expiring_jobs_alert": {
          const count = message.payload.count || 0;
          if (count > 0) {
            const first = message.payload.jobs?.[0];
            const sig = (message.payload.jobs ?? [])
              .map((j) => `${j.id}:${j.expires_at}`)
              .sort()
              .join("|");
            lastExpiringSignatureRef.current = sig;
            pushNotification(
              {
                category: "expiring_jobs_alert",
                kind: "warning",
                title: `${count} ${count === 1 ? "vaga expira" : "vagas expiram"} em ≤ ${message.payload.within_hours}h`,
                body: first
                  ? `${first.title || "Vaga"}${first.company ? ` (${first.company})` : ""} · vence em ${first.hours_remaining}h`
                  : undefined,
                action: {
                  label: "Ver vagas",
                  view: "jobs",
                  jobStatus: first?.status === "HITL_PENDING" ? "HITL_PENDING" : "CV_READY",
                },
              },
              { durationMs: 8500, desktop: true },
            );
          }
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
    };
  }, [appendLogs, inTauri, nextLogId, refreshCoreData]);

  const handleLaunchBrowser = useCallback(
    async (url?: string) => {
      setLaunchingBrowser(true);
      try {
        const targetUrl = url?.trim() || DEFAULT_BROWSER_URL;
        await api.launchBrowser({ url: targetUrl });
        pushNotification(
          {
            category: "system",
            kind: "info",
            title: "Chromium iniciado",
            body: targetUrl,
          },
          { recordInHistory: false },
        );
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Não foi possível abrir o Chromium.";
        pushNotification({
          category: "system",
          kind: "error",
          title: "Erro ao abrir Chromium",
          body: msg,
        });
        throw err;
      } finally {
        setLaunchingBrowser(false);
      }
    },
    [],
  );

  const handleRunStep = useCallback(
    async (request: PipelineRunRequest) => {
      if (agentMode && hasAiPipelineStep(request.step, request.steps)) {
        const steps = request.steps ?? (request.step ? [request.step] : []);
        const onlyStep = steps.length === 1 ? steps[0] : null;
        if (onlyStep === "triage") {
          setAgentPromptRequest(
            request.job_id
              ? { task: "triage_job", jobId: request.job_id }
              : { task: "triage_batch", maxJobs: request.max_jobs ?? null },
          );
        } else if (onlyStep === "build-cv") {
          setAgentPromptRequest(
            request.job_id
              ? { task: "tailor_job", jobId: request.job_id }
              : { task: "tailor_batch", maxJobs: request.max_jobs ?? null },
          );
        } else if (onlyStep === "apply") {
          setAgentPromptRequest({
            task: "apply_assist",
            jobId: request.job_id ?? null,
          });
        } else {
          setAgentPromptRequest({
            task: "pipeline_agent",
            jobId: request.job_id ?? null,
            maxJobs: request.max_jobs ?? null,
            steps: request.steps,
          });
        }
        return;
      }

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
      pushNotification(
        {
          category: "system",
          kind: "info",
          title: isSeq
            ? `Sequência "${stepLabel}" iniciada`
            : `Etapa "${stepLabel}" iniciada`,
        },
        { recordInHistory: false },
      );
    },
    [agentMode],
  );

  const handleCancelPipeline = useCallback(async () => {
    setCancellingPipeline(true);
    try {
      const res = await api.cancelPipeline();
      if (res.cancelled) {
        pushNotification(
          {
            category: "system",
            kind: "warning",
            title: "Cancelamento solicitado ao backend",
          },
          { recordInHistory: false },
        );
      } else {
        pushNotification(
          {
            category: "system",
            kind: "info",
            title: res.reason || "Nenhuma execução ativa para cancelar",
          },
          { recordInHistory: false },
        );
      }
      const st = await api.getPipelineStatus().catch(() => null);
      if (st) setPipeline(st);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Erro ao cancelar execução.";
      pushNotification({
        category: "system",
        kind: "error",
        title: "Erro ao cancelar",
        body: msg,
      });
    } finally {
      setCancellingPipeline(false);
    }
  }, []);

  const handleRestartBackend = useCallback(async () => {
    setRestartingBackend(true);
    try {
      if (inTauri) {
        await restartBackend();
      }
      streamRef.current?.disconnect();
      streamRef.current?.connect();
      await refreshCoreData();
      pushNotification(
        {
          category: "system",
          kind: "info",
          title: inTauri
            ? "Sidecar do backend reiniciado"
            : "Tentando reconectar ao backend",
        },
        { recordInHistory: false },
      );
    } catch (err) {
      pushNotification({
        category: "system",
        kind: "error",
        title: "Falha ao reiniciar backend",
        body: err instanceof Error ? err.message : undefined,
      });
    } finally {
      setRestartingBackend(false);
    }
  }, [inTauri, refreshCoreData]);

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

  const runWithUnsavedGuard = useCallback(
    (targetView: NavView, action: () => void) => {
      if (activeView === "settings" && settingsDirty && targetView !== "settings") {
        setPendingNav({
          sourceLabel: "Configurações (.env)",
          onConfirm: () => {
            setSettingsDirty(false);
            setPendingNav(null);
            action();
          },
        });
        return;
      }
      if (activeView === "profile" && profileDirty && targetView !== "profile") {
        setPendingNav({
          sourceLabel: "Perfil do Candidato",
          onConfirm: () => {
            setProfileDirty(false);
            setPendingNav(null);
            action();
          },
        });
        return;
      }
      action();
    },
    [activeView, profileDirty, settingsDirty],
  );

  const handleSelectView = useCallback(
    (nextView: NavView) => {
      runWithUnsavedGuard(nextView, () => setActiveView(nextView));
    },
    [runWithUnsavedGuard],
  );

  const handleNavigateToJobs = useCallback(
    (status: JobStatus | "ALL" = "ALL") => {
      runWithUnsavedGuard("jobs", () => {
        setJobsInitialStatus(status);
        setActiveView("jobs");
      });
    },
    [runWithUnsavedGuard],
  );

  const handleNavigateToSession = useCallback(
    (sessionId: string) => {
      runWithUnsavedGuard("sessions", () => {
        setSelectedSessionId(sessionId);
        setActiveView("sessions");
      });
    },
    [runWithUnsavedGuard],
  );

  const handleNavigateToSettings = useCallback(
    (tab: SettingsTab = "accounts") => {
      runWithUnsavedGuard("settings", () => {
        setSettingsInitialTab(tab);
        setActiveView("settings");
      });
    },
    [runWithUnsavedGuard],
  );

  const handleNavigateNotificationAction = useCallback(
    (action: NotificationActionTarget) => {
      runWithUnsavedGuard(action.view, () => {
        if (action.view === "jobs" && action.jobStatus) {
          setJobsInitialStatus(action.jobStatus);
        }
        if (action.view === "sessions" && action.sessionId) {
          setSelectedSessionId(action.sessionId);
        }
        setActiveView(action.view);
      });
    },
    [runWithUnsavedGuard],
  );

  useEffect(() => {
    if (!pendingNav) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setPendingNav(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingNav]);

  useEffect(() => {
    const hasUnsaved =
      (activeView === "settings" && settingsDirty) ||
      (activeView === "profile" && profileDirty);
    if (!hasUnsaved) return;
    function onBeforeUnload(e: BeforeUnloadEvent) {
      e.preventDefault();
      e.returnValue = "";
    }
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [activeView, profileDirty, settingsDirty]);

  const { prefs: appearance, toggleSidebar } = useAppearance();

  // Auto-refresh when returning to the window while Coding Agent mode is active
  useEffect(() => {
    if (!agentMode) return;
    let lastRefresh = 0;
    const triggerRefresh = () => {
      const now = Date.now();
      if (now - lastRefresh < 1500) return;
      lastRefresh = now;
      void refreshCoreData();
      setRefreshSignal((n) => n + 1);
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") triggerRefresh();
    };
    window.addEventListener("focus", triggerRefresh);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("focus", triggerRefresh);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [agentMode, refreshCoreData]);

  // Automatically collapse LiveLogDrawer when navigating to SessionsPage (avoids stacked log consoles)
  useEffect(() => {
    if (activeView === "sessions") {
      setLogDrawerOpen(false);
    }
  }, [activeView]);

  // Global keyboard shortcuts: Ctrl+` toggles LiveLogDrawer (outside SessionsPage), Ctrl+B toggles Sidebar
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey && !e.shiftKey && !e.altKey && (e.key === "`" || e.code === "Backquote")) {
        if (activeView === "sessions") return;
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
  }, [activeView, toggleSidebar]);

  const hitlCount = summary?.counts.HITL_PENDING ?? 0;
  const pendingQuestionsCount = summary?.pending_questions ?? 0;
  const totalJobs = summary?.total_jobs ?? 0;
  const effectiveSessionId =
    selectedSessionId ?? pipeline?.active?.session_id ?? null;

  return (
    <div className="surface-grain flex h-full w-full overflow-hidden bg-canvas text-ink-primary">
      <Sidebar
        activeView={activeView}
        onSelectView={handleSelectView}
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
          cancellingPipeline={cancellingPipeline}
          agentMode={agentMode}
          onCancelPipeline={() => void handleCancelPipeline()}
          onOpenSession={handleNavigateToSession}
          onNavigateNotificationAction={handleNavigateNotificationAction}
          onOpenNotificationSettings={() =>
            handleNavigateToSettings("notifications")
          }
          onOpenAgentSettings={() => handleNavigateToSettings("accounts")}
        />

        {/* Main view viewport */}
        <main className="relative min-h-0 flex-1 overflow-hidden">
          {activeView === "dashboard" && (
            <DashboardPage
              summary={summary}
              pipeline={pipeline}
              loading={loadingInitial}
              agentMode={agentMode}
              onOpenAgentSettings={() => handleNavigateToSettings("accounts")}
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
              agentMode={agentMode}
              onOpenAgentPrompt={setAgentPromptRequest}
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
              agentMode={agentMode}
              onOpenAgentPrompt={setAgentPromptRequest}
              onLaunchBrowser={(url) => handleLaunchBrowser(url)}
              onRunApplyRetryHitl={handleRunApplyRetryHitl}
              onSummaryChanged={handleSummaryChanged}
            />
          )}

          {activeView === "questions" && (
            <QuestionsPage
              refreshSignal={refreshSignal}
              agentMode={agentMode}
              onOpenAgentPrompt={setAgentPromptRequest}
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

          {activeView === "master-resumes" && (
            <MasterResumesPage
              agentMode={agentMode}
              onOpenAgentPrompt={setAgentPromptRequest}
              refreshSignal={refreshSignal}
            />
          )}

          {activeView === "profile" && (
            <ProfilePage
              agentMode={agentMode}
              onOpenAgentPrompt={setAgentPromptRequest}
              refreshSignal={refreshSignal}
              onDirtyChange={setProfileDirty}
            />
          )}

          {activeView === "settings" && (
            <SettingsPage
              initialTab={settingsInitialTab}
              onLaunchBrowser={(url: string) => handleLaunchBrowser(url)}
              onNavigateToProfile={() => handleSelectView("profile")}
              onDirtyChange={setSettingsDirty}
              onAgentModeChange={setAgentMode}
            />
          )}

          <AgentPromptDialog
            request={agentPromptRequest}
            onClose={() => setAgentPromptRequest(null)}
          />

          {pendingNav && (
            <div
              role="dialog"
              aria-modal="true"
              aria-labelledby="unsaved-nav-guard-title"
              className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/75 p-4 backdrop-blur-[2px]"
              onClick={() => setPendingNav(null)}
            >
              <div
                className="w-full max-w-md rounded-[var(--radius-card)] border border-hairline-strong bg-surface-1 p-5 shadow-xl"
                onClick={(e) => e.stopPropagation()}
              >
                <h2
                  id="unsaved-nav-guard-title"
                  className="text-sm font-semibold text-ink-primary"
                >
                  Descartar alterações não salvas?
                </h2>
                <p className="mt-2 text-xs leading-relaxed text-ink-secondary">
                  Você possui edições pendentes em{" "}
                  <span className="font-medium text-ink-primary">
                    {pendingNav.sourceLabel}
                  </span>
                  . Se sair agora, as alterações não salvas serão perdidas.
                </p>
                <div className="mt-4 flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setPendingNav(null)}
                    className="rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-hairline-strong hover:bg-surface-3"
                  >
                    Continuar editando
                  </button>
                  <button
                    type="button"
                    onClick={pendingNav.onConfirm}
                    className="rounded-[var(--radius-control)] bg-status-err px-3 py-1.5 text-xs font-medium text-white transition-opacity hover:opacity-90"
                  >
                    Descartar e sair
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Stackable Toasts (up to 3) */}
          <ToastStack
            toasts={toasts}
            onNavigateAction={handleNavigateNotificationAction}
          />
        </main>

        {activeView !== "sessions" && (
          <LiveLogDrawer
            logs={logs}
            isOpen={logDrawerOpen}
            onToggle={() => setLogDrawerOpen((open) => !open)}
            onClear={() => setLogs([])}
          />
        )}
      </div>
    </div>
  );
}
