import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NotificationCenter } from "../components/NotificationCenter";
import { NotificationsSettingsTab } from "../components/NotificationsSettingsTab";
import { ToastStack } from "../components/ToastStack";
import {
  MAX_HISTORY_ITEMS,
  MAX_VISIBLE_TOASTS,
  clearNotificationHistory,
  markAllNotificationsRead,
  pushNotification,
  resetNotificationsStoreForTests,
  sendTestNotification,
  updateNotificationPrefs,
  useNotifications,
} from "../lib/notifications";
import * as tauriMod from "../lib/tauri";

function StoreProbe() {
  const { toasts, history, unreadCount } = useNotifications();
  return (
    <div>
      <span data-testid="toast-count">{toasts.length}</span>
      <span data-testid="history-count">{history.length}</span>
      <span data-testid="unread-count">{unreadCount}</span>
      <ToastStack toasts={toasts} onNavigateAction={vi.fn()} />
    </div>
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  resetNotificationsStoreForTests();
});

describe("F6 — Notifications store, center, and preferences", () => {
  it("caps visible toasts to 3 and history to 50 items", () => {
    render(<StoreProbe />);

    act(() => {
      for (let i = 1; i <= 55; i += 1) {
        pushNotification(
          {
            category: "task_finished",
            kind: "success",
            title: `Alerta ${i}`,
          },
          { durationMs: 0 },
        );
      }
    });

    expect(screen.getByTestId("toast-count").textContent).toBe(
      String(MAX_VISIBLE_TOASTS),
    );
    expect(screen.getByTestId("history-count").textContent).toBe(
      String(MAX_HISTORY_ITEMS),
    );
    expect(screen.getByTestId("unread-count").textContent).toBe(
      String(MAX_HISTORY_ITEMS),
    );

    act(() => {
      markAllNotificationsRead();
    });
    expect(screen.getByTestId("unread-count").textContent).toBe("0");

    act(() => {
      clearNotificationHistory();
    });
    expect(screen.getByTestId("history-count").textContent).toBe("0");
  });

  it("respects per-event toggles and desktopMode preferences", () => {
    const desktopSpy = vi
      .spyOn(tauriMod, "notifyDesktop")
      .mockResolvedValue(undefined);

    // Mute task_finished
    updateNotificationPrefs({
      events: { task_finished: false },
      desktopMode: "always",
    });

    const suppressed = pushNotification(
      {
        category: "task_finished",
        kind: "success",
        title: "Silenciada",
      },
      { desktop: true, durationMs: 0 },
    );
    expect(suppressed).toBeNull();
    expect(desktopSpy).not.toHaveBeenCalled();

    // hitl_pending remains enabled and triggers desktop when mode=always
    const sent = pushNotification(
      {
        category: "hitl_pending",
        kind: "warning",
        title: "HITL Ativo",
        body: "Verifique o formulário",
      },
      { desktop: true, durationMs: 0 },
    );
    expect(sent).not.toBeNull();
    expect(desktopSpy).toHaveBeenCalledTimes(1);

    // desktopMode=off blocks desktop notifications even for test notification
    desktopSpy.mockClear();
    updateNotificationPrefs({ desktopMode: "off" });
    sendTestNotification();
    expect(desktopSpy).not.toHaveBeenCalled();
  });

  it("NotificationCenter shows unread badge, opens history popover, and runs action links", () => {
    const onNavigateAction = vi.fn();
    const onOpenSettings = vi.fn();

    pushNotification(
      {
        category: "hitl_pending",
        kind: "warning",
        title: "Revisão HITL: Backend Python",
        body: "Acme — Pergunta aberta",
        action: { label: "Revisar agora", view: "hitl" },
      },
      { durationMs: 0 },
    );

    render(
      <NotificationCenter
        onNavigateAction={onNavigateAction}
        onOpenSettings={onOpenSettings}
      />,
    );

    expect(screen.getByTestId("notification-unread-badge").textContent).toBe(
      "1",
    );

    fireEvent.click(screen.getByRole("button", { name: /Central de alertas/i }));
    expect(screen.getByText("Revisão HITL: Backend Python")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Revisar agora/i }));
    expect(onNavigateAction).toHaveBeenCalledWith({
      label: "Revisar agora",
      view: "hitl",
    });
    expect(screen.queryByTestId("notification-unread-badge")).toBeNull();
  });

  it("NotificationsSettingsTab toggles prefs and fires test notification", () => {
    const desktopSpy = vi
      .spyOn(tauriMod, "notifyDesktop")
      .mockResolvedValue(undefined);

    render(
      <>
        <NotificationsSettingsTab />
        <StoreProbe />
      </>,
    );

    // Toggle sound on
    const soundToggle = screen.getByLabelText("Ativar som sutil de notificações") as HTMLInputElement;
    expect(soundToggle.checked).toBe(false);
    fireEvent.click(soundToggle);
    expect(soundToggle.checked).toBe(true);

    // Click send test notification
    fireEvent.click(
      screen.getByRole("button", { name: /Enviar notificação de teste/i }),
    );
    expect(screen.getByText("Notificação de teste")).toBeTruthy();
    expect(desktopSpy).toHaveBeenCalledTimes(1);
  });
});
