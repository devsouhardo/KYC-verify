"""Cron endpoints, called by Cloud Scheduler with an OIDC token. The api
service is publicly invokable (it sits behind the Hosting rewrite), so these
verify the caller's OIDC identity in-app; locally they are open for tests."""

import time

from fastapi import APIRouter, Header, HTTPException

from app import state
from app.config import settings
from app.db import store
from app.storage import objects
from app.webhooks import emit

router = APIRouter(prefix="/internal/cron")


def _require_scheduler(authorization: str = Header(default="")) -> None:
    if settings().local:
        return
    import google.auth.transport.requests
    import google.oauth2.id_token

    try:
        claims = google.oauth2.id_token.verify_oauth2_token(
            authorization.removeprefix("Bearer "),
            google.auth.transport.requests.Request(),
        )
        if not claims.get("email", "").startswith("sa-veritas-scheduler@"):
            raise ValueError("wrong caller")
    except Exception:
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Scheduler only."}})


@router.post("/expire")
def expire_stale(authorization: str = Header(default="")):
    """Sweep expirable sessions past expiry (status+expires_at_epoch index).
    Review/deciding sessions are excluded — they never expire under an operator."""
    _require_scheduler(authorization)
    expired = 0
    for doc in store().sweep_sessions(before_epoch=time.time(), statuses=sorted(state.EXPIRABLE)):
        d = state.transition(store(), doc["id"], state.EXPIRED)
        emit(d["customer_id"], "verification.expired", {"session_id": doc["id"], "reference": d["reference"], "status": d["status"]}, live=d.get("live", True))
        expired += 1
    return {"expired": expired}


@router.post("/purge-sandbox")
def purge_sandbox(authorization: str = Header(default="")):
    """Nightly: sandbox (test-key) sessions are purged after expiry (API doc)."""
    from app.erasure import erase_session

    _require_scheduler(authorization)
    purged = 0
    for doc in store().sweep_sessions(before_epoch=time.time(), live=False, unerased=True):
        erase_session(doc["id"], actor="sandbox_purge", notify=False)
        purged += 1
    return {"purged": purged}


@router.post("/retention")
def retention_sweep(authorization: str = Header(default="")):
    """Delete evidence past each customer's retentionDays (data-protection
    doc). GCS lifecycle rules are the raw-uploads backstop regardless."""
    _require_scheduler(authorization)
    swept = 0
    # ponytail: candidates = every unerased session already past expiry (the
    # live retention window, ~retentionDays of docs); per-customer cutoff and
    # terminal-status checks happen client-side since they can't share one query.
    for doc in store().sweep_sessions(before_epoch=time.time(), unerased=True):
        if doc["status"] not in state.TERMINAL:
            continue
        customer = store().get("customers", doc["customer_id"]) or {}
        retention_s = customer.get("retentionDays", 90) * 86400
        if time.time() - doc["expires_at_epoch"] > retention_s:
            sid = doc["id"]
            objects().delete_prefix(settings().evidence_bucket, f"{sid}/")
            store().update_session(sid, lambda d: {**d, "extraction": {}, "face": {}, "signals": {}, "erased": True})
            store().append_event(sid, {"type": "erasure", "actor": "retention_sweep"})
            swept += 1
    return {"swept": swept}
