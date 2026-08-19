"""PII erasure with tombstones (data-protection doc). One implementation
shared by the customer API, dashboard, offboarding, and the sandbox purge."""

from app.config import settings
from app.db import store
from app.storage import objects
from app.webhooks import emit


def erase_session(session_id: str, actor: str, notify: bool = True) -> bool:
    """True when this call performed the erasure; False for missing or
    already-erased sessions."""
    doc = store().get("sessions", session_id)
    if not doc or doc.get("erased"):
        return False
    deleted = objects().delete_prefix(settings().uploads_bucket, f"{session_id}/")
    deleted += objects().delete_prefix(settings().evidence_bucket, f"{session_id}/")

    def tombstone(d: dict) -> dict:
        return {
            "id": d["id"], "customer_id": d["customer_id"], "reference": d["reference"],
            "level": d["level"], "status": d["status"], "created_at": d["created_at"],
            "expires_at_epoch": d["expires_at_epoch"], "live": d.get("live", True),
            "attempts": {}, "redirect_url": "", "locale": d.get("locale", "en"),
            "decision": {"outcome": d.get("decision", {}).get("outcome")},
            "erased": True,
        }

    store().update_session(session_id, tombstone)
    store().append_event(session_id, {"type": "erasure", "objects_deleted": deleted, "actor": actor})
    if notify:
        emit(doc["customer_id"], "verification.data_deleted", {"session_id": session_id, "reference": doc["reference"]}, live=doc.get("live", True))
    return True
