"""G3.1: device hints POSTed with the consent step land on session.signals.

The payload is applicant-controlled, so the interesting cases are the ones
where the browser sends nothing (must not change the flow) and where it sends
something it shouldn't (must not end up in the session)."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

SIGNALS = {
    "user_agent": "Mozilla/5.0 (Linux; Android 13; SM-A536E) Chrome/124.0",
    "platform": "Linux armv8l",
    "language": "bn-BD",
    "timezone": "Asia/Dhaka",
    "timezone_offset": 360,
    "screen_w": 412,
    "screen_h": 915,
    "pixel_ratio": 2.625,
    "webdriver": False,
    "touch_points": 5,
    "cores": 8,
}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_sig", {"name": "Signals"})
    store().put("levels", "lv_sig", {
        "id": "lv_sig", "customer_id": "cus_sig",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_sig", live=False)


def _session(key: str, reference: str) -> tuple[str, str]:
    r = client.post("/v1/sessions", json={"level": "lv_sig", "reference": reference}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]


def _hints(sid: str) -> dict:
    """Just the browser's device hints — the server also attaches a device
    bucket (G3.3) and network facts (G3.2) under the same key."""
    stored = store().get("sessions", sid).get("signals", {})
    return {k: v for k, v in stored.items() if k in SIGNALS}


def test_signals_are_stored_on_the_session(key):
    sid, token = _session(key, "sig-1")
    assert client.post("/j/consent", json={"token": token, "signals": SIGNALS}).json()["status"] == "doc_captured"
    assert _hints(sid) == SIGNALS


def test_consent_without_signals_is_unaffected(key):
    """The payload is optional: an older SDK, a blocked collector, or a browser
    that answers nothing must still get through consent and finish verifying."""
    sid, token = _session(key, "sig-2")
    assert client.post("/j/consent", json={"token": token}).json()["status"] == "doc_captured"
    assert _hints(sid) == {}  # no hints sent, none invented

    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert client.post("/j/face", json={"token": token}).json()["status"] == "approved"


def test_unknown_and_out_of_range_values_never_reach_the_session(key):
    """Applicant-controlled input: extra keys are dropped rather than stored,
    and an absurd number is refused instead of being written to the row."""
    sid, token = _session(key, "sig-3")
    r = client.post("/j/consent", json={"token": token, "signals": {**SIGNALS, "canvas_hash": "deadbeef"}})
    assert r.status_code == 200
    assert _hints(sid) == SIGNALS
    assert "canvas_hash" not in store().get("sessions", sid)["signals"]

    _, token2 = _session(key, "sig-4")
    r = client.post("/j/consent", json={"token": token2, "signals": {**SIGNALS, "cores": 10**9}})
    assert r.status_code == 422
