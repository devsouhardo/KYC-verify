"""Cron sweeps run through the store's sweep_sessions query (the prod path),
not a memory-only scan: expiry respects the status machine and fires webhooks.
Plus the two things about /internal/cron nothing else checks: that the OIDC door
holds when local mode is off, and that every route here has a Scheduler job."""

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


def test_cloud_rejects_a_caller_that_is_not_the_scheduler(monkeypatch):
    """Off-local, the OIDC check is the only thing between the internet and
    these sweeps: the api service is allUsers-invokable with INGRESS_TRAFFIC_ALL
    (main.tf) and Hosting rewrites /api/** at it, so /api/internal/cron/retention
    is a public URL. Every other test in the suite runs local, where
    _require_scheduler returns on its first line — deleting all seven guards
    left the whole suite green.

    Driven off internal.router.routes, not app.routes: include_router does not
    flatten into app.routes on this FastAPI, so an app.routes-based loop would
    assert over an empty set and pass with the door wide open.
    """
    from app.config import settings
    from app.routers import internal

    monkeypatch.setattr(settings(), "local", False)
    # The wrong-caller path, not the malformed-token path: a token that verifies
    # and carries someone else's email is the attack the email check exists for.
    monkeypatch.setattr(
        "google.oauth2.id_token.verify_oauth2_token",
        lambda *a, **k: {"email": "attacker@example.com"},
    )
    paths = sorted({r.path for r in internal.router.routes})
    assert paths, "no /internal/cron routes found — the loop below would assert nothing"
    for p in paths:
        assert client.post(p, headers={"Authorization": "Bearer forged"}).status_code == 403, p


def test_every_cron_endpoint_has_a_scheduler_job():
    """An /internal/cron route nothing calls is dead code that looks alive:
    analytics-refresh shipped with no job, so the materialized views it creates
    never existed and /d/analytics/* 500ed in prod while its unit tests passed.

    Set equality both ways — a job aimed at a path the router no longer serves
    is a Scheduler run that 404s on every tick and pages nobody.
    """
    import re
    from pathlib import Path

    from app.routers import internal

    tf = (Path(__file__).parents[3] / "infra" / "terraform" / "main.tf").read_text()
    # Only the http_target uri counts — main.tf:91 names a cron path in a
    # comment, and a comment is not a caller.
    scheduled = set(re.findall(r'uri\s*=\s*"[^"]*(/internal/cron/[a-z-]+)"', tf))
    assert scheduled == {r.path for r in internal.router.routes}
