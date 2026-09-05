"""Cross-cutting /v1 concerns promised by the API reference: Idempotency-Key
replay, per-key rate limits with RateLimit-* headers, and a 1 MB JSON body cap.

Rate limiting is two gates: a per-instance token bucket (free, absorbs bursts)
plus, in the cloud, a shared fixed-window counter in the primary store so
the documented 10 req/s sustained ceiling holds across all Cloud Run
instances. The shared gate fails open — a store blip must not take the API
down with it.

The holder's wallet doors (G6.6) go through the same two gates, keyed on the
client address because they carry no API key to key on. They are
unauthenticated and public, so without a ceiling they are free CPU and an
oracle nobody is counting (docs/vc-threat-model.html, T-HR-2). The same ceiling
rather than a tighter one on purpose: a wallet session is three or four
requests, so the documented allowance is already generous for a holder and
still leaves room for a carrier NAT with many of them behind it.
ponytail: one ceiling for both surfaces — split it the day holder traffic
warrants its own number, rather than guessing one now.

Everything else about the customer API — the body cap, the Idempotency-Key
replay — stays on /v1, because those are customer-API semantics and a wallet
body is tiny."""

import hashlib
import json
import threading
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import settings
from app.db import store

BODY_LIMIT = 1024 * 1024
RATE_SUSTAINED = 10.0  # tokens/s
RATE_BURST = 50.0
RATE_WINDOW_S = 10  # shared-counter granularity: 100 requests / 10 s
IDEMPOTENCY_TTL_S = 24 * 3600

# The unauthenticated holder doors (G6.6). `/j/credential` has no trailing
# slash because the bare path is a route; the rest of `/j` stays out — the
# capture endpoints are far chattier and are behind a session token.
HOLDER_PATHS = ("/w", "/j/credential")

# POSTs whose response is never replayed from the store. The replay cache keeps
# a copy of the response body for a day, and /v1/watchlists/check answers with
# the screened name and date of birth — the same data that is in the body
# rather than the URL precisely so it does not outlive the request. Nothing is
# created here either, so a retry is free: there is nothing for a replay to
# protect against.
NO_REPLAY = ("/v1/watchlists/check",)


class _Bucket:
    __slots__ = ("tokens", "at")

    def __init__(self) -> None:
        self.tokens = RATE_BURST
        self.at = time.monotonic()


_buckets: dict[str, _Bucket] = {}
_bucket_lock = threading.Lock()


def _take(key: str) -> tuple[bool, int, int]:
    """-> (allowed, remaining, reset_seconds)."""
    now = time.monotonic()
    with _bucket_lock:
        b = _buckets.setdefault(key, _Bucket())
        b.tokens = min(RATE_BURST, b.tokens + (now - b.at) * RATE_SUSTAINED)
        b.at = now
        if b.tokens >= 1:
            b.tokens -= 1
            return True, int(b.tokens), 0
        return False, 0, max(1, int((1 - b.tokens) / RATE_SUSTAINED))


def _take_shared(key: str, local_remaining: int) -> tuple[bool, int, int]:
    """Cross-instance sustained gate: fixed 10 s windows in the shared store."""
    window = int(time.time()) // RATE_WINDOW_S
    cap = int(RATE_SUSTAINED * RATE_WINDOW_S)
    try:
        count = store().rate_count(key, window)
    except Exception as exc:
        # Fail open (see module docstring) — and say so, one structured line
        # per event, so the rate-limit-fail-open alert (infra/terraform/
        # monitoring.tf) can tell a store blip from the gate being off.
        print(json.dumps({"event": "rate_limit_fail_open", "error": type(exc).__name__}), flush=True)
        return True, local_remaining, 0
    if count > cap:
        return False, 0, RATE_WINDOW_S - int(time.time()) % RATE_WINDOW_S
    return True, min(local_remaining, cap - count), 0


# T-5 in docs/threat-model.html: Cloud Run never serves plain HTTP and Firebase
# Hosting already sends this for the GUI, so the API carrying it too is belt and
# braces for the run.app host and the /api rewrite. Two years, as the preload
# list requires.
HSTS = "max-age=63072000; includeSubDomains; preload"


