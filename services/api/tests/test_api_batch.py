"""G4.4: POST /v1/sessions/batch — bulk invites, one result per row."""

import os
import time

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.routers.v1 import BATCH_MAX

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    # Enterprise, i.e. uncapped: this tenant's whole point is thousand-row
    # back-office batches, and a starter plan's default ceiling is 500 (G7.3).
    store().put("customers", "cus_batch", {"name": "Bulk", "plan": "enterprise"})
    store().put("levels", "lv_batch", {
        "id": "lv_batch", "customer_id": "cus_batch", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_batch", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _post(key: str, rows: list[dict], **kw):
    return client.post("/v1/sessions/batch", json={"sessions": rows}, headers=auth(key), **kw)


def _usage() -> int:
    doc = store().get("usage", f"cus_batch_{time.strftime('%Y%m')}") or {}
    return doc.get("sessions_created", 0)


def test_a_bad_row_fails_alone_and_in_place(key):
    r = _post(key, [
        {"level": "lv_batch", "reference": "bulk-1"},
        {"level": "lv_nonexistent", "reference": "bulk-2"},
        {"level": "lv_batch", "reference": "bulk-3"},
    ])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2 and body["failed"] == 1
    rows = body["data"]
    assert rows[0]["reference"] == "bulk-1" and "/s/" in rows[0]["url"]
    assert rows[1]["error"]["code"] == "invalid_level"  # the bad row, in its own position
    assert rows[2]["reference"] == "bulk-3"
    # The two good rows are real, usable sessions.
    assert store().get("sessions", rows[0]["id"])["status"] == "created"


def test_a_batch_cannot_walk_past_the_monthly_cap(key):
    """At cap-2, a batch of 5 is refused whole: a half-created batch is worse
    than a rejected one, and per-row checks would let it creep over."""
    live = mint_key("cus_batch", live=True)  # the cap counts live traffic only
    store().put("customers", "cus_batch", {"name": "Bulk", "monthly_cap": _usage() + 2})
    before = _usage()
    r = _post(live, [{"level": "lv_batch", "reference": f"cap-{i}"} for i in range(5)])
    assert r.status_code == 429 and r.json()["error"]["code"] == "usage_cap_exceeded"
    assert _usage() == before  # nothing created
    # Exactly filling the remaining room still works: the check is not off by one.
    ok = _post(live, [{"level": "lv_batch", "reference": f"fit-{i}"} for i in range(2)])
    assert ok.status_code == 200 and ok.json()["created"] == 2
    store().put("customers", "cus_batch", {"name": "Bulk", "plan": "enterprise"})


def test_batch_is_capped_at_a_thousand_rows(key):
    too_many = _post(key, [{"level": "lv_batch"} for _ in range(BATCH_MAX + 1)])
    assert too_many.status_code == 422
    assert _post(key, []).status_code == 422


def test_a_full_thousand_row_batch_completes(key):
    rows = [{"level": "lv_batch", "reference": f"load-{i}"} for i in range(BATCH_MAX)]
    started = time.monotonic()
    r = _post(key, rows)
    took = time.monotonic() - started
    assert r.status_code == 200 and r.json()["created"] == BATCH_MAX
    ids = [row["id"] for row in r.json()["data"]]
    assert len(set(ids)) == BATCH_MAX  # every row got its own session
    print(f"\n{BATCH_MAX}-row batch: {took:.2f}s")
    # Generous: the point is that it finishes well inside a request timeout,
    # not to benchmark a laptop.
    assert took < 30


def test_idempotent_replay_does_not_double_create(key):
    h = {**auth(key), "Idempotency-Key": "batch-1"}
    rows = {"sessions": [{"level": "lv_batch", "reference": "idem-batch"}]}
    first = client.post("/v1/sessions/batch", json=rows, headers=h)
    before = _usage()
    second = client.post("/v1/sessions/batch", json=rows, headers=h)
    assert second.json() == first.json()
    assert _usage() == before  # replayed, not re-run


def test_batch_needs_the_sessions_scope(key):
    narrow = mint_key("cus_batch", live=False, scopes=["files"])
    assert _post(narrow, [{"level": "lv_batch"}]).status_code == 403
