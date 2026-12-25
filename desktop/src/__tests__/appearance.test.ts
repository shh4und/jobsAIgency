import fs from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  APPEARANCE_STORAGE_KEY,
  DEFAULT_APPEARANCE,
  DISPLAY_FONT_PRESETS,
  FONT_SCALE_PRESETS,
  MONO_FONT_PRESETS,
  SANS_FONT_PRESETS,
  THEME_PRESETS,
  applyAppearanceToDocument,
  getAppearanceSnapshot,
  initAppearance,
  readStoredAppearance,
  resetAppearance,
  sanitizeAppearance,
  updateAppearance,
} from "../lib/appearance";

describe("appearance store & multi-theme invariants", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.removeAttribute("data-font-scale");
    document.documentElement.removeAttribute("data-font-sans");
    document.documentElement.removeAttribute("data-font-display");
    document.documentElement.removeAttribute("data-font-mono");
    initAppearance();
  });

  afterEach(() => {
    window.localStorage.clear();
    resetAppearance();
  });

  it("exposes the complete official catalog of themes, scales, and font presets", () => {
    expect(THEME_PRESETS.map((t) => t.id)).toEqual([
      "obsidian",
      "swiss",
      "forest",
      "cobalt",
      "zinc",
      "newsprint",
    ]);
    expect(THEME_PRESETS.filter((t) => t.mode === "light").map((t) => t.id)).toEqual([
      "newsprint",
    ]);
    expect(FONT_SCALE_PRESETS.map((s) => s.id)).toEqual(["sm", "md", "lg", "xl"]);
    expect(SANS_FONT_PRESETS.map((f) => f.id)).toEqual(["geist", "inter"]);
    expect(DISPLAY_FONT_PRESETS.map((f) => f.id)).toEqual([
      "instrument-serif",
      "newsreader",
      "barlow-condensed",
      "syne",
    ]);
    expect(MONO_FONT_PRESETS.map((f) => f.id)).toEqual([
      "ibm-plex-mono",
      "jetbrains-mono",
    ]);
  });

  it("initializes with defaults and applies data-* attributes to documentElement", () => {
    expect(getAppearanceSnapshot()).toEqual(DEFAULT_APPEARANCE);
    expect(document.documentElement.dataset.theme).toBe("obsidian");
    expect(document.documentElement.dataset.fontScale).toBe("md");
    expect(document.documentElement.dataset.fontSans).toBe("geist");
    expect(document.documentElement.dataset.fontDisplay).toBe("instrument-serif");
    expect(document.documentElement.dataset.fontMono).toBe("ibm-plex-mono");
  });

  it("sanitizes corrupted or unknown localStorage values safely", () => {
    window.localStorage.setItem(APPEARANCE_STORAGE_KEY, "{not-valid-json");
    expect(readStoredAppearance()).toEqual(DEFAULT_APPEARANCE);

    const partial = sanitizeAppearance({
      theme: "invalid-theme",
      fontScale: "xl",
      sansFont: "comic-sans",
      displayFont: "syne",
      monoFont: "jetbrains-mono",
      sidebarCollapsed: "yes",
    });
    expect(partial).toEqual({
      theme: "obsidian",
      fontScale: "xl",
      sansFont: "geist",
      displayFont: "syne",
      monoFont: "jetbrains-mono",
      sidebarCollapsed: false,
    });
  });

  it("persists updates to localStorage and updates documentElement dataset immediately", () => {
    updateAppearance({
      theme: "newsprint",
      fontScale: "lg",
      sansFont: "inter",
      displayFont: "barlow-condensed",
      monoFont: "jetbrains-mono",
      sidebarCollapsed: true,
    });

    expect(document.documentElement.dataset.theme).toBe("newsprint");
    expect(document.documentElement.dataset.fontScale).toBe("lg");
    expect(document.documentElement.dataset.fontSans).toBe("inter");
    expect(document.documentElement.dataset.fontDisplay).toBe("barlow-condensed");
    expect(document.documentElement.dataset.fontMono).toBe("jetbrains-mono");

    const stored = JSON.parse(
      window.localStorage.getItem(APPEARANCE_STORAGE_KEY) || "{}",
    );
    expect(stored).toEqual({
      theme: "newsprint",
      fontScale: "lg",
      sansFont: "inter",
      displayFont: "barlow-condensed",
      monoFont: "jetbrains-mono",
      sidebarCollapsed: true,
    });

    // Re-hydrating from storage restores exact preferences
    applyAppearanceToDocument(DEFAULT_APPEARANCE);
    const reloaded = initAppearance();
    expect(reloaded.theme).toBe("newsprint");
    expect(reloaded.sidebarCollapsed).toBe(true);
    expect(document.documentElement.dataset.theme).toBe("newsprint");
  });

  it("resets appearance back to official defaults", () => {
    updateAppearance({ theme: "swiss", fontScale: "xl", sidebarCollapsed: true });
    resetAppearance();
    expect(getAppearanceSnapshot()).toEqual(DEFAULT_APPEARANCE);
    expect(document.documentElement.dataset.theme).toBe("obsidian");
    expect(document.documentElement.dataset.fontScale).toBe("md");
  });

  it("keeps styles/index.css free of legacy tokens, cv05, italics, and hardcoded scrollbar/select colors", () => {
    const cssPath = path.resolve(__dirname, "../styles/index.css");
    const css = fs.readFileSync(cssPath, "utf8");

    expect(css).toContain("@theme inline");
    expect(css).not.toContain('"cv05"');
    expect(css).not.toContain("--bg-");
    expect(css).not.toContain("--text-");
    expect(css).not.toContain("--accent-editorial");
    expect(css).not.toContain("stroke='%239e9a91'");
    expect(css).not.toContain("#2c2a26");
    expect(css).not.toContain("#423f39");
    expect(css).not.toContain("font-style: italic");

    for (const preset of THEME_PRESETS) {
      expect(css).toContain(`[data-theme="${preset.id}"]`);
    }
  });

  it("enforces zero fixed-pixel typography classes (text-[...px]) across desktop/src", () => {
    const srcRoot = path.resolve(__dirname, "..");
    const fixedPxRegex = /text-\[\d+(?:\.\d+)?px\]/g;
    const violations: string[] = [];

    function walk(dir: string) {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (entry.name === "__tests__") continue;
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (/\.(tsx?|css)$/.test(entry.name)) {
          const content = fs.readFileSync(full, "utf8");
          const matches = content.match(fixedPxRegex);
          if (matches && matches.length > 0) {
            violations.push(
              `${path.relative(srcRoot, full)}: ${matches.join(", ")}`,
            );
          }
        }
      }
    }

    walk(srcRoot);
    expect(violations).toEqual([]);
  });
});
