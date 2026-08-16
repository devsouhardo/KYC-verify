"""veritas-api: sessions, journey, developer API, decisions, webhooks.
Docs routes are disabled outside local mode (hardening checklist)."""

from fastapi import FastAPI

from app.config import settings
from app.routers import dashboard, internal, journey, v1

docs_kwargs = {} if settings().local else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="veritas-api", **docs_kwargs)

app.include_router(v1.router)
app.include_router(journey.router)
app.include_router(dashboard.router)
app.include_router(internal.router)


@app.get("/health")
def health():
    return {"ok": True, "local": settings().local}
