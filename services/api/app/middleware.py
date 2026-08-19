"""Cross-cutting /v1 concerns promised by the API reference: Idempotency-Key
replay, per-key rate limits with RateLimit-* headers, and a 1 MB JSON body cap.

Rate limiting is two gates: a per-instance token bucket (free, absorbs bursts)
plus, in the cloud, a shared fixed-window counter in the primary store so
the documented 10 req/s sustained ceiling holds across all Cloud Run
instances. The shared gate fails open — a store blip must not take the API
down with it."""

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
    except Exception:
        return True, local_remaining, 0  # fail open (see module docstring)
    if count > cap:
        return False, 0, RATE_WINDOW_S - int(time.time()) % RATE_WINDOW_S
    return True, min(local_remaining, cap - count), 0


class ApiGuards(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not request.url.path.startswith("/v1"):
            return await call_next(request)

        # Body cap: uploads never pass through here (they PUT straight to GCS),
        # so anything over 1 MB is malformed or abusive.
        length = request.headers.get("content-length")
        if length and int(length) > BODY_LIMIT:
            return _err(413, "invalid_request", "Request body exceeds 1 MB.")

        auth = request.headers.get("authorization", "")
        rate_key = auth[7:23] if auth.startswith("Bearer ") else (request.client.host if request.client else "anon")
        allowed, remaining, reset = _take(rate_key)
        if allowed and not settings().local:
            allowed, remaining, reset = _take_shared(rate_key, remaining)
        if not allowed:
            resp = _err(429, "rate_limited", "Too many requests.")
            resp.headers["Retry-After"] = str(reset)
        else:
            idem = request.headers.get("idempotency-key")
            if idem and request.method == "POST":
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
        body_hash = hashlib.sha256(body).hexdigest()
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


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
