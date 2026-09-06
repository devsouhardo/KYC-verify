"""Verifiable credentials (G6): the model every other piece of the layer reads.

A credential is what a finished verification leaves behind that outlives the
session — a signed statement that this subject was verified to this standard,
that a relying party can check without calling us. The registry rows are the
issuer's own copy: what was issued, on what evidence, and whether it still
stands.

"To whom" is deliberately not among them. A subject id is minted per credential
and links to nothing (G6.T8), so the registry can say a credential is revoked
without ever being able to say two credentials are the same person.

**Trust levels** are the one number a relying party has to understand, so they
say what evidence is behind the credential and nothing else:

  1  doc-only            a document was verified; no live human was proven
  2  doc + liveness      the same, plus a liveness pass by a present person
  3  doc + liveness + biometric binding — a face template is on file for this
     subject, so a fresh selfie can be matched against it later

The levels are a ladder, not a score: 3 implies 2 implies 1, and a verifier
that needs a live match asks for >= 3 rather than reading our internals. A
credential is issued at the level its session earned and never moves.
"""

DOC_ONLY = 1
DOC_LIVENESS = 2
BIOMETRIC_BOUND = 3

TRUST_LEVELS = {
    DOC_ONLY: "doc-only",
    DOC_LIVENESS: "doc + liveness",
    BIOMETRIC_BOUND: "doc + liveness + biometric binding",
}


def trust_level(session: dict) -> int:
    """The level a finished session earns.

    Read off the evidence actually on the session rather than off the level's
    configured steps: a level can ask for a face step that then degraded to a
    document-only decision, and the credential has to describe what happened,
    not what was intended. A stored face template (`face_embed`) is what makes
    a later match possible at all, so it — not the liveness score — is what
    separates 3 from 2.
    """
    from app import registry

    face = session.get("face") or {}
    # A non-government document (a bill, a refugee or tribal certificate —
    # G11.3) proves an address or a status, not an identity a face can be
    # bound to, so it caps at doc-only however the face step went.
    if not face.get("liveness") or not registry.is_government(session.get("doc_type")):
        return DOC_ONLY
    return BIOMETRIC_BOUND if session.get("face_embed") else DOC_LIVENESS


def volume(event: str, *, live: bool) -> None:
    """One structured line per credential-lifecycle event (G6.T4).

    A stolen issuer key mints credentials indistinguishable from ours, so
    nothing about a single credential gives a compromise away. Volume does:
    every credential comes from an approval, so issuance should track approvals
    almost exactly, and a divergence means either a bug or a key being used
    somewhere we are not. Mass revocation is the other shape a compromise takes.

    Written to stdout as JSON because Cloud Run turns that into `jsonPayload`,
    which is what a log-based metric can extract — the same route the watchlist
    freshness gauge takes (app/routers/internal.py). The monthly `usage`
    counters cannot serve an hourly alert and Cloud Monitoring cannot read them.

    Carries no id, no tenant and no claim. The alert is a platform-level "is
    the key being used" signal, and a per-tenant label would buy cardinality
    rather than information.
    """
    import json

    print(json.dumps({"event": "vc_volume", "vc_event": event, "live": live}), flush=True)
