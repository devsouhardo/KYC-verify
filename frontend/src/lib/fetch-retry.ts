const DEFAULT_ATTEMPTS = 3;
const DEFAULT_BACKOFF_MS = 300;

/** Statuses that commonly represent a temporary transport or upstream issue. */
export function isTransientStatus(status: number): boolean {
  return status === 408 || status === 425 || status === 429 || status >= 500;
}

/** Exponential delay shared by JSON fetches and signed upload retries. */
export function retryDelay(attempt: number, baseMs = DEFAULT_BACKOFF_MS): number {
  return baseMs * 3 ** attempt;
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Fetch with bounded retries for connection failures and transient responses.
    Non-transient responses are returned immediately so callers keep ownership
    of endpoint-specific error handling. */
export async function fetchWithRetry(
  input: RequestInfo | URL,
  init?: RequestInit,
  attempts = DEFAULT_ATTEMPTS,
): Promise<Response> {
  let lastError: unknown;
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      const response = await fetch(input, init);
      if (!isTransientStatus(response.status) || attempt === attempts - 1) return response;
      // This response will not be consumed by the caller. Cancel it before the
      // backoff so the browser can reuse the connection on constrained links.
      await response.body?.cancel().catch(() => undefined);
    } catch (error) {
      lastError = error;
      if (attempt === attempts - 1) throw error;
    }
    await wait(retryDelay(attempt));
  }
  // `attempts` is fixed above, but keep the helper total if it is overridden.
  throw lastError ?? new Error("Request failed without an attempt");
}
