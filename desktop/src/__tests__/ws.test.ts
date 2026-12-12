import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { WsIncomingMessage } from "../lib/types";
import { EventStreamClient, type WsConnectionState } from "../lib/ws";

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  static instances: MockWebSocket[] = [];

  readonly url: string;
  readyState: number = MockWebSocket.CONNECTING;
  sent: string[] = [];

  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent<unknown>) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.readyState = MockWebSocket.CLOSED;
  }

  triggerOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  triggerMessage(data: unknown): void {
    this.onmessage?.(new MessageEvent("message", { data }));
  }

  triggerClose(): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new Event("close") as CloseEvent);
  }
}

describe("EventStreamClient", () => {
  const OriginalWebSocket = globalThis.WebSocket;

  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
    vi.stubGlobal("WebSocket", MockWebSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.stubGlobal("WebSocket", OriginalWebSocket);
    vi.restoreAllMocks();
  });

  it("tracks connection states, clamps history query param, and dispatches typed events", () => {
    const client = new EventStreamClient({
      url: "ws://127.0.0.1:8788/ws/events",
      history: 999,
      heartbeatMs: 5000,
    });

    const states: WsConnectionState[] = [];
    const allMessages: WsIncomingMessage[] = [];
    const hitlTitles: Array<string | null> = [];

    client.onStateChange((s) => states.push(s));
    client.onMessage((msg) => allMessages.push(msg));
    client.onEvent("hitl_pending", (msg) => hitlTitles.push(msg.payload.title));

    expect(client.getState()).toBe("disconnected");
    expect(client.sendPing()).toBe(false);

    client.connect();
    expect(states).toEqual(["connecting"]);
    expect(MockWebSocket.instances).toHaveLength(1);
    const socket = MockWebSocket.instances[0];
    expect(socket.url).toBe("ws://127.0.0.1:8788/ws/events?history=250");

    socket.triggerOpen();
    expect(client.getState()).toBe("connected");
    expect(states).toEqual(["connecting", "connected"]);

    // Heartbeat ping
    vi.advanceTimersByTime(5000);
    expect(socket.sent).toEqual(["ping"]);

    // Valid events + malformed frame ignored
    socket.triggerMessage("not-valid-json");
    socket.triggerMessage(JSON.stringify({ type: "pong" }));
    socket.triggerMessage(
      JSON.stringify({
        type: "hitl_pending",
        ts: "2026-12-12T00:00:00Z",
        payload: {
          job_id: "job-1",
          title: "Backend Engineer",
          company: "Acme",
          hitl_reason: "CAPTCHA detected",
          hitl_url: "https://example.com/job-1",
        },
      }),
    );

    expect(allMessages).toHaveLength(2);
    expect(allMessages[0].type).toBe("pong");
    expect(allMessages[1].type).toBe("hitl_pending");
    expect(hitlTitles).toEqual(["Backend Engineer"]);

    client.disconnect();
    expect(client.getState()).toBe("disconnected");
  });

  it("schedules exponential backoff reconnect on unexpected close and stops after disconnect", () => {
    const client = new EventStreamClient({
      url: "ws://127.0.0.1:8788/ws/events",
      reconnect: true,
      initialReconnectMs: 500,
      maxReconnectMs: 2000,
      heartbeatMs: 0,
    });

    const states: WsConnectionState[] = [];
    client.onStateChange((s) => states.push(s));

    client.connect();
    const first = MockWebSocket.instances[0];
    first.triggerOpen();
    first.triggerClose();

    expect(client.getState()).toBe("reconnecting");
    expect(states).toEqual(["connecting", "connected", "reconnecting"]);

    vi.advanceTimersByTime(499);
    expect(MockWebSocket.instances).toHaveLength(1);

    vi.advanceTimersByTime(1);
    expect(MockWebSocket.instances).toHaveLength(2);

    const second = MockWebSocket.instances[1];
    second.triggerClose();
    vi.advanceTimersByTime(999);
    expect(MockWebSocket.instances).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(MockWebSocket.instances).toHaveLength(3);

    client.disconnect();
    expect(client.getState()).toBe("disconnected");
    vi.advanceTimersByTime(10_000);
    expect(MockWebSocket.instances).toHaveLength(3);
  });
});
