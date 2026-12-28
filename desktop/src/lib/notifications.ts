import { useSyncExternalStore } from "react";
import { notifyDesktop } from "./tauri";
import type { JobStatus } from "./types";

export const NOTIFICATION_PREFS_KEY = "job-agent:notification-prefs";
export const NOTIFICATION_HISTORY_KEY = "job-agent:notification-history";
export const MAX_VISIBLE_TOASTS = 3;
export const MAX_HISTORY_ITEMS = 50;

export type NotificationKind = "info" | "success" | "warning" | "error";

export type NotificationCategory =
  | "hitl_pending"
  | "task_finished"
  | "task_failed"
  | "question_pending"
  | "daily_limit_reached"
  | "expiring_jobs_alert"
  | "system";

export type DesktopNotifyMode = "off" | "unfocused" | "always";

export interface NotificationActionTarget {
  label: string;
  view:
    | "dashboard"
    | "jobs"
    | "hitl"
    | "questions"
    | "sessions"
    | "costs"
    | "profile"
    | "settings";
  jobStatus?: JobStatus | "ALL";
  sessionId?: string;
}

export interface NotificationRecord {
  id: string;
  category: NotificationCategory;
  kind: NotificationKind;
  title: string;
  body?: string;
  createdAt: string;
  read: boolean;
  action?: NotificationActionTarget;
}

export interface ActiveToast {
  id: string;
  category: NotificationCategory;
  kind: NotificationKind;
  title: string;
  body?: string;
  action?: NotificationActionTarget;
}

export interface NotificationPrefs {
  inAppEnabled: boolean;
  desktopMode: DesktopNotifyMode;
  soundEnabled: boolean;
  events: Record<Exclude<NotificationCategory, "system">, boolean>;
}

export interface NotificationCategoryMeta {
  id: Exclude<NotificationCategory, "system">;
  label: string;
  description: string;
}

export const NOTIFICATION_EVENT_CATEGORIES: ReadonlyArray<NotificationCategoryMeta> =
  [
    {
      id: "hitl_pending",
      label: "Revisão HITL pendente",
      description:
        "Alerta quando uma candidatura exige intervenção humana no formulário.",
    },
    {
      id: "task_finished",
      label: "Etapa do pipeline concluída",
      description:
        "Confirma quando ingestão, coleta de JD, triagem, CV ou aplicação finaliza.",
    },
    {
      id: "task_failed",
      label: "Falha em etapa do pipeline",
      description:
        "Avisa imediatamente se uma execução terminar com erro.",
    },
    {
      id: "question_pending",
      label: "Nova pergunta aberta pendente",
      description:
        "Notifica quando o agente registra perguntas novas na central Q&A.",
    },
    {
      id: "daily_limit_reached",
      label: "Limite diário de aplicações atingido",
      description:
        "Informa ao atingir MAX_DAILY_APPLICATIONS no dia.",
    },
    {
      id: "expiring_jobs_alert",
      label: "Vagas expirando em breve (≤ 48h)",
      description:
        "Lembra sobre vagas em CV Pronto ou HITL cujo prazo vence nas próximas 48 horas.",
    },
  ];

export const DEFAULT_NOTIFICATION_PREFS: NotificationPrefs = {
  inAppEnabled: true,
  desktopMode: "unfocused",
  soundEnabled: false,
  events: {
    hitl_pending: true,
    task_finished: true,
    task_failed: true,
    question_pending: true,
    daily_limit_reached: true,
    expiring_jobs_alert: true,
  },
};

export interface NotificationsSnapshot {
  prefs: NotificationPrefs;
  history: NotificationRecord[];
  toasts: ActiveToast[];
  unreadCount: number;
}

function isDesktopMode(value: unknown): value is DesktopNotifyMode {
  return value === "off" || value === "unfocused" || value === "always";
}

export function sanitizeNotificationPrefs(raw: unknown): NotificationPrefs {
  if (!raw || typeof raw !== "object") {
    return {
      ...DEFAULT_NOTIFICATION_PREFS,
      events: { ...DEFAULT_NOTIFICATION_PREFS.events },
    };
  }
  const obj = raw as Record<string, unknown>;
  const rawEvents =
    obj.events && typeof obj.events === "object"
      ? (obj.events as Record<string, unknown>)
      : {};
  const events = { ...DEFAULT_NOTIFICATION_PREFS.events };
  for (const key of Object.keys(events) as Array<keyof typeof events>) {
    if (typeof rawEvents[key] === "boolean") {
      events[key] = rawEvents[key] as boolean;
    }
  }
  return {
    inAppEnabled:
      typeof obj.inAppEnabled === "boolean"
        ? obj.inAppEnabled
        : DEFAULT_NOTIFICATION_PREFS.inAppEnabled,
    desktopMode: isDesktopMode(obj.desktopMode)
      ? obj.desktopMode
      : DEFAULT_NOTIFICATION_PREFS.desktopMode,
    soundEnabled:
      typeof obj.soundEnabled === "boolean"
        ? obj.soundEnabled
        : DEFAULT_NOTIFICATION_PREFS.soundEnabled,
    events,
  };
}

