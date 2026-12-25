import { useCallback, useSyncExternalStore } from "react";

export const APPEARANCE_STORAGE_KEY = "job_agent.ui.appearance";

export type ThemeId =
  | "obsidian"
  | "swiss"
  | "forest"
  | "cobalt"
  | "zinc"
  | "newsprint";

export type FontScaleId = "sm" | "md" | "lg" | "xl";

export type SansFontId = "geist" | "inter";

export type DisplayFontId =
  | "instrument-serif"
  | "newsreader"
  | "barlow-condensed"
  | "syne";

export type MonoFontId = "ibm-plex-mono" | "jetbrains-mono";

export interface AppearancePrefs {
  theme: ThemeId;
  fontScale: FontScaleId;
  sansFont: SansFontId;
  displayFont: DisplayFontId;
  monoFont: MonoFontId;
  sidebarCollapsed: boolean;
}

export interface ThemePreset {
  id: ThemeId;
  name: string;
  concept: string;
  mode: "dark" | "light";
  isDefault?: boolean;
  swatches: {
    canvas: string;
    surface1: string;
    surface2: string;
    inkPrimary: string;
    accent: string;
    statusOk: string;
    statusWarn: string;
    statusErr: string;
  };
}

export interface FontScalePreset {
  id: FontScaleId;
  label: string;
  px: number;
  pxLabel: string;
  isDefault?: boolean;
}

export interface FontFamilyPreset<T extends string> {
  id: T;
  label: string;
  cssFamily: string;
  description: string;
  note?: string;
  isDefault?: boolean;
}

export const THEME_PRESETS: readonly ThemePreset[] = [
  {
    id: "obsidian",
    name: "Obsidiana & Cobre",
    concept: "Dossiê mineral quente",
    mode: "dark",
    isDefault: true,
    swatches: {
      canvas: "#0d0d0c",
      surface1: "#151513",
      surface2: "#1e1d1a",
      inkPrimary: "#eceae4",
      accent: "#d4824a",
      statusOk: "#5e9e76",
      statusWarn: "#c99543",
      statusErr: "#c75d57",
    },
  },
  {
    id: "swiss",
    name: "Imprensa Suíça",
    concept: "Alto contraste tipográfico",
    mode: "dark",
    swatches: {
      canvas: "#0a0a0b",
      surface1: "#121214",
      surface2: "#1b1b1e",
      inkPrimary: "#f2f1ed",
      accent: "#d94841",
      statusOk: "#4e9a6d",
      statusWarn: "#d49a3a",
      statusErr: "#d94841",
    },
  },
  {
    id: "forest",
    name: "Arquivo Florestal",
    concept: "Biblioteca noturna dessaturada",
    mode: "dark",
    swatches: {
      canvas: "#0b0f0d",
      surface1: "#121815",
      surface2: "#1b241f",
      inkPrimary: "#e7ebe6",
      accent: "#c8a961",
      statusOk: "#62a37a",
      statusWarn: "#c8a961",
      statusErr: "#c9625b",
    },
  },
  {
    id: "cobalt",
    name: "Grafite & Cobalto",
    concept: "Técnico arquitetural frio",
    mode: "dark",
    swatches: {
      canvas: "#0b0d10",
      surface1: "#13161b",
      surface2: "#1c2129",
      inkPrimary: "#e6e9ef",
      accent: "#6390e6",
      statusOk: "#52997a",
      statusWarn: "#cc9849",
      statusErr: "#cc6060",
    },
  },
  {
    id: "zinc",
    name: "Monocromo Zinco",
    concept: "Minimalismo absoluto, foco extremo",
    mode: "dark",
    swatches: {
      canvas: "#090909",
      surface1: "#121212",
      surface2: "#1c1c1c",
      inkPrimary: "#f0f0f0",
      accent: "#e6e6e6",
      statusOk: "#639e79",
      statusWarn: "#c79a4b",
      statusErr: "#c9615b",
    },
  },
  {
    id: "newsprint",
    name: "Papel Jornal",
    concept: "Modo diurno de baixo brilho",
    mode: "light",
    swatches: {
      canvas: "#f2eee5",
      surface1: "#e9e3d5",
      surface2: "#dfd7c5",
      inkPrimary: "#171614",
      accent: "#b85324",
      statusOk: "#2e6e48",
      statusWarn: "#9c6816",
      statusErr: "#a63a35",
    },
  },
] as const;

