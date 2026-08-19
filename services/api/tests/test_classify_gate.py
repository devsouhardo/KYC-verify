"""thresholds.classify_min (G1.5): a low-confidence doc-type classification
never blocks extraction (the OCR ladder already succeeded) — it routes the
session to manual review instead, same as the other soft checks in
app.decisions.decide."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import classify as classify_mod
from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_c", {"name": "Classify"})
    store().put("levels", "lv_c", {
        "id": "lv_c", "customer_id": "cus_c",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_c", live=False)  # flipped to live per-session below


def _live_session(reference: str) -> str:
    r = client.post("/v1/sessions", json={"level": "lv_c", "reference": reference}, headers={"Authorization": f"Bearer {mint_key('cus_c', live=False)}"})
    sid, url = r.json()["id"], r.json()["url"]
    store().update_session(sid, lambda d: {**d, "live": True})
    token = url.rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")
    return token


def _approve_face(token: str) -> dict:
    first = client.post("/j/face", json={"token": token}).json()
    if first.get("status") != "challenge":
        return first  # returning-applicant fast pass: decided on the first call
    return client.post("/j/face", json={"token": token, "frame_count": 20}).json()


def test_low_confidence_classification_routes_to_review(key, monkeypatch):
    monkeypatch.setattr(classify_mod, "classify", lambda _img: {"confidence": 0.1, "doc_type": "bd_nid_smart"})
    token = _live_session("cl-low")
    body = client.post("/j/extract", json={"token": token}).json()
    assert body["status"] == "face_pending"  # extraction itself still succeeds

    client.post("/j/confirm", json={"token": token})
    assert _approve_face(token)["status"] == "review"


def test_confident_classification_does_not_force_review(key, monkeypatch):
    monkeypatch.setattr(classify_mod, "classify", lambda _img: {"confidence": 0.99, "doc_type": "bd_nid_smart"})
    token = _live_session("cl-high")
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert _approve_face(token)["status"] == "approved"


def test_classify_min_is_level_config_driven_not_hardcoded(key, monkeypatch):
    """A level with a lenient classify_min accepts the same low-confidence
    classification that the default threshold would flag for review."""
    monkeypatch.setattr(classify_mod, "classify", lambda _img: {"confidence": 0.1, "doc_type": "bd_nid_smart"})
    level = store().get("levels", "lv_c")
    store().put("levels", "lv_c", {**level, "thresholds": {"classify_min": 0.05}})
    try:
        token = _live_session("cl-lenient")
        client.post("/j/extract", json={"token": token})
        client.post("/j/confirm", json={"token": token})
        assert _approve_face(token)["status"] == "approved"
    finally:
        store().put("levels", "lv_c", level)