function readStoredPrefs(): NotificationPrefs {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return sanitizeNotificationPrefs(null);
    }
    const raw = window.localStorage.getItem(NOTIFICATION_PREFS_KEY);
    if (!raw) return sanitizeNotificationPrefs(null);
    return sanitizeNotificationPrefs(JSON.parse(raw));
  } catch {
    return sanitizeNotificationPrefs(null);
  }
}

function writeStoredPrefs(prefs: NotificationPrefs): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(NOTIFICATION_PREFS_KEY, JSON.stringify(prefs));
    }
  } catch {
    // ignore storage quota errors
  }
}

function readStoredHistory(): NotificationRecord[] {
  try {
    if (typeof window === "undefined" || !window.localStorage) return [];
    const raw = window.localStorage.getItem(NOTIFICATION_HISTORY_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (item): item is NotificationRecord =>
          Boolean(item) &&
          typeof item === "object" &&
          typeof item.id === "string" &&
          typeof item.title === "string",
      )
      .slice(0, MAX_HISTORY_ITEMS);
  } catch {
    return [];
  }
}

function writeStoredHistory(items: NotificationRecord[]): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(
        NOTIFICATION_HISTORY_KEY,
        JSON.stringify(items.slice(0, MAX_HISTORY_ITEMS)),
      );
    }
  } catch {
    // ignore
  }
}

export function playNotificationChime(kind: NotificationKind): void {
  try {
    if (typeof window === "undefined") return;
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return;

    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";

    const freq =
      kind === "error"
        ? 440
        : kind === "warning"
          ? 587.33
          : kind === "success"
            ? 659.25
            : 523.25;
    osc.frequency.setValueAtTime(freq, ctx.currentTime);
    gain.gain.setValueAtTime(0.0001, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.06, ctx.currentTime + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.18);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.2);
    osc.onended = () => {
      void ctx.close().catch(() => {});
    };
  } catch {
    // Web Audio unavailable or blocked by autoplay policy
  }
}

function shouldDispatchDesktop(mode: DesktopNotifyMode, force = false): boolean {
  if (mode === "off") return false;
  if (force || mode === "always") return true;
  if (typeof document === "undefined") return false;
  return Boolean(document.hidden || !document.hasFocus());
}

// ---------------------------------------------------------------------------
// External Store
// ---------------------------------------------------------------------------

let prefsState: NotificationPrefs = readStoredPrefs();
let historyState: NotificationRecord[] = readStoredHistory();
let toastsState: ActiveToast[] = [];
let idSeq = 1;
const toastTimers = new Map<string, ReturnType<typeof setTimeout>>();
const listeners = new Set<() => void>();

function buildSnapshot(): NotificationsSnapshot {
  return {
    prefs: prefsState,
    history: historyState,
    toasts: toastsState,
    unreadCount: historyState.reduce((acc, item) => acc + (item.read ? 0 : 1), 0),
  };
}

let cachedSnapshot: NotificationsSnapshot = buildSnapshot();

function emitChange(): void {
  cachedSnapshot = buildSnapshot();
  for (const listener of listeners) {
    listener();
  }
}

function nextNotificationId(): string {
  const id = `notif-${Date.now()}-${idSeq}`;
  idSeq += 1;
  return id;
}

export interface PushNotificationInput {
  category: NotificationCategory;
  kind: NotificationKind;
  title: string;
  body?: string;
  action?: NotificationActionTarget;
}

export interface PushNotificationOptions {
  durationMs?: number;
  desktop?: boolean;
  forceDesktop?: boolean;
  recordInHistory?: boolean;
}

export function isCategoryEnabled(
  category: NotificationCategory,
  prefs: NotificationPrefs = prefsState,
): boolean {
  if (category === "system") return true;
  return prefs.events[category] !== false;
}

export function dismissToast(toastId: string): void {
  const timer = toastTimers.get(toastId);
  if (timer !== undefined) {
    clearTimeout(timer);
    toastTimers.delete(toastId);
  }
  const next = toastsState.filter((t) => t.id !== toastId);
  if (next.length !== toastsState.length) {
    toastsState = next;
    emitChange();
  }
}

