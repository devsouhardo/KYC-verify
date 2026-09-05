"""Credential endpoints (G6.4): issue on demand, read, verify, revoke — and
the one public document the whole scheme rests on, the published status list.

All four private endpoints want the `credentials` scope, which is its own
scope and not folded into `sessions`: a backend that creates verifications has
no business minting or revoking durable statements about people, and
least-privilege only means anything if the split follows the blast radius.
"""

import time

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app import state
from app.auth import scoped
from app.openapi import ERROR_RESPONSES
from app.db import store
from app.vc import status, volume, wallet
from app.vc.issue import TYP, issue_for_session
from app.vc.keys import verify as verify_token

router = APIRouter(prefix="/v1/credentials", tags=["credentials"], responses=ERROR_RESPONSES)

SCOPE = "credentials"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())


def _public(record: dict) -> dict:
    """The issuer's copy as a customer sees it. The signed token goes with it —
    a tenant that lost the holder's copy can hand it back — but nothing here is
    derived, so there is no second source of truth to disagree with the token."""
    return {
        "vc_id": record["vc_id"], "subject_id": record["subject_id"],
        "session_id": record["session_id"], "trust_level": record["trust_level"],
        "claims": record["claims"], "issued_at": record["issued_at"],
        "expires_at": record["expires_at"], "revoked": record["revoked"],
        "revoked_at": record.get("revoked_at"), "issuer": record["issuer_did"],
        "credential": record["payload_jwt"],
    }


