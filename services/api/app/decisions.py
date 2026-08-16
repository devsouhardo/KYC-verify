"""Decision engine: level thresholds + checks -> approved | review | declined.
Bands, not a single cutoff (UX flow S9): clear pass approves, clear fail
declines, everything in between goes to a human."""

DEFAULT_THRESHOLDS = {"match_min": 0.85, "liveness_min": 0.90, "ocr_conf_min": 0.85}
# Below the decline floor a match is a clear mismatch, not a borderline case.
MATCH_DECLINE_FLOOR = 0.55
LIVENESS_DECLINE_FLOOR = 0.50


def decide(extraction: dict, face: dict, thresholds: dict, edited_fields: int) -> tuple[str, list[str]]:
    t = {**DEFAULT_THRESHOLDS, **thresholds}
    reasons: list[str] = []

    if extraction["checks"].get("doc_expiry") == "fail":
        return "declined", ["document_expired"]
    if face["liveness"] < LIVENESS_DECLINE_FLOOR:
        return "declined", ["liveness_failed"]
    if face["match"] < MATCH_DECLINE_FLOOR:
        return "declined", ["face_match_failed"]

    if face["liveness"] < t["liveness_min"]:
        reasons.append("liveness_borderline")
    if face["match"] < t["match_min"]:
        reasons.append("face_match_borderline")
    if extraction["checks"].get("cross_zone") == "fail":
        reasons.append("cross_zone_mismatch")
    if edited_fields:
        reasons.append("fields_edited")
    # Edited fields carry confidence 0 by design and already flag via
    # fields_edited; the OCR-confidence signal measures only machine output.
    confs = [f["confidence"] for f in extraction["fields"].values() if not f.get("edited")]
    if confs and sum(confs) / len(confs) < t["ocr_conf_min"]:
        reasons.append("extraction_low_confidence")

    return ("review", reasons) if reasons else ("approved", [])
