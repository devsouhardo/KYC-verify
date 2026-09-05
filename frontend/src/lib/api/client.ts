// HTTP client for the serverless Veritas API. Journey calls (/j/*) are authed
// by the session token in the body or query; dashboard calls (/d/*) by the
// Identity Platform ID token (cloud) or X-Dev-Customer (local mode).
//
// Uploads never pass through this client's JSON path: /j/upload-url mints a
// target (signed GCS PUT in cloud, an API stand-in locally) and the browser
// PUTs the JPEG bytes straight to it.

import { idToken, refreshIdToken, signOut } from "../auth";
import { journey } from "../journey";
import { CAPTURE_JPEG_QUALITY } from "../image-quality";
import { fetchWithRetry, isTransientStatus, retryDelay } from "../fetch-retry";
import { applyTheme } from "../theme";
import type { Signals } from "../signals";
import type {
  AnalyticsDecisionMixPoint,
  AnalyticsDocMixPoint,
  AnalyticsLatencyPoint,
  AnalyticsRiskPoint,
  AnalyticsSummaryPoint,
  ApiError,
  ApiKeyRow,
  Assignee,
  CreateLinkInput,
  CreatedLink,
  CredentialView,
  DocumentOption,
  DocumentType,
  ExtractResult,
  FaceResult,
  Insights,
  Level,
  LevelPatch,
  LevelRevision,
  MintedKey,
  PlanSettings,
  SessionBootstrap,
  SessionDetail,
  SessionRow,
  SessionStatus,
  TeamMember,
  TeamRole,
  ThemeSettings,
  UploadKind,
  UploadTarget,
  WebhookConfig,
} from "./types";

interface ReqInit {
  method?: string;
  json?: unknown;
  /** Multipart body (file uploads that need server-side validation, unlike
      the signed-PUT captures below). Mutually exclusive with `json`. */
  form?: FormData;
  /** Dashboard endpoints: attach the operator's identity. */
  dashboard?: boolean;
}

/** Operator identity for /d/*: an Identity Platform ID token in production,
    or the X-Dev-Customer header that a local API trusts instead. The token
    always wins — the dev header only fills a gap. */
function authHeaders(): Record<string, string> {
  const token = idToken();
  if (token) return { Authorization: `Bearer ${token}` };
  if (journey.devCustomer) {
    return { "X-Dev-Customer": journey.devCustomer, ...(journey.devRole ? { "X-Dev-Role": journey.devRole } : {}) };
  }
  return {};
}

async function req<T>(path: string, init: ReqInit = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  let body: BodyInit | undefined;
  if (init.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.json);
  } else if (init.form !== undefined) {
    // No Content-Type here: the browser sets multipart/form-data with the
    // boundary itself, which it can only do when it owns the header.
    body = init.form;
  }
  if (init.dashboard) Object.assign(headers, authHeaders());

  let res: Response;
  try {
    res = await fetchWithRetry(journey.apiBase + path, { method: init.method ?? "GET", headers, body });
  } catch (e) {
    throw { kind: "network", message: e instanceof Error ? e.message : String(e) } satisfies ApiError;
  }
  // An expired ID token is the common case, not a failure: swap it for a fresh
  // one and replay the call once. If the refresh itself is rejected the session
  // is genuinely over, and auth state flips the dashboard back to sign-in.
  if (res.status === 401 && init.dashboard && !retried && idToken()) {
    const fresh = await refreshIdToken();
    if (fresh) return req<T>(path, init, true);
    signOut();
  }
  if (!res.ok) {
    // The API answers with {error:{code,message}}; keep the code so callers can
    // branch (bad_state → the session moved on, not a transport failure).
    const payload: unknown = await res.json().catch(() => null);
    const envelope =
      typeof payload === "object" && payload !== null && "error" in payload
        ? (payload as { error: { code?: string; message?: string } }).error
        : null;
    throw {
      kind: "http",
      status: res.status,
      code: envelope?.code,
      message: envelope?.message ?? `Request failed (${res.status})`,
    } satisfies ApiError;
  }
  return (await res.json()) as T;
}

