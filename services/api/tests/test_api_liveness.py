"""G4.2: POST /v1/sessions/{id}/liveness — server-side face check for
integrations with no hosted journey. Passive only, by construction."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.config import settings
from app.db import store
from app.main import app
from app.pipeline import MAX_SELFIE_FRAMES
from app.storage import objects

client = TestClient(app)

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body" * 4


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_live", {"name": "Direct"})
    store().put("levels", "lv_live", {
        "id": "lv_live", "customer_id": "cus_live", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_live", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _at_face_pending(key: str, reference: str) -> str:
    """A session driven to the face step entirely through /v1 — no journey."""
    r = client.post("/v1/sessions", json={"level": "lv_live", "reference": reference}, headers=auth(key))
    sid = r.json()["id"]
    up = client.post(f"/v1/sessions/{sid}/documents", files={"front": ("f.jpg", JPEG, "image/jpeg")}, headers=auth(key))
    assert up.json()["status"] == "face_pending", up.text
    return sid


def _frames(n: int, body: bytes = JPEG) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("frames", (f"selfie-{i}.jpg", body, "image/jpeg")) for i in range(n)]


def _submit(key: str, sid: str, n: int = 8, body: bytes = JPEG):
    return client.post(f"/v1/sessions/{sid}/liveness", files=_frames(n, body), headers=auth(key))


def test_api_only_session_reaches_a_decision(key):
    """Create, upload, liveness — a full verification without the journey."""
    sid = _at_face_pending(key, "live-approve-1")
    r = _submit(key, sid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert r.json()["decision"]["outcome"] == "approved"
    assert r.json()["decision"]["decided_by"] == "auto"
    # Frames landed on the journey's object paths, and the result carries the
    # same face block the browser path produces.
    assert objects().exists(settings().uploads_bucket, f"{sid}/selfie-000.jpg")
    result = client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).json()
    assert result["face"]["liveness"] and result["face"]["match"]
    assert result["risk"]["risk_score"] is not None


def test_declining_and_review_fixtures_run_the_same_table(key):
    sid = _at_face_pending(key, "live-decline-1")
    assert _submit(key, sid).json()["decision"]["outcome"] == "declined"
    sid = _at_face_pending(key, "live-review-1")
    out = _submit(key, sid).json()
    assert out["status"] == "review" and out["decision"]["reasons"]


def test_no_active_challenge_on_the_api_door(key):
    """The journey answers a borderline liveness score with a turn prompt. The
    API cannot show one, so the same score must reach a human instead."""
    sid = _at_face_pending(key, "live-challenge-1")
    out = _submit(key, sid).json()
    assert out["status"] == "review"
    assert "liveness_borderline" in out["decision"]["reasons"]
    assert "prompt" not in out
    assert store().get("sessions", sid).get("face_challenge") is None


def test_frame_count_is_capped(key):
    sid = _at_face_pending(key, "live-cap-1")
    r = _submit(key, sid, n=MAX_SELFIE_FRAMES + 1)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    # Nothing written, session untouched — still ready for a real burst.
    assert not objects().exists(settings().uploads_bucket, f"{sid}/selfie-000.jpg")
    assert store().get("sessions", sid)["status"] == "face_pending"
    assert _submit(key, sid, n=MAX_SELFIE_FRAMES).status_code == 200


def test_frames_must_be_jpeg(key):
    sid = _at_face_pending(key, "live-badbytes-1")
    r = _submit(key, sid, body=b"GIF89a not a jpeg")
    assert r.status_code == 400
    assert store().get("sessions", sid)["status"] == "face_pending"


def test_oversized_frame_is_413(key, monkeypatch):
    from app.routers import v1

    monkeypatch.setattr(v1, "FRAME_MAX_BYTES", 1024)
    sid = _at_face_pending(key, "live-big-1")
    assert _submit(key, sid, n=2, body=b"\xff\xd8\xff\xe0" + b"x" * 2048).status_code == 413


def test_liveness_only_from_the_face_step(key):
    r = client.post("/v1/sessions", json={"level": "lv_live", "reference": "live-early"}, headers=auth(key))
    sid = r.json()["id"]
    early = _submit(key, sid)  # still `created`: no document yet
    assert early.status_code == 409 and early.json()["error"]["code"] == "bad_state"
    sid = _at_face_pending(key, "live-twice")
    assert _submit(key, sid).status_code == 200
    assert _submit(key, sid).status_code == 409  # decided; evidence is sealed


def test_liveness_needs_the_sessions_scope_and_the_right_tenant(key):
    sid = _at_face_pending(key, "live-scope")
    assert _submit(mint_key("cus_live", live=False, scopes=["files"]), sid).status_code == 403
    store().put("customers", "cus_live_other", {"name": "Other"})
    assert _submit(mint_key("cus_live_other", live=False), sid).status_code == 404
    assert _submit(mint_key("cus_live", live=True), sid).status_code == 403


def test_journey_face_still_challenges(key):
    """The refactor must not have flattened the browser path: same fixture,
    hosted journey, still gets a prompt rather than a decision."""
    r = client.post("/v1/sessions", json={"level": "lv_live", "reference": "live-challenge-2"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    first = client.post("/j/face", json={"token": token}).json()
    assert first["status"] == "challenge" and first["prompt"] in ("turn_left", "turn_right")
