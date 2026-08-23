"""Risk aggregator v1 (G3.4): the document, face, tamper, network and velocity
evidence collected across G2 and G3 blended into one score, a list of flags, and
a category.

Transparent weighted rules, not a model. DEVIATIONS.md settles why: there are
zero labelled fraud sessions to train on, so a learned model would be fitting
noise, and explainable weights are what a regulator conversation needs anyway.
G3.6 collects reviewer labels from day one so the learned version becomes
possible when volume exists.

Two properties this module owes the rest of the system:

* **Deterministic.** Same vector in, same score out, forever. No clock, no
  randomness, no store access — `aggregate()` is a pure function so a decision
  can be replayed years later and defended.
* **Explainable.** Every point of the score traces to one named rule with one
  weight. `risk_flags` is not a summary of the score, it *is* the score's
  derivation.

Combination is noisy-OR, matching app/tamper.py: each rule's weight is how
strongly that one observation alone implies fraud, and independent suspicious
observations compound rather than being averaged away by the innocent ones.

This module does not decide anything — G3.5's decision matrix consumes the
score. Scoring and deciding stay apart so the weights can be retuned without
touching the outcome logic.
"""

from app.decisions import DEFAULT_THRESHOLDS

# Cut points that say what a flag *means*. Merged under the level's thresholds
# like every other gate (golden rule: thresholds live in config, not in code),
# and deliberately reusing decisions.py's names where one already exists so a
# customer who relaxes match_min relaxes it in both places at once.
RISK_TRIGGERS = {
    "tamper_review": 0.5,        # below decisions.tamper_max, which hard-rejects
    "match_fail": 0.30,          # clear mismatch (decisions.MATCH_DECLINE_FLOOR territory)
    "liveness_weak": 0.70,
    "ocr_unreliable": 0.60,
    # ponytail: velocity trip points are guesses until real traffic exists —
    # they are level config precisely so they can be tuned per customer without
    # a deploy. A high-volume kiosk operator will need them raised.
    "velocity_device_max": 3,    # sessions from this device bucket in 24 h
    "velocity_ip_max": 5,        # sessions from this address in 24 h
    "attempts_max": 4,           # retries across all stages
}

# flag -> how much this observation ALONE implies fraud. Every one is a level
# config override away from being retuned; none of them is a probability of
# anything, they are weights and the doc says so.
DEFAULT_WEIGHTS = {
    "document_tampered": 0.90,
    "document_check_failed": 0.35,
    "extraction_unreliable": 0.15,
    "face_mismatch": 0.70,
    "liveness_weak": 0.60,
    "face_reused": 0.80,
    "id_number_reused": 0.30,
    "automation_flag": 0.50,
    "datacenter_network": 0.30,
    "vpn_network": 0.15,
    "device_velocity": 0.45,
    "address_velocity": 0.35,
    "repeated_attempts": 0.20,
}

# (flag, category, predicate). Order is the tie-break for fraud_category, so it
# runs strongest-evidence first — and it is a plain tuple because the table
# being readable top to bottom is the entire point of a transparent aggregator.
RULES: tuple[tuple[str, str, object], ...] = (
    ("document_tampered", "forged_document", lambda f, t: f["tamper_probability"] >= t["tamper_review"]),
    ("face_reused", "identity_farming", lambda f, t: f["face_reuse"]),
    ("face_mismatch", "impersonation", lambda f, t: f["face_match"] < t["match_fail"]),
    ("liveness_weak", "face_spoof", lambda f, t: f["face_liveness"] < t["liveness_weak"]),
    ("automation_flag", "automation", lambda f, t: f["webdriver"]),
    ("device_velocity", "automation", lambda f, t: f["sessions_same_device_24h"] >= t["velocity_device_max"]),
    ("address_velocity", "automation", lambda f, t: f["sessions_same_ip_24h"] >= t["velocity_ip_max"]),
    ("document_check_failed", "forged_document", lambda f, t: f["checks_failed"] >= 1),
    ("datacenter_network", "automation", lambda f, t: f["is_datacenter"]),
    # A returning applicant legitimately reuses their own ID number — the face
    # already matched a prior approved session, so this is the fast pass, not
    # an identity farm.
    ("id_number_reused", "identity_farming", lambda f, t: f["id_number_repeat"] >= 1 and not f["returning"]),
    ("repeated_attempts", "automation", lambda f, t: f["attempts_total"] >= t["attempts_max"]),
    ("extraction_unreliable", "forged_document", lambda f, t: f["ocr_confidence"] < t["ocr_unreliable"]),
    ("vpn_network", "automation", lambda f, t: f["is_vpn"]),
)

