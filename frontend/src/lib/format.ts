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

/** Hours since a review opened, in whichever unit reads best — a review
    queue's SLA badge (G10.7). */
export function formatAge(hours: number): string {
  if (hours < 1) return `${Math.max(0, Math.round(hours * 60))}m`;
  if (hours < 48) return `${hours.toFixed(1)}h`;
  return `${(hours / 24).toFixed(1)}d`;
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

/** Human labels for the fields a document or a credential carries. An unmapped
    key is de-slugged rather than hidden: the applicant should see every value
    that is being read off their document or handed to a company. */
const FIELD_LABELS: Record<string, string> = {
  full_name: "Full name",
  name_bn: "নাম",
  date_of_birth: "Date of birth",
  id_number: "ID number",
  expires: "Expires",
  nationality: "Nationality",
  sex: "Sex",
  place_of_birth: "Place of birth",
};

export function fieldLabel(key: string): string {
  return FIELD_LABELS[key] ?? key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}
