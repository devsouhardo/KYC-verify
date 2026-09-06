// Domain types for the serverless Veritas contract (/j/* applicant journey,
// /d/* ops dashboard). Field names mirror the API's snake_case wire format so
// the client stays a thin fetch with no per-field mapping.

/** Session lifecycle (services/api/app/state.py). */
export type SessionStatus =
  | "created"
  | "doc_captured"
  | "extracting"
  | "extraction_failed"
  | "face_pending"
  | "deciding"
  | "approved"
  | "review"
  | "declined"
  | "expired"
  | "canceled"
  | "abandoned_consent";

export const TERMINAL_STATUSES = [
  "approved",
  "review",
  "declined",
  "expired",
  "canceled",
  "abandoned_consent",
] as const satisfies readonly SessionStatus[];

export type TerminalStatus = (typeof TERMINAL_STATUSES)[number];

export function isTerminal(status: SessionStatus): status is TerminalStatus {
  return (TERMINAL_STATUSES as readonly SessionStatus[]).includes(status);
}

/** Document IDs are registry-owned strings, not a closed client-side list. */
export type DocumentType = string;

export type DocumentClass = "national_id" | "passport" | "drivers_license" | "utility_bill" | "refugee_card" | "tribal_certificate";

/** A registry entry as the API describes it (GET /j/session
    `document_options`, GET /d/documents): everything a client needs to present
    a document without a catalogue of its own. */
export interface DocumentOption {
  id: DocumentType;
  name: string;
  country: string;
  class: DocumentClass;
  sides: ("front" | "back")[];
}

/** Which sides the applicant must photograph; see lib/documents.ts sidesFor. */
export type DocumentSide = "doc-front" | "doc-back";

/** Upload kinds accepted by POST /j/upload-url. */
export type UploadKind = DocumentSide | "selfie";

/** GET /j/session — everything the client needs to render and resume. */
export interface SessionBootstrap {
  status: SessionStatus;
  locale: string;
  documents: DocumentType[];
  /** `documents`, described from the registry. Optional only for an API older
      than this field; the picker degrades to humanised ids without it. */
  document_options?: DocumentOption[];
  /** Optional level-owned client pre-check policy. Missing quality is a
      supported legacy/bootstrap fallback and must never strand an applicant. */
  quality?: CaptureQualityPolicy;
  /** Level step list (e.g. ["document","face"]). Informational for now: the API
      has no path to a decision that skips /j/face, so the journey always runs
      both steps. */
  steps: string[];
  /** "fast_pass" when the applicant presented a credential instead of a
      document (G6.5): the journey is the disclosure choice plus one selfie. */
  mode?: "full" | "fast_pass";
  /** Claim names the presented credential carries, for the holder to choose
      from. Empty on a full verification. */
  disclosure?: string[];
  redirect_url: string | null;
  /** Tenant white-label theme (G10.3), gated server-side by the white_label
      plan feature — every field is null and white_label is false when the
      tenant's plan doesn't include it, never a value the client has to gate. */
  theme?: SessionTheme;
  /** True once a decision email is on file for this session — from the
      tenant at creation or the applicant's own opt-in at consent (G9.2).
      Lets the slow-wait screens tell a resuming applicant they can close
      the tab. */
  notify_opt_in?: boolean;
}

/** Thresholds for the cheap browser-side capture pre-check. The server's
    quality gate remains authoritative after upload. */
export interface CaptureQualityPolicy {
  blur_min: number;
  glare_max: number;
}

export interface SessionTheme {
  logo_url: string | null;
  primary_color: string | null;
  accent_color: string | null;
  white_label: boolean;
}

/** GET/PATCH /d/settings' theme slice. Present regardless of plan (an admin
    on starter still sees what they'd set); `features.white_label` says
    whether it's actually savable. */
export interface ThemeSettings {
  logo_url: string | null;
  primary_color: string | null;
  accent_color: string | null;
  features: Record<string, boolean>;
}

export interface UploadTarget {
  url: string;
  path: string;
  /** Signed headers the PUT must carry verbatim (cloud mode only). */
  headers?: Record<string, string>;
}

/** One extracted field. `confidence` is 0 and `edited` true once the applicant
    corrects it — an honest input, not trusted truth. */
export interface ExtractedField {
  value: string;
  confidence: number;
  edited?: boolean;
}

export type ExtractedFields = Record<string, ExtractedField>;

export type ExtractFailureReason = "wrong_document" | "unreadable" | "quality_rejected";

