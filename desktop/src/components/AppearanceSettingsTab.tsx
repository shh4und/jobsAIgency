import {
  Check,
  PanelLeft,
  Palette,
  RotateCcw,
  Type,
} from "lucide-react";
import {
  DISPLAY_FONT_PRESETS,
  FONT_SCALE_PRESETS,
  MONO_FONT_PRESETS,
  SANS_FONT_PRESETS,
  THEME_PRESETS,
  useAppearance,
} from "../lib/appearance";

export function AppearanceSettingsTab() {
  const {
    prefs,
    setTheme,
    setFontScale,
    setSansFont,
    setDisplayFont,
    setMonoFont,
    setSidebarCollapsed,
    resetAppearance,
  } = useAppearance();

  return (
    <div className="mx-auto max-w-6xl space-y-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-sans text-xl font-semibold tracking-tight text-ink-primary">
            Aparência &amp; Tipografia
          </h2>
          <p className="editorial-byline mt-0.5 text-xs">
            Tema de cores, escala global de texto, famílias tipográficas offline
            e modo da barra lateral. Todas as alterações aplicam-se
            imediatamente.
          </p>
        </div>

        <button
          type="button"
          onClick={resetAppearance}
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-hairline-strong bg-surface-2 px-3 py-1.5 text-xs font-medium text-ink-primary transition-colors hover:border-accent/50 hover:bg-surface-3"
        >
          <RotateCcw className="h-3.5 w-3.5 text-accent" />
          <span>Restaurar padrões</span>
        </button>
      </div>

      {/* 1. Color Palette (6 presets) */}
      <section className="editorial-rule space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex items-center gap-2">
            <Palette className="h-4 w-4 text-accent" />
            <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
              Paleta de Cores
            </h3>
          </div>
          <span className="text-xs text-ink-muted">
            6 temas calibrados com contraste WCAG AA (&gt;= 4.5:1)
          </span>
        </div>

        <div
          role="radiogroup"
          aria-label="Paleta de cores"
          className="grid grid-cols-1 gap-px border border-hairline bg-hairline sm:grid-cols-2 lg:grid-cols-3"
        >
          {THEME_PRESETS.map((preset) => {
            const active = prefs.theme === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => setTheme(preset.id)}
                className={`group flex flex-col justify-between gap-3 p-4 text-left transition-colors ${
                  active
                    ? "bg-surface-2 ring-1 ring-inset ring-accent"
                    : "bg-surface-1 hover:bg-surface-2/60"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-semibold text-ink-primary">
                        {preset.name}
                      </span>
                      <span className="rounded-[var(--radius-control)] border border-hairline bg-canvas/70 px-1.5 py-0.5 text-[0.6875rem] font-medium text-ink-secondary">
                        {preset.mode === "light" ? "Claro" : "Escuro"}
                      </span>
                      {preset.isDefault && (
                        <span className="text-[0.6875rem] text-ink-muted">
                          Padrão
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-ink-secondary">
                      {preset.concept}
                    </p>
                  </div>

                  <span
                    aria-hidden="true"
                    className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-[var(--radius-control)] border transition-colors ${
                      active
                        ? "border-accent bg-accent text-accent-contrast"
                        : "border-hairline-strong bg-canvas/60 text-transparent"
                    }`}
                  >
                    <Check className="h-3 w-3" />
                  </span>
                </div>

                {/* Composite Swatch Strip */}
                <div
                  aria-hidden="true"
                  className="flex items-center gap-1.5 pt-1"
                >
                  <div className="flex h-5 flex-1 overflow-hidden rounded-[var(--radius-control)] border border-hairline-strong">
                    <span
                      className="flex-1"
                      style={{ backgroundColor: preset.swatches.canvas }}
                    />
                    <span
                      className="flex-1"
                      style={{ backgroundColor: preset.swatches.surface1 }}
                    />
                    <span
                      className="flex-1"
                      style={{ backgroundColor: preset.swatches.surface2 }}
                    />
                    <span
                      className="w-5"
                      style={{ backgroundColor: preset.swatches.accent }}
                    />
                  </div>
                  <div className="flex items-center gap-1">
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: preset.swatches.statusOk }}
                    />
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: preset.swatches.statusWarn }}
                    />
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: preset.swatches.statusErr }}
                    />
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* 2. Global Font Scale */}
      <section className="editorial-rule space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex items-center gap-2">
            <Type className="h-4 w-4 text-accent" />
            <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
              Escala Global de Fonte
            </h3>
          </div>
          <span className="tabular-nums-mono text-xs text-ink-muted">
            Base atual:{" "}
            {FONT_SCALE_PRESETS.find((s) => s.id === prefs.fontScale)?.pxLabel}
          </span>
        </div>

        <div
          role="radiogroup"
          aria-label="Escala global de fonte"
          className="grid grid-cols-2 gap-px border border-hairline bg-hairline sm:grid-cols-4"
        >
          {FONT_SCALE_PRESETS.map((scale) => {
            const active = prefs.fontScale === scale.id;
            return (
              <button
                key={scale.id}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => setFontScale(scale.id)}
                className={`flex flex-col items-start justify-between gap-1 px-4 py-3 text-left transition-colors ${
                  active
                    ? "bg-surface-2 ring-1 ring-inset ring-accent"
                    : "bg-surface-1 hover:bg-surface-2/60"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-ink-primary">
                    {scale.label}
                  </span>
                  <span
                    className={`tabular-nums-mono text-xs ${
                      active ? "text-accent" : "text-ink-muted"
                    }`}
                  >
                    {scale.pxLabel}
                  </span>
                </div>
                <span className="text-[0.6875rem] text-ink-muted">
                  {scale.isDefault
                    ? "Equilíbrio editorial padrão"
                    : scale.id === "sm"
                      ? "Máxima densidade de informação"
                      : scale.id === "lg"
                        ? "Leitura confortável em 1080p+"
                        : "Texto ampliado em alta legibilidade"}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* 3. Typography (3 independent groups) */}
      <section className="editorial-rule space-y-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
            Tipografia (Fontes Offline)
          </h3>
          <span className="text-xs text-ink-muted">
            Display aplicada apenas em títulos principais (h1) e KPIs &gt;= 24px
          </span>
        </div>

        {/* 3a. Sans */}
        <div className="space-y-2">
          <div className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-secondary">
            Interface (Sans)
          </div>
          <div
            role="radiogroup"
            aria-label="Fonte de interface (Sans)"
            className="grid grid-cols-1 gap-px border border-hairline bg-hairline sm:grid-cols-2"
          >
            {SANS_FONT_PRESETS.map((font) => {
              const active = prefs.sansFont === font.id;
              return (
                <button
                  key={font.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => setSansFont(font.id)}
                  className={`flex flex-col gap-1.5 px-4 py-3 text-left transition-colors ${
                    active
                      ? "bg-surface-2 ring-1 ring-inset ring-accent"
                      : "bg-surface-1 hover:bg-surface-2/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className="text-base font-semibold text-ink-primary"
                      style={{ fontFamily: font.cssFamily }}
                    >
                      {font.label}
                    </span>
                    {font.isDefault && (
                      <span className="text-[0.6875rem] text-ink-muted">
                        Padrão
                      </span>
                    )}
                  </div>
                  <span
                    className="text-xs text-ink-secondary"
                    style={{ fontFamily: font.cssFamily }}
                  >
                    {font.description}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 3b. Display */}
        <div className="space-y-2">
          <div className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-secondary">
            Títulos &amp; KPIs (Display)
          </div>
          <div
            role="radiogroup"
            aria-label="Fonte de títulos e KPIs (Display)"
            className="grid grid-cols-1 gap-px border border-hairline bg-hairline sm:grid-cols-2 lg:grid-cols-4"
          >
            {DISPLAY_FONT_PRESETS.map((font) => {
              const active = prefs.displayFont === font.id;
              return (
                <button
                  key={font.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => setDisplayFont(font.id)}
                  className={`flex flex-col justify-between gap-2 px-4 py-3 text-left transition-colors ${
                    active
                      ? "bg-surface-2 ring-1 ring-inset ring-accent"
                      : "bg-surface-1 hover:bg-surface-2/60"
                  }`}
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="text-xs font-medium text-ink-secondary">
                        {font.label}
                      </span>
                      {font.isDefault && (
                        <span className="text-[0.6875rem] text-ink-muted">
                          Padrão
                        </span>
                      )}
                    </div>
                    <div
                      className="text-2xl leading-tight text-ink-primary"
                      style={{
                        fontFamily: font.cssFamily,
                        fontWeight:
                          font.id === "barlow-condensed" || font.id === "syne"
                            ? 600
                            : 400,
                      }}
                    >
                      Dashboard · 106
                    </div>
                  </div>
                  <div className="space-y-1">
                    <p className="text-[0.6875rem] text-ink-muted">
                      {font.description}
                    </p>
                    {font.note && (
                      <span className="inline-flex rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/12 px-1.5 py-0.5 text-[0.6875rem] font-medium text-status-warn-fg">
                        {font.note}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* 3c. Mono */}
        <div className="space-y-2">
          <div className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-secondary">
            Dados &amp; Logs (Mono)
          </div>
          <div
            role="radiogroup"
            aria-label="Fonte de dados e logs (Mono)"
            className="grid grid-cols-1 gap-px border border-hairline bg-hairline sm:grid-cols-2"
          >
            {MONO_FONT_PRESETS.map((font) => {
              const active = prefs.monoFont === font.id;
              return (
                <button
                  key={font.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  onClick={() => setMonoFont(font.id)}
                  className={`flex flex-col gap-1.5 px-4 py-3 text-left transition-colors ${
                    active
                      ? "bg-surface-2 ring-1 ring-inset ring-accent"
                      : "bg-surface-1 hover:bg-surface-2/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-ink-primary">
                      {font.label}
                    </span>
                    {font.isDefault && (
                      <span className="text-[0.6875rem] text-ink-muted">
                        Padrão
                      </span>
                    )}
                  </div>
                  <div
                    className="tabular-data truncate text-xs text-ink-secondary"
                    style={{ fontFamily: font.cssFamily }}
                  >
                    01 · 127.0.0.1:8788 · $0.0412
                  </div>
                  <span className="text-[0.6875rem] text-ink-muted">
                    {font.description}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* 4. Navigation (Sidebar rail toggle) */}
      <section className="editorial-rule space-y-3">
        <div className="flex items-center gap-2">
          <PanelLeft className="h-4 w-4 text-accent" />
          <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
            Navegação
          </h3>
        </div>

        <label className="editorial-grid flex cursor-pointer items-center justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-surface-2/50">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-ink-primary">
                Sidebar recolhida (modo rail 56px)
              </span>
              <kbd className="rounded-[var(--radius-control)] border border-hairline-strong bg-canvas px-1.5 py-0.5 text-[0.6875rem] text-ink-secondary">
                Ctrl+B
              </kbd>
            </div>
            <p className="mt-0.5 text-xs text-ink-secondary">
              Mantém ícones, badges compactos de HITL/Q&amp;A, tooltips e o
              popover do backend em 56px de largura.
            </p>
          </div>

          <span className="relative inline-flex shrink-0 items-center">
            <input
              type="checkbox"
              checked={prefs.sidebarCollapsed}
              onChange={(e) => setSidebarCollapsed(e.target.checked)}
              aria-label="Sidebar recolhida (modo rail 56px)"
              className="peer sr-only"
            />
            <span
              aria-hidden="true"
              className={`relative inline-flex h-5 w-9 items-center rounded-full border transition peer-focus-visible:ring-2 peer-focus-visible:ring-accent/60 ${
                prefs.sidebarCollapsed
                  ? "border-accent bg-accent"
                  : "border-hairline-strong bg-surface-2"
              }`}
            >
              <span
                className={`inline-block h-3.5 w-3.5 transform rounded-full shadow-xs transition ${
                  prefs.sidebarCollapsed
                    ? "translate-x-4 bg-canvas"
                    : "translate-x-0.5 bg-ink-primary"
                }`}
              />
            </span>
          </span>
        </label>
      </section>

      {/* 5. Live Specimen Preview */}
      <section className="editorial-rule-accent space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="font-sans text-lg font-semibold tracking-tight text-ink-primary">
            Pré-visualização ao Vivo
          </h3>
          <span className="tabular-nums-mono text-xs text-ink-muted">
            {prefs.theme} · {prefs.fontScale} · {prefs.sansFont} /{" "}
            {prefs.displayFont} / {prefs.monoFont}
          </span>
        </div>

        <div className="editorial-grid space-y-4 p-5">
          <div className="flex flex-wrap items-end justify-between gap-4 border-b border-hairline pb-4">
            <div className="min-w-0">
              <div className="editorial-headline text-[1.75rem] text-ink-primary">
                Dossiê Operacional
              </div>
              <p className="editorial-byline mt-1 text-xs">
                Subtítulo editorial em peso normal na fonte Sans ativa — sem
                itálico.
              </p>
            </div>

            <div className="flex items-baseline gap-6">
              <div>
                <div className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  Vagas
                </div>
                <div className="font-editorial tabular-data text-4xl font-normal tracking-tight text-ink-primary">
                  106
                </div>
              </div>
              <div>
                <div className="text-[0.6875rem] font-medium uppercase tracking-[0.08em] text-ink-muted">
                  Custo 30d
                </div>
                <div className="font-editorial tabular-data text-4xl font-normal tracking-tight text-accent">
                  $0.0412
                </div>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-ok/35 bg-status-ok/14 px-2 py-0.5 text-xs font-medium text-status-ok-fg">
                <span className="h-1.5 w-1.5 rounded-full bg-status-ok" />
                OK · Aplicada
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-warn/35 bg-status-warn/14 px-2 py-0.5 text-xs font-medium text-status-warn-fg">
                <span className="h-1.5 w-1.5 rounded-full bg-status-warn" />
                Warn · HITL
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-status-err/35 bg-status-err/14 px-2 py-0.5 text-xs font-medium text-status-err-fg">
                <span className="h-1.5 w-1.5 rounded-full bg-status-err" />
                Err · Falha
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] border border-accent/35 bg-accent-subtle px-2 py-0.5 text-xs font-medium text-accent">
                Acento
              </span>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                tabIndex={-1}
                className="rounded-[var(--radius-control)] bg-ink-primary px-3 py-1.5 text-xs font-medium text-canvas"
              >
                Ação Principal
              </button>
              <button
                type="button"
                tabIndex={-1}
                className="rounded-[var(--radius-control)] bg-accent px-3 py-1.5 text-xs font-medium text-accent-contrast"
              >
                Destaque
              </button>
            </div>
          </div>

          <div className="tabular-nums-mono rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2 text-xs text-ink-secondary">
            19:42:08.120 · <span className="text-status-info-fg">INFO</span> ·
            apply · Formulário validado em 127.0.0.1:8788 ·{" "}
            <span className="text-status-ok-fg">$0.0029</span>
          </div>
        </div>
      </section>
    </div>
  );
}
