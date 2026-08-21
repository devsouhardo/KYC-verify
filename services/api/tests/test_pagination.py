"""Cursor pagination on /v1/sessions and /v1/events: opaque cursor, no
overlap/gap between pages, env-scoped."""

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
    store().put("customers", "cus_pg", {"name": "Pager", "retentionDays": 90})
    store().put("levels", "lv_pg", {
        "id": "lv_pg", "customer_id": "cus_pg", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_pg", live=False)


def test_sessions_paginate_without_overlap_or_gap(key):
    h = {"Authorization": f"Bearer {key}"}
    made = [client.post("/v1/sessions", json={"level": "lv_pg", "reference": f"pg-{i}"}, headers=h).json()["id"] for i in range(5)]

    page1 = client.get("/v1/sessions?limit=2", headers=h).json()
    assert len(page1["data"]) == 2 and page1["next_cursor"]
    page2 = client.get(f"/v1/sessions?limit=2&cursor={page1['next_cursor']}", headers=h).json()
    page3 = client.get(f"/v1/sessions?limit=2&cursor={page2['next_cursor']}", headers=h).json()

    seen = [s["id"] for p in (page1, page2, page3) for s in p["data"]]
    assert sorted(seen) == sorted(made) and len(set(seen)) == 5
    assert page3["next_cursor"] is None or client.get(
        f"/v1/sessions?limit=2&cursor={page3['next_cursor']}", headers=h
    ).json()["data"] == []
    assert client.get("/v1/sessions?cursor=%25bad", headers=h).status_code == 400


def test_events_paginate_and_stay_in_env(key):
    h = {"Authorization": f"Bearer {key}"}
    from app.webhooks import emit

    for i in range(3):
        emit("cus_pg", "verification.started", {"session_id": f"vs_pg{i}"}, live=False)
    emit("cus_pg", "verification.started", {"session_id": "vs_live"}, live=True)

    page1 = client.get("/v1/events?limit=2", headers=h).json()
    page2 = client.get(f"/v1/events?limit=2&cursor={page1['next_cursor']}", headers=h).json()
    got = page1["data"] + page2["data"]
    assert len(page1["data"]) == 2 and len(got) >= 3
    assert all(e["live"] is False for e in got)  # test key never sees live events


def test_a_tied_created_at_does_not_swallow_a_session():
    """Two sessions minted in the same microsecond, split across a page
    boundary. Paged on created_at alone, the second one is unreachable: the
    first sets the cursor and `created_at < cursor` then excludes them both.

    Written straight into the store because the API mints created_at itself —
    a tie is a burst away in production and impossible to arrange through the
    front door. Its own tenant, so the walk below is only ever these rows."""
    store().put("customers", "cus_pgtie", {"name": "Tied", "retentionDays": 90})
    h = {"Authorization": f"Bearer {mint_key('cus_pgtie', live=False)}"}
    tied = "2026-05-01T08:00:00.000001Z"
    made = []
    for i, created in enumerate((tied, tied, "2026-05-01T07:59:59.000001Z")):
        sid = f"vs_pgtie{i}"
        store().put("sessions", sid, {
            "id": sid, "customer_id": "cus_pgtie", "live": False, "level": "lv_pg",
            "reference": f"tie-{i}", "redirect_url": "", "locale": "en",
            "status": "pending", "erased": False, "attempts": {},
            "created_at": created, "expires_at_epoch": 1_800_000_000.0,
        })
        made.append(sid)

    seen, cursor = [], None
    while True:
        page = client.get(f"/v1/sessions?limit=1{f'&cursor={cursor}' if cursor else ''}", headers=h).json()
        seen += [s["id"] for s in page["data"]]
        cursor = page["next_cursor"]
        if not cursor:
            break

    assert sorted(seen) == sorted(made), "a session at the page boundary was skipped"
    assert len(seen) == len(set(seen)), "a session was returned on two pages"
