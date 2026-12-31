import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppearanceSettingsTab } from "../components/AppearanceSettingsTab";
import { Sidebar } from "../components/Sidebar";
import {
  APPEARANCE_STORAGE_KEY,
  initAppearance,
  resetAppearance,
  useAppearance,
} from "../lib/appearance";
import { SettingsPage } from "../pages/SettingsPage";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {},
  api: {
    getAccountsStatus: vi.fn().mockResolvedValue({
      linkedin_cookie_exists: true,
      gmail_configured: true,
      openrouter_configured: true,
      chromium_profile_exists: true,
      profile_exists: true,
    }),
    getServicesStatus: vi.fn().mockResolvedValue({
      native_resume_engine: {
        url: "in-process://src.resume.engine",
        healthy: true,
        mode: "native",
        renderer: "playwright_swiss_single",
        master_slots: ["pt"],
        tailored_count: 0,
      },
    }),
    getSettings: vi.fn().mockResolvedValue({}),
    getProfile: vi.fn().mockResolvedValue({
      personal: { name: "Teste" },
      location: { work_models: [] },
    }),
  },
}));

function SidebarHarness() {
  const { prefs, toggleSidebar } = useAppearance();
  return (
    <Sidebar
      activeView="dashboard"
      onSelectView={() => {}}
      hitlCount={3}
      pendingQuestionsCount={2}
      totalJobs={420}
      wsState="connected"
      sidecarStatus={{
        running: true,
        managed: true,
        pid: 1234,
        url: "http://127.0.0.1:8788",
      }}
      inTauri={true}
      restartingBackend={false}
      pipelineRunning={false}
      collapsed={prefs.sidebarCollapsed}
      onToggleCollapsed={toggleSidebar}
      onRestartBackend={() => {}}
      onLaunchChromium={() => {}}
    />
  );
}

