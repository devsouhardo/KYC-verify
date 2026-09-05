"""PII erasure with tombstones (data-protection doc). One implementation
shared by the customer API, dashboard, offboarding, and the sandbox purge."""

from app.auth import security_event
from app.config import settings
from app.db import store
from app.storage import objects
from app.webhooks import emit


def screening_record(screening: dict) -> dict:
    """The screening outcome, minus who was screened.

    Two obligations meet here. An AML regime wants proof that the check happened
    and what it found, kept for years; a data-protection regime wants the
    applicant's personal data gone. Both are satisfiable, because they are about
    different things — so the query itself (the name and date of birth we
    searched) is dropped, while the fact of the search, which lists were
    consulted at which version, and any match survive.

    Without this the audit export told a regulator that a screened session had
    never been screened, which is the opposite of what erasure is supposed to
    cost.

    Shared rather than private to this module: the query is the applicant's own
    name, so every path that clears a session's personal data owes the same
    strip (the retention sweep does it too), and every path that serves the
    record to a human reads through here rather than trusting what is at
    rest."""
    return {
        "checked": screening.get("checked", False),
        "provider": screening.get("provider", ""),
        "checked_at": screening.get("checked_at", ""),
        "lists": screening.get("lists", []),
        # A hit names an entry on a public sanctions list, not the applicant.
        "hits": screening.get("hits", []),
        "flags": screening.get("flags", []),
    }


def erase_credential(vc_id: str | None) -> bool:
    """Drop our copy of a credential's personal data, keeping the shell.

    `claims` and `payload_jwt` are the only columns that hold the holder's own
    data; everything else on the row is ids, a trust level, dates and a bit
    index. Clearing the two means we no longer store the person while the row
    can still answer the one question a verifier asks it — is this revoked.

    It deliberately does **not** revoke. The holder is still carrying a token
    we signed, and erasing our records is not a statement that their credential
    is invalid; revoking it would destroy something of theirs because they
    asked us to forget them, which is the opposite of what they asked for.
    Revocation stays an explicit act (PATCH /v1/credentials/{id}/revoke).
    Verification is unaffected either way: a signature is checked against the
    token, never against our copy of the claims.
    """
    if not vc_id:
        return False
    record = store().get("credentials", vc_id)
    if not record or (not record["claims"] and not record["payload_jwt"]):
        return False
    # The holder binding goes too (G6.6): a passkey and a link hash that tie a
    # device to a person outlive their purpose once the person's data is gone,
    # and the wallet they would open is now empty anyway.
    store().put("credentials", vc_id, {**record, "claims": {}, "payload_jwt": "", "holder": {}})
    return True


def erase_session(session_id: str, actor: str, notify: bool = True) -> bool:
    """True when this call performed the erasure; False for missing or
    already-erased sessions."""
    doc = store().get("sessions", session_id)
    if not doc or doc.get("erased"):
        return False
    deleted = objects().delete_prefix(settings().uploads_bucket, f"{session_id}/")
    deleted += objects().delete_prefix(settings().evidence_bucket, f"{session_id}/")

    def tombstone(d: dict) -> dict:
        decision = d.get("decision") or {}
        screening = d.get("screening") or {}
        return {
            "id": d["id"], "customer_id": d["customer_id"], "reference": d["reference"],
            "level": d["level"], "status": d["status"], "created_at": d["created_at"],
            "expires_at_epoch": d["expires_at_epoch"], "live": d.get("live", True),
            "attempts": {}, "redirect_url": "", "locale": d.get("locale", "en"),
            # The record that a decision was reached, and on what grounds, is
            # what an AML regime requires kept for years — it says nothing about
            # the applicant beyond the fact that we assessed them. The reviewer's
            # note does not survive: it is free prose about a person, written by
            # a person, and nothing obliges us to keep it.
            "decision": {
                "outcome": decision.get("outcome"),
                "reasons": decision.get("reasons", []),
                "decided_by": decision.get("decided_by", ""),
                "decided_at": decision.get("decided_at", ""),
            },
            **({"screening": screening_record(screening)} if screening else {}),
            # Tenant configuration, not applicant data: which documents this
            # level accepted, which steps it required, which thresholds it
            # decided on. It stays because it is what still answers "was this
            # session required to be screened" once the answer can no longer be
            # reconstructed from a name — the export reads screening_required
            # from it, and a level edited since would otherwise rewrite history.
            **({"level_snapshot": d["level_snapshot"]} if d.get("level_snapshot") else {}),
            "erased": True,
        }

    store().update_session(session_id, tombstone)
    erase_credential(doc.get("credential_issued"))
    store().append_event(session_id, {"type": "erasure", "objects_deleted": deleted, "actor": actor})
    security_event("erasure", session_id=session_id, actor=actor, objects_deleted=deleted)
    if notify:
        emit(doc["customer_id"], "verification.data_deleted", {"session_id": session_id, "reference": doc["reference"]}, live=doc.get("live", True))
    return True