export const FONT_SCALE_PRESETS: readonly FontScalePreset[] = [
  { id: "sm", label: "Compacta", px: 14, pxLabel: "14px" },
  { id: "md", label: "Padrão", px: 15, pxLabel: "15px", isDefault: true },
  { id: "lg", label: "Confortável", px: 16.5, pxLabel: "16.5px" },
  { id: "xl", label: "Ampliada", px: 18, pxLabel: "18px" },
] as const;

export const SANS_FONT_PRESETS: readonly FontFamilyPreset<SansFontId>[] = [
  {
    id: "geist",
    label: "Geist",
    cssFamily: '"Geist Variable", "Geist", system-ui, -apple-system, sans-serif',
    description: "Neo-grotesca precisa para interfaces densas",
    isDefault: true,
  },
  {
    id: "inter",
    label: "Inter",
    cssFamily: '"Inter Variable", "Inter", system-ui, -apple-system, sans-serif',
    description: "Alta legibilidade neutra em tabelas e rótulos",
  },
] as const;

export const DISPLAY_FONT_PRESETS: readonly FontFamilyPreset<DisplayFontId>[] = [
  {
    id: "instrument-serif",
    label: "Instrument Serif",
    cssFamily: '"Instrument Serif", Georgia, serif',
    description: "Serifa editorial condensada de alto impacto",
    isDefault: true,
  },
  {
    id: "newsreader",
    label: "Newsreader",
    cssFamily: '"Newsreader Variable", "Newsreader", Georgia, serif',
    description: "Serifa literária equilibrada para leitura longa",
  },
  {
    id: "barlow-condensed",
    label: "Barlow Condensed",
    cssFamily: '"Barlow Condensed", sans-serif',
    description: "Manchete condensada de mesa operacional",
  },
  {
    id: "syne",
    label: "Syne",
    cssFamily: '"Syne Variable", "Syne", sans-serif',
    description: "Display geométrica contemporânea",
    note: "Restrita a títulos curtos",
  },
] as const;

export const MONO_FONT_PRESETS: readonly FontFamilyPreset<MonoFontId>[] = [
  {
    id: "ibm-plex-mono",
    label: "IBM Plex Mono",
    cssFamily: '"IBM Plex Mono", ui-monospace, monospace',
    description: "Monoespaçada arquitetural para métricas e logs",
    isDefault: true,
  },
  {
    id: "jetbrains-mono",
    label: "JetBrains Mono",
    cssFamily: '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, monospace',
    description: "Alta altura-x otimizada para código e JSON",
  },
] as const;

export const DEFAULT_APPEARANCE: AppearancePrefs = {
  theme: "obsidian",
  fontScale: "md",
  sansFont: "geist",
  displayFont: "instrument-serif",
  monoFont: "ibm-plex-mono",
  sidebarCollapsed: false,
};

const VALID_THEMES = new Set<string>(THEME_PRESETS.map((p) => p.id));
const VALID_SCALES = new Set<string>(FONT_SCALE_PRESETS.map((p) => p.id));
const VALID_SANS = new Set<string>(SANS_FONT_PRESETS.map((p) => p.id));
const VALID_DISPLAY = new Set<string>(DISPLAY_FONT_PRESETS.map((p) => p.id));
const VALID_MONO = new Set<string>(MONO_FONT_PRESETS.map((p) => p.id));

export function isThemeId(value: unknown): value is ThemeId {
  return typeof value === "string" && VALID_THEMES.has(value);
}

export function isFontScaleId(value: unknown): value is FontScaleId {
  return typeof value === "string" && VALID_SCALES.has(value);
}

export function isSansFontId(value: unknown): value is SansFontId {
  return typeof value === "string" && VALID_SANS.has(value);
}

export function isDisplayFontId(value: unknown): value is DisplayFontId {
  return typeof value === "string" && VALID_DISPLAY.has(value);
}

export function isMonoFontId(value: unknown): value is MonoFontId {
  return typeof value === "string" && VALID_MONO.has(value);
}

