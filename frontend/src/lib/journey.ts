// Client-side journey state. The session token and API base are resolved once
// at boot (URL first, then sessionStorage) so an in-app navigation — which drops
// the query string — keeps working, and a mid-flow refresh resumes the same
// backend session. Captured blobs stay in memory; they never need to survive.

import type { DocumentOption, DocumentSide, DocumentType, ExtractedFields, SessionBootstrap } from "./api/types";
import { documentOption } from "./documents";

const TOKEN_KEY = "veritas.token";
const API_KEY = "veritas.api";
const DOC_KEY = "veritas.docType";
const REDIRECT_KEY = "veritas.redirectUrl";
const CUSTOMER_KEY = "veritas.devCustomer";
const ROLE_KEY = "veritas.devRole";
const EMBED_KEY = "veritas.embed";

/** `/s/<token>` (hosted link) or `?token=` (local/dev entry). */
function tokenFromUrl(): string {
  const path = window.location.pathname;
  if (path.startsWith("/s/")) return decodeURIComponent(path.slice(3).split("/")[0]);
  return new URLSearchParams(window.location.search).get("token") ?? "";
}

/** `?api=` override, else the Hosting rewrite that fronts Cloud Run. */
function apiFromUrl(): string {
  return new URLSearchParams(window.location.search).get("api") ?? "";
}

function boot(key: string, fromUrl: string): string {
  if (fromUrl) sessionStorage.setItem(key, fromUrl);
  return sessionStorage.getItem(key) ?? "";
}

const resolvedToken = boot(TOKEN_KEY, tokenFromUrl());
const resolvedApi = boot(API_KEY, apiFromUrl()) || `${window.location.origin}/api`;
const resolvedCustomer = boot(CUSTOMER_KEY, new URLSearchParams(window.location.search).get("cust") ?? "");
const resolvedRole = boot(ROLE_KEY, new URLSearchParams(window.location.search).get("role") ?? "");
const resolvedEmbed = boot(EMBED_KEY, new URLSearchParams(window.location.search).get("embed") ?? "");

export const journey = {
  /** Session token from the hosted link. Empty → no verification to run. */
  token: resolvedToken,
  /** Absolute base for every API call (no trailing slash). */
  apiBase: resolvedApi.replace(/\/+$/, ""),
  /** Dashboard identity in local mode (X-Dev-Customer); unused in cloud. */
  devCustomer: resolvedCustomer,
  /** Dashboard role in local mode (X-Dev-Role, `?role=reviewer`); the server
      defaults to admin when absent. Lets the e2e walk the reviewer path. */
  devRole: resolvedRole,

  /** True when framed by the Web SDK (`?embed=1`, set by veritas.js). */
  embedded: resolvedEmbed === "1",

  /** Notify the SDK host page of a lifecycle event. Payloads are status/code
      strings only — never applicant data — which is why "*" is a safe target
      (the host page's origin is unknowable from inside the frame). */
  emit(type: "ready" | "step" | "completed" | "error", data: Record<string, string> = {}): void {
    if (this.embedded) window.parent.postMessage({ veritas: true, type, ...data }, "*");
  },

  /** GET /j/session payload — set by the bootstrap screen, read everywhere. */
  bootstrap: null as SessionBootstrap | null,

  /** Fields returned by /j/extract, handed to the confirm screen. */
  fields: null as ExtractedFields | null,

  /** Portrait cropped from the ID (data URL), shown on the confirm screen. */
  portrait: null as string | null,

  /** Cropped front-of-ID preview (object URL) — the extracting screen shows
      it under a scan line so the wait has something true to look at. */
  docPreview: null as string | null,

  /** Which doc sides have been uploaded this attempt (drives capture ordering). */
  captured: [] as DocumentSide[],

  get documentType(): DocumentType {
    return (sessionStorage.getItem(DOC_KEY) as DocumentType | null) ?? this.bootstrap?.documents[0] ?? "";
  },
  set documentType(v: DocumentType) {
    sessionStorage.setItem(DOC_KEY, v);
  },
  /** The chosen document as the bootstrap described it (name, sides…). */
  get documentOption(): DocumentOption | undefined {
    return documentOption(this.bootstrap?.document_options, this.documentType);
  },

  /** Where to send the applicant when they're done (per-session, may be empty). */
  get redirectUrl(): string {
    return sessionStorage.getItem(REDIRECT_KEY) ?? "";
  },
  set redirectUrl(v: string) {
    if (v) sessionStorage.setItem(REDIRECT_KEY, v);
    else sessionStorage.removeItem(REDIRECT_KEY);
  },

  reset(): void {
    this.bootstrap = null;
    this.fields = null;
    this.portrait = null;
    if (this.docPreview) URL.revokeObjectURL(this.docPreview);
    this.docPreview = null;
    this.captured = [];
    sessionStorage.removeItem(DOC_KEY);
    sessionStorage.removeItem(REDIRECT_KEY);
  },
};
