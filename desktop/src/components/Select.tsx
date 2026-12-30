import {
  Children,
  isValidElement,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";

interface SelectOption {
  value: string;
  label: ReactNode;
  disabled?: boolean;
}

export interface SelectChangeEvent {
  target: { value: string };
}

interface SelectProps {
  value: string | number | undefined | null;
  onChange?: (event: SelectChangeEvent) => void;
  /** `<option>` elements, exactly like a native `<select>`. */
  children?: ReactNode;
  disabled?: boolean;
  className?: string;
  id?: string;
  name?: string;
  title?: string;
  "aria-label"?: string;
}

type OptionElement = ReactElement<{
  value?: string | number;
  disabled?: boolean;
  children?: ReactNode;
}>;

function collectOptions(children: ReactNode, out: SelectOption[] = []): SelectOption[] {
  Children.forEach(children, (child) => {
    if (!isValidElement(child)) return;
    const el = child as OptionElement;
    if (el.type === "option") {
      const raw = el.props.value ?? el.props.children;
      out.push({
        value: String(raw ?? ""),
        label: el.props.children,
        disabled: el.props.disabled,
      });
    } else if (el.props.children) {
      // Fragments / optgroups
      collectOptions(el.props.children, out);
    }
  });
  return out;
}

/**
 * Theme-consistent drop-in replacement for the native `<select>`.
 *
 * The native popup in WebKitGTK/Tauri ignores CSS (renders a light GTK menu),
 * so this renders its own dark listbox while keeping the `<select>` API
 * (`value`, `onChange(e) => e.target.value`, `<option>` children).
 */
export function Select({
  value,
  onChange,
  children,
  disabled,
  className = "",
  id,
  name,
  title,
  "aria-label": ariaLabel,
}: SelectProps) {
  const options = collectOptions(children);
  const current = String(value ?? "");
  const selected = options.find((o) => o.value === current);

  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [rect, setRect] = useState<{ left: number; top: number; width: number; maxHeight: number; above: boolean } | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listRef = useRef<HTMLUListElement | null>(null);

  function updatePosition() {
    const btn = buttonRef.current;
    if (!btn) return;
    const r = btn.getBoundingClientRect();
    const spaceBelow = window.innerHeight - r.bottom - 8;
    const spaceAbove = r.top - 8;
    const above = spaceBelow < 180 && spaceAbove > spaceBelow;
    setRect({
      left: r.left,
      top: above ? r.top - 4 : r.bottom + 4,
      width: r.width,
      maxHeight: Math.max(120, Math.min(320, above ? spaceAbove : spaceBelow)),
      above,
    });
  }

  useLayoutEffect(() => {
    if (open) updatePosition();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onDocPointer(e: MouseEvent) {
      const t = e.target as Node;
      if (buttonRef.current?.contains(t) || listRef.current?.contains(t)) return;
      setOpen(false);
    }
    function onScrollOrResize(e: Event) {
      if (listRef.current && e.target instanceof Node && listRef.current.contains(e.target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onDocPointer);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      document.removeEventListener("mousedown", onDocPointer);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open]);

  useEffect(() => {
    if (open && activeIndex >= 0) {
      listRef.current
        ?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
        ?.scrollIntoView?.({ block: "nearest" });
    }
  }, [open, activeIndex]);

  function openList() {
    if (disabled) return;
    setActiveIndex(Math.max(0, options.findIndex((o) => o.value === current)));
    setOpen(true);
  }

  function choose(opt: SelectOption) {
    if (opt.disabled) return;
    setOpen(false);
    buttonRef.current?.focus();
    if (opt.value !== current) onChange?.({ target: { value: opt.value } });
  }

  function move(delta: number) {
    if (options.length === 0) return;
    let idx = activeIndex;
    for (let i = 0; i < options.length; i += 1) {
      idx = (idx + delta + options.length) % options.length;
      if (!options[idx].disabled) break;
    }
    setActiveIndex(idx);
  }

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    if (disabled) return;
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
        e.preventDefault();
        openList();
      }
      return;
    }
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        move(1);
        break;
      case "ArrowUp":
        e.preventDefault();
        move(-1);
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        if (options[activeIndex]) choose(options[activeIndex]);
        break;
      case "Escape":
      case "Tab":
        setOpen(false);
        break;
    }
  }

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        id={id}
        name={name}
        title={title}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={onKeyDown}
        className={`inline-flex items-center justify-between gap-2 rounded-[var(--radius-control)] text-left disabled:cursor-not-allowed disabled:opacity-50 ${className} ${
          open ? "border-accent ring-1 ring-accent/40" : ""
        }`}
      >
        <span className="min-w-0 truncate">{selected?.label ?? current}</span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-ink-muted transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>
      {open &&
        rect &&
        createPortal(
          <ul
            ref={listRef}
            role="listbox"
            style={{
              position: "fixed",
              left: rect.left,
              top: rect.top,
              minWidth: rect.width,
              maxHeight: rect.maxHeight,
              transform: rect.above ? "translateY(-100%)" : undefined,
            }}
            className="z-[1000] overflow-y-auto rounded-[var(--radius-card)] border border-hairline-strong bg-surface-2 py-1 text-xs text-ink-primary shadow-xl shadow-black/25"
          >
            {options.map((opt, idx) => {
              const isSelected = opt.value === current;
              const isActive = idx === activeIndex;
              return (
                <li
                  key={`${opt.value}-${idx}`}
                  data-index={idx}
                  role="option"
                  aria-selected={isSelected}
                  aria-disabled={opt.disabled}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => choose(opt)}
                  className={`flex cursor-pointer items-center justify-between gap-3 whitespace-nowrap px-3 py-1.5 ${
                    opt.disabled
                      ? "cursor-not-allowed text-ink-muted"
                      : isActive
                        ? "bg-surface-3 text-ink-primary"
                        : "text-ink-secondary"
                  } ${isSelected ? "font-medium text-ink-primary" : ""}`}
                >
                  <span>{opt.label}</span>
                  {isSelected && <Check className="h-3.5 w-3.5 shrink-0 text-accent" />}
                </li>
              );
            })}
          </ul>,
          document.body,
        )}
    </>
  );
}
