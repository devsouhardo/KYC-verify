/** Veritas wordmark: a lime seal mark + word. Placeholder brand mark. */
export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className="logo" aria-label="Veritas">
      <svg
        className="logo__mark"
        width="28"
        height="28"
        viewBox="0 0 28 28"
        aria-hidden="true"
        focusable="false"
      >
        <circle cx="14" cy="14" r="14" fill="var(--primary)" />
        <path
          d="M8 14.5l3.8 3.8L20 10"
          fill="none"
          stroke="var(--forest)"
          strokeWidth="2.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      {!compact && <span className="logo__word">Veritas</span>}
    </span>
  );
}