# The flags whose evidence is the face itself. A turn prompt gathers exactly
# that evidence again, so escalating to one *because* of them is circular: a
# clear mismatch is a decision rather than a doubt, and a weak liveness score
# already has its own escalation with a decline floor under it (G6.T7).
FACE_EVIDENCE_FLAGS = frozenset({"face_mismatch", "liveness_weak", "face_reused"})


def score_excluding(flags: list[str], excluded: frozenset[str], weights: dict | None = None) -> float:
    """The score of a subset of the flags that fired.

    `risk_flags` is not a summary of the score, it is the score's derivation —
    so a subset of it has a score of its own, computed by the same noisy-OR
    over the same weights. Used to ask "how much of this risk is about
    something other than the face", which is the only part a prompt can answer.
    """
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    p_clean = 1.0
    for flag in flags:
        if flag in excluded:
            continue
        p_clean *= 1.0 - min(1.0, max(0.0, w.get(flag, 0.0)))
    return round(1.0 - p_clean, 4)


# Absent evidence must never look like bad evidence: a missing score defaults to
# the innocent end, so a face service outage or a geoip table that hasn't been
# published cannot manufacture risk.
EMPTY = {
    "tamper_probability": 0.0, "face_match": 1.0, "face_liveness": 1.0, "ocr_confidence": 1.0,
    "checks_failed": 0, "webdriver": False, "is_datacenter": False, "is_vpn": False,
    "sessions_same_device_24h": 0, "sessions_same_ip_24h": 0, "id_number_repeat": 0,
    "attempts_total": 0, "face_reuse": False, "returning": False,
}


def vector(*, extraction: dict, face: dict, tamper: dict, signals: dict, velocity: dict) -> dict:
    """Flatten what the pipeline produced into the feature vector the rules read.
    Kept separate from aggregate() so the scoring stays a pure function of plain
    numbers that a test can write out by hand."""
    fields = (extraction or {}).get("fields") or {}
    confs = [f["confidence"] for f in fields.values() if not f.get("edited")]
    network = (signals or {}).get("network") or {}
    return {
        **EMPTY,
        "tamper_probability": (tamper or {}).get("probability", 0.0),
        "face_match": (face or {}).get("match", EMPTY["face_match"]),
        "face_liveness": (face or {}).get("liveness", EMPTY["face_liveness"]),
        "ocr_confidence": sum(confs) / len(confs) if confs else EMPTY["ocr_confidence"],
        "checks_failed": sum(1 for v in ((extraction or {}).get("checks") or {}).values() if v == "fail"),
        "webdriver": bool((signals or {}).get("webdriver")),
        "is_datacenter": bool(network.get("is_datacenter")),
        "is_vpn": bool(network.get("is_vpn")),
        **{k: v for k, v in (velocity or {}).items() if k in EMPTY},
    }


def aggregate(features: dict, thresholds: dict | None = None, weights: dict | None = None) -> dict:
    """-> {risk_score, risk_flags, fraud_category}. Pure and total: an
    incomplete vector scores on what it has rather than raising, because a
    partial pipeline must still produce a defensible number."""
    t = {**DEFAULT_THRESHOLDS, **RISK_TRIGGERS, **(thresholds or {})}
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    f = {**EMPTY, **features}

    flags: list[str] = []
    best = (0.0, None)  # (weight, category) of the strongest fired rule
    p_clean = 1.0
    for flag, category, fires in RULES:
        if not fires(f, t):
            continue
        flags.append(flag)
        weight = min(1.0, max(0.0, w.get(flag, 0.0)))
        p_clean *= 1.0 - weight
        if weight > best[0]:
            best = (weight, category)
    return {
        "risk_score": round(1.0 - p_clean, 4),
        "risk_flags": flags,
        "fraud_category": best[1],
    }


def demo() -> None:
    assert aggregate({}) == {"risk_score": 0.0, "risk_flags": [], "fraud_category": None}
    clean = aggregate({"face_match": 0.8, "face_liveness": 0.95})
    assert clean["risk_score"] == 0.0 and clean["fraud_category"] is None
    # One strong signal names its own category.
    forged = aggregate({"tamper_probability": 0.7})
    assert forged["risk_flags"] == ["document_tampered"] and forged["fraud_category"] == "forged_document"
    # Two weak, independent signals compound past either alone.
    both = aggregate({"is_datacenter": True, "attempts_total": 9})
    assert both["risk_score"] > max(DEFAULT_WEIGHTS["datacenter_network"], DEFAULT_WEIGHTS["repeated_attempts"])
    # A level can retune any weight without touching this table.
    assert aggregate({"is_vpn": True}, weights={"vpn_network": 0.9})["risk_score"] == 0.9
    # Same input, same output — the property the whole audit trail rests on.
    v = {"face_match": 0.1, "is_datacenter": True, "attempts_total": 5}
    assert aggregate(v) == aggregate(v)


if __name__ == "__main__":
    demo()
    print("ok")
