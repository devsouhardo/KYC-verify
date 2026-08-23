"""Holder-facing routes (G6.6): the two doors an applicant's own credential is
reached through.

`/j/credential` belongs to the journey and is authed by the session token the
applicant is already holding — it exists for the moments right after approval,
while they are still on the result screen.

`/w/*` belongs to the holder afterwards, and is authed by their passkey or the
emailed link. It knows nothing about sessions or tenants: a wallet is the
person's, not the customer's, which is the entire point of a credential
outliving the verification that produced it.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import state
from app.auth import require_session_token
from app.db import store
from app.vc import volume, wallet

journey_router = APIRouter(prefix="/j/credential")
holder_router = APIRouter(prefix="/w")


class TokenBody(BaseModel):
    token: str


def _session_credential(token: str) -> dict:
    """The credential this session earned, reached through the applicant's own
    session token. Approved sessions only: nothing else has one."""
    doc = require_session_token(token)
    vc_id = doc.get("credential_issued")
    if doc["status"] != state.APPROVED or not vc_id:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "This verification has no credential."}})
    record = store().get("credentials", vc_id)
    if not record:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "This verification has no credential."}})
    return record


def _view(record: dict) -> dict:
    """What a holder is shown. Their own claims, and the facts about the
    credential they would need to answer a question about it — never the
    status list index, the session it came from, or the tenant that paid."""
    return {
        "vc_id": record["vc_id"],
        "claims": record["claims"],
        "trust_level": record["trust_level"],
        "issued_at": record["issued_at"],
        "expires_at": record["expires_at"],
        "revoked": record["revoked"],
        "has_passkey": bool((record.get("holder") or {}).get("public_key")),
    }


# ---- the journey door: right after approval ----

@journey_router.get("")
def journey_credential(token: str):
    """What the 'keep a copy' screen names before anything is saved."""
    return _view(_session_credential(token))


@journey_router.post("/challenge")
def journey_challenge(body: TokenBody):
    record = _session_credential(body.token)
    return {
        "challenge": wallet.challenge(record["vc_id"]),
        "rp_id": wallet.rp_id(),
        "vc_id": record["vc_id"],
        # A label for the passkey in the phone's own list. The subject id, not
        # a name: an OS credential manager is a place other apps can see, and
        # the holder's name does not need to be in it.
        "user_name": f"ID check {record['subject_id'][-6:]}",
    }


class BindBody(TokenBody):
    challenge: str
    client_data_json: str
    public_key: str
    credential_id: str


@journey_router.post("/passkey")
def journey_bind(body: BindBody):
    record = _session_credential(body.token)
    return wallet.bind_passkey(
        record["vc_id"], challenge_token=body.challenge, client_data_json=body.client_data_json,
        public_key=body.public_key, credential_id=body.credential_id,
    )


@journey_router.post("/link")
def journey_link(body: TokenBody):
    """The fallback: a retrieval link, emailed to the address the session was
    created with. Offered because a holder who changes phones has no passkey
    any more, and their credential should not die with the handset."""
    doc = require_session_token(body.token)
    record = _session_credential(body.token)
    email = ((doc.get("metadata") or {}).get("notifications") or {}).get("email", "")
    url = wallet.issue_link(record["vc_id"])
    sent = False
    if email:
        from app.notify.delivery import queue_email
        from app.notify.templates import credential_link

        sent = bool(queue_email(email, credential_link(url=url)))
    # The link is returned either way. A session created without an email
    # address still has an applicant in front of the screen, and refusing to
    # show them their own link because we cannot post it is absurd.
    return {"sent": sent, "url": url}


# ---- the holder door: afterwards ----

class OpenChallengeBody(BaseModel):
    vc_id: str


@holder_router.post("/challenge")
def holder_challenge(body: OpenChallengeBody):
    record = store().get("credentials", body.vc_id)
    if not record:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such credential."}})
    return {"challenge": wallet.challenge(body.vc_id), "rp_id": wallet.rp_id()}


class OpenBody(BaseModel):
    vc_id: str
    challenge: str = ""
    client_data_json: str = ""
    authenticator_data: str = ""
    signature: str = ""
    link: str = ""


def _open(body: OpenBody) -> dict:
    if body.link:
        return wallet.open_with_link(body.vc_id, body.link)
    return wallet.open_with_passkey(
        body.vc_id, challenge_token=body.challenge, client_data_json=body.client_data_json,
        authenticator_data=body.authenticator_data, signature=body.signature,
    )


@holder_router.post("/open")
def holder_open(body: OpenBody):
    return _view(_open(body))


class PresentBody(OpenBody):
    claims: list[str] = []
    request: str = ""


@holder_router.post("/present")
def holder_present(body: PresentBody):
    """Hand one verifier the chosen claims and nothing else.

    A signed credential cannot have claims removed from it, so withholding
    means signing something narrower: a short-lived presentation over exactly
    what the holder ticked.

    The verifier's request is mandatory, and it is checked before the passkey
    ceremony is spent — a holder who pasted a stale request should not have to
    re-do Face ID to find that out. Without a request there is nobody to
    address the presentation to, and an unaddressed presentation is a bearer
    token for its five minutes (G6.T1)."""
    if not body.request:
        raise HTTPException(400, {"error": {"code": "request_required", "message": "Enter the code from the business asking to see your ID check."}})
    ask = wallet.read_request(body.request)
    record = _open(body)
    if record["revoked"]:
        raise HTTPException(409, {"error": {"code": "revoked", "message": "This credential has been revoked."}})
    unknown = [c for c in body.claims if c not in record["claims"]]
    if unknown:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Not in this credential: {', '.join(sorted(unknown))}."}})
    return {
        "presentation": wallet.present(record, body.claims, audience=ask["aud"], nonce=ask["n"]),
        "shared": sorted(body.claims),
        "expires_in": wallet.PRESENTATION_TTL_S,
    }


@holder_router.post("/delete")
def holder_delete(body: OpenBody):
    """The holder's own delete. It revokes: unlike a tenant erasing their
    records, this *is* the person saying the credential should stop working,
    and leaving it valid while telling them it is gone would be a lie."""
    import time

    record = _open(body)
    if not record["revoked"]:
        volume("revoked", live=record["live"])
    store().put("credentials", record["vc_id"], {
        **record, "revoked": True,
        "revoked_at": record.get("revoked_at") or time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime()),
        "claims": {}, "payload_jwt": "", "holder": {},
    })
    if record["session_id"]:
        store().append_event(record["session_id"], {"type": "credential_revoked", "vc_id": record["vc_id"], "by": "holder"})
    return {"deleted": True}
