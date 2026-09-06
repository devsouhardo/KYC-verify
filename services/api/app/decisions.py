"""Decision engine: one ordered table from evidence to
approved | review | declined (G3.5).

Bands, not a single cutoff (UX flow S9): a clear pass approves, a clear fail
declines, everything in between goes to a human. The table below *is* the
policy — every gate that used to be an `if` scattered through this function is
a row, so "why was this declined" is answered by pointing at a line rather than
by re-reading control flow, and adding a gate is adding a row.

Two sections, and the split is load-bearing:

* **DECLINES** are ordered and the first match wins, so the reason is the
  *cause* rather than a list. A forged document is not also a face mismatch —
  whether the face matches a forgery is moot.
* **REVIEWS** accumulate. A human should see every reason at once.

Age-aware matching (spec: hard cases): a 10+ year old NID portrait inflates
false rejects, so for old documents the approve threshold relaxes by
old_doc_match_delta and borderline cases carry an old_document_portrait reason
so reviewers see why. The decline floors never move.

The aggregate risk_score (G3.4) is one more input here, and deliberately the
weakest: it can route to review out of the box but cannot decline unless a
customer lowers risk_decline. Unvalidated weights must not auto-reject people.
"""

import datetime

DEFAULT_THRESHOLDS = {
    # Calibrated for raw ArcFace cosine between a document portrait and a live
    # selfie (cross-domain): genuine pairs land ~0.30-0.65, impostors <~0.20.
    # The old 0.85 was a same-domain verification number no honest doc-selfie
    # pair reaches — it auto-declined real people.
    "match_min": 0.45,
    "liveness_min": 0.90,
    "ocr_conf_min": 0.85,
    "old_doc_years": 7,        # portrait older than this counts as old
    "old_doc_match_delta": 0.08,  # approve-threshold relaxation for old docs
    "tamper_max": 0.8,         # PDF: fused tamper_probability at/above this is a clear forgery, hard reject
    "risk_review": 0.50,       # aggregate risk at/above this routes to a human
    # At 1.0 nothing reaches it unless a customer sets some risk weight to 1.0
    # — i.e. off by default, on purpose. The aggregator's weights have never
    # been calibrated against real fraud, and an uncalibrated score must not be
    # allowed to reject a real applicant on its own.
    "risk_decline": 1.0,
    # A fast pass runs one passive liveness check, because the credential
    # behind it is a stronger claim than a prompt. At or above this aggregate
    # risk it earns one turn prompt anyway (G6.T7): someone who stole a
    # credential *and* has a photo of its holder is exactly the attacker a
    # single passive check favours. Below risk_review on purpose — a prompt is
    # cheaper than a human, and clearing it does not clear the risk.
    "fast_pass_challenge_risk": 0.30,
    # Client capture gate (G8): the on-device pre-check every SDK applies
    # before it spends an upload. Same two cheap signals as the server grader —
    # Laplacian variance for blur, saturated-pixel ratio for glare — measured
    # on a 320px analysis image, so the numbers are comparable across the web
    # and native SDKs. Deliberately loose: they only reject a clearly
    # unreadable frame, the server stays the source of truth for quality.
    "capture_blur_min": 180.0,
    "capture_glare_max": 0.08,
}
# Below the decline floor a match is a clear mismatch, not a borderline case.
MATCH_DECLINE_FLOOR = 0.20
LIVENESS_DECLINE_FLOOR = 0.50
# Smart-NID ghost image vs main portrait: a reprint of the same photo, so a
# low cosine smells like photo substitution. Review-only — the ghost crop is
# tiny and grainy, never decline on it. ponytail: calibrate on real cards.
GHOST_MATCH_FLOOR = 0.25
# Below this doc-portrait crop size (min side, px — mirrors the face service's
# PORTRAIT_MIN_PX) the match cosine is weak evidence: a real owner's washed-out
# laminated NID scored 0.05 against a perfect selfie. Match then only routes to
# review, never declines.
PORTRAIT_QUALITY_MIN_PX = 112

# BD smart NID validity: portrait age ~ expiry minus 10 years when no issue date.
NID_VALIDITY_YEARS = 10