/** The /w/* holder doors carry no session token: a wallet is the person's,
    not the customer's, and it outlives the verification that produced it. */
function walletPost<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return req<T>(path, { method: "POST", json: body });
}

export const wallet = {
  challenge(vcId: string): Promise<{ challenge: string; rp_id: string }> {
    return walletPost("/w/challenge", { vc_id: vcId });
  },
  open(auth: Record<string, unknown>): Promise<CredentialView> {
    return walletPost("/w/open", auth);
  },
  /** `request` is the verifier's signed ask (audience + nonce). Without it the
      presentation would be a five-minute bearer token anyone who receives it
      could relay onward, so the API refuses. */
  present(auth: Record<string, unknown>, claims: string[], request: string): Promise<{ presentation: string; shared: string[]; expires_in: number }> {
    return walletPost("/w/present", { ...auth, claims, request });
  },
  remove(auth: Record<string, unknown>): Promise<{ deleted: boolean }> {
    return walletPost("/w/delete", auth);
  },
};

/** Every /j/* POST carries the session token in the body. */
function post<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  return req<T>(path, { method: "POST", json: { token: journey.token, ...body } });
}

/** Re-encode any capture (camera frame, gallery pick, HEIC) to a normalized
    JPEG. createImageBitmap applies EXIF orientation so uploads are upright. */
export async function toJpeg(source: Blob, maxDim = 1600, quality = CAPTURE_JPEG_QUALITY): Promise<Blob> {
  const bitmap = await createImageBitmap(source, { imageOrientation: "from-image" });
  const scale = Math.min(1, maxDim / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("no 2d context");
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return new Promise<Blob>((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("toBlob failed"))), "image/jpeg", quality),
  );
}

/** One PUT attempt with upload progress — fetch() can't report it, XHR can. */
function putBlobOnce(url: string, headers: Record<string, string>, blob: Blob, onProgress?: (frac: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    if (onProgress) xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject({ kind: "http", status: xhr.status, message: "Upload failed" } satisfies ApiError);
    xhr.onerror = () => reject({ kind: "network", message: "Upload connection failed" } satisfies ApiError);
    xhr.send(blob);
  });
}

/** A signed object PUT is idempotent, so a dropped connection or transient
    storage response can safely replay the same bytes against the same URL. */
async function putBlob(
  url: string,
  headers: Record<string, string>,
  blob: Blob,
  onProgress?: (frac: number) => void,
): Promise<void> {
  let lastError: unknown;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt) {
      onProgress?.(0);
      await new Promise((resolve) => setTimeout(resolve, retryDelay(attempt - 1)));
    }
    try {
      await putBlobOnce(url, headers, blob, onProgress);
      return;
    } catch (error) {
      const apiError = error as ApiError;
      if (apiError.kind === "http" && (apiError.status === undefined || !isTransientStatus(apiError.status))) throw error;
      lastError = error;
    }
  }
  throw lastError;
}

