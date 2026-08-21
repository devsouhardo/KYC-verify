"""Verifiable credentials (G6): the model every other piece of the layer reads.

A credential is what a finished verification leaves behind that outlives the
session — a signed statement that this subject was verified to this standard,
that a relying party can check without calling us. The registry rows are the
issuer's own copy: what was issued, to whom, on what evidence, and whether it
still stands.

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
    face = session.get("face") or {}
    if not face.get("liveness"):
        return DOC_ONLY
    return BIOMETRIC_BOUND if session.get("face_embed") else DOC_LIVENESS
