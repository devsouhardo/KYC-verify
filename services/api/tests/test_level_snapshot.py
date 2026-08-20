"""G10.8: a session decides against the level config as of its own creation,
not whatever the level says at decide-time — so an operator editing a level's
thresholds mid-flight cannot change the rules an in-flight applicant is
judged by (the gap #83 left open)."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body" * 4


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_snap", {"name": "Snapshot"})
    store().put("levels", "lv_snap", {
        "id": "lv_snap", "customer_id": "cus_snap", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_snap", live=False)


def auth(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


def _at_face_pending(k: str, reference: str) -> str:
    r = client.post("/v1/sessions", json={"level": "lv_snap", "reference": reference}, headers=auth(k))
    sid = r.json()["id"]
    up = client.post(f"/v1/sessions/{sid}/documents", files={"front": ("f.jpg", JPEG, "image/jpeg")}, headers=auth(k))
    assert up.json()["status"] == "face_pending", up.text
    return sid


def _decide(k: str, sid: str) -> dict:
    frames = [("frames", (f"selfie-{i}.jpg", JPEG, "image/jpeg")) for i in range(8)]
    return client.post(f"/v1/sessions/{sid}/liveness", files=frames, headers=auth(k)).json()


def test_decision_uses_the_snapshot_not_a_later_level_edit(key):
    """The sandbox "review" fixture scores match=0.35, which the default
    match_min=0.45 (empty thresholds at session creation) puts below the bar
    -> review. Lowering match_min to 0.30 on the live level AFTER creation
    would make 0.35 pass if the pipeline read the live level at decide-time —
    it must not: the session was created against the original config."""
    sid = _at_face_pending(key, "live-review-1")
    level = store().get("levels", "lv_snap")
    store().put("levels", "lv_snap", {**level, "thresholds": {"match_min": 0.30}})
    try:
        out = _decide(key, sid)
        assert out["status"] == "review", out
        assert "face_match_borderline" in out["decision"]["reasons"]
    finally:
        store().put("levels", "lv_snap", level)


def test_session_without_a_snapshot_falls_back_to_the_live_level(key):
    """Sessions created before this shipped have no level_snapshot column
    value; they must keep deciding against the live level rather than 500 or
    silently misjudge, so a deploy never strands one mid-flight."""
    sid = _at_face_pending(key, "live-review-2")
    store().update_session(sid, lambda d: {k: v for k, v in d.items() if k != "level_snapshot"})
    assert "level_snapshot" not in store().get("sessions", sid)

    level = store().get("levels", "lv_snap")
    store().put("levels", "lv_snap", {**level, "thresholds": {"match_min": 0.30}})
    try:
        out = _decide(key, sid)
        assert out["status"] == "approved", out
    finally:
        store().put("levels", "lv_snap", level)


def test_a_level_edit_still_applies_immediately_to_a_session_created_after_it(key):
    """This issue does not change that a level edit is live for new sessions —
    only in-flight ones must be insulated from it."""
    level = store().get("levels", "lv_snap")
    store().put("levels", "lv_snap", {**level, "thresholds": {"match_min": 0.30}})
    try:
        sid = _at_face_pending(key, "live-review-3")
        assert store().get("sessions", sid)["level_snapshot"]["thresholds"]["match_min"] == 0.30
        out = _decide(key, sid)
        assert out["status"] == "approved", out
    finally:
        store().put("levels", "lv_snap", level)