/** POST /j/extract — success carries the fields, failure the retry budget. */
export type ExtractResult =
  /** `portrait`: the face cropped from the ID as a data URL, for the applicant
      to verify on the confirm screen. Absent when no face was found. */
  | { status: "face_pending"; fields: ExtractedFields; portrait?: string | null }
  /** `quality_reason`: only with `reason: "quality_rejected"` — a code the UI
      maps to copy (see lib/retake-copy.ts), never shown to the applicant. */
  | { status: "doc_captured" | "review"; reason: ExtractFailureReason; quality_reason?: string; attempts_left?: number };

export type ChallengePrompt = "turn_left" | "turn_right";

/** Why the previous challenge burst didn't pass (drives on-screen guidance),
    or "fast_pass_risk" when there was no previous burst at all and the prompt
    was issued because the risk aggregator flagged the attempt (G6.T7). */
export type ChallengeIssue =
  | "wrong_direction"
  | "no_turn"
  | "no_face"
  | "multiple_faces"
  | "fast_pass_risk";

/** POST /j/face — a randomized active-liveness challenge (with guidance when a
    previous attempt failed), or the verdict. */
export type FaceResult =
  | {
      status: "challenge";
      prompt: ChallengePrompt;
      reason?: ChallengeIssue;
      observed?: "left" | "right" | "none";
      expected?: "left" | "right";
    }
  | { status: "approved" | "review" | "declined"; redirect_url: string | null };

// ---- Dashboard (/d/*) ----

export interface Decision {
  outcome: "approved" | "review" | "declined";
  reasons: string[];
  decided_by: "auto" | "reviewer";
  reviewer_note?: string;
  decided_at: string;
}

/** Age since the session entered review (G10.7) — the review queue's SLA
    badge. Absent whenever the session isn't currently in review. */
export interface ReviewSla {
  opened_at: string;
  age_hours: number;
  /** age_hours past the (fixed, 24h) SLA threshold. */
  breach: boolean;
}

export interface SessionRow {
  id: string;
  status: SessionStatus;
  reference: string | null;
  level: string;
  created_at: string | null;
  decision: Decision | null;
  /** Case assignment (G10.7): a free identifier, typically a /d/team uid. */
  assigned_to: string | null;
  review: ReviewSla | null;
}

export interface FaceScores {
  liveness: number;
  match: number;
  liveness_mode: string;
  /** Which PAD engine scored passive liveness ("minifasnet" | "detector_confidence" | "stub"). */
  pad?: string;
  /** Raw PAD aggregate before the verified-turn floor lifts `liveness` to 0.95. */
  pad_score?: number;
  /** Returning applicant: cosine vs the prior approved session's selfie. */
  returning_match?: number;
  /** Doc-portrait crop size (min side, px). Below 112 match is review-only. */
  portrait_px?: number | null;
}

/** One entry from the session's server-side event log (challenges issued,
    evidence views, reviewer notes …). Extra keys vary by type. */
export interface SessionEvent {
  type: string;
  at?: number;
  /** status events: the state transitioned to. */
  to?: string;
  prompt?: string;
  issue?: string | null;
  observed?: string | null;
  file?: string;
  /** note events (G10.7): the text and the author's dashboard role. */
  text?: string;
  by?: string;
}

/** What the decision engine compared: effective thresholds (level over
    defaults), hard decline floors, and the derived signals. */
export interface Diagnosis {
  thresholds: Record<string, number>;
  floors: { match: number; liveness: number };
  portrait_age_years: number | null;
  ocr_mean_confidence: number | null;
  extraction_path: string | null;
  checks: Record<string, string>;
  attempts: Record<string, number>;
  face_challenge: { prompt: string } | null;
}

/** One watchlist entry the matcher scored against this applicant. The shape is
    the local matcher's; the yente provider fills the same keys and leaves
    aliases, dob and programs empty, so treat those as optional. */
export interface WatchlistHit {
  list: string;
  entry_id: string;
  score: number;
  name: string;
  aliases?: string[];
  dob?: string;
  type?: string;
  programs?: string[];
}

/** A list as it stood when we searched it. This is the provenance of the
    search itself rather than of any hit, and it is what makes "no matches"
    falsifiable: a clean result nobody can check is not a result. */
export interface WatchlistList {
  list: string;
  version: string;
  loaded_at: string;
}

export interface Screening {
  /** Whether this session's level asked for a screening at all. Most levels
      do not, and those sessions show no screening panel. */
  required: boolean;
  /** Whether one actually ran. Required and unchecked is the case a reviewer
      has to be shown rather than left to infer from an absence. */
  checked: boolean;
  /** "watchlist" | "yente", or "" when the step never reached a provider. */
  provider: string;
  checked_at?: string;
  lists: WatchlistList[];
  hits: WatchlistHit[];
  flags?: string[];
}

