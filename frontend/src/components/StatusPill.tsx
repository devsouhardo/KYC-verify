export type VerificationStatus = "approved" | "rejected" | "review" | "processing";

const META: Record<VerificationStatus, { label: string; glyph: string }> = {
  approved: { label: "Verified", glyph: "✓" },
  rejected: { label: "Not verified", glyph: "✕" },
  review: { label: "In review", glyph: "◑" },
  processing: { label: "Checking", glyph: "•" },
};

/** Status is carried by fill + glyph + label — never colour alone (DESIGN.md). */
export function StatusPill({
  status,
  label,
}: {
  status: VerificationStatus;
  label?: string;
}) {
  const meta = META[status];
  return (
    <span className={`pill pill--${status}`}>
      <span className="pill__glyph" aria-hidden="true">
        {meta.glyph}
      </span>
      <span>{label ?? meta.label}</span>
    </span>
  );
}
