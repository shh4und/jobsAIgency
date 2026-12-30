import type {
  BackendSidecarStatus,
  ResumeDataModel,
  ResumePersonalInfo,
  ResumeTemplateSettings,
  TypstPdfStatus,
} from "./types";

export type { BackendSidecarStatus, TypstPdfStatus };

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

function toUint8Array(raw: unknown): Uint8Array | null {
  if (raw instanceof Uint8Array) return raw;
  if (raw instanceof ArrayBuffer) return new Uint8Array(raw);
  if (Array.isArray(raw)) return new Uint8Array(raw as number[]);
  return null;
}

/**
 * Queries the embedded Rust Typst PDF renderer inside Tauri.
 * Returns null when running in a plain browser.
 */
export async function getTypstPdfStatus(): Promise<TypstPdfStatus | null> {
  return invokeTauri<TypstPdfStatus>("typst_pdf_status");
}

/**
 * Renders a swiss-single resume PDF directly in-process via Tauri's embedded Typst Rust engine (~10-40ms).
 * Returns null when not running inside Tauri.
 */
export async function renderResumePdfTypst(params: {
  resumeData: ResumeDataModel;
  templateSettings?: ResumeTemplateSettings;
  lang?: "pt" | "en";
}): Promise<Uint8Array | null> {
  if (!isTauri()) {
    return null;
  }
  const raw = await invokeTauri<ArrayBuffer | Uint8Array | number[]>(
    "render_resume_pdf_typst",
    {
      resumeData: params.resumeData,
      templateSettings: params.templateSettings ?? null,
      lang: params.lang ?? "pt",
    },
  );
  return toUint8Array(raw);
}

/**
 * Renders a Cover Letter PDF directly in-process via Tauri's embedded Typst Rust engine (~10-30ms).
 * Returns null when not running inside Tauri.
 */
export async function renderCoverLetterPdfTypst(params: {
  coverLetter: string;
  personalInfo?: Partial<ResumePersonalInfo>;
  jobTitle?: string | null;
  company?: string | null;
  templateSettings?: ResumeTemplateSettings;
  lang?: "pt" | "en";
}): Promise<Uint8Array | null> {
  if (!isTauri()) {
    return null;
  }
  const raw = await invokeTauri<ArrayBuffer | Uint8Array | number[]>(
    "render_cover_letter_pdf_typst",
    {
      coverLetter: params.coverLetter,
      personalInfo: params.personalInfo ?? null,
      jobTitle: params.jobTitle ?? null,
      company: params.company ?? null,
      templateSettings: params.templateSettings ?? null,
      lang: params.lang ?? "pt",
    },
  );
  return toUint8Array(raw);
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

/**
 * Reveals a local file in the OS default file manager via @tauri-apps/plugin-opener
 * (Finder on macOS, Explorer on Windows, XDG FileManager1/xdg-open on Linux).
 */
export async function revealInFileManager(path: string): Promise<void> {
  if (!path) return;
  if (isTauri()) {
    const { revealItemInDir } = await import("@tauri-apps/plugin-opener");
    await revealItemInDir(path);
  }
}