export interface SessionDetail extends SessionRow {
  extraction: { fields: ExtractedFields; path?: string } | null;
  face: FaceScores | null;
  tamper?: {
    probability?: number;
    signals?: Record<string, number>;
    regions?: Array<{
      kind?: string;
      bbox?: [number, number, number, number];
      score?: number;
    }>;
  };
  erased?: boolean;
  /** Optional because hosting and the API deploy as separate steps: a browser
      holding the newer bundle can reach an API that predates the field. */
  screening?: Screening;
  /** Signed, time-limited evidence URLs keyed by artifact name. */
  evidence: Record<string, string>;
  events?: SessionEvent[];
  diagnosis?: Diagnosis;
}

export interface Insights {
  usage: Record<string, number>;
}

/** What /d/settings says about this tenant's plan (G7.3).
    `monthly_cap` is the tenant's own override and is usually null;
    `effective_monthly_cap` is what actually binds, null meaning uncapped. */
export interface PlanSettings {
  plan: "starter" | "growth" | "enterprise";
  monthly_cap: number | null;
  effective_monthly_cap: number | null;
  features: Record<string, boolean>;
}

// ---- Analytics (G10.2) — daily rollups, tenant-scoped, no PII ----
// Shapes mirror services/api/app/analytics.py's public_rows() exactly.

export interface AnalyticsSummaryPoint {
  date: string;
  volume: number;
  pass_rate: number | null;
}

export interface AnalyticsLatencyPoint {
  date: string;
  p50_ms: number | null;
  p95_ms: number | null;
}

export interface AnalyticsDocMixPoint {
  date: string;
  doc_type: string;
  count: number;
}

export interface AnalyticsDecisionMixPoint {
  date: string;
  decision: string;
  count: number;
}

export interface AnalyticsRiskPoint {
  date: string;
  bucket: string;
  count: number;
}

/** A verification level: which documents are accepted, which steps run, and the
    score floors the decision engine applies. Editable in the dashboard (G10.6
    flow builder) through PATCH /d/levels/{id}, which reuses the customer API's
    own PATCH /v1/levels/{id} validation server-side. */
export interface Level {
  id: string;
  name: string;
  documents: string[];
  steps: string[];
  thresholds: Record<string, number>;
  auto_approve: boolean;
}

/** The fields a level-config save may change — same shape PATCH /v1/levels/{id}
    accepts, so a builder save and a hand-written API call are byte-identical. */
export type LevelPatch = Partial<Pick<Level, "name" | "documents" | "steps" | "thresholds" | "auto_approve">>;

/** A snapshot of a level's config as it stood before some change (G10.6). */
export interface LevelRevision {
  id: string;
  level_id: string;
  snapshot: LevelPatch;
  created_by: string;
  created_at: string;
}

/** An API key as the dashboard may see it — never the secret, only its prefix. */
export interface ApiKeyRow {
  prefix: string;
  live: boolean;
  revoked: boolean;
}

/** POST /d/keys — the only moment the raw key exists outside the customer's hands. */
export interface MintedKey {
  key: string;
  prefix: string;
}

export interface WebhookConfig {
  url: string | null;
  events: string[];
}

/** The three dashboard roles _dashboard_auth reads off the Identity Platform
    custom claims (services/api/app/routers/dashboard.py) — no others exist. */
export type TeamRole = "admin" | "reviewer" | "viewer";

export const TEAM_ROLES: readonly TeamRole[] = ["admin", "reviewer", "viewer"];

/** A dashboard team member. `status` is "invited" until they complete their
    first Identity Platform sign-in (cloud only — local mode is always "active"). */
export interface TeamMember {
  uid: string;
  email: string;
  role: TeamRole;
  status: "active" | "invited";
}

/** One row of GET /d/team/assignable — what the case-assignment picker
    shows. Deliberately not a TeamMember: no role, no status. */
export interface Assignee {
  uid: string;
  email: string;
}

export interface CreateLinkInput {
  level: string;
  reference?: string;
  locale?: string;
  /** Seconds until the link dies; the API clamps it to its own maximum. */
  expires_in?: number;
}

/** POST /d/sessions/create — a hosted link ready to send to an applicant. */
export interface CreatedLink {
  id: string;
  status: SessionStatus;
  url: string;
  reference: string;
  level: string;
  created_at: string;
}

export interface ApiError {
  kind: "network" | "http";
  status?: number;
  /** Machine-readable code from the API's `{error:{code,message}}` envelope. */
  code?: string;
  message: string;
}

export function isApiError(e: unknown): e is ApiError {
  return typeof e === "object" && e !== null && "kind" in e && "message" in e;
}

/** The holder's own view of a credential (G6.6). Never the status list index,
    the session it came from, or the tenant that paid for it. */
export interface CredentialView {
  vc_id: string;
  claims: Record<string, string>;
  trust_level: number;
  issued_at: string;
  expires_at: string;
  revoked: boolean;
  has_passkey: boolean;
}
