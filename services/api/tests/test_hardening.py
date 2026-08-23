"""Hardening coverage: stage-scoped uploads, challenge TTL, the
returning-applicant fast pass, the face-reuse review flag, and screening
leaving a clean name alone. Uses its own customer so stored embeddings never leak into other
modules' journeys."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import time

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

STUB_EMBED = [0.1, 0.3, 0.5, 0.7]  # what StubFaceClient returns for every face


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_h", {"name": "Hard"})
    store().put("levels", "lv_h", {
        "id": "lv_h", "customer_id": "cus_h", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_h", live=False)


def _live_session(key: str, reference: str) -> tuple[str, str]:
    r = client.post("/v1/sessions", json={"level": "lv_h", "reference": reference}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    # Test keys mint sandbox sessions; flip to live to exercise the real path.
    store().update_session(sid, lambda d: {**d, "live": True})
    return sid, token


def test_uploads_are_stage_scoped(key):
    sid, token = _live_session(key, "gate-1")
    assert client.post("/j/upload-url", json={"token": token, "kind": "doc-front"}).status_code == 409
    client.post("/j/consent", json={"token": token})
    assert client.post("/j/upload-url", json={"token": token, "kind": "doc-front"}).status_code == 200
    assert client.post("/j/upload-url", json={"token": token, "kind": "selfie"}).status_code == 409
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert client.post("/j/upload-url", json={"token": token, "kind": "selfie", "frame": 3}).status_code == 200
    assert client.post("/j/upload-url", json={"token": token, "kind": "selfie", "frame": 400}).status_code == 400
    assert client.post("/j/upload-url", json={"token": token, "kind": "doc-front"}).status_code == 409
    assert client.post("/j/face", json={"token": token}).json()["status"] == "challenge"
    assert client.post("/j/face", json={"token": token}).json()["status"] == "approved"
    # Terminal: evidence can never be overwritten after a decision.
    assert client.post("/j/upload-url", json={"token": token, "kind": "selfie"}).status_code == 409
    assert store().get("sessions", sid)["face_embed"] == STUB_EMBED


def test_returning_applicant_fast_pass(key):
    # gate-1 above approved with the stub embed + stub ID number stored: same
    # ID + same face -> the first /j/face decides directly, no challenge.
    sid, token = _live_session(key, "returning-1")
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    first = client.post("/j/face", json={"token": token}).json()
    assert first["status"] == "approved"
    assert store().get("sessions", sid)["face"]["returning_match"] == 1.0


def test_face_reuse_different_id_goes_to_review(key):
    # A prior approval carrying the SAME face but a DIFFERENT ID number.
    store().put("sessions", "vs_reuse_prior", {
        "id": "vs_reuse_prior", "customer_id": "cus_h", "status": "approved",
        "id_number_key": "OTHER-ID", "face_embed": STUB_EMBED,
        "created_at": "2026-01-01T00:00:00Z",
    })
    sid, token = _live_session(key, "reuse-1")
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    final = client.post("/j/face", json={"token": token}).json()
    assert final["status"] == "review"
    assert "face_reuse" in store().get("sessions", sid)["decision"]["reasons"]


def test_stale_challenge_is_reminted_not_scored(key):
    sid, token = _live_session(key, "ttl-1")
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    # Unique ID so the returning fast pass can't skip the challenge.
    store().update_session(sid, lambda d: {**d, "id_number_key": "UNIQUE-TTL"})
    assert client.post("/j/face", json={"token": token}).json()["status"] == "challenge"
    store().update_session(sid, lambda d: {**d, "face_challenge": {**d["face_challenge"], "issued_at": time.time() - 999}})
    res = client.post("/j/face", json={"token": token}).json()
    assert res["status"] == "challenge" and res.get("reason") == "expired"


def test_low_quality_portrait_never_auto_declines():
    # Real case: an honest owner's washed-out laminated NID scored match 0.05
    # with a 91px doc portrait — weak evidence must review, never decline.
    from app.decisions import decide

    extraction = {"fields": {}, "checks": {}}
    face = {"liveness": 0.95, "match": 0.05, "liveness_mode": "active", "portrait_px": 91}
    outcome, reasons = decide(extraction, face, {}, 0)
    assert outcome == "review" and "doc_portrait_low_quality" in reasons
    # Same match with a healthy portrait stays a clear mismatch.
    outcome, reasons = decide(extraction, {**face, "portrait_px": 150}, {}, 0)
    assert outcome == "declined" and reasons == ["face_match_failed"]
    # Zero usable selfie frames (dark/blurred) = no evidence, so review too.
    outcome, reasons = decide(extraction, {**face, "portrait_px": 150, "eligible_frames": 0, "match": 0.0}, {}, 0)
    assert outcome == "review" and "selfie_quality_low" in reasons


def test_a_name_on_no_watchlist_produces_no_flag():
    """G5.3 changed screen() from a reason list to a structured outcome, so the
    audit export can tell "we screened and found nothing" from "we never
    screened". Either way a clean name must never raise a flag."""
    from app.screening import screen

    # Deliberately not the stub extractor's name: the watchlist is global by
    # nature (one copy of OFAC serves every tenant), so another module seeding
    # a fixture entry must not be able to decide this assertion.
    out = screen("Zzyzx Nonexistent Person", "1990-01-31")
    assert out["hits"] == [] and out["flags"] == []