# (reason, predicate over the evidence vector). Order matters: first match wins.
DECLINES = (
    # Document integrity first: whether the face matches a forged document is
    # moot. Applicants never see "tamper_probability" — the journey's declined
    # copy is generic by status, not by reason (G2.4).
    ("document_integrity", lambda v: v["tamper"] >= v["t"]["tamper_max"]),
    ("document_expired", lambda v: v["checks"].get("doc_expiry") == "fail"),
    ("liveness_failed", lambda v: v["liveness"] < LIVENESS_DECLINE_FLOOR),
    # A weak portrait crop or zero usable selfie frames is absence of evidence,
    # not a mismatch — those route to review below instead of declining.
    ("face_match_failed", lambda v: v["match"] < MATCH_DECLINE_FLOOR and not v["low_portrait"] and not v["no_selfie"]),
    # Last, so a specific cause always outranks the aggregate that contains it.
    ("high_risk", lambda v: v["risk_score"] >= v["t"]["risk_decline"]),
)

# (reason, predicate). All matches accumulate, in this order.
REVIEWS = (
    ("liveness_borderline", lambda v: v["liveness"] < v["t"]["liveness_min"]),
    ("face_match_borderline", lambda v: v["match"] < v["match_min"]),
    ("doc_portrait_low_quality", lambda v: v["match"] < v["match_min"] and v["low_portrait"]),
    ("selfie_quality_low", lambda v: v["match"] < v["match_min"] and v["no_selfie"]),
    ("old_document_portrait", lambda v: v["match"] < v["match_min"] and v["is_old_doc"]),
    ("cross_zone_mismatch", lambda v: v["checks"].get("cross_zone") == "fail"),
    ("doc_portrait_mismatch", lambda v: v["checks"].get("ghost_portrait") == "fail"),
    ("classification_low_confidence", lambda v: v["checks"].get("classification") == "fail"),
    ("issuer_unrecognised", lambda v: v["checks"].get("issuer") == "fail"),
    ("fields_edited", lambda v: v["edited"] > 0),
    ("extraction_low_confidence", lambda v: v["ocr_conf"] is not None and v["ocr_conf"] < v["t"]["ocr_conf_min"]),
    ("elevated_risk", lambda v: v["risk_score"] >= v["t"]["risk_review"]),
)


def portrait_age_years(fields: dict) -> float | None:
    """Estimate how old the document portrait is from issue date, falling back
    to expiry minus validity. None when neither is readable."""
    def _parse(name: str):
        v = (fields.get(name) or {}).get("value")
        try:
            return datetime.date.fromisoformat(str(v))
        except (TypeError, ValueError):
            return None

    today = datetime.date.today()
    issued = _parse("issue_date")
    if issued:
        return max(0.0, (today - issued).days / 365.25)
    expires = _parse("expires")
    if expires:
        issued_est = expires.replace(year=expires.year - NID_VALIDITY_YEARS)
        return max(0.0, (today - issued_est).days / 365.25)
    return None


def evidence_vector(extraction: dict, face: dict, thresholds: dict, edited_fields: int, tamper: dict | None, risk: dict | None) -> dict:
    """Everything the table's predicates read, derived once. Separated from the
    table so the derivations (age relaxation, absent-evidence handling) are
    readable on their own and the policy stays a flat list."""
    t = {**DEFAULT_THRESHOLDS, **thresholds}
    fields = extraction.get("fields", {})
    age = portrait_age_years(fields)
    is_old_doc = age is not None and age >= t["old_doc_years"]
    # Edited fields carry confidence 0 by design and already flag via
    # fields_edited; the OCR-confidence signal measures only machine output.
    confs = [f["confidence"] for f in fields.values() if not f.get("edited")]
    return {
        "t": t,
        "checks": extraction.get("checks", {}),
        "liveness": face["liveness"],
        "match": face["match"],
        "is_old_doc": is_old_doc,
        "match_min": t["match_min"] - (t["old_doc_match_delta"] if is_old_doc else 0.0),
        "low_portrait": (face.get("portrait_px") or PORTRAIT_QUALITY_MIN_PX) < PORTRAIT_QUALITY_MIN_PX,
        "no_selfie": face.get("eligible_frames") == 0,
        "edited": edited_fields,
        "ocr_conf": sum(confs) / len(confs) if confs else None,
        "tamper": (tamper or {}).get("probability", 0.0),
        "risk_score": (risk or {}).get("risk_score", 0.0),
    }


def decide(
    extraction: dict, face: dict, thresholds: dict, edited_fields: int,
    tamper: dict | None = None, risk: dict | None = None,
) -> tuple[str, list[str]]:
    v = evidence_vector(extraction, face, thresholds, edited_fields, tamper, risk)
    for reason, fires in DECLINES:
        if fires(v):
            return "declined", [reason]
    reasons = [reason for reason, fires in REVIEWS if fires(v)]
    return ("review", reasons) if reasons else ("approved", [])
