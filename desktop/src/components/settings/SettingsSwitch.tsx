interface SettingsSwitchProps {
  id: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  envVar?: string;
  description?: string;
  dirty?: boolean;
  highlighted?: boolean;
  error?: string;
}

export function SettingsSwitch({
  id,
  checked,
  onChange,
  label,
  envVar,
  description,
  dirty,
  highlighted,
  error,
}: SettingsSwitchProps) {
  const labelId = `${id}-label`;

  return (
    <div
      className={`rounded-[var(--radius-control)] border px-3 py-2.5 transition ${
        error
          ? "border-status-err/70 bg-status-err/10"
          : highlighted
            ? "border-accent bg-accent-subtle ring-2 ring-accent/55"
            : dirty
              ? "border-accent/55 bg-accent-subtle"
              : "border-hairline bg-canvas"
      }`}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <label
            id={labelId}
            htmlFor={id}
            className="flex cursor-pointer flex-wrap items-center gap-x-2 gap-y-0.5 text-xs font-medium text-ink-primary"
          >
            <span>{label}</span>
            {envVar && (
              <span className="font-mono text-[0.6875rem] font-normal text-ink-muted">
                {envVar}
              </span>
            )}
            {dirty && (
              <span
                className="h-1.5 w-1.5 rounded-full bg-accent"
                title="Alterado"
              />
            )}
          </label>
          {description && (
            <p className="mt-0.5 text-xs text-ink-muted">{description}</p>
          )}
        </div>
        <button
          id={id}
          type="button"
          role="switch"
          aria-checked={checked}
          aria-labelledby={labelId}
          onClick={() => onChange(!checked)}
          className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition ${
            checked
              ? "border-accent bg-accent"
              : "border-hairline-strong bg-surface-2"
          }`}
        >
          <span
            className={`inline-block h-3.5 w-3.5 transform rounded-full shadow-xs transition ${
              checked
                ? "translate-x-4 bg-canvas"
                : "translate-x-0.5 bg-ink-primary"
            }`}
          />
        </button>
      </div>
      {error && (
        <p className="mt-1.5 text-[0.6875rem] font-medium text-status-err">
          {error}
        </p>
      )}
    </div>
  );
}
