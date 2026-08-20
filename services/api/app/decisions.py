"""Decision engine: level thresholds + checks -> approved | review | declined.
Bands, not a single cutoff (UX flow S9): clear pass approves, clear fail
declines, everything in between goes to a human.

Age-aware matching (spec: hard cases): a 10+ year old NID portrait inflates
false rejects, so for old documents the approve threshold relaxes by
old_doc_match_delta and borderline cases carry an old_document_portrait
reason so reviewers see why. The decline floor never moves."""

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


def decide(extraction: dict, face: dict, thresholds: dict, edited_fields: int, tamper: dict | None = None) -> tuple[str, list[str]]:
    t = {**DEFAULT_THRESHOLDS, **thresholds}
    reasons: list[str] = []

    age = portrait_age_years(extraction.get("fields", {}))
    is_old_doc = age is not None and age >= t["old_doc_years"]
    match_min = t["match_min"] - (t["old_doc_match_delta"] if is_old_doc else 0.0)

    low_portrait = (face.get("portrait_px") or PORTRAIT_QUALITY_MIN_PX) < PORTRAIT_QUALITY_MIN_PX
    # Zero usable selfie frames = absence of evidence, not a mismatch.
    no_selfie_evidence = face.get("eligible_frames") == 0

    # Document-integrity check first: whether the face matches a forged
    # document is moot. Applicants never see "tamper_probability" — the
    # journey's declined copy is generic by status, not by reason (G2.4).
    if (tamper or {}).get("probability", 0.0) >= t["tamper_max"]:
        return "declined", ["document_integrity"]
    if extraction["checks"].get("doc_expiry") == "fail":
        return "declined", ["document_expired"]
    if face["liveness"] < LIVENESS_DECLINE_FLOOR:
        return "declined", ["liveness_failed"]
    if face["match"] < MATCH_DECLINE_FLOOR and not low_portrait and not no_selfie_evidence:
        return "declined", ["face_match_failed"]

    if face["liveness"] < t["liveness_min"]:
        reasons.append("liveness_borderline")
    if face["match"] < match_min:
        reasons.append("face_match_borderline")
        if low_portrait:
            reasons.append("doc_portrait_low_quality")
        if no_selfie_evidence:
            reasons.append("selfie_quality_low")
        if is_old_doc:
            reasons.append("old_document_portrait")
    if extraction["checks"].get("cross_zone") == "fail":
        reasons.append("cross_zone_mismatch")
    if extraction["checks"].get("ghost_portrait") == "fail":
        reasons.append("doc_portrait_mismatch")
    if extraction["checks"].get("classification") == "fail":
        reasons.append("classification_low_confidence")
    if edited_fields:
        reasons.append("fields_edited")
    # Edited fields carry confidence 0 by design and already flag via
    # fields_edited; the OCR-confidence signal measures only machine output.
    confs = [f["confidence"] for f in extraction["fields"].values() if not f.get("edited")]
    if confs and sum(confs) / len(confs) < t["ocr_conf_min"]:
        reasons.append("extraction_low_confidence")

    return ("review", reasons) if reasons else ("approved", [])
