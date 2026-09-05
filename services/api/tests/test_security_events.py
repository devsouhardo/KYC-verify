"""The security event log (G12.4b, threat model A-4): one structured line per
kind, printed the way the `security_events` logs-based metric counts them.
Each test names the line its kind must produce; a kind that stops printing
fails here and would otherwise silently vanish from the alert."""

import json
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)
D = {"X-Dev-Customer": "cus_sec"}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_sec", {"name": "Sec"})
    store().put("levels", "lv_sec", {
        "id": "lv_sec", "customer_id": "cus_sec", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_sec", live=False)


def security_lines(capsys) -> list[dict]:
    return [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith('{"event": "security"')]


def test_api_key_auth_failures_say_why(key, capsys):
    assert client.get("/v1/sessions").status_code == 401
    assert client.get("/v1/sessions", headers={"Authorization": "Bearer vk_test_nobody0000000000000"}).status_code == 401
    assert client.get("/v1/sessions", headers={"Authorization": f"Bearer {key[:-2]}xx"}).status_code == 401
    kinds = security_lines(capsys)
    assert [(l["kind"], l["reason"]) for l in kinds] == [
        ("api_key_auth_failed", "missing"), ("api_key_auth_failed", "unknown"), ("api_key_auth_failed", "mismatch"),
    ]
    assert kinds[2]["prefix"] == key[:16]
    assert key not in capsys.readouterr().out  # the raw key is never logged


def test_revoked_key_failure_names_the_prefix(key, capsys):
    raw = mint_key("cus_sec", live=False)
    client.post(f"/d/keys/{raw[:16]}/revoke", headers=D)
    assert client.get("/v1/sessions", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
    lines = security_lines(capsys)
    assert {"event": "security", "kind": "key_revoked", "customer_id": "cus_sec", "prefix": raw[:16]} in lines
    assert lines[-1] == {"event": "security", "kind": "api_key_auth_failed", "reason": "revoked", "prefix": raw[:16]}


def test_key_creation_is_an_event(capsys):
    r = client.post("/d/keys", json={"scopes": ["sessions"], "live": False}, headers=D)
    assert r.status_code == 201
    line = security_lines(capsys)[-1]
    assert line == {"event": "security", "kind": "key_created", "customer_id": "cus_sec", "prefix": r.json()["prefix"], "live": False, "scopes": ["sessions"]}
    assert r.json()["key"] not in json.dumps(line)


def test_webhook_config_change_names_the_host_not_the_secret(key, capsys):
    r = client.patch("/v1/webhook", json={"url": "https://93.184.216.34/hooks"}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 200, r.text
    line = security_lines(capsys)[-1]
    assert line == {"event": "security", "kind": "webhook_config_changed", "customer_id": "cus_sec", "live": False, "host": "93.184.216.34"}


def test_threshold_changes_from_both_doors(key, capsys):
    client.post("/d/levels/lv_sec/thresholds", json={"thresholds": {"match_min": 0.9}}, headers=D)
    client.patch("/v1/levels/lv_sec", json={"thresholds": {"match_min": 0.8}}, headers={"Authorization": f"Bearer {key}"})
    client.patch("/v1/levels/lv_sec", json={"name": "renamed"}, headers={"Authorization": f"Bearer {key}"})
    lines = [l for l in security_lines(capsys) if l["kind"] == "thresholds_changed"]
    assert lines == [
        {"event": "security", "kind": "thresholds_changed", "customer_id": "cus_sec", "level_id": "lv_sec", "keys": ["match_min"]},
        {"event": "security", "kind": "thresholds_changed", "customer_id": "cus_sec", "level_id": "lv_sec", "keys": ["match_min"]},
    ]  # a rename is not a threshold change


def test_revoked_dashboard_token_is_an_event(capsys):
    """Local mode has no ID tokens, so the one cloud reason reachable
    hermetically is `revoked`, through _reject_revoked with a primed cache.
    invalid_token and no_customer_claim sit on the google-verify path."""
    import time

    from fastapi import HTTPException

    from app.routers import dashboard

    dashboard._valid_since_cache["u_sec"] = (2000, time.monotonic())
    with pytest.raises(HTTPException):
        dashboard._reject_revoked({"sub": "u_sec", "auth_time": 1999})
    assert security_lines(capsys)[-1] == {"event": "security", "kind": "dashboard_auth_failed", "reason": "revoked", "uid": "u_sec"}


def test_erasure_is_an_event(key, capsys):
    r = client.post("/v1/sessions", json={"level": "lv_sec", "reference": "erase-me"}, headers={"Authorization": f"Bearer {key}"})
    sid = r.json()["id"]
    assert client.delete(f"/v1/sessions/{sid}/data", headers={"Authorization": f"Bearer {key}"}).status_code == 202
    line = [l for l in security_lines(capsys) if l["kind"] == "erasure"][-1]
    assert line["session_id"] == sid and line["actor"] == "api_key"
