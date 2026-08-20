"""G3.4: the weighted-rules aggregator, over synthetic feature vectors.

Every expectation here is written out by hand from DEFAULT_WEIGHTS rather than
recorded from a run — a table that just echoes the implementation would pass
whatever the implementation did."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.risk.aggregate import DEFAULT_WEIGHTS, aggregate, vector

client = TestClient(app)

W = DEFAULT_WEIGHTS


def noisy_or(*weights: float) -> float:
    p = 1.0
    for w in weights:
        p *= 1 - w
    return round(1 - p, 4)


# vector -> (score, flags, category). Worked out from the weights table.
CASES = [
    ("clean session", {"face_match": 0.8, "face_liveness": 0.98}, 0.0, [], None),
    ("forged document", {"tamper_probability": 0.85}, W["document_tampered"], ["document_tampered"], "forged_document"),
    ("face mismatch", {"face_match": 0.05}, W["face_mismatch"], ["face_mismatch"], "impersonation"),
    ("spoofed liveness", {"face_liveness": 0.4}, W["liveness_weak"], ["liveness_weak"], "face_spoof"),
    ("headless browser", {"webdriver": True}, W["automation_flag"], ["automation_flag"], "automation"),
    (
        "bot farm: headless, hosting network, hammering one device",
        {"webdriver": True, "is_datacenter": True, "sessions_same_device_24h": 7},
        noisy_or(W["automation_flag"], W["device_velocity"], W["datacenter_network"]),
        ["automation_flag", "device_velocity", "datacenter_network"],
        "automation",
    ),
    (
        "same face, new ID, from a datacenter",
        {"face_reuse": True, "id_number_repeat": 2, "is_datacenter": True},
        noisy_or(W["face_reused"], W["datacenter_network"], W["id_number_reused"]),
        ["face_reused", "datacenter_network", "id_number_reused"],
        "identity_farming",
    ),
    (
        "returning applicant: same ID is the fast pass, not a farm",
        {"id_number_repeat": 3, "returning": True},
        0.0, [], None,
    ),
    (
        "unreadable capture with a failed cross-zone check",
        {"ocr_confidence": 0.2, "checks_failed": 1},
        noisy_or(W["document_check_failed"], W["extraction_unreliable"]),
        ["document_check_failed", "extraction_unreliable"],
        "forged_document",
    ),
]


@pytest.mark.parametrize("name,features,score,flags,category", CASES, ids=[c[0] for c in CASES])
def test_synthetic_vectors_score_as_expected(name, features, score, flags, category):
    out = aggregate(features)
    assert out["risk_score"] == pytest.approx(score, abs=1e-4)
    assert out["risk_flags"] == flags
    assert out["fraud_category"] == category


def test_absent_evidence_is_never_risk():
    """A face-service outage or an unpublished geoip table must score 0, not
    score badly — otherwise an infrastructure failure declines real people."""
    assert aggregate({}) == {"risk_score": 0.0, "risk_flags": [], "fraud_category": None}
    assert aggregate({"is_datacenter": None, "face_match": 1.0})["risk_flags"] == []


def test_the_same_vector_always_scores_the_same():
    v = {"face_match": 0.1, "is_datacenter": True, "attempts_total": 9, "webdriver": True}
    first = aggregate(v)
    assert all(aggregate(v) == first for _ in range(5))
    assert v == {"face_match": 0.1, "is_datacenter": True, "attempts_total": 9, "webdriver": True}  # not mutated


def test_level_config_retunes_weights_and_triggers():
    v = {"is_vpn": True}
    assert aggregate(v)["risk_score"] == W["vpn_network"]
    assert aggregate(v, weights={"vpn_network": 0.95})["risk_score"] == 0.95
    # A weight of zero keeps the flag (it is still an observation) but stops it
    # moving the score — the honest way to disable a rule for one customer.
    off = aggregate(v, weights={"vpn_network": 0.0})
    assert off["risk_flags"] == ["vpn_network"] and off["risk_score"] == 0.0
    # Trigger points are level config too: a kiosk operator raises the ceiling.
    busy = {"sessions_same_device_24h": 5}
    assert aggregate(busy)["risk_flags"] == ["device_velocity"]
    assert aggregate(busy, thresholds={"velocity_device_max": 50})["risk_flags"] == []


def test_vector_flattens_the_pipeline_output():
    v = vector(
        extraction={"checks": {"cross_zone": "fail", "ghost_portrait": "pass"},
                    "fields": {"a": {"confidence": 0.9}, "b": {"confidence": 0.5},
                               "c": {"confidence": 0.0, "edited": True}}},
        face={"match": 0.62, "liveness": 0.94},
        tamper={"probability": 0.3},
        signals={"webdriver": True, "network": {"is_datacenter": True, "is_vpn": False}},
        velocity={"sessions_same_device_24h": 2, "attempts_total": 1, "face_reuse": False, "returning": True},
    )
    # Edited fields carry confidence 0 by design and must not drag the average.
    assert v["ocr_confidence"] == pytest.approx(0.7)
    assert v["checks_failed"] == 1
    assert (v["webdriver"], v["is_datacenter"], v["is_vpn"]) == (True, True, False)
    assert (v["sessions_same_device_24h"], v["returning"]) == (2, True)
    # Nothing from a missing stage: an empty pipeline is an innocent vector.
    assert vector(extraction={}, face={}, tamper={}, signals={}, velocity={})["face_match"] == 1.0


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_agg", {"name": "Agg"})
    store().put("levels", "lv_agg", {
        "id": "lv_agg", "customer_id": "cus_agg",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
        # A level that cares more than most about hosting networks.
        "risk_weights": {"datacenter_network": 0.6},
    })
    return mint_key("cus_agg", live=False)


def test_a_decided_session_carries_score_flags_and_features(key):
    r = client.post("/v1/sessions", json={"level": "lv_agg", "reference": "agg-1"}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token, "signals": {"user_agent": "HeadlessChrome/151", "webdriver": True}})
    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    client.post("/j/face", json={"token": token})

    risk = store().get("sessions", sid)["risk_features"]
    assert set(risk) == {"features", "risk_score", "risk_flags", "fraud_category"}
    # The browser admitted to being driven; that is the flag and the category.
    assert risk["risk_flags"] == ["automation_flag"]
    assert risk["fraud_category"] == "automation"
    assert risk["risk_score"] == W["automation_flag"]
    # G3.3's per-session features ride along in the same record. The
    # cross-session counts are live-only (they say nothing about synthetic
    # sandbox traffic), so this sandbox session carries the rest.
    assert "attempts_total" in risk["features"]
    # And the decision table acts on it (G3.5): a score at the review bar sends
    # the session to a human rather than auto-approving it.
    session = store().get("sessions", sid)
    assert session["status"] == "review"
    assert "elevated_risk" in session["decision"]["reasons"]
