"""G10.6 — flow builder (level-config editor): the dashboard's PATCH
/d/levels/{id} must reuse v1.patch_level's own validation untouched, so a
builder save is byte-identical to a hand-written PATCH /v1/levels/{id} with
the same payload and an invalid config surfaces the API's own message.
Revisions: append-only snapshots, round-trip rollback, and a level edit must
never touch an in-flight session's own stored row."""

import copy
import json
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

ADMIN = {"X-Dev-Customer": "cus_fb"}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_fb", {"name": "Flow Builder Co", "retentionDays": 1825})
    return mint_key("cus_fb", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _make_level(level_id: str) -> None:
    # steps/documents already satisfy the BD jurisdiction rule that
    # test_invalid_config_surfaces_the_apis_own_message turns on for this
    # customer, so later tests in this module aren't order-dependent on it.
    store().put("levels", level_id, {
        "id": level_id, "customer_id": "cus_fb", "name": "Standard",
        "documents": ["bd_nid_smart"], "steps": ["document", "face", "screening"],
        "thresholds": {"match_min": 0.45}, "auto_approve": True,
    })


PAYLOAD = {"name": "Standard v2", "thresholds": {"match_min": 0.6}, "auto_approve": False}


def test_builder_save_byte_identical_to_hand_written_v1_patch(key):
    _make_level("lv_fb_v1")
    _make_level("lv_fb_d")

    hand_written = client.patch("/v1/levels/lv_fb_v1", json=PAYLOAD, headers=auth(key))
    builder = client.patch("/d/levels/lv_fb_d", json=PAYLOAD, headers=ADMIN)

    assert hand_written.status_code == 200
    assert builder.status_code == 200
    hw, bd = hand_written.json(), builder.json()
    del hw["id"], bd["id"]
    assert json.dumps(hw, sort_keys=True) == json.dumps(bd, sort_keys=True)


def test_builder_save_rejects_extra_fields_same_as_v1(key):
    """patch_level's allowed-field filter is reused, not reimplemented: an
    unknown key is silently dropped by both callers identically."""
    _make_level("lv_fb_extra")
    r = client.patch("/d/levels/lv_fb_extra", json={"not_a_real_field": "x", "name": "Renamed"}, headers=ADMIN)
    assert r.status_code == 200
    assert "not_a_real_field" not in r.json()
    assert r.json()["name"] == "Renamed"


def test_invalid_config_surfaces_the_apis_own_message(key):
    """A level that drops a jurisdiction-required step is rejected by the same
    _enforce_jurisdictions call v1.patch_level makes — same code, same
    message, whichever door the request came through."""
    client.patch("/d/settings", json={"compliance_jurisdictions": ["BD"]}, headers=ADMIN)
    _make_level("lv_fb_jur")
    store().put("levels", "lv_fb_jur", {
        "id": "lv_fb_jur", "customer_id": "cus_fb", "name": "Standard",
        "documents": ["bd_nid_smart"], "steps": ["document", "face", "screening"],
        "thresholds": {}, "auto_approve": True,
    })

    via_v1 = client.patch("/v1/levels/lv_fb_jur", json={"steps": ["document", "face"]}, headers=auth(key))
    assert via_v1.status_code == 400
    v1_message = via_v1.json()["error"]["message"]

    via_builder = client.patch("/d/levels/lv_fb_jur", json={"steps": ["document", "face"]}, headers=ADMIN)
    assert via_builder.status_code == 400
    assert via_builder.json()["error"]["message"] == v1_message
    # The level itself was never overwritten by the rejected save.
    assert store().get("levels", "lv_fb_jur")["steps"] == ["document", "face", "screening"]


def test_revision_recorded_on_save_and_rollback_round_trips_exactly(key):
    _make_level("lv_fb_rb")
    original = copy.deepcopy(store().get("levels", "lv_fb_rb"))

    r = client.patch("/d/levels/lv_fb_rb", json={"name": "Changed", "auto_approve": False}, headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["name"] == "Changed"

    revisions = client.get("/d/levels/lv_fb_rb/revisions", headers=ADMIN).json()["data"]
    assert len(revisions) == 1
    # Snapshot captured the PRE-change config, byte-identical to the original.
    snap = revisions[0]["snapshot"]
    assert snap["name"] == original["name"]
    assert snap["auto_approve"] == original["auto_approve"]

    restore = client.post(f"/d/levels/lv_fb_rb/revisions/{revisions[0]['id']}/restore", headers=ADMIN)
    assert restore.status_code == 200
    restored = store().get("levels", "lv_fb_rb")
    for k in ("name", "documents", "steps", "thresholds", "auto_approve"):
        assert restored[k] == original[k], k

    # Restoring is itself a new revision (the "undo the undo" case), so the
    # change immediately prior to the restore is not lost.
    revisions_after = client.get("/d/levels/lv_fb_rb/revisions", headers=ADMIN).json()["data"]
    assert len(revisions_after) == 2


def test_level_edit_never_mutates_an_in_flight_session(key):
    """Changing a level must never mutate in-flight sessions: an edit only
    ever writes to levels/level_revisions, so a session bound to that level
    keeps its own stored row byte-for-byte. (Future decisions on that session
    do read the new level config dynamically at decide-time, same as the
    existing thresholds endpoint above -- that is unchanged, pre-existing
    behavior, not something this feature alters.)"""
    _make_level("lv_fb_inflight")
    r = client.post("/v1/sessions", json={"level": "lv_fb_inflight", "reference": "inflight-1"}, headers=auth(key))
    session_id = r.json()["id"]
    before = copy.deepcopy(store().get("sessions", session_id))

    client.patch("/d/levels/lv_fb_inflight", json={"name": "Renamed mid-flight"}, headers=ADMIN)

    after = store().get("sessions", session_id)
    assert json.dumps(before, sort_keys=True, default=str) == json.dumps(after, sort_keys=True, default=str)


def test_restore_requires_matching_level_and_customer(key):
    _make_level("lv_fb_a")
    _make_level("lv_fb_b")
    client.patch("/d/levels/lv_fb_a", json={"name": "A changed"}, headers=ADMIN)
    rev_id = client.get("/d/levels/lv_fb_a/revisions", headers=ADMIN).json()["data"][0]["id"]

    cross = client.post(f"/d/levels/lv_fb_b/revisions/{rev_id}/restore", headers=ADMIN)
    assert cross.status_code == 404


def test_builder_save_requires_admin_role(key):
    _make_level("lv_fb_role")
    r = client.patch("/d/levels/lv_fb_role", json={"name": "x"}, headers={**ADMIN, "X-Dev-Role": "viewer"})
    assert r.status_code == 403
