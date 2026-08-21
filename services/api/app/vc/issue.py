"""Issuance (G6.3): turning an approved verification into a signed W3C VC 2.0
credential the applicant can carry away.

**Gated, never automatic.** A credential is a durable statement about a person
that outlives the session and travels beyond the tenant that paid for it.
Nothing issues one until a level's `issue_credential` is switched on, and the
gate is read off the session's frozen level snapshot, so turning it on does not
retroactively mint credentials for verifications already in flight.

**One claim per field.** `credentialSubject` is flat — `full_name`,
`date_of_birth`, one key each — rather than a nested identity object, because
that is what a holder can later disclose selectively. A nested blob discloses
all or nothing.

**A subject is per credential.** Two credentials for the same person share no
identifier, so nothing links them — which is the privacy-positive choice and
also the only one compatible with the rule that a tenant must never be able to
tell two of their applicants are one person. It costs per-person revocation and
a lifecycle view; both are written down as accepted in docs/credentials.html.

**Only what the level configured.** The claim subset comes from
`credential_claims`; a field the level did not ask for never reaches the token,
even though the session holds it. The token travels, so what is in it is the
whole privacy question.

**Securing format** is VC-JOSE-COSE: the JWT payload *is* the credential (VC
2.0 dropped the 1.1 `vc` wrapper), `typ` is `vc+jwt`, and the registered
`iss`/`sub`/`nbf`/`exp`/`jti` claims mirror the credential's own fields so an
ordinary JWT library can check expiry without understanding VCs at all.

**A failed issuance never loses an approval.** The verification is decided and
the applicant has been told; a credential that could not be minted is recorded
on the session's event stream and can be issued later through
POST /v1/credentials/issue. Swallowing it silently would be worse than not
issuing at all — the event is what makes it findable.
"""

from datetime import datetime, timedelta, timezone

from app.db import store
from app.ids import new_id
from app.vc import trust_level, volume
from app.vc.keys import issuer_did, sign
from app.vc.status import entry_for

# The claim subset a level gets when it turns issuance on without naming one:
# who the credential is about and when they were born. Enough for a relying
# party to match a person, and nothing that identifies a document.
DEFAULT_CLAIMS = ("full_name", "date_of_birth")

# Two years, per the issue. Long enough that a credential is worth carrying,
# short enough that a rotation's retired key is not published forever.
DEFAULT_LIFETIME_DAYS = 730

TYP = "vc+jwt"
CONTEXT = "https://www.w3.org/ns/credentials/v2"
CREDENTIAL_TYPE = "IdentityCredential"


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def claims_for(session: dict, level: dict) -> dict:
    """The disclosed subset: the level's configured fields, and only the ones
    the session actually holds a value for. An empty configuration means
    DEFAULT_CLAIMS — a level that turns issuance on without naming fields still
    issues something meaningful."""
    wanted = list(level.get("credential_claims") or DEFAULT_CLAIMS)
    fields = (session.get("extraction") or {}).get("fields") or {}
    return {
        name: fields[name]["value"]
        for name in wanted
        if fields.get(name) and fields[name].get("value") is not None
    }


def issue_for_session(session: dict, level: dict) -> dict | None:
    """Mint and store a credential for an approved session. None when the
    level does not issue, when there is nothing to say, or when this session
    already has one (issuance is once per session — a second approval of the
    same verification is the same fact)."""
    if not level.get("issue_credential") or session.get("credential_issued"):
        return None
    claims = claims_for(session, level)
    if not claims:
        return None

    # A fresh subject per credential, decided rather than inherited (G6.T8):
    # two credentials for the same person share nothing, so nothing in the
    # registry links them and no tenant can observe that two of their
    # applicants are one. It is an identifier, not a row — there is no subject
    # record, because there is nothing true about a subject that the credential
    # does not already hold. The reasoning and what it costs are in
    # docs/credentials.html.
    subject_id = new_id("sub")
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=DEFAULT_LIFETIME_DAYS)

    vc_id = new_id("vc")
    record = {
        "vc_id": vc_id,
        "subject_id": subject_id,
        "customer_id": session["customer_id"],
        "session_id": session["id"],
        "live": session.get("live", True),
        "issuer_did": issuer_did(),
        "claims": claims,
        "trust_level": trust_level(session),
        "issued_at": _iso(now),
        "expires_at": _iso(expires),
        "revoked": False,
        "status_list_index": store().next_status_index(),
    }
    record["payload_jwt"] = sign(credential_payload(record), typ=TYP)
    store().put("credentials", vc_id, record)
    return record


