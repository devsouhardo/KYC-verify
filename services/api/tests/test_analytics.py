"""G10.1 tenant/day analytics: exact rollups, PII-free response schemas, and
an idempotent nightly refresh."""

import os
from datetime import datetime, timedelta, timezone

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import db
from app.db import MemoryStore
from app.main import app

client = TestClient(app)
HEADERS = {"X-Dev-Customer": "cus_analytics"}
SERIES = ("summary", "doc-mix", "decision-mix", "risk-distribution", "latency")


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _session(store, sid, created, *, customer="cus_analytics", status, doc_type, risk, latency=None):
    store.put("sessions", sid, {
        "id": sid,
        "customer_id": customer,
        "live": True,
        "level": "lv_analytics",
        "reference": f"private-reference-{sid}",
        "status": status,
        "created_at": _iso(created),
        "expires_at_epoch": 4102444800.0,
        "doc_type": doc_type,
        "decision": {"outcome": status, "reviewer_note": "private note"},
        "risk_features": {"risk_score": risk},
        "extraction": {"fields": {"full_name": {"value": "Private Person"}}},
    })
    if latency is not None:
        store.append_event(sid, {
            "type": "status", "to": status,
            "at": (created + timedelta(seconds=latency)).timestamp(),
        })


@pytest.fixture()
def analytics_store(monkeypatch):
    memory = MemoryStore()
    monkeypatch.setattr(db, "_store", memory)
    today = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    _session(memory, "vs_a1", yesterday, status="approved", doc_type="passport", risk=0.10, latency=10)
    _session(memory, "vs_a2", yesterday, status="declined", doc_type="passport", risk=0.55, latency=30)
    _session(memory, "vs_a3", yesterday, status="review", doc_type="bd_nid_smart", risk=0.95)
    _session(memory, "vs_a4", today, status="approved", doc_type="bd_dl", risk=0.25, latency=4)
    _session(memory, "vs_other", today, customer="cus_other", status="approved", doc_type="passport", risk=0.05, latency=2)
    return yesterday.date().isoformat(), today.date().isoformat()


def _get(series: str) -> list[dict]:
    response = client.get(f"/d/analytics/{series}", headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_seeded_rollup_matches_hand_computed_values_exactly(analytics_store):
    yesterday, today = analytics_store
    assert client.post("/internal/cron/analytics-refresh").json() == {"tenant_days": 3}

    assert _get("summary") == [
        {"date": yesterday, "volume": 3, "pass_rate": 1 / 3},
        {"date": today, "volume": 1, "pass_rate": 1.0},
    ]
    assert _get("doc-mix") == [
        {"doc_type": "bd_nid_smart", "count": 1, "date": yesterday},
        {"doc_type": "passport", "count": 2, "date": yesterday},
        {"doc_type": "bd_dl", "count": 1, "date": today},
    ]
    assert _get("decision-mix") == [
        {"decision": "approved", "count": 1, "date": yesterday},
        {"decision": "declined", "count": 1, "date": yesterday},
        {"decision": "review", "count": 1, "date": yesterday},
        {"decision": "approved", "count": 1, "date": today},
    ]
    assert _get("risk-distribution") == [
        {"bucket": "0.0-0.2", "count": 1, "date": yesterday},
        {"bucket": "0.4-0.6", "count": 1, "date": yesterday},
        {"bucket": "0.8-1.0", "count": 1, "date": yesterday},
        {"bucket": "0.2-0.4", "count": 1, "date": today},
    ]
    assert _get("latency") == [
        {"date": yesterday, "p50_ms": 20_000.0, "p95_ms": 29_000.0},
        {"date": today, "p50_ms": 4_000.0, "p95_ms": 4_000.0},
    ]


def test_analytics_response_schema_contains_no_pii_fields(analytics_store):
    client.post("/internal/cron/analytics-refresh")
    allowed = {
        "summary": {"date", "volume", "pass_rate"},
        "doc-mix": {"date", "doc_type", "count"},
        "decision-mix": {"date", "decision", "count"},
        "risk-distribution": {"date", "bucket", "count"},
        "latency": {"date", "p50_ms", "p95_ms"},
    }
    for series in SERIES:
        rows = _get(series)
        assert rows
        assert all(set(row) == allowed[series] for row in rows)
        payload = str(rows).lower()
        assert "private" not in payload and "session_id" not in payload and "customer_id" not in payload


def test_refresh_is_idempotent(analytics_store):
    first_refresh = client.post("/internal/cron/analytics-refresh").json()
    first = {series: _get(series) for series in SERIES}
    second_refresh = client.post("/internal/cron/analytics-refresh").json()
    second = {series: _get(series) for series in SERIES}
    assert second_refresh == first_refresh
    assert second == first
