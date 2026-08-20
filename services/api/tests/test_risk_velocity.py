"""G3.3: velocity + reuse counts, and the snapshot a decided session carries.

The counts themselves are exercised against seeded rows with known answers; the
journey test proves a real decision freezes them onto the session."""

import os
import time

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.risk import velocity

client = TestClient(app)

PHONE = {"user_agent": "Chrome/124.0", "platform": "Linux armv8l", "screen_w": 412,
         "screen_h": 915, "pixel_ratio": 2.625, "cores": 8, "touch_points": 5, "timezone": "Asia/Dhaka"}
LAPTOP = {**PHONE, "platform": "MacIntel", "screen_w": 1512, "touch_points": 0}


def _seed(sid: str, *, customer="cus_v", hours_ago=0.0, signals=None, id_key=None, live=False) -> dict:
    doc = {
        "id": sid, "customer_id": customer, "live": live, "level": "lv_v",
        "reference": sid, "redirect_url": "", "locale": "en", "status": "approved",
        "erased": False, "attempts": {},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S.000001Z", time.gmtime(time.time() - hours_ago * 3600)),
        "expires_at_epoch": time.time() + 86400,
    }
    if signals is not None:
        doc["signals"] = signals
    if id_key:
        doc["id_number_key"] = id_key
    store().put("sessions", sid, doc)
    return doc


def test_device_hash_buckets_by_hardware_not_by_moment():
    a = velocity.device_hash(PHONE)
    assert a and a == velocity.device_hash({**PHONE, "language": "en-US"})  # language is not in the bucket
    assert a != velocity.device_hash(LAPTOP)
    # No hints at all must not collapse every silent client into one bucket.
    assert velocity.device_hash({}) == ""
    assert velocity.device_hash({"user_agent": "", "cores": 0}) == ""


def test_counts_have_the_expected_answers():
    """Seeded rows with counts worked out by hand: three sessions on the phone
    (two inside the window), one on a laptop, one on the phone but 30 h old, one
    belonging to a different customer, and one sandbox row."""
    for k in list(store()._data.get("sessions", {})):
        del store()._data["sessions"][k]
    phone = {**PHONE, "device_hash": velocity.device_hash(PHONE), "network": {"ip_hash": "aaaa"}}
    other_ip = {**phone, "network": {"ip_hash": "bbbb"}}
    laptop = {**LAPTOP, "device_hash": velocity.device_hash(LAPTOP), "network": {"ip_hash": "aaaa"}}

    _seed("vs_self", signals=phone, id_key="ID-1")
    _seed("vs_p1", hours_ago=1, signals=phone, id_key="ID-1")
    _seed("vs_p2", hours_ago=5, signals=other_ip)          # same device, different address
    _seed("vs_p_old", hours_ago=30, signals=phone)         # same device+address, outside the window
    _seed("vs_l1", hours_ago=2, signals=laptop)            # different device, same address
    _seed("vs_other_cust", hours_ago=1, customer="cus_z", signals=phone)
    _seed("vs_live", hours_ago=1, signals=phone, live=True)

    counts = store().velocity_counts(
        "cus_v", live=False, exclude_session="vs_self", since_h=24,
        device_hash=phone["device_hash"], ip_hash="aaaa", id_number_key="ID-1",
    )
    assert counts == {"device": 2, "ip": 2, "id_number": 1}
    # The old row is outside the window for the rate counts but still counts as
    # an ID repeat, which is deliberately unwindowed.
    counts = store().velocity_counts(
        "cus_v", live=False, exclude_session="vs_self", since_h=24,
        device_hash="", ip_hash="", id_number_key="ID-1",
    )
    assert counts == {"device": 0, "ip": 0, "id_number": 1}


def test_empty_keys_never_match_each_other():
    """Sessions with no device hints all carry an empty hash; counting those as
    'the same device' would flag every one of them."""
    for k in list(store()._data.get("sessions", {})):
        del store()._data["sessions"][k]
    _seed("vs_blank1", hours_ago=1, signals={"device_hash": "", "network": {}})
    _seed("vs_blank2", hours_ago=1, signals={"device_hash": "", "network": {}})
    assert store().velocity_counts(
        "cus_v", live=False, exclude_session="vs_blank1", since_h=24,
        device_hash="", ip_hash="", id_number_key="",
    ) == {"device": 0, "ip": 0, "id_number": 0}


