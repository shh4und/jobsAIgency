import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveLogDrawer, type LiveLogEntry } from "../components/LiveLogDrawer";
import { ToastStack } from "../components/ToastStack";

describe("UX-1 Shell — ToastStack & LiveLogDrawer ergonomics/ARIA", () => {
  afterEach(() => {
    cleanup();
  });

  it("positions ToastStack at top-4 right-4 so sticky footers and pagination are never covered", () => {
    render(
      <ToastStack
        toasts={[
          {
            id: "t-1",
            category: "system",
            kind: "success",
            title: "Salvo com sucesso",
          },
        ]}
        onNavigateAction={vi.fn()}
      />,
    );

    const container = screen.getByLabelText("Notificações ativas");
    expect(container.className).toContain("top-4");
    expect(container.className).toContain("right-4");
    expect(container.className).not.toContain("bottom-4");
  });

  it("renders valid ARIA toggle button (no nested controls), omits duplicate WS dot, and hides WS/CDP noise by default", () => {
    const logs: LiveLogEntry[] = [
      {
        id: 1,
        ts: "2026-12-31T14:00:01Z",
        level: "INFO",
        logger: "apply",
        message: "Aplicação iniciada",
      },
      {
        id: 2,
        ts: "2026-12-31T14:00:02Z",
        level: "INFO",
        logger: "websockets.client",
        message: "CDP ping noisy frame",
      },
      {
        id: 3,
        ts: "2026-12-31T14:00:03Z",
        level: "DEBUG",
        logger: "apply",
        message: "Debug interno detalhado",
      },
    ];

    const { container } = render(
      <LiveLogDrawer
        logs={logs}
        isOpen={true}
        onToggle={vi.fn()}
        onClear={vi.fn()}
      />,
    );

    // Header toggle is a real <button> and contains no nested <button> or <input>
    const toggleBtn = screen.getByRole("button", { name: /Console ao Vivo/i });
    expect(toggleBtn.tagName).toBe("BUTTON");
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
    expect(toggleBtn.querySelector("button")).toBeNull();
    expect(toggleBtn.querySelector("input")).toBeNull();

    // No duplicate WebSocket status indicator in LiveLogDrawer
    expect(container.querySelector('[title^="WebSocket:"]')).toBeNull();

    // Default INFO+ + hideTransportNoise=true hides websockets.client and DEBUG
    expect(screen.getByText("Aplicação iniciada")).toBeTruthy();
    expect(screen.queryByText("CDP ping noisy frame")).toBeNull();
    expect(screen.queryByText("Debug interno detalhado")).toBeNull();

    // Disabling WS/CDP noise filter reveals the websockets log
    const noiseToggle = screen.getByRole("button", { name: /Sem WS\/CDP/i });
    fireEvent.click(noiseToggle);
    expect(screen.getByText("CDP ping noisy frame")).toBeTruthy();

    // Switching level filter to ALL reveals DEBUG
    fireEvent.click(screen.getByRole("button", { name: "ALL" }));
    expect(screen.getByText("Debug interno detalhado")).toBeTruthy();
  });

  it("pauses auto-scroll on upward scroll and shows 'Voltar ao vivo' pill to resume", () => {
    const logs: LiveLogEntry[] = [
      {
        id: 1,
        ts: "2026-12-31T14:00:01Z",
        level: "INFO",
        logger: "pipeline",
        message: "Linha 1",
      },
      {
        id: 2,
        ts: "2026-12-31T14:00:02Z",
        level: "INFO",
        logger: "pipeline",
        message: "Linha 2",
      },
    ];

    render(
      <LiveLogDrawer
        logs={logs}
        isOpen={true}
        onToggle={vi.fn()}
        onClear={vi.fn()}
      />,
    );

    const body = document.getElementById("live-log-drawer-body") as HTMLDivElement;
    expect(body).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Voltar ao vivo/i })).toBeNull();

    // Simulate user scrolling up away from bottom
    Object.defineProperty(body, "scrollHeight", { value: 600, configurable: true });
    Object.defineProperty(body, "clientHeight", { value: 200, configurable: true });
    Object.defineProperty(body, "scrollTop", {
      value: 100,
      writable: true,
      configurable: true,
    });

    fireEvent.scroll(body);

    const jumpBtn = screen.getByRole("button", { name: /Voltar ao vivo/i });
    expect(jumpBtn).toBeTruthy();

    // Clicking "Voltar ao vivo" scrolls back to bottom and hides the pill
    fireEvent.click(jumpBtn);
    expect(body.scrollTop).toBe(600);
    expect(screen.queryByRole("button", { name: /Voltar ao vivo/i })).toBeNull();
  });
});