export const api = {
  // ---- Journey ----

  /** Bootstrap: validate the token and learn status/documents/redirect. */
  async session(): Promise<SessionBootstrap> {
    const boot = await req<SessionBootstrap>(`/j/session?token=${encodeURIComponent(journey.token)}`);
    journey.bootstrap = boot;
    journey.redirectUrl = boot.redirect_url ?? "";
    applyTheme(boot.theme);
    return boot;
  },

  /** `signals` is the device-hint payload collected at the consent screen
      (lib/signals.ts); omitting it is a supported, fully working flow.
      `email` is the applicant's own decision-notify opt-in (G9.2); omit it
      when they didn't check the box, or when the tenant already supplied one
      at session creation. */
  async consent(signals?: Signals, email?: string): Promise<{ status: SessionStatus; notify_opt_in?: boolean }> {
    const res = await post<{ status: SessionStatus; notify_opt_in?: boolean }>("/j/consent", {
      ...(signals ? { signals } : {}),
      ...(email ? { email } : {}),
    });
    // Server truth, folded into the bootstrap the rest of the journey already
    // reads from — no separate place to remember this.
    if (journey.bootstrap) journey.bootstrap = { ...journey.bootstrap, notify_opt_in: res.notify_opt_in ?? journey.bootstrap.notify_opt_in };
    return res;
  },

  /** Fast pass (G6.5): the holder's selective-disclosure choice. Only the
      claims named here reach the business that sent them. */
  disclose(claims: string[]): Promise<{ status: SessionStatus; shared: string[] }> {
    return post<{ status: SessionStatus; shared: string[] }>("/j/disclose", { claims });
  },

  // ---- Holder wallet (G6.6) ----

  /** The credential this approved session earned, for the "keep a copy" screen. */
  credential(): Promise<CredentialView> {
    return req<CredentialView>(`/j/credential?token=${encodeURIComponent(journey.token)}`);
  },

  keepChallenge(): Promise<{ challenge: string; rp_id: string; vc_id: string; user_name: string }> {
    return post("/j/credential/challenge");
  },

  keepPasskey(body: Record<string, string>): Promise<{ bound: boolean; wallet_url: string }> {
    return post("/j/credential/passkey", body);
  },

  keepLink(): Promise<{ sent: boolean; url: string }> {
    return post("/j/credential/link");
  },

  abandon(): Promise<{ status: SessionStatus }> {
    return post<{ status: SessionStatus }>("/j/abandon");
  },

  /** Upload one JPEG. `corners` is the capture quad in the uploaded image's
      pixel space, clockwise from top-left — it drives server-side perspective
      rectification; omit it and the server detects corners itself.
      Network blips and transient storage responses replay the signed PUT twice
      with backoff (mobile networks flake; the user stays on the same screen).
      `onProgress` reports 0..1 across the PUT. */
  async upload(
    kind: UploadKind,
    blob: Blob,
    opts: { frame?: number; docType?: DocumentType; corners?: number[][]; onProgress?: (frac: number) => void } = {},
  ): Promise<void> {
    const target = await post<UploadTarget>("/j/upload-url", {
      kind,
      frame: opts.frame ?? 0,
      doc_type: opts.docType ?? "",
      corners: opts.corners ?? null,
    });
    // Local mode returns a relative path served by the API itself.
    const url = target.url.startsWith("/") ? journey.apiBase + target.url : target.url;
    await putBlob(url, { "Content-Type": "image/jpeg", ...target.headers }, blob, opts.onProgress);
  },

  extract(): Promise<ExtractResult> {
    return post<ExtractResult>("/j/extract");
  },

  /** Fire-and-forget: warm the face service while the user is still framing. */
  warmup(): Promise<unknown> {
    return post("/j/warmup");
  },

  /** Only changed fields are sent — an empty map still advances the flow. */
  confirm(edits: Record<string, string>): Promise<{ status: SessionStatus }> {
    return post<{ status: SessionStatus }>("/j/confirm", { edits });
  },

  face(frameCount: number): Promise<FaceResult> {
    return post<FaceResult>("/j/face", { frame_count: frameCount });
  },

  // ---- Dashboard ----

  async listSessions(status?: string): Promise<SessionRow[]> {
    const qs = status && status !== "all" ? `?status=${encodeURIComponent(status)}` : "";
    const res = await req<{ data: SessionRow[] }>(`/d/sessions${qs}`, { dashboard: true });
    return res.data;
  },

  getSession(id: string): Promise<SessionDetail> {
    return req<SessionDetail>(`/d/sessions/${encodeURIComponent(id)}`, { dashboard: true });
  },

  decide(id: string, outcome: "approved" | "declined", note: string): Promise<{ status: SessionStatus }> {
    return req<{ status: SessionStatus }>(`/d/sessions/${encodeURIComponent(id)}/decision`, {
      method: "POST",
      json: { outcome, note },
      dashboard: true,
    });
  },

  /** Case assignment (G10.7) — ops metadata, not a status change. `uid` null clears it. */
  assignSession(id: string, uid: string | null): Promise<{ id: string; assigned_to: string | null }> {
    return req(`/d/sessions/${encodeURIComponent(id)}/assign`, { method: "POST", json: { uid }, dashboard: true });
  },

  /** Appends one note to the session's event stream. */
  addSessionNote(id: string, text: string): Promise<{ id: string; text: string; by: string }> {
    return req(`/d/sessions/${encodeURIComponent(id)}/notes`, { method: "POST", json: { text }, dashboard: true });
  },

  insights(): Promise<Insights> {
    return req<Insights>("/d/insights", { dashboard: true });
  },

  /** Plan, effective cap and feature flags (G7.3). Settings carries more than
      this; the billing page reads only the plan half. */
  planSettings(): Promise<PlanSettings> {
    return req<PlanSettings>("/d/settings", { dashboard: true });
  },

  /** The theme half of the same /d/settings document (G10.3). */
  themeSettings(): Promise<ThemeSettings> {
    return req<ThemeSettings>("/d/settings", { dashboard: true });
  },

  /** Save brand colors. 402 (`plan_upgrade_required`) when the plan doesn't
      include white-label — the caller renders that as an upgrade prompt. */
  patchTheme(colors: { primary_color?: string | null; accent_color?: string | null }): Promise<ThemeSettings> {
    return req<ThemeSettings>("/d/settings", { method: "PATCH", json: colors, dashboard: true });
  },

  /** Logo upload: bytes go through the API (not a signed direct-to-bucket
      PUT) because the server validates PNG/SVG and sanitizes SVG content. */
  uploadLogo(file: File): Promise<{ logo_url: string }> {
    const form = new FormData();
    form.append("file", file);
    return req<{ logo_url: string }>("/d/settings/logo", { method: "POST", form, dashboard: true });
  },

  /** A one-time Stripe customer portal URL (G7.4). Short-lived: fetch it on the
      click, never on page load, or a tenant who leaves the tab open follows a
      dead link. */
  billingPortal(): Promise<{ url: string }> {
    return req<{ url: string }>("/d/billing/portal", { method: "POST", dashboard: true });
  },

  async levels(): Promise<Level[]> {
    const res = await req<{ data: Level[] }>("/d/levels", { dashboard: true });
    return res.data;
  },

  /** Tweak a level's decision thresholds (admin). Future decisions only. */
  updateThresholds(levelId: string, thresholds: Record<string, number>): Promise<{ id: string; thresholds: Record<string, number> }> {
    return req(`/d/levels/${encodeURIComponent(levelId)}/thresholds`, {
      method: "POST",
      json: { thresholds },
      dashboard: true,
    });
  },

  /** Flow builder save (G10.6, admin). Whatever the payload, the server reuses
      PATCH /v1/levels/{id}'s own validation — an invalid config throws the
      API's own message via isApiError. */
  patchLevel(levelId: string, patch: LevelPatch): Promise<Level> {
    return req<Level>(`/d/levels/${encodeURIComponent(levelId)}`, { method: "PATCH", json: patch, dashboard: true });
  },

  async levelRevisions(levelId: string): Promise<LevelRevision[]> {
    const res = await req<{ data: LevelRevision[] }>(`/d/levels/${encodeURIComponent(levelId)}/revisions`, { dashboard: true });
    return res.data;
  },

  restoreLevelRevision(levelId: string, revisionId: string): Promise<Level> {
    return req<Level>(`/d/levels/${encodeURIComponent(levelId)}/revisions/${encodeURIComponent(revisionId)}/restore`, {
      method: "POST",
      dashboard: true,
    });
  },

  /** Mint a hosted verification link. Dashboard-created sessions are live. */
  createLink(input: CreateLinkInput): Promise<CreatedLink> {
    return req<CreatedLink>("/d/sessions/create", { method: "POST", json: input, dashboard: true });
  },

  async keys(): Promise<ApiKeyRow[]> {
    const res = await req<{ data: ApiKeyRow[] }>("/d/keys", { dashboard: true });
    return res.data;
  },

  /** The response carries the raw key — show it once, never persist it. */
  createKey(live: boolean): Promise<MintedKey> {
    return req<MintedKey>("/d/keys", { method: "POST", json: { live }, dashboard: true });
  },

  revokeKey(prefix: string): Promise<{ prefix: string; revoked: boolean }> {
    return req<{ prefix: string; revoked: boolean }>(`/d/keys/${encodeURIComponent(prefix)}/revoke`, {
      method: "POST",
      dashboard: true,
    });
  },

  webhook(): Promise<WebhookConfig> {
    return req<WebhookConfig>("/d/webhook", { dashboard: true });
  },

  // ---- Analytics (G10.2) ----

  async analyticsSummary(days: number): Promise<AnalyticsSummaryPoint[]> {
    const res = await req<{ data: AnalyticsSummaryPoint[] }>(`/d/analytics/summary?days=${days}`, { dashboard: true });
    return res.data;
  },

  async analyticsLatency(days: number): Promise<AnalyticsLatencyPoint[]> {
    const res = await req<{ data: AnalyticsLatencyPoint[] }>(`/d/analytics/latency?days=${days}`, { dashboard: true });
    return res.data;
  },

  async analyticsDocMix(days: number): Promise<AnalyticsDocMixPoint[]> {
    const res = await req<{ data: AnalyticsDocMixPoint[] }>(`/d/analytics/doc-mix?days=${days}`, { dashboard: true });
    return res.data;
  },

  async analyticsDecisionMix(days: number): Promise<AnalyticsDecisionMixPoint[]> {
    const res = await req<{ data: AnalyticsDecisionMixPoint[] }>(`/d/analytics/decision-mix?days=${days}`, { dashboard: true });
    return res.data;
  },

  async analyticsRiskDistribution(days: number): Promise<AnalyticsRiskPoint[]> {
    const res = await req<{ data: AnalyticsRiskPoint[] }>(`/d/analytics/risk-distribution?days=${days}`, { dashboard: true });
    return res.data;
  },

  /** The enabled document registry, described — the level editor's list. */
  async documentCatalogue(): Promise<DocumentOption[]> {
    const res = await req<{ data: DocumentOption[] }>("/d/documents", { dashboard: true });
    return res.data;
  },

  /** Roster for the assignment picker — admin or reviewer, uid + email only. */
  async assignableTeam(): Promise<Assignee[]> {
    const res = await req<{ data: Assignee[] }>("/d/team/assignable", { dashboard: true });
    return res.data;
  },

  async team(): Promise<TeamMember[]> {
    const res = await req<{ data: TeamMember[] }>("/d/team", { dashboard: true });
    return res.data;
  },

  /** Sets the customerId/role claims (or, cloud-side, emails a sign-in link
      when the account doesn't exist yet). Admin only. */
  inviteTeamMember(email: string, role: TeamRole): Promise<TeamMember> {
    return req<TeamMember>("/d/team/invite", { method: "POST", json: { email, role }, dashboard: true });
  },

  setTeamRole(uid: string, role: TeamRole): Promise<TeamMember> {
    return req<TeamMember>(`/d/team/${encodeURIComponent(uid)}/role`, {
      method: "POST",
      json: { role },
      dashboard: true,
    });
  },

  removeTeamMember(uid: string): Promise<{ uid: string; removed: boolean }> {
    return req(`/d/team/${encodeURIComponent(uid)}/remove`, { method: "POST", dashboard: true });
  },
};

export type Api = typeof api;
