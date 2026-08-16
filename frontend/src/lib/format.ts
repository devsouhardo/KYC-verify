import type { SessionStatus } from "./api/types";

export function formatDateTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatPercent(n: number): string {
  return `${Math.round(n * 100)}%`;
}

const STATUS_LABELS: Record<SessionStatus, string> = {
  created: "Not started",
  doc_captured: "Capturing ID",
  extracting: "Reading ID",
  extraction_failed: "ID unreadable",
  face_pending: "Awaiting selfie",
  deciding: "Deciding",
  approved: "Verified",
  review: "In review",
  declined: "Not verified",
  expired: "Expired",
  canceled: "Cancelled",
  abandoned_consent: "Declined consent",
};

export function statusLabel(s: SessionStatus): string {
  return STATUS_LABELS[s] ?? s;
}

/** Map any session status to the four-way status-pill vocabulary. In-flight
    statuses all read as "processing" — the pill says how it ended, not where. */
export function statusToPill(s: SessionStatus): "approved" | "rejected" | "review" | "processing" {
  if (s === "approved") return "approved";
  if (s === "declined" || s === "expired" || s === "canceled" || s === "abandoned_consent") return "rejected";
  if (s === "review") return "review";
  return "processing";
}
