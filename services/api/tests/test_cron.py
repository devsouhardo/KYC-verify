"""Cron sweeps run through the store's sweep_sessions query (the prod path),
not a memory-only scan: expiry respects the status machine and fires webhooks."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_cron", {"name": "Cron Co", "retentionDays": 90})
    store().put("levels", "lv_cron", {
        "id": "lv_cron", "customer_id": "cus_cron", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    store().put("webhookConfig", "cus_cron", {"url": "https://cron.example/h", "secret": "whsec_c"})
    return mint_key("cus_cron", live=False)


def _session(key: str, reference: str) -> str:
    r = client.post("/v1/sessions", json={"level": "lv_cron", "reference": reference},
                    headers={"Authorization": f"Bearer {key}"})
    return r.json()["id"]


def test_expire_sweep_expires_stale_but_not_review(key):
    stale = _session(key, "cron-stale")
    reviewing = _session(key, "cron-review")
    store().update_session(stale, lambda d: {**d, "expires_at_epoch": 0})
    store().update_session(reviewing, lambda d: {**d, "status": "review", "expires_at_epoch": 0})

    out = client.post("/internal/cron/expire").json()

    assert out["expired"] >= 1
    assert store().get("sessions", stale)["status"] == "expired"
    assert store().get("sessions", reviewing)["status"] == "review"
    outbox = store()._data.get("outbox", {})
    assert any("verification.expired" in o["body"] and stale in o["body"] for o in outbox.values())


def test_purge_sandbox_erases_expired_test_sessions(key):
    sid = _session(key, "cron-purge")
    store().update_session(sid, lambda d: {**d, "status": "approved", "expires_at_epoch": 0})

    client.post("/internal/cron/purge-sandbox")

    doc = store().get("sessions", sid)
    assert doc["erased"] is True
    # Erased sessions drop out of the sweep — a second run must not re-purge.
    assert client.post("/internal/cron/purge-sandbox").json()["purged"] == 0


def test_an_oversized_download_is_refused_before_it_lands(monkeypatch):
    """The api container runs on 512Mi. An uncapped read of a hostile or broken
    response has no upper bound at all, so the cap is enforced as the bytes
    arrive rather than after the container has swallowed them."""
    import httpx

    from app.routers import internal

    class _Streamed:
        status_code = 200

        def raise_for_status(self):
            return None

        def iter_bytes(self):
            for _ in range(10):
                yield b"x" * 1024

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: _Streamed())

    assert len(internal._fetch("https://example.test/list.xml", 5, 10 * 1024)) == 10 * 1024
    with pytest.raises(ValueError, match="refusing a response over"):
        internal._fetch("https://example.test/list.xml", 5, 4 * 1024)