export function sanitizeAppearance(raw: unknown): AppearancePrefs {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_APPEARANCE };
  }
  const obj = raw as Record<string, unknown>;
  return {
    theme: isThemeId(obj.theme) ? obj.theme : DEFAULT_APPEARANCE.theme,
    fontScale: isFontScaleId(obj.fontScale)
      ? obj.fontScale
      : DEFAULT_APPEARANCE.fontScale,
    sansFont: isSansFontId(obj.sansFont)
      ? obj.sansFont
      : DEFAULT_APPEARANCE.sansFont,
    displayFont: isDisplayFontId(obj.displayFont)
      ? obj.displayFont
      : DEFAULT_APPEARANCE.displayFont,
    monoFont: isMonoFontId(obj.monoFont)
      ? obj.monoFont
      : DEFAULT_APPEARANCE.monoFont,
    sidebarCollapsed:
      typeof obj.sidebarCollapsed === "boolean"
        ? obj.sidebarCollapsed
        : DEFAULT_APPEARANCE.sidebarCollapsed,
  };
}

export function readStoredAppearance(): AppearancePrefs {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return { ...DEFAULT_APPEARANCE };
    }
    const raw = window.localStorage.getItem(APPEARANCE_STORAGE_KEY);
    if (!raw) {
      return { ...DEFAULT_APPEARANCE };
    }
    const parsed: unknown = JSON.parse(raw);
    return sanitizeAppearance(parsed);
  } catch {
    return { ...DEFAULT_APPEARANCE };
  }
}

export function writeStoredAppearance(prefs: AppearancePrefs): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return;
    }
    window.localStorage.setItem(APPEARANCE_STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // Ignore storage quota or restricted webview storage errors.
  }
}

export function applyAppearanceToDocument(
  prefs: AppearancePrefs,
  root?: HTMLElement | null,
): void {
  const target =
    root ?? (typeof document !== "undefined" ? document.documentElement : null);
  if (!target) return;

  target.dataset.theme = prefs.theme;
  target.dataset.fontScale = prefs.fontScale;
  target.dataset.fontSans = prefs.sansFont;
  target.dataset.fontDisplay = prefs.displayFont;
  target.dataset.fontMono = prefs.monoFont;
}

// ---------- Lightweight external store ----------

let currentPrefs: AppearancePrefs = { ...DEFAULT_APPEARANCE };
const listeners = new Set<() => void>();

function emitChange(): void {
  for (const listener of listeners) {
    listener();
  }
}

function commitPrefs(next: AppearancePrefs): AppearancePrefs {
  const clean = sanitizeAppearance(next);
  currentPrefs = clean;
  writeStoredAppearance(clean);
  applyAppearanceToDocument(clean);
  emitChange();
  return clean;
}

export function initAppearance(): AppearancePrefs {
  const loaded = readStoredAppearance();
  currentPrefs = loaded;
  applyAppearanceToDocument(loaded);
  emitChange();
  return loaded;
}

export function getAppearanceSnapshot(): AppearancePrefs {
  return currentPrefs;
}

export function subscribeAppearance(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function updateAppearance(
  patch:
    | Partial<AppearancePrefs>
    | ((prev: AppearancePrefs) => Partial<AppearancePrefs>),
): AppearancePrefs {
  const resolved = typeof patch === "function" ? patch(currentPrefs) : patch;
  return commitPrefs({ ...currentPrefs, ...resolved });
}

export function resetAppearance(): AppearancePrefs {
  return commitPrefs({ ...DEFAULT_APPEARANCE });
}

export function useAppearance() {
  const prefs = useSyncExternalStore(
    subscribeAppearance,
    getAppearanceSnapshot,
    () => DEFAULT_APPEARANCE,
  );

  const setTheme = useCallback((theme: ThemeId) => {
    updateAppearance({ theme });
  }, []);

  const setFontScale = useCallback((fontScale: FontScaleId) => {
    updateAppearance({ fontScale });
  }, []);

  const setSansFont = useCallback((sansFont: SansFontId) => {
    updateAppearance({ sansFont });
  }, []);

  const setDisplayFont = useCallback((displayFont: DisplayFontId) => {
    updateAppearance({ displayFont });
  }, []);

  const setMonoFont = useCallback((monoFont: MonoFontId) => {
    updateAppearance({ monoFont });
  }, []);

  const setSidebarCollapsed = useCallback((sidebarCollapsed: boolean) => {
    updateAppearance({ sidebarCollapsed });
  }, []);

  const toggleSidebar = useCallback(() => {
    updateAppearance((prev) => ({ sidebarCollapsed: !prev.sidebarCollapsed }));
  }, []);

  const reset = useCallback(() => {
    resetAppearance();
  }, []);

  return {
    prefs,
    setTheme,
    setFontScale,
    setSansFont,
    setDisplayFont,
    setMonoFont,
    setSidebarCollapsed,
    toggleSidebar,
    resetAppearance: reset,
  };
}
