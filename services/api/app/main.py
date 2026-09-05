"""veritas-api: sessions, journey, developer API, decisions, webhooks.
Docs routes are disabled outside local mode (hardening checklist)."""

import logging
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from app.config import settings
from app.middleware import ApiGuards
from app.billing import webhook as billing_webhook
from app.routers import credentials, dashboard, internal, journey, v1
from app.vc import holder, well_known


def _scrub_query_values(record: logging.LogRecord) -> bool:
    """Drop query-parameter values from our own access log, keeping their names.

    uvicorn logs the request line with the query string attached and Cloud Run
    ships that straight to Cloud Logging — a store the erasure path cannot
    reach, and one nobody thinks of as holding personal data.

    This covers the log this process writes and nothing else. Cloud Run also
    logs the request itself, outside the container, and no code here can touch
    that one — which is why the endpoint that screens a name takes it in a POST
    body (routers/v1.py watchlist_check): a body is the only thing that stays
    out of both. The journey token in `?token=` is still in the platform's log
    and only stripped from ours; moving it out of the URL means changing the
    web client and the Android SDK together.

    So: a second line of defence, not the guarantee. What it does buy is that
    the next query parameter someone adds cannot quietly become a leak in the
    log we control."""
    args = record.args
    if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str) and "?" in args[2]:
        path, _, query = args[2].partition("?")
        names = "&".join(part.split("=", 1)[0] for part in query.split("&"))
        record.args = (*args[:2], f"{path}?{names}", *args[3:])
    return True


logging.getLogger("uvicorn.access").addFilter(_scrub_query_values)

docs_kwargs = {} if settings().local else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="veritas-api", **docs_kwargs)


@app.middleware("http")
async def strip_hosting_prefix(request, call_next):
    """Firebase Hosting's /api/** rewrite forwards the full original path;
    routes are defined without the prefix, so strip it here."""
    if request.scope["path"].startswith("/api/"):
        request.scope["path"] = request.scope["path"][4:]
    return await call_next(request)


app.add_middleware(ApiGuards)

# Local GUI dev serves the static frontend from another port. VERITAS_CORS=1
# covers the full compose stack, which runs real cloud paths (VERITAS_LOCAL=0)
# but still fronts a cross-origin local GUI; prod sets neither.
if settings().local or os.getenv("VERITAS_CORS") == "1":
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

app.include_router(v1.router)
app.include_router(credentials.router)
app.include_router(journey.router)
app.include_router(dashboard.router)
app.include_router(internal.router)
# Stripe's inbound door (G7.1): signature-authenticated, so it carries no
# dependency and sits outside the /v1 guards.
app.include_router(billing_webhook.router)
# did:web resolution: the path is fixed by the method, so this router carries
# no prefix (app/vc/well_known.py).
app.include_router(well_known.router)
# The holder's own doors (G6.6): one inside the journey, one for afterwards.
app.include_router(holder.journey_router)
app.include_router(holder.holder_router)

DOCS_URL = "https://pp.tuiber.com/veritas-api"

_openapi_v1: dict | None = None


@app.get("/v1/openapi.json", include_in_schema=False)
def public_openapi():
    """Public machine-readable spec for the customer API only — what partners
    codegen clients from. /j, /d and /internal are internal surfaces and stay
    out of it (interactive docs remain disabled outside local, see above).

    Every router that mounts a /v1 path has to be named here by hand, and one
    was not: the six live /v1/credentials operations were missing from this
    document, so integrators could not codegen them and e2e/api-contract.sh
    generated zero cases against them. test_openapi.py now diffs this against
    the app's own schema, so a third router cannot go missing the same way."""
    global _openapi_v1
    if _openapi_v1 is None:
        from fastapi.openapi.utils import get_openapi

        _openapi_v1 = get_openapi(
            title="Veritas API",
            version="v1",
            description=f"Customer API. Human-readable reference: {DOCS_URL}",
            routes=v1.router.routes + credentials.router.routes,
        )
    return _openapi_v1


@app.exception_handler(HTTPException)
async def error_shape(request: Request, exc: HTTPException):
    """Every error body carries the documented {error: {code, message, doc_url}}."""
    detail = exc.detail if isinstance(exc.detail, dict) else {"error": {"code": "error", "message": str(exc.detail)}}
    if "error" in detail and "doc_url" not in detail["error"]:
        detail["error"]["doc_url"] = DOCS_URL
    return JSONResponse(detail, status_code=exc.status_code, headers=exc.headers or {})


@app.get("/health")
def health():
    return {"ok": True, "local": settings().local}


import os as _os
if settings().local or _os.getenv("VERITAS_SEED") == "1":
    # Local/compose seed: fixed test key + default level so a fresh container is
    # immediately usable (scripts/e2e-smoke.sh, frontend dev). Local only.
    from app.auth import hash_key
    from app.db import store

    _KEY = "vk_test_localdevlocaldevlocal000"
    store().put("customers", "cus_local", {"name": "Local Dev", "retentionDays": 90})
    store().put("apiKeys", _KEY[:16], {"customer_id": "cus_local", "hash": hash_key(_KEY), "live": False, "revoked": False})
    from app.storage import emulated

    if emulated():
        # The emulator does not auto-create buckets, and — because the browser
        # now PUTs straight at it with a signed URL — the uploads bucket needs
        # the same CORS rule Terraform puts on the real one (infra/terraform/
        # main.tf), or every upload dies on the preflight instead. Same origin
        # variable feeds both: VERIFY_BASE_URL is Terraform's verify_origin.
        from app.storage import objects as _objects

        _client = _objects()._client
        for b in (settings().uploads_bucket, settings().evidence_bucket):
            try:
                _client.create_bucket(b)
            except Exception:
                pass  # already exists
        _uploads = _client.bucket(settings().uploads_bucket)
        _uploads.cors = [{
            "origin": [settings().verify_base_url],
            "method": ["PUT"],
            # responseHeader doubles as the request-header allowlist, and the
            # PUT carries the V4-signed x-goog-content-length-range header.
            "responseHeader": ["Content-Type", "x-goog-content-length-range"],
            "maxAgeSeconds": 3600,
        }]
        try:
            _uploads.patch()
        except Exception:  # noqa: BLE001 - never fail startup on the emulator
            # Loud, not silent: without CORS the journey's uploads fail in the
            # browser and nothing else explains why.
            logging.getLogger("veritas").warning("emulator: could not set uploads-bucket CORS; browser PUTs will fail")
    store().put("levels", "lv_local", {
        "id": "lv_local", "customer_id": "cus_local", "name": "default",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