def _own(vc_id: str, key: dict) -> dict:
    record = store().get("credentials", vc_id)
    # A credential belonging to another tenant is indistinguishable from one
    # that does not exist — an id must not be probeable across accounts.
    if not record or record["customer_id"] != key["customer_id"] or record["live"] != key["live"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such credential."}})
    return record


class IssueBody(BaseModel):
    session_id: str


@router.post("/issue", status_code=201)
def issue(body: IssueBody, key=Depends(scoped(SCOPE))):
    """Mint a credential for an approved session.

    This is the door for the two cases the approval hook cannot cover: a
    session whose automatic issuance failed (a signing outage leaves
    `credential_failed` on its event stream), and a level that was not issuing
    when the session was decided. Calling this *is* the decision, so it does
    not consult the level's `issue_credential` gate — but the claim subset
    still comes from the level, because which fields travel is a configuration
    question and not a per-call one.
    """
    from app.pipeline import session_level

    session = store().get("sessions", body.session_id)
    if not session or session["customer_id"] != key["customer_id"] or session.get("live", True) != key["live"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    if session["status"] != state.APPROVED:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Session is {session['status']}, not approved."}})
    if session.get("credential_issued"):
        # Idempotent by nature rather than by header: this session's credential
        # already exists, and a second one would be the same fact signed twice.
        return _public(store().get("credentials", session["credential_issued"]))

    level = {**session_level(session), "issue_credential": True}
    record = issue_for_session(session, level)
    if record is None:
        raise HTTPException(409, {"error": {"code": "no_claims", "message": "This session holds none of the fields its level would put in a credential."}})
    store().update_session(session["id"], lambda d: {**d, "credential_issued": record["vc_id"]})
    store().append_event(session["id"], {"type": "credential_issued", "vc_id": record["vc_id"], "via": "api"})
    store().bump_usage(key["customer_id"], "credentials_issued")
    volume("issued", live=key["live"])
    return _public(record)


@router.get("/{vc_id}")
def get_credential(vc_id: str, key=Depends(scoped(SCOPE))):
    return _public(_own(vc_id, key))


@router.post("/presentation-request", status_code=201)
def presentation_request(key=Depends(scoped(SCOPE))):
    """Mint the ask a holder answers with a presentation.

    A presentation has to name the verifier it is for and echo a nonce that
    verifier chose, or it is a bearer token anybody who receives it can relay
    onward. Both facts come from here rather than from the holder's client: the
    request is signed, so an audience cannot simply be typed (G6.T1).

    The holder is shown the token and pastes or scans it into their wallet.
    """
    return {
        "request": wallet.presentation_request(key["customer_id"], live=key["live"]),
        "expires_in": wallet.REQUEST_TTL_S,
    }


class VerifyBody(BaseModel):
    credential: str


@router.post("/verify")
def verify(body: VerifyBody, key=Depends(scoped(SCOPE))):
    """Check a presented credential or presentation: signature, validity
    window, revocation — and, for a presentation, that it was addressed to this
    caller and has not been seen before.

    Never fails closed on a technicality it cannot explain — every rejection
    names its reason, because "invalid" with no reason is what makes an
    integration guess. Revocation is read out of the published status list
    rather than the `revoked` column, so this endpoint answers exactly what an
    outside verifier would compute for itself.
    """
    import jwt

    if _typ_of(body.credential) == wallet.PRESENTATION_TYP:
        return _verify_presentation(body.credential, key)

    try:
        payload = verify_token(body.credential, typ=TYP)
    except jwt.ExpiredSignatureError:
        return {"valid": False, "reason": "expired"}
    except jwt.InvalidSignatureError:
        return {"valid": False, "reason": "bad_signature"}
    except jwt.InvalidTokenError as exc:
        return {"valid": False, "reason": "malformed", "detail": str(exc)}

    entry = payload.get("credentialStatus") or {}
    if entry.get("statusPurpose") == status.PURPOSE:
        index = int(entry.get("statusListIndex", -1))
        list_id = status.list_id_for(index) if index >= 0 else 0
        if index >= 0 and status.is_set(status.revoked_bits(list_id), index, list_id):
            return {"valid": False, "reason": "revoked"}

    subject = dict(payload.get("credentialSubject") or {})
    return {
        "valid": True,
        "issuer": payload.get("issuer"),
        "trust_level": payload.get("trustLevel"),
        "subject": subject.pop("id", None),
        "claims": subject,
        "valid_from": payload.get("validFrom"),
        "valid_until": payload.get("validUntil"),
    }


def _typ_of(token: str) -> str:
    """The token's media type, read off an unverified header. Only ever used to
    choose which check runs; both branches verify the signature themselves."""
    import jwt

    try:
        return jwt.get_unverified_header(token).get("typ", "")
    except jwt.InvalidTokenError:
        return ""


def _verify_presentation(token: str, key: dict) -> dict:
    """A presentation is valid for one verifier, once.

    `aud` is checked against the calling key's tenant, so a verifier who
    received a presentation cannot relay it to a second one. The nonce is spent
    on first sight, so even the right verifier cannot replay it into a second
    session. Both halves are needed: an audience alone still lets the addressed
    verifier reuse it, and a nonce alone still lets anyone else.
    """
    import jwt

    try:
        payload = verify_token(token, typ=wallet.PRESENTATION_TYP, audience=key["customer_id"])
    except jwt.ExpiredSignatureError:
        return {"valid": False, "reason": "expired"}
    except jwt.InvalidAudienceError:
        # Addressed to somebody else. Ahead of the generic handler below, which
        # would otherwise report a relay as a malformed token.
        return {"valid": False, "reason": "wrong_audience"}
    except jwt.InvalidSignatureError:
        return {"valid": False, "reason": "bad_signature"}
    except jwt.InvalidTokenError as exc:
        return {"valid": False, "reason": "malformed", "detail": str(exc)}

    nonce = payload.get("nonce") or ""
    if not nonce:
        return {"valid": False, "reason": "malformed", "detail": "presentation carries no nonce"}
    # Seen-once, on the shared counter the rate limiter already uses: it returns
    # the post-increment count, so anything past one is a second sighting. The
    # window id is the presentation's own expiry rather than a clock bucket —
    # a replay has to land in the same window as the original, or the memory
    # rolls over underneath it.
    # ponytail: rate_windows rows live an hour; a presentation lives five
    # minutes, so the memory outlasts what it has to remember.
    if store().rate_count(f"vp:{key['customer_id']}:{nonce}", int(payload.get("exp", 0))) > 1:
        return {"valid": False, "reason": "replayed"}

    # Cross-tenant on purpose — the credential was very likely earned
    # elsewhere, and this endpoint is the door for exactly that. The
    # environment is not negotiable though: a sandbox credential must never
    # open a live one, the same rule the fast pass enforces.
    record = store().get("credentials", payload.get("credentialId") or "")
    if record:
        if record["live"] != key["live"]:
            return {"valid": False, "reason": "wrong_environment"}
        index = record["status_list_index"]
        list_id = status.list_id_for(index)
        if status.is_set(status.revoked_bits(list_id), index, list_id):
            return {"valid": False, "reason": "revoked"}

    subject = dict(payload.get("credentialSubject") or {})
    return {
        "valid": True,
        "issuer": payload.get("iss"),
        "trust_level": payload.get("trustLevel"),
        "subject": subject.pop("id", None),
        "claims": subject,
        "credential_id": payload.get("credentialId"),
        "presented_to": key["customer_id"],
    }


@router.patch("/{vc_id}/revoke")
def revoke(vc_id: str, key=Depends(scoped(SCOPE))):
    """Flip this credential's bit in the published list. Idempotent: revoking
    an already-revoked credential keeps the original timestamp, because when it
    stopped being valid is a fact and the second call is not a new one."""
    record = _own(vc_id, key)
    if not record["revoked"]:
        record = {**record, "revoked": True, "revoked_at": _now()}
        store().put("credentials", vc_id, record)
        # Inside the guard: this endpoint is idempotent, and counting a retry
        # would let an honest client fake the mass-revocation alert.
        volume("revoked", live=key["live"])
        if record["session_id"]:
            store().append_event(record["session_id"], {"type": "credential_revoked", "vc_id": vc_id})
    return {"vc_id": vc_id, "revoked": True, "revoked_at": record["revoked_at"]}


@router.get("/status/{list_id}", include_in_schema=False)
def status_list(list_id: int):
    """The published revocation list. Deliberately unauthenticated: a verifier
    who has never met us must be able to read it, and requiring a key would
    both defeat that and tell us who is checking whom — the exact leak the
    bitstring exists to prevent.

    It is signed, so an unauthenticated document is still not a forgeable one.
    """
    return Response(
        status.status_credential(list_id),
        media_type="application/vc+jwt",
        headers={
            "Cache-Control": f"public, max-age={status.CACHE_S}",
            "Access-Control-Allow-Origin": "*",
        },
    )