export function pushNotification(
  input: PushNotificationInput,
  options: PushNotificationOptions = {},
): NotificationRecord | null {
  if (!isCategoryEnabled(input.category, prefsState)) {
    return null;
  }

  const {
    durationMs = 6000,
    desktop = false,
    forceDesktop = false,
    recordInHistory = true,
  } = options;

  const id = nextNotificationId();
  const record: NotificationRecord = {
    id,
    category: input.category,
    kind: input.kind,
    title: input.title,
    body: input.body,
    createdAt: new Date().toISOString(),
    read: false,
    action: input.action,
  };

  if (recordInHistory) {
    historyState = [record, ...historyState].slice(0, MAX_HISTORY_ITEMS);
    writeStoredHistory(historyState);
  }

  if (prefsState.inAppEnabled) {
    const toast: ActiveToast = {
      id,
      category: input.category,
      kind: input.kind,
      title: input.title,
      body: input.body,
      action: input.action,
    };

    const nextToasts = [...toastsState, toast];
    while (nextToasts.length > MAX_VISIBLE_TOASTS) {
      const evicted = nextToasts.shift();
      if (evicted) {
        const oldTimer = toastTimers.get(evicted.id);
        if (oldTimer !== undefined) {
          clearTimeout(oldTimer);
          toastTimers.delete(evicted.id);
        }
      }
    }
    toastsState = nextToasts;

    if (durationMs > 0) {
      const timer = setTimeout(() => {
        dismissToast(id);
      }, durationMs);
      toastTimers.set(id, timer);
    }
  }

  if (prefsState.soundEnabled) {
    playNotificationChime(input.kind);
  }

  if (desktop && shouldDispatchDesktop(prefsState.desktopMode, forceDesktop)) {
    void notifyDesktop(
      `Job Agent · ${input.title}`,
      input.body || input.title,
    ).catch(() => {});
  }

  emitChange();
  return record;
}

export function markNotificationRead(id: string): void {
  let changed = false;
  historyState = historyState.map((item) => {
    if (item.id === id && !item.read) {
      changed = true;
      return { ...item, read: true };
    }
    return item;
  });
  if (changed) {
    writeStoredHistory(historyState);
    emitChange();
  }
}

export function markAllNotificationsRead(): void {
  if (!historyState.some((item) => !item.read)) return;
  historyState = historyState.map((item) =>
    item.read ? item : { ...item, read: true },
  );
  writeStoredHistory(historyState);
  emitChange();
}

export function clearNotificationHistory(): void {
  if (historyState.length === 0) return;
  historyState = [];
  writeStoredHistory(historyState);
  emitChange();
}

export function updateNotificationPrefs(
  patch: Partial<Omit<NotificationPrefs, "events">> & {
    events?: Partial<NotificationPrefs["events"]>;
  },
): NotificationPrefs {
  prefsState = sanitizeNotificationPrefs({
    ...prefsState,
    ...patch,
    events: {
      ...prefsState.events,
      ...(patch.events ?? {}),
    },
  });
  writeStoredPrefs(prefsState);
  emitChange();
  return prefsState;
}

export function resetNotificationPrefs(): NotificationPrefs {
  prefsState = sanitizeNotificationPrefs(DEFAULT_NOTIFICATION_PREFS);
  writeStoredPrefs(prefsState);
  emitChange();
  return prefsState;
}

export function sendTestNotification(): NotificationRecord | null {
  return pushNotification(
    {
      category: "system",
      kind: "info",
      title: "Notificação de teste",
      body: "A central de alertas e notificações desktop estão configuradas corretamente.",
      action: {
        label: "Ir para Dashboard",
        view: "dashboard",
      },
    },
    {
      durationMs: 5000,
      desktop: prefsState.desktopMode !== "off",
      forceDesktop: true,
      recordInHistory: true,
    },
  );
}

export function resetNotificationsStoreForTests(): void {
  for (const timer of toastTimers.values()) {
    clearTimeout(timer);
  }
  toastTimers.clear();
  prefsState = sanitizeNotificationPrefs(DEFAULT_NOTIFICATION_PREFS);
  historyState = [];
  toastsState = [];
  idSeq = 1;
  writeStoredPrefs(prefsState);
  writeStoredHistory(historyState);
  emitChange();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot(): NotificationsSnapshot {
  return cachedSnapshot;
}

export function useNotifications(): NotificationsSnapshot {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}
