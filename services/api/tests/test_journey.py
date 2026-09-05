"""Hermetic end-to-end test of the core loop: key auth -> session -> consent ->
upload URLs -> extraction -> confirm (with an edit) -> face -> decision ->
result + webhook. Plus the state machine's refusal to double-complete a step
and webhook signature verification."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.state import BadTransition, DECIDING, FACE_PENDING, transition
from app.webhooks import sign, verify

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_test", {"name": "Acme"})
    store().put("levels", "lv_default", {
        "id": "lv_default", "customer_id": "cus_test",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    store().put("webhookConfig", "cus_test", {"url": "https://acme.example/hooks", "secret": "whsec_test"})
    return mint_key("cus_test", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def test_full_journey_approved(key):
    r = client.post("/v1/sessions", json={"level": "lv_default", "reference": "user-1"}, headers=auth(key))
    assert r.status_code == 201, r.text
    sid, url = r.json()["id"], r.json()["url"]
    token = url.rsplit("/s/", 1)[1]

    assert client.get(f"/j/session?token={token}").json()["documents"] == ["bd_nid_smart"]
    assert client.post("/j/consent", json={"token": token}).json()["status"] == "doc_captured"

    for kind in ("doc-front", "doc-back"):
        r = client.post(
            "/j/upload-url",
            json={"token": token, "kind": kind, "doc_type": "bd_nid_smart", "corners": [[10, 10], [500, 10], [500, 300], [10, 300]]},
        )
        assert "url" in r.json()
    # Corners persist flat (Firestore can't nest arrays) per side.
    assert store().get("sessions", sid)["corners"]["doc-back"] == [10, 10, 500, 10, 500, 300, 10, 300]

    r = client.post("/j/extract", json={"token": token})
    assert r.json()["status"] == "face_pending"
    assert r.json()["fields"]["full_name"]["value"]

    r = client.post("/j/confirm", json={"token": token, "edits": {"full_name": "Md. Edited Name"}})
    assert r.status_code == 200

    r = client.post("/j/face", json={"token": token})
    # An edited field biases to review, never silent auto-approve.
    assert r.json()["status"] == "review"

    r = client.get(f"/v1/sessions/{sid}/result", headers=auth(key))
    assert r.status_code == 200
    body = r.json()
    assert body["decision"]["reasons"] == ["fields_edited"]
    assert body["document"]["fields"]["full_name"]["edited"] is True

    outbox = [v for k, v in store()._data.get("outbox", {}).items()]
    assert any("review.opened" in o["body"] for o in outbox)


def test_clean_journey_auto_approves(key):
    r = client.post("/v1/sessions", json={"level": "lv_default", "reference": "user-2"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert client.post("/j/face", json={"token": token}).json()["status"] == "approved"


def test_result_not_ready_and_key_isolation(key):
    r = client.post("/v1/sessions", json={"level": "lv_default"}, headers=auth(key))
    sid = r.json()["id"]
    assert client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).status_code == 409
    other = mint_key("cus_other", live=False)
    # Foreign key sees a 404 indistinguishable from nonexistence.
    assert client.get(f"/v1/sessions/{sid}", headers=auth(other)).status_code == 404
    assert client.get(f"/v1/sessions/{sid}", headers={"Authorization": "Bearer vk_test_bogus"}).status_code == 401


def test_cas_blocks_double_completion(key):
    r = client.post("/v1/sessions", json={"level": "lv_default"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    sid = r.json()["id"]
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    transition(store(), sid, DECIDING, expect=FACE_PENDING)
    # Second device attempting the same step loses the CAS cleanly.
    with pytest.raises(BadTransition):
        transition(store(), sid, DECIDING, expect=FACE_PENDING)
    assert client.post("/j/face", json={"token": token}).status_code == 409


def test_confident_classification_corrects_doc_type(key, monkeypatch):
    """G1.4: a multi-doc level shouldn't need a WrongDocument round-trip when
    the classifier is confident — extract silently corrects doc_type."""
    store().put("levels", "lv_multi", {
        "id": "lv_multi", "customer_id": "cus_test",
        "documents": ["bd_nid_smart", "passport"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_multi", "reference": "multi-1"}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    store().update_session(sid, lambda d: {**d, "live": True})
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")

    from app import classify as classify_mod

    monkeypatch.setattr(
        classify_mod, "classify",
        lambda image: {"doc_type": "passport", "country": "generic", "side": "front", "orientation": "upright", "confidence": 0.95},
    )
    r = client.post("/j/extract", json={"token": token})
    assert r.json()["status"] == "face_pending"
    assert store().get("sessions", sid)["doc_type"] == "passport"


def test_low_confidence_classification_keeps_the_manual_choice(key, monkeypatch):
    """The manual picker's choice stays authoritative until the classifier
    clears the confidence bar."""
    store().put("levels", "lv_multi2", {
        "id": "lv_multi2", "customer_id": "cus_test",
        "documents": ["bd_nid_smart", "passport"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_multi2", "reference": "multi-2"}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    store().update_session(sid, lambda d: {**d, "live": True})
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")

    from app import classify as classify_mod

    monkeypatch.setattr(
        classify_mod, "classify",
        lambda image: {"doc_type": "passport", "country": "generic", "side": "front", "orientation": "upright", "confidence": 0.4},
    )
    r = client.post("/j/extract", json={"token": token})
    assert r.json()["status"] == "face_pending"
    assert store().get("sessions", sid)["doc_type"] == "bd_nid_smart"


def test_classifier_outage_never_blocks_extract(key, monkeypatch):
    """The auto-correct is a nicety: a raising classifier (Gemini outage) must
    fail open and extract with the applicant's own choice."""
    store().put("levels", "lv_multi3", {
        "id": "lv_multi3", "customer_id": "cus_test",
        "documents": ["bd_nid_smart", "passport"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_multi3", "reference": "multi-3"}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    store().update_session(sid, lambda d: {**d, "live": True})
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")

    from app import classify as classify_mod

    def explode(image):
        raise RuntimeError("gemini outage")

    monkeypatch.setattr(classify_mod, "classify", explode)
    r = client.post("/j/extract", json={"token": token})
    assert r.status_code == 200 and r.json()["status"] == "face_pending"
    assert store().get("sessions", sid)["doc_type"] == "bd_nid_smart"


def test_webhook_signature_roundtrip():
    body = b'{"id":"ev_x","type":"test.ping"}'
    header = sign("whsec_test", 1_755_000_000, body)
    import time
    good = sign("whsec_test", int(time.time()), body)
    assert verify("whsec_test", good, body)
    assert not verify("whsec_test", good, body + b" ")   # tampered body
    assert not verify("whsec_test", header, body)         # stale timestamp


def test_live_flow_requires_and_verifies_turn_challenge(key):
    r = client.post("/v1/sessions", json={"level": "lv_default", "reference": "live-1"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    sid = r.json()["id"]
    # Test keys mint sandbox sessions; flip to live to exercise the real path
    # (stub face client answers the challenge affirmatively in local mode).
    store().update_session(sid, lambda d: {**d, "live": True})
    client.post("/j/consent", json={"token": token})
    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})

    first = client.post("/j/face", json={"token": token}).json()
    assert first["status"] == "challenge"
    assert first["prompt"] in ("turn_left", "turn_right")

    second = client.post("/j/face", json={"token": token, "frame_count": 20}).json()
    assert second["status"] == "approved"


def test_bootstrap_describes_the_level_documents_from_the_registry(key):
    """G11.5: the picker renders what the bootstrap says, so a level offering
    a wave-1 document must arrive with its registry name, class and sides —
    not an id the client has to know. `documents` stays the id list the SDK
    contract reads; `document_options` is additive."""
    from app import registry

    store().put("levels", "lv_docs", {
        "id": "lv_docs", "customer_id": "cus_test",
        "documents": ["ph_philid", "id_ktp", "passport"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_docs", "reference": "docs-1"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    boot = client.get(f"/j/session?token={token}").json()
    assert boot["documents"] == ["ph_philid", "id_ktp", "passport"]
    assert [o["id"] for o in boot["document_options"]] == boot["documents"]
    philid = boot["document_options"][0]
    assert philid == {"id": "ph_philid", "name": registry.get("ph_philid")["name"], "country": "PH",
                      "class": "national_id", "sides": ["front", "back"]}
    assert boot["document_options"][2]["sides"] == ["front"]  # a passport is the photo page only
    assert set(philid) == {"id", "name", "country", "class", "sides"}  # hints never reach the browser


def test_bootstrap_quality_policy_comes_from_level(key):
    """The native SDKs' capture gate (G8.2) reads its thresholds here — level
    config, not a constant baked into an app build."""
    r = client.post("/v1/sessions", json={"level": "lv_default"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    assert client.get(f"/j/session?token={token}").json()["quality"] == {"blur_min": 180.0, "glare_max": 0.08}

    level = store().get("levels", "lv_default")
    store().put("levels", "lv_default", {**level, "thresholds": {"capture_blur_min": 900.0}})
    try:
        q = client.get(f"/j/session?token={token}").json()["quality"]
        assert q == {"blur_min": 900.0, "glare_max": 0.08}
    finally:
        store().put("levels", "lv_default", level)