def subject_uri(subject_id: str) -> str:
    """credentialSubject.id has to be a URI (VC 2.0). Holders have no DIDs of
    their own yet, so it is a URN naming our subject rather than a did:key we
    would have to mint a keypair for and nobody holds."""
    return f"urn:veritas:subject:{subject_id}"


def credential_payload(record: dict) -> dict:
    """The VC 2.0 credential, which under VC-JOSE-COSE is the JWT payload
    itself. The registered claims beside it are the same facts in the shape a
    plain JWT library reads, so expiry is checkable without a VC parser."""
    subject = subject_uri(record["subject_id"])
    issued, expires = record["issued_at"], record["expires_at"]
    return {
        "@context": [CONTEXT],
        "id": f"urn:veritas:credential:{record['vc_id']}",
        "type": ["VerifiableCredential", CREDENTIAL_TYPE],
        "issuer": record["issuer_did"],
        "validFrom": issued,
        "validUntil": expires,
        "credentialSubject": {"id": subject, **record["claims"]},
        # Where to check whether this is still valid, and which bit to read.
        # Embedded at issuance because a verifier holding only the token has no
        # other way to find either (G6.4).
        "credentialStatus": entry_for(record["status_list_index"]),
        # Not a claim about the person: what evidence stands behind the
        # statement. A verifier that needs a live match asks for >= 3.
        "trustLevel": record["trust_level"],
        "iss": record["issuer_did"],
        "sub": subject,
        "jti": record["vc_id"],
        "nbf": int(_epoch(issued)),
        "exp": int(_epoch(expires)),
    }


def _epoch(iso: str) -> float:
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()


def on_approved(session: dict) -> dict | None:
    """The hook both approval paths call — the automatic decision and a
    reviewer's. Never raises: an approved verification must not be lost because
    a credential could not be minted, so a failure lands on the session's event
    stream where the retry path (POST /v1/credentials/issue) can find it."""
    from app.pipeline import session_level
    from app.webhooks import emit

    # The denominator of the divergence alert (G6.T4), emitted here rather than
    # beside the decision counters because both approval doors — the automatic
    # one and a reviewer's — funnel through this hook, and it is ahead of the
    # issuance gate because an approval counts whether or not its level issues.
    volume("approved", live=session.get("live", True))
    try:
        record = issue_for_session(session, session_level(session))
    except Exception as exc:  # noqa: BLE001 — see the docstring
        store().append_event(session["id"], {"type": "credential_failed", "error": type(exc).__name__})
        return None
    if record is None:
        return None

    store().update_session(session["id"], lambda d: {**d, "credential_issued": record["vc_id"]})
    store().append_event(session["id"], {"type": "credential_issued", "vc_id": record["vc_id"]})
    store().bump_usage(session["customer_id"], "credentials_issued")
    volume("issued", live=session.get("live", True))
    # No PII: an id, a level and a date say nothing about who the applicant is
    # (webhooks doc). The claims live in the credential, which goes to the
    # holder, not to the tenant's endpoint.
    emit(session["customer_id"], "credential.issued", {
        "session_id": session["id"], "reference": session["reference"],
        "vc_id": record["vc_id"], "subject_id": record["subject_id"],
        "trust_level": record["trust_level"], "expires_at": record["expires_at"],
    }, live=session.get("live", True))
    return record
