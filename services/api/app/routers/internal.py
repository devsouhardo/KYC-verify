"""Cron endpoints, hit by Cloud Scheduler with OIDC as sa-scheduler. Cloud Run
ingress + IAM enforce the auth; nothing here is reachable unauthenticated in
the cloud. Locally they are plain endpoints for tests."""

import time

from fastapi import APIRouter

from app import state
from app.db import store
from app.webhooks import emit

router = APIRouter(prefix="/internal/cron")


@router.post("/expire")
def expire_stale():
    """Sweep pre-terminal sessions past their expiry. MemoryStore scans;
    Firestore uses an expires_at_epoch < now index (firestore.indexes.json)."""
    expired = 0
    data = getattr(store(), "_data", {}).get("sessions", {})
    for sid, doc in list(data.items()):
        if doc["status"] not in state.TERMINAL and time.time() > doc["expires_at_epoch"]:
            d = state.transition(store(), sid, state.EXPIRED)
            emit(d["customer_id"], "verification.expired", {"session_id": sid, "reference": d["reference"], "status": d["status"]})
            expired += 1
    return {"expired": expired}
