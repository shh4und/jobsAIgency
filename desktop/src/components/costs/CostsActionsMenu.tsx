import { DatabaseBackup, Loader2, MoreHorizontal } from "lucide-react";
import { useEffect, useRef, useState } from "react";

export interface CostsActionsMenuProps {
  backfilling: boolean;
  onBackfill: () => void;
}

export function CostsActionsMenu({
  backfilling,
  onBackfill,
}: CostsActionsMenuProps) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        aria-label="Mais ações de custos"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        disabled={backfilling}
        className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-control)] border border-hairline bg-surface-1 text-ink-secondary transition-colors hover:border-hairline-strong hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
      >
        {backfilling ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />
        ) : (
          <MoreHorizontal className="h-4 w-4" />
        )}
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Ações secundárias de custos"
          className="absolute right-0 z-30 mt-1.5 w-56 rounded-[var(--radius-card)] border border-hairline bg-surface-1 p-1 shadow-lg"
        >
          <button
            type="button"
            role="menuitem"
            disabled={backfilling}
            onClick={() => {
              setOpen(false);
              onBackfill();
            }}
            className="flex w-full items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-left text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink-primary disabled:opacity-50"
          >
            {backfilling ? (
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
            ) : (
              <DatabaseBackup className="h-3.5 w-3.5 shrink-0 text-accent" />
            )}
            <span>
              {backfilling ? "Importando..." : "Importar logs históricos"}
            </span>
          </button>
        </div>
      )}
    </div>
  );
}