def test_features_survive_a_store_that_cannot_answer(monkeypatch):
    """The counts are optional; the attempt and reuse flags are not."""
    monkeypatch.setattr(type(store()), "velocity_counts", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    out = velocity.features({"id": "vs_x", "customer_id": "cus_v", "attempts": {"extract": 2, "face_challenge": 1}}, face_reuse=True)
    assert out == {"attempts_total": 3, "face_reuse": True, "returning": False}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_vel", {"name": "Vel"})
    store().put("levels", "lv_vel", {
        "id": "lv_vel", "customer_id": "cus_vel",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_vel", live=False)


def _journey(key: str, reference: str, signals: dict, *, live: bool = True) -> str:
    """A full journey. Live by default, because velocity is a live-traffic
    feature: sandbox sessions deliberately carry no cross-session counts (their
    fixtures share one ID number and one runner address, so counting them would
    measure our own test loop). Flipping the flag after creation is the same
    trick test_tamper_gate uses to exercise the live path hermetically."""
    r = client.post("/v1/sessions", json={"level": "lv_vel", "reference": reference}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    if live:
        store().update_session(sid, lambda d: {**d, "live": True})
    client.post("/j/consent", json={"token": token, "signals": signals}, headers={"X-Forwarded-For": "103.108.140.7"})
    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    # Live first-time faces get one active challenge before they are scored.
    if client.post("/j/face", json={"token": token}).json().get("status") == "challenge":
        client.post("/j/face", json={"token": token, "frame_count": 20})
    return sid


def _snapshot(sid: str) -> dict:
    """The frozen feature vector inside the session's risk record (the record
    also carries G3.4's score, flags and category)."""
    return store().get("sessions", sid)["risk_features"]["features"]


def test_a_decided_session_carries_the_feature_snapshot(key):
    first = _journey(key, "vel-1", PHONE)
    snapshot = _snapshot(first)
    assert set(snapshot) == {
        "attempts_total", "face_reuse", "returning",
        "sessions_same_device_24h", "sessions_same_ip_24h", "id_number_repeat",
    }
    assert snapshot["sessions_same_device_24h"] == 0  # nothing before it

    # Same device and address again: the second session sees the first.
    later = _snapshot(_journey(key, "vel-2", PHONE))
    assert later["sessions_same_device_24h"] == 1
    assert later["sessions_same_ip_24h"] == 1
    # Same stub extraction both times, so the ID number repeats too.
    assert later["id_number_repeat"] == 1
    # The first session's snapshot is frozen — it must not drift as traffic arrives.
    assert _snapshot(first)["sessions_same_device_24h"] == 0

    # A different device on the same address moves only the address count.
    third = _snapshot(_journey(key, "vel-3", LAPTOP))
    assert third["sessions_same_device_24h"] == 0 and third["sessions_same_ip_24h"] == 2


def test_sandbox_sessions_carry_no_velocity_counts(key):
    """Regression (#149): every sandbox fixture extracts the same stub ID
    number and integration tests run from one address, so counting sandbox
    traffic as velocity flagged our own test loop as an identity farm. Since
    the ID-number repeat is unwindowed, it never decayed — the e2e gate's
    approve journey drifted to review and stayed there."""
    first = _journey(key, "sandbox-vel-1", PHONE, live=False)
    fifth = None
    for i in range(2, 6):
        fifth = _journey(key, f"sandbox-vel-{i}", PHONE, live=False)

    assert set(_snapshot(first)) == {"attempts_total", "face_reuse", "returning"}
    risk = store().get("sessions", fifth)["risk_features"]
    assert risk["risk_flags"] == []           # not "id_number_reused" on every repeat
    assert risk["risk_score"] == 0.0
    # The point of the whole thing: the fifth sandbox run still approves.
    assert store().get("sessions", fifth)["status"] == "approved"
    # Per-session signals still score in the sandbox, so risk stays exercisable.
    assert "attempts_total" in _snapshot(fifth)
