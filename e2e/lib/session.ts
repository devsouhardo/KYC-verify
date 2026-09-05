import type { APIRequestContext, Page } from "@playwright/test";

export const API = process.env.API_URL ?? "http://localhost:8000";
export const TEST_KEY = process.env.TEST_KEY ?? "vk_test_localdevlocaldevlocal000";
export const DEV_CUSTOMER = process.env.DEV_CUSTOMER ?? "cus_local";
export const GCS = process.env.GCS_URL ?? "";
export const UPLOADS_BUCKET = process.env.UPLOADS_BUCKET ?? "veritas-uploads";

/** The customer's own door: mint a session the way an integrator would, and
    hand back the journey token the applicant's link carries. This is the
    session helper the e2e recipe asks for — every spec pays for auth once,
    here, instead of clicking through a login it is not testing. */
export const AUTH = { Authorization: `Bearer ${TEST_KEY}`, "Content-Type": "application/json" };

/** A level accepting exactly these registry documents, through the customer
    API — the same call an integrator makes, so the picker specs test what a
    real level produces rather than a seeded fixture. */
export async function newLevel(request: APIRequestContext, name: string, documents: string[]) {
  const res = await request.post(`${API}/v1/levels`, { headers: AUTH, data: { name, documents } });
  if (!res.ok()) throw new Error(`/v1/levels -> ${res.status()} ${await res.text()}`);
  return (await res.json()).id as string;
}

export async function newSession(request: APIRequestContext, reference: string, opts: { level?: string; locale?: string } = {}) {
  const auth = AUTH;
  const levels = opts.level ? null : await (await request.get(`${API}/v1/levels`, { headers: auth })).json();
  const level =
    opts.level ??
    levels.data?.[0]?.id ??
    (await (
      await request.post(`${API}/v1/levels`, {
        headers: auth,
        data: { name: "e2e", documents: ["bd_nid_smart"] },
      })
    ).json()).id;

  const res = await request.post(`${API}/v1/sessions`, { headers: auth, data: { level, reference, ...(opts.locale ? { locale: opts.locale } : {}) } });
  const session = await res.json();
  return { id: session.id as string, token: String(session.url).split("/s/").pop()! };
}

/** Drive a session forward through the applicant's own API, no browser.
    Three specs need a session in a particular STATE — terminal to frame, in
    review to resolve, at the face step to photograph — and none of them is
    testing the screens in front of it; `gui-walk.sh` advances the same session
    with the same calls. Throws on the first refusal, because a silent non-2xx
    leaves the session a state behind and the spec then fails on a screen it
    never reached, which reads as a UI bug. */
export async function advance(
  request: APIRequestContext,
  token: string,
  steps: ("consent" | "extract" | "confirm" | "face")[],
) {
  for (const step of steps) {
    const res = await request.post(`${API}/j/${step}`, { data: { token } });
    if (!res.ok()) throw new Error(`/j/${step} -> ${res.status()} ${await res.text()}`);
  }
}

/** Read the session back through the customer API. Every spec asserts the
    server agrees with the screen — a green UI over a session still sitting in
    `created` is the failure this catches. */
export async function result(request: APIRequestContext, id: string) {
  const res = await request.get(`${API}/v1/sessions/${id}`, { headers: { Authorization: `Bearer ${TEST_KEY}` } });
  return res.json();
}

/** The journey as the applicant opens it: the GUI is served separately from
    the API, so it is told where the API lives. */
export function journeyURL(token: string) {
  return `/index.html?api=${encodeURIComponent(API)}&token=${token}`;
}

/** The app's entry point, carrying the API location and (optionally) the dev
    customer and role. `cust` puts X-Dev-Customer on every call the client
    makes, which `_dashboard_auth` trusts only when VERITAS_LOCAL=1.

    Deep links are deliberately not used anywhere: the router is
    createBrowserRouter and the GUI is served by a plain static server, so
    /dashboard is a 404 on a fresh load. Every spec enters at index.html and
    navigates in-app, exactly as a person does. */
export function entryURL(opts: { customer?: string; role?: "admin" | "reviewer" | "viewer" } = {}) {
  const cust = opts.customer === undefined ? DEV_CUSTOMER : opts.customer;
  // `role` puts X-Dev-Role beside it; the server defaults to admin without it.
  return `/index.html?api=${encodeURIComponent(API)}${cust ? `&cust=${cust}` : ""}${opts.role ? `&role=${opts.role}` : ""}`;
}

/** Surface browser errors in the test log — a blank screen with a console
    TypeError otherwise reads as "the element never appeared". */
export function logPageErrors(page: Page) {
  page.on("pageerror", (e) => console.log(`  [pageerror] ${e.message}`));
  page.on("console", (m) => m.type() === "error" && console.log(`  [console.error] ${m.text()}`));
}

/** Is the object in the bucket? The upload does not move the session — status
    stays `doc_captured` until /j/extract — so the bucket, not the status, is
    what proves the browser's PUT landed. Needs GCS_URL (compose only; a
    deployed bucket is private, as it must be). */
export async function objectSize(request: APIRequestContext, sessionId: string, name: string): Promise<number | null> {
  if (!GCS) return null;
  const key = encodeURIComponent(`${sessionId}/${name}`);
  const res = await request.get(`${GCS}/storage/v1/b/${UPLOADS_BUCKET}/o/${key}?alt=media`);
  return res.ok() ? (await res.body()).length : 0;
}
