// Dashboard sign-in against Google Identity Platform (email + password).
//
// The API verifies the ID token server-side and reads the customer claim from
// it, so the browser only has to obtain one and send it. ID tokens expire after
// an hour; the refresh token buys a new one without asking for the password
// again. Both live in localStorage — a dashboard session should survive a tab
// close, and neither token is useful without the API's own claim check.
//
// The web API key below is public by design: it identifies the project to
// Identity Platform and grants nothing on its own.

import { fetchWithRetry } from "./fetch-retry";

const API_KEY = "AIzaSyAS0Jwd-kuvHMxxti2dZhpVnFg1S7_sWks";
const SIGN_IN_URL = `https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=${API_KEY}`;
const REFRESH_URL = `https://securetoken.googleapis.com/v1/token?key=${API_KEY}`;

const ID_KEY = "veritas.idToken";
const REFRESH_KEY = "veritas.refreshToken";

/** Identity Platform's error codes, in words an operator can act on. */
const SIGN_IN_ERRORS: Record<string, string> = {
  EMAIL_NOT_FOUND: "No account with that email.",
  INVALID_PASSWORD: "That password doesn't match.",
  INVALID_LOGIN_CREDENTIALS: "That email and password don't match.",
  INVALID_EMAIL: "That doesn't look like an email address.",
  USER_DISABLED: "This account has been disabled. Contact your administrator.",
  TOO_MANY_ATTEMPTS_TRY_LATER: "Too many attempts. Wait a few minutes and try again.",
};

// A tiny store so React can re-render the moment sign-in state changes.
const listeners = new Set<() => void>();
function notify(): void {
  listeners.forEach((fn) => fn());
}

export function idToken(): string {
  return localStorage.getItem(ID_KEY) ?? "";
}

function store(id: string, refresh: string): void {
  localStorage.setItem(ID_KEY, id);
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
  notify();
}

export function signOut(): void {
  localStorage.removeItem(ID_KEY);
  localStorage.removeItem(REFRESH_KEY);
  notify();
}

/** Thrown-free sign-in: resolves to null on success, or a human message. */
export async function signIn(email: string, password: string): Promise<string | null> {
  let res: Response;
  try {
    res = await fetchWithRetry(SIGN_IN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, returnSecureToken: true }),
    });
  } catch {
    return "Couldn't reach the sign-in service. Check your connection.";
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const code =
      typeof body === "object" && body !== null && "error" in body
        ? String((body as { error: { message?: string } }).error?.message ?? "")
        : "";
    // Codes can arrive suffixed (e.g. "TOO_MANY_ATTEMPTS_TRY_LATER : ...").
    const match = Object.keys(SIGN_IN_ERRORS).find((k) => code.startsWith(k));
    return match ? SIGN_IN_ERRORS[match] : "Sign-in failed. Check your email and password.";
  }
  const ok = body as { idToken?: string; refreshToken?: string };
  if (!ok?.idToken) return "Sign-in failed. Please try again.";
  store(ok.idToken, ok.refreshToken ?? "");
  return null;
}

/** Trade the refresh token for a fresh ID token. Returns null when the refresh
    token is gone or rejected — the caller then falls back to the sign-in screen. */
export async function refreshIdToken(): Promise<string | null> {
  const refreshToken = localStorage.getItem(REFRESH_KEY);
  if (!refreshToken) return null;
  try {
    const res = await fetchWithRetry(REFRESH_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ grant_type: "refresh_token", refresh_token: refreshToken }),
    });
    if (!res.ok) {
      signOut();
      return null;
    }
    // This endpoint answers in snake_case, unlike the sign-in one.
    const body = (await res.json()) as { id_token?: string; refresh_token?: string };
    if (!body.id_token) {
      signOut();
      return null;
    }
    store(body.id_token, body.refresh_token ?? refreshToken);
    return body.id_token;
  } catch {
    return null; // transport failure: keep the tokens, let the user retry
  }
}

export function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function isSignedIn(): boolean {
  return !!idToken();
}
