"""veritas-api: sessions, journey, developer API, decisions, webhooks.
Docs routes are disabled outside local mode (hardening checklist)."""

import os

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse

from app.config import settings
from app.middleware import ApiGuards
from app.routers import dashboard, internal, journey, v1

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
app.include_router(journey.router)
app.include_router(dashboard.router)
app.include_router(internal.router)

DOCS_URL = "https://pp.tuiber.com/veritas-api"

_openapi_v1: dict | None = None


@app.get("/v1/openapi.json", include_in_schema=False)
def public_openapi():
    """Public machine-readable spec for the customer API only — what partners
    codegen clients from. /j, /d and /internal are internal surfaces and stay
    out of it (interactive docs remain disabled outside local, see above)."""
    global _openapi_v1
    if _openapi_v1 is None:
        from fastapi.openapi.utils import get_openapi

        _openapi_v1 = get_openapi(
            title="Veritas API",
            version="v1",
            description=f"Customer API. Human-readable reference: {DOCS_URL}",
            routes=v1.router.routes,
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
        # fake-gcs-server does not auto-create buckets.
        from app.storage import objects as _objects

        for b in (settings().uploads_bucket, settings().evidence_bucket):
            try:
                _objects()._client.create_bucket(b)
            except Exception:
                pass  # already exists
    store().put("levels", "lv_local", {
        "id": "lv_local", "customer_id": "cus_local", "name": "default",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
