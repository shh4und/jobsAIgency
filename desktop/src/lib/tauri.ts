import type { BackendSidecarStatus, WindowBounds } from "./types";

export type { BackendSidecarStatus, WindowBounds };

/**
 * Returns true when running inside the Tauri v2 WebView shell.
 * Safe to call in plain browsers during Vite dev or jsdom tests.
 */
export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

async function invokeTauri<T>(
  command: string,
  args?: Record<string, unknown>,
): Promise<T | null> {
  if (!isTauri()) {
    return null;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(command, args);
}

/**
 * Moves/resizes the Tauri window to the left 50% of the active monitor
 * and returns the right 50% screen bounds for launching Chromium side-by-side.
 * Returns null when running in a standard browser.
 */
export async function positionWindowLeftHalf(): Promise<WindowBounds | null> {
  return invokeTauri<WindowBounds>("position_window_left_half");
}

/**
 * Returns the right 50% screen bounds of the active monitor without moving the app window.
 * Returns null when running in a standard browser.
 */
export async function getRightHalfBounds(): Promise<WindowBounds | null> {
  return invokeTauri<WindowBounds>("get_right_half_bounds");
}

/**
 * Queries the Rust sidecar manager for the local Python backend status.
 * Returns null when running in a standard browser.
 */
export async function getBackendStatus(): Promise<BackendSidecarStatus | null> {
  return invokeTauri<BackendSidecarStatus>("backend_status");
}

/**
 * Asks the Rust sidecar manager to restart the managed Python backend process.
 * No-op when running in a standard browser.
 */
export async function restartBackend(): Promise<void> {
  await invokeTauri<void>("restart_backend");
}

/**
 * Sends a native desktop notification via @tauri-apps/plugin-notification in Tauri,
 * falling back to the Web Notification API in regular browsers.
 */
export async function notifyDesktop(title: string, body: string): Promise<void> {
  if (isTauri()) {
    const notification = await import("@tauri-apps/plugin-notification");
    let granted = await notification.isPermissionGranted();
    if (!granted) {
      const permission = await notification.requestPermission();
      granted = permission === "granted";
    }
    if (granted) {
      notification.sendNotification({ title, body });
    }
    return;
  }

  if (typeof window !== "undefined" && "Notification" in window) {
    if (Notification.permission === "granted") {
      new Notification(title, { body });
      return;
    }
    if (Notification.permission !== "denied") {
      const permission = await Notification.requestPermission();
      if (permission === "granted") {
        new Notification(title, { body });
      }
    }
  }
}

/**
 * Opens an external URL in the system default browser via @tauri-apps/plugin-opener
 * when running in Tauri, or via window.open in a standard browser.
 */
export async function openExternalUrl(url: string): Promise<void> {
  if (!url) return;
  if (isTauri()) {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
    return;
  }
  if (typeof window !== "undefined") {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}