class ApiGuards(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        resp = await self._guard(request, call_next)
        resp.headers["Strict-Transport-Security"] = HSTS
        return resp

    async def _guard(self, request: Request, call_next):
        # This middleware sits outside main.py's hosting-prefix strip, so the
        # path it sees is the one Firebase Hosting forwarded — `/api/v1/…`, not
        # `/v1/…`. Matching the raw path left every hosting-routed request
        # unlimited, which through the rewrite is all of them.
        path = request.url.path
        if path.startswith("/api/"):
            path = path[4:]
        holder = path.startswith(HOLDER_PATHS)
        if not path.startswith("/v1") and not holder:
            return await call_next(request)

        if not holder:
            # Body cap: browser uploads never pass through here (they PUT
            # straight to GCS), so 1 MB is generous for JSON. The one exception
            # is the API-only upload routes (G4.1/G4.2), which carry image
            # bytes — the endpoints cap each side and each frame themselves.
            limit = 2 * settings().upload_max_bytes if path.endswith(("/documents", "/liveness")) else BODY_LIMIT
            length = request.headers.get("content-length")
            if length and int(length) > limit:
                return _err(413, "invalid_request", f"Request body exceeds {limit // (1024 * 1024)} MB.")

        rate_key = _rate_key(request, holder)
        allowed, remaining, reset = _take(rate_key)
        if allowed and not settings().local:
            allowed, remaining, reset = _take_shared(rate_key, remaining)
        if not allowed:
            resp = _err(429, "rate_limited", "Too many requests.")
            resp.headers["Retry-After"] = str(reset)
        else:
            idem = request.headers.get("idempotency-key")
            if not holder and idem and request.method == "POST" and path not in NO_REPLAY:
                resp = await self._idempotent(request, idem, rate_key, call_next)
            else:
                resp = await call_next(request)
        resp.headers["RateLimit-Limit"] = str(int(RATE_BURST))
        resp.headers["RateLimit-Remaining"] = str(remaining)
        resp.headers["RateLimit-Reset"] = str(reset)
        return resp

    async def _idempotent(self, request: Request, idem: str, rate_key: str, call_next):
        body = await request.body()
        record_id = hashlib.sha256(f"{rate_key}:{request.url.path}:{idem}".encode()).hexdigest()
        body_hash = hashlib.sha256(_hashable(body, request.headers.get("content-type", ""))).hexdigest()
        prior = store().get("idempotency", record_id)
        if prior and time.time() - prior["at"] < IDEMPOTENCY_TTL_S:
            if prior["body_hash"] != body_hash:
                return _err(409, "idempotency_conflict", "Idempotency-Key reused with a different body.")
            return JSONResponse(json.loads(prior["response"]), status_code=prior["status"])

        response = await call_next(request)
        chunks = [chunk async for chunk in response.body_iterator]
        raw = b"".join(chunks)
        if 200 <= response.status_code < 300:
            store().put("idempotency", record_id, {
                "body_hash": body_hash, "response": raw.decode(), "status": response.status_code, "at": time.time(),
            })
        return Response(raw, status_code=response.status_code, headers=dict(response.headers), media_type=response.media_type)


def _rate_key(request: Request, holder: bool) -> str:
    """What the ceiling is counted against.

    The customer API keys on the API key prefix — one tenant's flood is their
    own problem. The holder doors carry no key, so they key on the client
    address, in their own namespace so a wallet flood cannot eat a customer's
    budget or the reverse.

    `client_ip` prefers the first X-Forwarded-For hop, which is spoofable — an
    attacker can spread themselves across addresses. That ceiling is inherent
    to limiting an unauthenticated public door and is why this is the cheap
    gate rather than the defence; nothing here is ever *exempted* on it.
    """
    from app.risk import client_ip

    if holder:
        return "w:" + (client_ip(request) or "anon")
    auth = request.headers.get("authorization", "")
    return auth[7:23] if auth.startswith("Bearer ") else (request.client.host if request.client else "anon")


def _hashable(body: bytes, content_type: str) -> bytes:
    """The bytes the replay check compares. Multipart clients pick a fresh
    random boundary per attempt, so hashing it raw would make every honest
    retry of a document upload look like a different body (409). Drop the
    boundary and the same files hash the same."""
    if "boundary=" not in content_type:
        return body
    boundary = content_type.split("boundary=", 1)[1].split(";")[0].strip().strip('"')
    return body.replace(boundary.encode(), b"") if boundary else body


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
