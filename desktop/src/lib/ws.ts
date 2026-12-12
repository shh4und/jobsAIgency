import type { WsIncomingMessage } from "./types";

const RAW_WS_URL =
  (import.meta.env?.VITE_WS_EVENTS_URL as string | undefined) ||
  "ws://127.0.0.1:8788/ws/events";

export const WS_EVENTS_URL = RAW_WS_URL;

export type WsConnectionState =
  | "disconnected"
  | "connecting"
  | "connected"
  | "reconnecting";

export type WsMessageType = WsIncomingMessage["type"];

export type WsMessageByType<T extends WsMessageType> = Extract<
  WsIncomingMessage,
  { type: T }
>;

export type WsMessageListener = (message: WsIncomingMessage) => void;
export type WsStateListener = (state: WsConnectionState) => void;

export interface EventStreamOptions {
  url?: string;
  history?: number;
  reconnect?: boolean;
  initialReconnectMs?: number;
  maxReconnectMs?: number;
  heartbeatMs?: number;
}

export class EventStreamClient {
  private readonly baseUrl: string;
  private readonly history: number;
  private readonly autoReconnect: boolean;
  private readonly initialReconnectMs: number;
  private readonly maxReconnectMs: number;
  private readonly heartbeatMs: number;

  private socket: WebSocket | null = null;
  private state: WsConnectionState = "disconnected";
  private shouldStayConnected = false;
  private reconnectAttempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;

  private readonly messageListeners = new Set<WsMessageListener>();
  private readonly stateListeners = new Set<WsStateListener>();

  constructor(options: EventStreamOptions = {}) {
    this.baseUrl = options.url ?? WS_EVENTS_URL;
    const rawHistory = options.history ?? 100;
    this.history = Math.max(0, Math.min(Math.trunc(rawHistory), 250));
    this.autoReconnect = options.reconnect ?? true;
    this.initialReconnectMs = options.initialReconnectMs ?? 800;
    this.maxReconnectMs = options.maxReconnectMs ?? 10_000;
    this.heartbeatMs = options.heartbeatMs ?? 25_000;
  }

  getState(): WsConnectionState {
    return this.state;
  }

  connect(): void {
    this.shouldStayConnected = true;
    this.clearReconnectTimer();

    if (
      this.socket &&
      (this.socket.readyState === WebSocket.OPEN ||
        this.socket.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    this.setState(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");

    const wsUrl = this.buildConnectionUrl();
    const ws = new WebSocket(wsUrl);
    this.socket = ws;

    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.reconnectAttempts = 0;
      this.setState("connected");
      this.startHeartbeat();
    };

    ws.onmessage = (event: MessageEvent<unknown>) => {
      if (this.socket !== ws) return;
      if (typeof event.data !== "string") return;
      try {
        const parsed = JSON.parse(event.data) as WsIncomingMessage;
        if (parsed && typeof parsed === "object" && "type" in parsed) {
          this.emitMessage(parsed);
        }
      } catch {
        // Ignore malformed frames
      }
    };

    ws.onerror = () => {
      // onclose will always follow and trigger reconnect if needed
    };

    ws.onclose = () => {
      if (this.socket !== ws) return;
      this.socket = null;
      this.stopHeartbeat();

      if (this.shouldStayConnected && this.autoReconnect) {
        this.scheduleReconnect();
      } else {
        this.setState("disconnected");
      }
    };
  }

  disconnect(): void {
    this.shouldStayConnected = false;
    this.reconnectAttempts = 0;
    this.clearReconnectTimer();
    this.stopHeartbeat();

    const ws = this.socket;
    this.socket = null;
    if (ws) {
      ws.onopen = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.onclose = null;
      if (
        ws.readyState === WebSocket.OPEN ||
        ws.readyState === WebSocket.CONNECTING
      ) {
        ws.close();
      }
    }
    this.setState("disconnected");
  }

  sendPing(): boolean {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send("ping");
      return true;
    }
    return false;
  }

  onMessage(listener: WsMessageListener): () => void {
    this.messageListeners.add(listener);
    return () => {
      this.messageListeners.delete(listener);
    };
  }

  onEvent<T extends WsMessageType>(
    type: T,
    listener: (message: WsMessageByType<T>) => void,
  ): () => void {
    return this.onMessage((msg) => {
      if (msg.type === type) {
        listener(msg as WsMessageByType<T>);
      }
    });
  }

  onStateChange(listener: WsStateListener): () => void {
    this.stateListeners.add(listener);
    return () => {
      this.stateListeners.delete(listener);
    };
  }

  private buildConnectionUrl(): string {
    try {
      const url = new URL(this.baseUrl);
      url.searchParams.set("history", String(this.history));
      return url.toString();
    } catch {
      const sep = this.baseUrl.includes("?") ? "&" : "?";
      return `${this.baseUrl}${sep}history=${this.history}`;
    }
  }

  private setState(next: WsConnectionState): void {
    if (this.state === next) return;
    this.state = next;
    for (const listener of this.stateListeners) {
      try {
        listener(next);
      } catch {
        // Isolate subscriber errors
      }
    }
  }

  private emitMessage(message: WsIncomingMessage): void {
    for (const listener of this.messageListeners) {
      try {
        listener(message);
      } catch {
        // Isolate subscriber errors
      }
    }
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    if (this.heartbeatMs <= 0) return;
    this.heartbeatTimer = setInterval(() => {
      this.sendPing();
    }, this.heartbeatMs);
  }

  private stopHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    const delay = Math.min(
      this.initialReconnectMs * 2 ** this.reconnectAttempts,
      this.maxReconnectMs,
    );
    this.reconnectAttempts += 1;
    this.setState("reconnecting");
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.shouldStayConnected) {
        this.connect();
      }
    }, delay);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }
}

export function createEventStream(
  options?: EventStreamOptions,
): EventStreamClient {
  return new EventStreamClient(options);
}
