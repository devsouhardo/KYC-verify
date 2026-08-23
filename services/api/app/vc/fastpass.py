"""Fast pass (G6.5): a verification anchored on a credential the applicant
already holds, instead of on a document they photograph again.

The trade is deliberate and narrow. A presented credential proves a document
was verified and a live person was behind it, but it proves nothing about who
is holding the phone *now* — so the fresh selfie is not optional, it is the
whole check. What the credential removes is the document leg, not the human
one.

**The biometric binding stays on the server.** The credential names a subject;
we hold the face template from the verification that earned it. Putting an
embedding in the token would put a biometric in something designed to be
handed to strangers, permanently and irrevocably — a template cannot be
reissued the way a password can. So the token carries a reference and we
resolve it here.

**Only trust level 3 can fast pass**, because only level 3 has a template on
file. That is what the ladder is for: a verifier needing a live match asks for
>= 3, and here we are that verifier.

**Cross-tenant on purpose, one-way by design.** The credential a holder
presents to this tenant was very likely earned at another. The presenting
tenant learns whether the face matched and whichever claims the holder chose
to disclose. They never learn the anchor session, the issuing tenant, or any
claim the holder withheld.
"""

from fastapi import HTTPException

from app.db import store
from app.vc import BIOMETRIC_BOUND
from app.vc import status as status_list
from app.vc.issue import TYP
from app.vc.keys import verify as verify_token

MODE = "fast_pass"


def mode_of(session: dict) -> str:
    return MODE if session.get(MODE) else "full"


def _refuse(code: str, message: str) -> HTTPException:
    return HTTPException(400, {"error": {"code": code, "message": message}})


def present(credential_jwt: str, *, live: bool) -> dict:
    """Validate a presented credential and resolve its anchor, or raise.

    Every refusal names its cause. A tenant integrating this needs to be able
    to tell "your applicant's credential expired" from "we do not support
    that credential", and a single `invalid_credential` makes both look like a
    bug in their code.
    """
    import jwt

    try:
        payload = verify_token(credential_jwt, typ=TYP)
    except jwt.ExpiredSignatureError:
        raise _refuse("credential_expired", "This credential has expired; run a full verification.")
    except jwt.InvalidTokenError:
        raise _refuse("credential_invalid", "This credential is not one we issued, or it has been altered.")

    record = store().get("credentials", payload.get("jti", ""))
    if record is None:
        # Signed by us but unknown to us: the registry row is what holds the
        # biometric anchor, so there is nothing to match a selfie against.
        raise _refuse("credential_unknown", "We cannot find this credential.")
    if record["live"] != live:
        # A sandbox credential must never open a live door, and vice versa.
        raise _refuse("credential_wrong_environment", "This credential belongs to the other environment.")
    if record["revoked"] or _revoked_in_list(payload):
        raise _refuse("credential_revoked", "This credential has been revoked.")
    if record["trust_level"] < BIOMETRIC_BOUND:
        raise _refuse(
            "credential_not_bound",
            "This credential has no biometric binding, so a selfie cannot be matched against it. Run a full verification.",
        )

    anchor = store().get("sessions", record["session_id"] or "")
    if not anchor or not anchor.get("face_embed"):
        # The binding is gone — erased, most likely. The credential is still a
        # true statement, but nothing here can check a live face against it.
        raise _refuse("credential_binding_unavailable", "The biometric behind this credential is no longer held. Run a full verification.")

    subject = dict(payload.get("credentialSubject") or {})
    subject.pop("id", None)
    return {
        "vc_id": record["vc_id"],
        "subject_id": record["subject_id"],
        "trust_level": record["trust_level"],
        "anchor_session": anchor["id"],
        # What the holder *may* disclose. Nothing is disclosed until they say
        # so at the consent step — this is the menu, not the order.
        "offered": subject,
        "disclosed": None,
    }


def _revoked_in_list(payload: dict) -> bool:
    """Read the bit an outside verifier would read, rather than trusting our
    own column alone — the two disagreeing is a bug worth catching here."""
    entry = payload.get("credentialStatus") or {}
    if entry.get("statusPurpose") != status_list.PURPOSE:
        return False
    index = int(entry.get("statusListIndex", -1))
    if index < 0:
        return False
    list_id = status_list.list_id_for(index)
    return status_list.is_set(status_list.revoked_bits(list_id), index, list_id)


def anchor_embedding(session: dict) -> list[float] | None:
    """The face template the fresh selfie is scored against."""
    fast = session.get(MODE) or {}
    anchor = store().get("sessions", fast.get("anchor_session", "")) or {}
    return anchor.get("face_embed")


def disclosed_extraction(disclosed: dict) -> dict:
    """The disclosed claims, in the shape the rest of the pipeline already
    reads. A fast pass has no OCR, so the credential *is* the extraction: these
    fields were verified once already and carry full confidence, which is what
    keeps the decision table, the report and the audit export working unchanged
    instead of growing a second code path for a second kind of session."""
    return {
        "path": "credential",
        "checks": {},
        "fields": {name: {"value": value, "confidence": 1.0, "edited": False} for name, value in disclosed.items()},
    }
