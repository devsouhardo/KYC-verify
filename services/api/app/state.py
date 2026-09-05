"""Session status machine (spec: data model section). Every transition is a
compare-and-set through the store so two devices can never complete a step
twice; every applied transition appends an audit event."""

from app.db import Store

CREATED = "created"
DOC_CAPTURED = "doc_captured"
EXTRACTING = "extracting"
EXTRACTION_FAILED = "extraction_failed"
FACE_PENDING = "face_pending"
DECIDING = "deciding"
APPROVED = "approved"
REVIEW = "review"
DECLINED = "declined"
EXPIRED = "expired"
ABANDONED_CONSENT = "abandoned_consent"
CANCELED = "canceled"

TERMINAL = {APPROVED, DECLINED, EXPIRED, ABANDONED_CONSENT, CANCELED}

# Statuses the expiry sweep may move to EXPIRED. Derived from ALLOWED below —
# notably review and deciding sessions never expire out from under an operator.
EXPIRABLE = {CREATED, DOC_CAPTURED, EXTRACTING, EXTRACTION_FAILED, FACE_PENDING}

ALLOWED: dict[str, set[str]] = {
    CREATED: {DOC_CAPTURED, ABANDONED_CONSENT, EXPIRED, CANCELED},
    DOC_CAPTURED: {EXTRACTING, EXPIRED, CANCELED},
    EXTRACTING: {EXTRACTION_FAILED, FACE_PENDING, EXPIRED, CANCELED},
    EXTRACTION_FAILED: {DOC_CAPTURED, REVIEW, EXPIRED, CANCELED},
    FACE_PENDING: {DECIDING, REVIEW, EXPIRED, CANCELED},
    # FACE_PENDING re-entry = the one active-liveness-challenge loop.
    DECIDING: {APPROVED, REVIEW, DECLINED, FACE_PENDING},
    # A tenant may withdraw a case from the review queue (POST /v1/.../cancel);
    # the operator loses the row, nothing else moves. Expiry still never does.
    REVIEW: {APPROVED, DECLINED, CANCELED},
}


class BadTransition(Exception):
    pass


def transition(store: Store, session_id: str, to: str, *, expect: str | None = None, event: dict | None = None) -> dict:
    """CAS transition. `expect` pins the from-state (multi-device safety);
    omitted, any legal from-state is accepted."""

    def apply(doc: dict) -> dict:
        frm = doc["status"]
        if expect is not None and frm != expect:
            raise BadTransition(f"expected {expect}, found {frm}")
        if to not in ALLOWED.get(frm, set()):
            raise BadTransition(f"{frm} -> {to} not allowed")
        doc["status"] = to
        return doc

    doc = store.update_session(session_id, apply)
    store.append_event(session_id, {"type": "status", "to": to, **(event or {})})
    return doc
