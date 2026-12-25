export interface BrandMarkProps {
  className?: string;
}

/**
 * Minimal geometric 18x18 editorial mark (no outer box or border).
 * Open architectural corner rule in currentColor + precision accent vector.
 */
export function BrandMark({ className = "" }: BrandMarkProps) {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 18 18"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={`shrink-0 ${className}`}
    >
      <path
        d="M3.5 3.5V14.5H14.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M7 11L13.5 4.5"
        stroke="var(--color-accent)"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path
        d="M9.5 4.5H13.5V8.5"
        stroke="var(--color-accent)"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
