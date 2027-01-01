import { useState } from "react";
import { ChevronDown, ChevronRight, Plus, Trash2, X } from "lucide-react";

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function profileFieldClass(invalid = false): string {
  return `w-full rounded-[var(--radius-control)] border bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted transition focus:outline-none ${
    invalid
      ? "border-status-err focus:border-status-err"
      : "border-hairline focus:border-accent"
  }`;
}

export function nullableStr(val: string): string | null {
  const trimmed = val.trim();
  return trimmed ? trimmed : null;
}

export function nullableNum(val: string): number | null {
  const trimmed = val.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

export function ProfileIsoDateInput({
  id,
  value,
  onChange,
  placeholder = "AAAA-MM-DD",
  ariaLabel,
}: {
  id?: string;
  value: string | null | undefined;
  onChange: (next: string | null) => void;
  placeholder?: string;
  ariaLabel?: string;
}) {
  const strVal = value ?? "";
  const isInvalid = Boolean(strVal.trim()) && !ISO_DATE_RE.test(strVal.trim());
  return (
    <div>
      <input
        id={id}
        type="text"
        inputMode="numeric"
        maxLength={10}
        aria-label={ariaLabel}
        value={strVal}
        onChange={(e) => onChange(nullableStr(e.target.value))}
        placeholder={placeholder}
        className={`mt-1 font-mono ${profileFieldClass(isInvalid)}`}
      />
      {isInvalid && (
        <p className="mt-1 text-[0.6875rem] text-status-err">
          Use o formato AAAA-MM-DD (ex.: 2026-08-01).
        </p>
      )}
    </div>
  );
}

export function ProfileToggleSwitch({
  id,
  checked,
  onChange,
  label,
  description,
  badge,
}: {
  id?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  description?: string;
  badge?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-[var(--radius-control)] border border-hairline bg-canvas px-3 py-2.5 transition">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-ink-primary">
          <span>{label}</span>
          {badge && (
            <span className="rounded-full bg-surface-2 px-1.5 py-0.5 font-mono text-[0.625rem] font-normal text-ink-muted">
              {badge}
            </span>
          )}
        </div>
        {description && (
          <p className="mt-0.5 text-xs text-ink-muted">{description}</p>
        )}
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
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
  );
}

export function ProfileTagListInput({
  id,
  label,
  helper,
  values,
  placeholder,
  onChange,
  accent = "accent",
}: {
  id?: string;
  label: string;
  helper?: string;
  values: string[];
  placeholder: string;
  onChange: (next: string[]) => void;
  accent?: "accent" | "err";
}) {
  const [input, setInput] = useState("");

  const addItems = () => {
    const parts = input
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s.length > 0);
    if (parts.length === 0) return;
    const existing = new Set(values.map((v) => v.toLowerCase()));
    const next = [...values];
    for (const part of parts) {
      if (!existing.has(part.toLowerCase())) {
        next.push(part);
        existing.add(part.toLowerCase());
      }
    }
    onChange(next);
    setInput("");
  };

  const removeItem = (idx: number) => {
    onChange(values.filter((_, i) => i !== idx));
  };

  const chipClass =
    accent === "err"
      ? "border-status-err/35 bg-status-err/12 text-status-err"
      : "border-accent/35 bg-accent-subtle text-accent";

  return (
    <div>
      <label
        htmlFor={id}
        className="block text-xs font-medium text-ink-secondary"
      >
        {label}
      </label>
      {helper && <p className="mt-0.5 text-xs text-ink-muted">{helper}</p>}
      <div className="mt-1.5 flex gap-1.5">
        <input
          id={id}
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              addItems();
            }
          }}
          placeholder={placeholder}
          className="min-w-0 flex-1 rounded-[var(--radius-control)] border border-hairline bg-canvas px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none"
        />
        <button
          type="button"
          onClick={addItems}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs font-medium text-ink-primary transition hover:border-hairline-strong hover:bg-surface-3"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>Adicionar</span>
        </button>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {values.length === 0 ? (
          <span className="text-xs text-ink-muted">Nenhum item adicionado.</span>
        ) : (
          values.map((item, idx) => (
            <span
              key={`${item}-${idx}`}
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${chipClass}`}
            >
              <span>{item}</span>
              <button
                type="button"
                onClick={() => removeItem(idx)}
                className="opacity-75 hover:opacity-100"
                aria-label={`Remover ${item}`}
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))
        )}
      </div>
    </div>
  );
}

export function ProfileSectionCard({
  id,
  title,
  count,
  open: controlledOpen,
  defaultOpen = false,
  onOpenChange,
  hasError = false,
  action,
  children,
}: {
  id?: string;
  title: string;
  count?: number;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (next: boolean) => void;
  hasError?: boolean;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  const [internalOpen, setInternalOpen] = useState(defaultOpen);
  const isControlled = controlledOpen !== undefined;
  const open = isControlled ? controlledOpen : internalOpen;

  const toggle = () => {
    const next = !open;
    if (!isControlled) setInternalOpen(next);
    onOpenChange?.(next);
  };

  return (
    <section
      id={id}
      className={`rounded-[var(--radius-card)] border bg-surface-1 p-4 transition-colors ${
        hasError ? "border-status-err/60" : "border-hairline"
      }`}
    >
      <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2">
        <button
          type="button"
          aria-expanded={open}
          onClick={toggle}
          className="inline-flex items-center gap-1.5 text-left text-xs font-semibold uppercase tracking-wider text-ink-primary transition-colors hover:text-accent"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 text-ink-secondary" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-ink-secondary" />
          )}
          <span>{title}</span>
          {count !== undefined && (
            <span className="ml-1 rounded-[var(--radius-control)] bg-surface-2 px-1.5 py-0.5 font-mono text-[0.6875rem] font-normal text-ink-secondary">
              {count}
            </span>
          )}
        </button>
        {action}
      </div>
      {open && <div className="mt-3.5 space-y-3">{children}</div>}
    </section>
  );
}

export function ProfileLinesListEditor({
  id,
  label,
  values,
  onChange,
  placeholder,
}: {
  id?: string;
  label: string;
  values: string[];
  onChange: (next: string[]) => void;
  placeholder: string;
}) {
  return (
    <div>
      <label
        htmlFor={id}
        className="block text-xs font-medium text-ink-secondary"
      >
        {label}
      </label>
      <textarea
        id={id}
        rows={Math.min(8, Math.max(3, values.length + 1))}
        value={values.join("\n")}
        onChange={(e) =>
          onChange(
            e.target.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean),
          )
        }
        placeholder={placeholder}
        className={`mt-1 ${profileFieldClass()}`}
      />
      <p className="mt-1 text-xs text-ink-muted">Um item por linha.</p>
    </div>
  );
}

export function ProfileKeyValueEditor({
  entries,
  onChange,
  keyPlaceholder,
  valuePlaceholder,
  multiline = false,
  addLabel = "Adicionar",
}: {
  entries: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
  keyPlaceholder: string;
  valuePlaceholder: string;
  multiline?: boolean;
  addLabel?: string;
}) {
  const [newKey, setNewKey] = useState("");
  const [newVal, setNewVal] = useState("");
  const pairs = Object.entries(entries);

  const handleAdd = () => {
    const k = newKey.trim();
    if (!k) return;
    onChange({ ...entries, [k]: newVal.trim() });
    setNewKey("");
    setNewVal("");
  };

  const handleUpdate = (oldKey: string, nextVal: string) => {
    onChange({ ...entries, [oldKey]: nextVal });
  };

  const handleRemove = (keyToRemove: string) => {
    const copy = { ...entries };
    delete copy[keyToRemove];
    onChange(copy);
  };

  return (
    <div className="space-y-2.5">
      {pairs.map(([k, v]) => (
        <div
          key={k}
          className="space-y-1.5 rounded-[var(--radius-control)] border border-hairline bg-canvas p-2.5"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-xs font-medium text-accent">
              {k}
            </span>
            <button
              type="button"
              onClick={() => handleRemove(k)}
              className="inline-flex items-center gap-1 rounded-[var(--radius-control)] px-1.5 py-0.5 text-xs text-status-err hover:bg-status-err/15"
              aria-label={`Remover ${k}`}
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </div>
          {multiline ? (
            <textarea
              rows={3}
              value={v}
              onChange={(e) => handleUpdate(k, e.target.value)}
              className={profileFieldClass()}
            />
          ) : (
            <input
              type="text"
              value={v}
              onChange={(e) => handleUpdate(k, e.target.value)}
              className={profileFieldClass()}
            />
          )}
        </div>
      ))}

      <div className="space-y-2 rounded-[var(--radius-control)] border border-dashed border-hairline-strong bg-canvas/60 p-2.5">
        <input
          type="text"
          value={newKey}
          onChange={(e) => setNewKey(e.target.value)}
          placeholder={keyPlaceholder}
          className={`font-mono ${profileFieldClass()}`}
        />
        {multiline ? (
          <textarea
            rows={2}
            value={newVal}
            onChange={(e) => setNewVal(e.target.value)}
            placeholder={valuePlaceholder}
            className={profileFieldClass()}
          />
        ) : (
          <input
            type="text"
            value={newVal}
            onChange={(e) => setNewVal(e.target.value)}
            placeholder={valuePlaceholder}
            className={profileFieldClass()}
          />
        )}
        <button
          type="button"
          onClick={handleAdd}
          disabled={!newKey.trim()}
          className="inline-flex items-center gap-1 rounded-[var(--radius-control)] border border-hairline bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-3 disabled:opacity-45"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>{addLabel}</span>
        </button>
      </div>
    </div>
  );
}