describe("Wave 8: BrandMark, Collapsible Sidebar Rail, and Appearance Tab", () => {
  beforeEach(() => {
    window.localStorage.clear();
    initAppearance();
  });

  afterEach(() => {
    cleanup();
    window.localStorage.clear();
    resetAppearance();
  });

  it("renders clean 18x18 BrandMark + Jobs AI-gency without JA. box or subtitle and ordered nav items", () => {
    const { container } = render(<SidebarHarness />);
    expect(screen.getByText("Jobs AI-gency")).toBeTruthy();
    expect(screen.queryByText("Mesa de Operações")).toBeNull();
    expect(screen.queryByText("JA.")).toBeNull();

    const brandSvg = container.querySelector('svg[width="18"][height="18"]');
    expect(brandSvg).not.toBeNull();
    expect(brandSvg?.querySelector('path[stroke-width="1.5"]')).not.toBeNull();

    const navLabels = Array.from(container.querySelectorAll("nav button")).map(
      (btn) => btn.getAttribute("aria-label") ?? btn.textContent ?? "",
    );
    expect(navLabels.map((l) => l.trim())).toEqual([
      expect.stringContaining("Dashboard"),
      expect.stringContaining("Vagas"),
      expect.stringContaining("Revisão HITL"),
      expect.stringContaining("Perguntas"),
      expect.stringContaining("Currículos Master"),
      expect.stringContaining("Perfil"),
      expect.stringContaining("Custos"),
      expect.stringContaining("Sessões"),
      expect.stringContaining("Configurações"),
    ]);

    // 3 semantic navigation groups without numeric 01-09 folios
    expect(screen.getByRole("group", { name: "Operação" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Candidato" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Sistema" })).toBeTruthy();
    expect(screen.queryByText("01")).toBeNull();
  });

  it("collapses and expands between 228px and 56px, persists state, renders portal tooltips and rail popover", () => {
    const { container } = render(<SidebarHarness />);
    const aside = container.querySelector("aside");
    expect(aside?.getAttribute("data-collapsed")).toBe("false");
    expect(aside?.className).toContain("w-[228px]");

    // Collapse via header button
    fireEvent.click(screen.getByRole("button", { name: "Recolher barra lateral" }));
    expect(aside?.getAttribute("data-collapsed")).toBe("true");
    expect(aside?.className).toContain("w-[56px]");
    expect(screen.queryByText("Jobs AI-gency")).toBeNull();

    // Persisted in localStorage
    const stored = JSON.parse(
      window.localStorage.getItem(APPEARANCE_STORAGE_KEY) || "{}",
    );
    expect(stored.sidebarCollapsed).toBe(true);

    // Portal tooltip on hover for Vagas displays count
    const jobsBtn = screen.getByRole("button", { name: "Vagas" });
    fireEvent.mouseEnter(jobsBtn);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip.textContent).toBe("Vagas · 420");
    expect(tooltip.parentElement).toBe(document.body);
    fireEvent.mouseLeave(jobsBtn);
    expect(screen.queryByRole("tooltip")).toBeNull();

    // Sidecar popover opens to the right of rail
    const sidecarBtn = screen.getByRole("button", {
      name: "Status do backend e WebSocket",
    });
    fireEvent.click(sidecarBtn);
    const dialog = screen.getByRole("dialog", { name: "Detalhes do Backend" });
    expect(dialog.className).toContain("left-full");

    // Expand back via rail button
    fireEvent.click(screen.getByRole("button", { name: "Expandir barra lateral" }));
    expect(aside?.getAttribute("data-collapsed")).toBe("false");
    expect(screen.getByText("Jobs AI-gency")).toBeTruthy();
  });

  it("AppearanceSettingsTab updates theme, font scale, fonts, sidebar toggle, and resets to defaults", () => {
    render(<AppearanceSettingsTab />);

    fireEvent.click(screen.getByRole("radio", { name: /Papel Jornal/i }));
    expect(document.documentElement.dataset.theme).toBe("newsprint");

    fireEvent.click(screen.getByRole("radio", { name: /Ampliada/i }));
    expect(document.documentElement.dataset.fontScale).toBe("xl");

    fireEvent.click(screen.getByRole("radio", { name: /^Inter\b/i }));
    expect(document.documentElement.dataset.fontSans).toBe("inter");

    fireEvent.click(screen.getByRole("radio", { name: /Syne/i }));
    expect(document.documentElement.dataset.fontDisplay).toBe("syne");
    expect(screen.getByText("Restrita a títulos curtos")).toBeTruthy();

    fireEvent.click(screen.getByRole("radio", { name: /JetBrains Mono/i }));
    expect(document.documentElement.dataset.fontMono).toBe("jetbrains-mono");

    const sidebarCheckbox = screen.getByRole("checkbox", {
      name: /Sidebar recolhida/i,
    }) as HTMLInputElement;
    expect(sidebarCheckbox.checked).toBe(false);
    fireEvent.click(sidebarCheckbox);
    expect(sidebarCheckbox.checked).toBe(true);

    // Reset restores all defaults
    fireEvent.click(screen.getByRole("button", { name: /Restaurar padrões/i }));
    expect(document.documentElement.dataset.theme).toBe("obsidian");
    expect(document.documentElement.dataset.fontScale).toBe("md");
    expect(document.documentElement.dataset.fontSans).toBe("geist");
    expect(document.documentElement.dataset.fontDisplay).toBe("instrument-serif");
    expect(document.documentElement.dataset.fontMono).toBe("ibm-plex-mono");
    expect(sidebarCheckbox.checked).toBe(false);
  });

  it("SettingsPage exposes the Aparência tab and renders AppearanceSettingsTab when clicked", () => {
    render(<SettingsPage initialTab="accounts" />);
    const tabBtn = screen.getByRole("button", { name: "Aparência" });
    fireEvent.click(tabBtn);
    expect(screen.getByText("Aparência & Tipografia")).toBeTruthy();
    expect(screen.getByRole("radiogroup", { name: "Paleta de cores" })).toBeTruthy();
  });
});
