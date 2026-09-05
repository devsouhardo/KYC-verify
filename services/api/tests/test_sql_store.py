"""SQLStore integration tests — every Store protocol method against a real
Postgres. Skipped unless VERITAS_SQL_DSN is set (CI provides a postgres
service in G0.5; locally: docker run postgres:16, apply migrations/0001_init.sql,
VERITAS_SQL_DSN=postgresql://postgres:x@localhost:5433/postgres pytest tests/test_sql_store.py)."""

import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.db import _iso

DSN = os.getenv("VERITAS_SQL_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="VERITAS_SQL_DSN not set")

MONTH = time.strftime("%Y%m")


@pytest.fixture()
def sql_store():
    import sqlalchemy as sa

    from app.db import SQLStore

    store = SQLStore(DSN)
    with store._engine.begin() as conn:
        if "sessions" not in store._t:
            conn.execute(sa.text((Path(__file__).parents[3] / "migrations" / "0001_init.sql").read_text()))
    store = SQLStore(DSN)  # re-reflect after a fresh apply
    with store._engine.begin() as conn:
        conn.execute(sa.text(
            "TRUNCATE tenants, api_keys, levels, sessions, extracted_fields, session_events, "
            "tokens, webhook_configs, events, files, usage, idempotency, rate_windows, audit, outbox, "
            "risk_labels, watchlist_entries, jurisdiction_rules, verifiable_credentials CASCADE"
        ))
    store.put("customers", "cus_t", {"name": "T", "retentionDays": 90})
    store.put("levels", "lv_t", {"id": "lv_t", "customer_id": "cus_t", "name": "default",
                                 "documents": ["passport"], "steps": ["document", "face"],
                                 "thresholds": {}, "auto_approve": True})
    return store


def _session(sid: str, *, status="created", created="2026-08-19T10:00:00.000001Z", live=False, erased=False) -> dict:
    return {
        "id": sid, "customer_id": "cus_t", "live": live, "level": "lv_t",
        "reference": "ref-" + sid, "redirect_url": "", "locale": "en",
        "status": status, "erased": erased, "attempts": {},
        "created_at": created, "expires_at_epoch": 4102444800.0,
    }


def test_get_put_simple_collections(sql_store):
    s = sql_store
    assert s.get("customers", "missing") is None
    assert s.get("customers", "cus_t")["retentionDays"] == 90

    s.put("apiKeys", "vk_test_prefix00", {"prefix": "vk_test_prefix00", "customer_id": "cus_t",
                                          "hash": "h", "live": False, "revoked": False})
    key = s.get("apiKeys", "vk_test_prefix00")
    assert key["hash"] == "h" and key["scopes"] == ["*"]  # seed-style put omits scopes

    assert s.get("levels", "lv_t")["documents"] == ["passport"]

    s.put("sessions", "vs_tok", _session("vs_tok"))
    s.put("tokens", "tok1", {"session_id": "vs_tok"})
    assert s.get("tokens", "tok1") == {"session_id": "vs_tok"}

    s.put("webhookConfig", "cus_t_test", {"url": "https://x.example/h", "events": [], "secret": "whsec_1"})
    assert s.get("webhookConfig", "cus_t_test")["secret"] == "whsec_1"
    assert s.get("webhookConfig", "cus_t") is None  # legacy env-less id

    s.put("files", "f1", {"customer_id": "cus_t", "session_id": "vs_tok", "bucket": "b", "path": "p"})
    assert s.get("files", "f1")["bucket"] == "b"

    s.put("idempotency", "rec1", {"body_hash": "bh", "response": "{}", "status": 201, "at": 1755600000.0})
    assert s.get("idempotency", "rec1")["at"] == 1755600000.0

    s.put("audit", "ev_a", {"type": "level_changed", "level": "lv_t", "customer_id": "cus_t",
                            "at": "2026-08-19T10:00:00.000001Z"})
    assert s.get("audit", "ev_a")["level"] == "lv_t"

    s.put("outbox", "ev_o", {"url": "https://x.example", "signature": "t=1,v1=a", "body": "{}"})
    assert s.get("outbox", "ev_o")["signature"] == "t=1,v1=a"


def test_every_customer_field_the_app_writes_survives_the_row_mapping(sql_store):
    """G10.3's theme was written onto the customer doc by PATCH /d/settings but
    had no column, so SQLStore dropped it on every write and the next read had
    no colours (#223). Round-trip a doc carrying every field the app writes on
    a customer, through a fresh store so nothing is served from memory: the next
    field added without a column fails here instead of vanishing in prod."""
    from app.db import SQLStore

    doc = {
        "name": "T", "redirect_domains": ["kyc.t.example"], "retentionDays": 30, "monthly_cap": 5,
        "metadata": {"team": {"u1": {"email": "a@t.example", "role": "admin"}}},
        "compliance_jurisdictions": ["bd"], "plan": "growth", "stripe_customer_id": "cus_stripe_t",
        "custom_domain": "verify.t.example",
        "theme": {"primary_color": "#112233", "accent_color": "#445566", "logo_ext": "png"},
    }
    sql_store.put("customers", "cus_t", doc)
    assert SQLStore(DSN).get("customers", "cus_t") == doc


def test_session_roundtrip_with_extraction(sql_store):
    s = sql_store
    doc = _session("vs_1")
    doc["extraction"] = {
        "path": "stub", "checks": {"mrz_checksum": "pass"},
        "fields": {"full_name": {"value": "Md. Example", "confidence": 0.98, "edited": False},
                   "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": True}},
    }
    doc["face"] = {"match": 0.91, "liveness": 0.88}
    doc["face_embed"] = [0.1, 0.2, 0.3]
    s.put("sessions", "vs_1", doc)
    assert s.get("sessions", "vs_1") == doc


def test_update_session_and_events(sql_store):
    s = sql_store
    s.put("sessions", "vs_2", _session("vs_2"))
    # doc_type and signals are the two things /j/consent + /j/upload-url attach
    # mid-flow; both must survive the JSONB round-trip, not just the in-memory one.
    signals = {"user_agent": "Chrome/124.0", "platform": "Linux armv8l", "webdriver": False, "cores": 8}
    updated = s.update_session("vs_2", lambda d: {**d, "status": "doc_captured", "doc_type": "passport", "signals": signals})
    assert updated["status"] == "doc_captured"
    assert s.get("sessions", "vs_2")["doc_type"] == "passport"
    assert s.get("sessions", "vs_2")["signals"] == signals

    s.append_event("vs_2", {"type": "status", "to": "doc_captured"})
    s.append_event("vs_2", {"type": "consent", "text_version": "v1"})
    evs = s.events("vs_2")
    assert [e["type"] for e in evs] == ["status", "consent"] and evs[0]["to"] == "doc_captured"

    s.append_event("settings", {"type": "settings_changed", "customer_id": "cus_t"})  # pseudo-id stream
    assert s.events("settings")[0]["customer_id"] == "cus_t"


def test_list_sessions_filters_and_cursor(sql_store):
    s = sql_store
    for i, status in enumerate(["created", "approved", "approved"]):
        s.put("sessions", f"vs_l{i}", _session(f"vs_l{i}", status=status, created=f"2026-08-19T10:00:0{i}.000000Z"))
    s.put("sessions", "vs_live", _session("vs_live", live=True, created="2026-08-19T10:00:03.000000Z"))

    assert [d["id"] for d in s.list_sessions("cus_t", None, 10)] == ["vs_live", "vs_l2", "vs_l1", "vs_l0"]
    assert [d["id"] for d in s.list_sessions("cus_t", "approved", 10)] == ["vs_l2", "vs_l1"]
    assert [d["id"] for d in s.list_sessions("cus_t", None, 10, live=True)] == ["vs_live"]
    page = s.list_sessions("cus_t", None, 2, before_created="2026-08-19T10:00:02.000000Z")
    assert [d["id"] for d in page] == ["vs_l1", "vs_l0"]


def test_a_tied_created_at_still_pages_through_every_row(sql_store):
    """Postgres has no more of a tiebreak than the memory store does: ordering
    on created_at alone leaves two rows sharing a timestamp in arbitrary order,
    and `created_at < cursor` then excludes the one that did not set the cursor
    along with the one that did. Paged a row at a time, every row has to appear
    exactly once."""
    s = sql_store
    tied = "2026-08-19T12:00:00.000001Z"
    for sid, created in (("vs_t0", tied), ("vs_t1", tied), ("vs_t2", "2026-08-19T11:59:59.000001Z")):
        s.put("sessions", sid, _session(sid, created=created))

    seen: list[str] = []
    cursor: tuple[str, str] | None = None
    while True:
        page = s.list_sessions(
            "cus_t", None, 1,
            before_created=cursor[0] if cursor else None, before_id=cursor[1] if cursor else None,
        )
        if not page:
            break
        seen.append(page[0]["id"])
        cursor = (page[0]["created_at"], page[0]["id"])

    assert sorted(seen) == ["vs_t0", "vs_t1", "vs_t2"]
    assert len(seen) == len(set(seen))


def test_events_page_on_the_same_cursor(sql_store):
    """/v1/events pages through the identical primitive, so it carries the
    identical defect until the id half is part of the cursor."""
    s = sql_store
    tied = "2026-08-19T13:00:00.000001Z"
    for eid, created in (("ev_0", tied), ("ev_1", tied)):
        s.put("events", eid, {"id": eid, "customer_id": "cus_t", "type": "verification.started",
                              "live": False, "created_at": created, "data": {}})

    first = s.list_events("cus_t", False, 1)
    rest = s.list_events("cus_t", False, 10, first[0]["created_at"], before_id=first[0]["id"])

    assert [first[0]["id"]] + [e["id"] for e in rest] == sorted(["ev_0", "ev_1"], reverse=True)


def test_risk_labels_append_and_round_trip(sql_store):
    """G3.6's training rows on real Postgres: arrays, JSONB and the timestamp
    all survive, and a second label appends rather than replacing the first."""
    s = sql_store
    base = {"customer_id": "cus_t", "session_id": "vs_1", "live": True,
            "at": "2026-08-20T10:00:00.000000Z", "outcome": "approved",
            "auto_outcome": "review", "reasons": ["face_match_borderline"],
            "note": "checked by hand", "risk_score": 0.42,
            "risk_flags": ["datacenter_network"], "features": {"attempts_total": 2}}
    s.put("riskLabels", "rl_1", {**base, "id": "rl_1"})
    s.put("riskLabels", "rl_2", {**base, "id": "rl_2", "session_id": "vs_2", "outcome": "declined"})

    rows = {r["id"]: r for r in s.list_by_customer("riskLabels", "cus_t")}
    assert set(rows) == {"rl_1", "rl_2"}
    assert rows["rl_1"]["reasons"] == ["face_match_borderline"]
    assert rows["rl_1"]["risk_flags"] == ["datacenter_network"]
    assert rows["rl_1"]["features"] == {"attempts_total": 2}
    assert rows["rl_1"]["risk_score"] == 0.42
    assert rows["rl_2"]["outcome"] == "declined" and rows["rl_1"]["outcome"] == "approved"


def test_velocity_counts_against_seeded_rows(sql_store):
    """G3.3's feature queries, with the answers worked out by hand. The rate
    counts are windowed and the ID-number repeat is not, so the 30-hour-old row
    is the one that separates them."""
    s = sql_store
    now = datetime.now(timezone.utc)

    def seed(sid, *, hours_ago=0.0, device="", ip="", id_key=None, live=False):
        doc = _session(sid, live=live, created=_iso(now - timedelta(hours=hours_ago)))
        doc["signals"] = {"device_hash": device, "network": {"ip_hash": ip}}
        if id_key:
            doc["id_number_key"] = id_key
        s.put("sessions", sid, doc)

    seed("vs_v0", device="dev-a", ip="ip-a", id_key="ID-1")            # the session being decided
    seed("vs_v1", hours_ago=1, device="dev-a", ip="ip-a", id_key="ID-1")
    seed("vs_v2", hours_ago=5, device="dev-a", ip="ip-b")              # same device, other address
    seed("vs_v3", hours_ago=2, device="dev-b", ip="ip-a")              # other device, same address
    seed("vs_v4", hours_ago=30, device="dev-a", ip="ip-a", id_key="ID-1")  # outside the window
    seed("vs_v5", hours_ago=1, device="dev-a", ip="ip-a", live=True)   # sandbox vs live never mix
    seed("vs_v6", hours_ago=1, device="", ip="")                       # no hints: must match nothing

    counts = s.velocity_counts(
        "cus_t", live=False, exclude_session="vs_v0", since_h=24,
        device_hash="dev-a", ip_hash="ip-a", id_number_key="ID-1",
    )
    assert counts == {"device": 2, "ip": 2, "id_number": 2}

    # An empty key is not a value: a session that sent no hints must not count
    # every other silent session as the same device.
    assert s.velocity_counts(
        "cus_t", live=False, exclude_session="vs_v6", since_h=24,
        device_hash="", ip_hash="", id_number_key="",
    ) == {"device": 0, "ip": 0, "id_number": 0}


def test_analytics_materialized_views_exact_and_idempotent(sql_store):
    """The production adapter persists only aggregate columns and matches the
    hand-worked tenant/day result, including percentile_cont interpolation."""
    s = sql_store
    created = datetime(2026, 8, 19, 10, tzinfo=timezone.utc)
    rows = [
        ("vs_an1", "approved", "passport", 0.10, 10),
        ("vs_an2", "declined", "passport", 0.55, 30),
        ("vs_an3", "review", "bd_nid_smart", 0.95, None),
    ]
    for sid, status, doc_type, risk, _ in rows:
        doc = _session(sid, status=status, created=_iso(created))
        doc.update({
            "doc_type": doc_type,
            "decision": {"outcome": status},
            "risk_features": {"risk_score": risk},
        })
        s.put("sessions", sid, doc)
    with s._engine.begin() as conn:
        events = s._t["session_events"]
        conn.execute(events.insert(), [
            {"session_id": sid, "at": created + timedelta(seconds=latency),
             "type": "status", "data": {"to": status}}
            for sid, status, _, _, latency in rows if latency is not None
        ])

    assert s.refresh_analytics() == 1
    expected = [
        {"date": "2026-08-19", "volume": 3, "pass_rate": 1 / 3},
    ]
    assert s.analytics("cus_t", date(2026, 8, 19), "summary") == expected
    assert s.analytics("cus_t", date(2026, 8, 19), "latency") == [
        {"date": "2026-08-19", "p50_ms": 20_000.0, "p95_ms": 29_000.0},
    ]
    before = {metric: s.analytics("cus_t", date(2026, 8, 19), metric) for metric in (
        "summary", "doc-mix", "decision-mix", "risk-distribution", "latency"
    )}
    assert s.refresh_analytics() == 1
    assert {metric: s.analytics("cus_t", date(2026, 8, 19), metric) for metric in before} == before


def test_list_events_and_by_customer(sql_store):
    s = sql_store
    for i in range(3):
        s.put("events", f"ev_{i}", {"customer_id": "cus_t", "id": f"ev_{i}", "type": "test.ping",
                                    "live": False, "created_at": f"2026-08-19T10:00:0{i}.000000Z", "data": {}})
    assert [e["id"] for e in s.list_events("cus_t", False, 10)] == ["ev_2", "ev_1", "ev_0"]
    assert s.list_events("cus_t", True, 10) == []
    page = s.list_events("cus_t", False, 10, before_created="2026-08-19T10:00:02.000000Z")
    assert [e["id"] for e in page] == ["ev_1", "ev_0"]

    assert [k["prefix"] for k in s.list_by_customer("apiKeys", "cus_t")] == []
    assert len(s.list_by_customer("levels", "cus_t")) == 1
    s.put("sessions", "vs_b", _session("vs_b"))
    assert any(d["id"] == "vs_b" for d in s.list_by_customer("sessions", "cus_t"))


def test_bump_usage(sql_store):
    s = sql_store
    assert s.get("usage", f"cus_t_{MONTH}") is None
    s.bump_usage("cus_t", "sessions_created")
    s.bump_usage("cus_t", "sessions_created")
    s.bump_usage("cus_t", "decisions_approved")
    assert s.get("usage", f"cus_t_{MONTH}") == {"sessions_created": 2, "decisions_approved": 1}


def test_sweep_sessions(sql_store):
    s = sql_store
    past = _session("vs_past")
    past["expires_at_epoch"] = 1000.0
    s.put("sessions", "vs_past", past)
    erased = _session("vs_erased", erased=True)
    erased["expires_at_epoch"] = 1000.0
    s.put("sessions", "vs_erased", erased)
    s.put("sessions", "vs_future", _session("vs_future"))

    swept = {d["id"] for d in s.sweep_sessions(before_epoch=time.time(), statuses=["created"])}
    assert swept == {"vs_past", "vs_erased"}
    swept = {d["id"] for d in s.sweep_sessions(before_epoch=time.time(), unerased=True)}
    assert swept == {"vs_past"}
    assert s.sweep_sessions(before_epoch=time.time(), statuses=["approved"]) == []


def test_rate_count(sql_store):
    s = sql_store
    assert s.rate_count("k1", 100) == 1
    assert s.rate_count("k1", 100) == 2
    assert s.rate_count("k1", 101) == 1  # new window
    assert s.rate_count("k2", 100, n=5) == 5


def test_transition_race_exactly_one_wins(sql_store):
    """G0.4: two devices race conflicting transitions pinned to the same
    from-state; SELECT ... FOR UPDATE serializes them, the expect pin fails the
    loser, and exactly one status audit event lands."""
    import threading

    from app import state

    s = sql_store
    s.put("sessions", "vs_race", _session("vs_race"))
    barrier = threading.Barrier(2)
    results = []

    def go(to: str):
        barrier.wait()
        try:
            state.transition(s, "vs_race", to, expect=state.CREATED)
            results.append(("won", to))
        except state.BadTransition:
            results.append(("lost", to))

    threads = [threading.Thread(target=go, args=(t,)) for t in (state.DOC_CAPTURED, state.CANCELED)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    wins = [to for outcome, to in results if outcome == "won"]
    assert len(wins) == 1
    assert s.get("sessions", "vs_race")["status"] == wins[0]
    status_events = [e for e in s.events("vs_race") if e["type"] == "status"]
    assert [e["to"] for e in status_events] == wins


def test_bad_transition_rolls_back_row_unchanged(sql_store):
    from app import state

    s = sql_store
    doc = _session("vs_bad")
    doc["extraction"] = {"path": "stub", "checks": {},
                        "fields": {"full_name": {"value": "X", "confidence": 0.9, "edited": False}}}
    s.put("sessions", "vs_bad", doc)
    pre = s.get("sessions", "vs_bad")

    with pytest.raises(state.BadTransition):
        state.transition(s, "vs_bad", state.APPROVED)  # created -> approved is illegal

    assert s.get("sessions", "vs_bad") == pre  # rollback left every column and field row intact
    assert s.events("vs_bad") == []  # no audit event for a failed transition


def test_watchlist_load_replaces_by_version_and_stays_idempotent(sql_store):
    """G5.1: the parity that matters — a whole-list replacement on Postgres,
    with an unchanged version skipping the rewrite entirely."""
    s = sql_store
    entries = [
        {"entry_id": "36", "names": ["ramon abbas", "hushpuppi"], "dob": "1982-10-15",
         "meta": {"primary_name": "Ramón ABBAS", "type": "individual", "dobs": ["1982-10-15"]}},
        {"entry_id": "500", "names": ["banco delta asia"], "dob": "", "meta": {"type": "entity"}},
    ]

    assert s.load_watchlist("ofac", "n1-aaaa", entries) == {"rows": 2, "reloaded": True}
    assert s.load_watchlist("ofac", "n1-aaaa", entries) == {"rows": 2, "reloaded": False}

    # A shorter list at a new version must shrink the table, not merge into it.
    assert s.load_watchlist("ofac", "n1-bbbb", entries[:1]) == {"rows": 1, "reloaded": True}
    s.load_watchlist("un", "n1-cccc", entries[1:])

    status = {r["list"]: r for r in s.watchlist_status()}
    assert status["ofac"]["rows"] == 1 and status["ofac"]["version"] == "n1-bbbb"
    assert status["un"]["rows"] == 1
    assert status["ofac"]["loaded_at"].endswith("Z")

    row = s.get("watchlistEntries", "ofac:36")
    assert row["names"] == ["ramon abbas", "hushpuppi"]      # TEXT[] round-trips
    assert row["meta"]["primary_name"] == "Ramón ABBAS"      # JSONB round-trips
    assert row["loaded_at"].endswith("Z")                    # same ISO shape as memory


def _synthetic_entries(n: int) -> list[dict]:
    """A pool big enough that no single token is rare — the case a GIN index has
    to survive, not a table of unique strings where anything looks fast."""
    from app.compliance.names import normalize

    first = ["mohammed", "vladimir", "yusuf", "ali", "nikolai", "saddam", "ayman",
             "viktor", "abdul", "semion", "ramon", "hassan", "ibrahim", "omar"]
    last = ["abbas", "petrov", "tikriti", "majid", "zawahiri", "bout", "yasin",
            "mogilevich", "rahman", "tsvetkov", "milosevic", "omar", "khan"]
    out = []
    for i in range(n):
        name = f"{first[i % len(first)]} {last[(i // len(first)) % len(last)]} {i}"
        out.append({
            "entry_id": str(i), "names": [normalize(name)], "dob": f"19{50 + i % 50}",
            "meta": {"primary_name": name, "type": "individual", "dobs": [f"19{50 + i % 50}"]},
        })
    return out


def test_screening_1000_checks_against_50k_rows_stays_in_budget(sql_store):
    """G5.2 timing gate: 1,000 checks against a 50k-row table under 100s.

    This measures the index, not the scorer. Without the GIN index on tokens
    every one of those checks is a sequential scan of 50k rows, so the assertion
    below is really "the index is being used" — and EXPLAIN says so directly."""
    import time

    import sqlalchemy as sa

    from app.compliance import match

    CHECKS = 1000
    s = sql_store
    s.load_watchlist("perf", "n2-perf", _synthetic_entries(50_000))
    assert {r["list"]: r["rows"] for r in s.watchlist_status()}["perf"] == 50_000

    with s._engine.connect() as conn:
        plan = "\n".join(row[0] for row in conn.execute(sa.text(
            "EXPLAIN SELECT id FROM watchlist_entries "
            "WHERE tokens && CAST(ARRAY['mhmd','rhmn'] AS text[])"
        )))
    assert "watchlist_entries_tokens" in plan, plan   # the GIN index...
    assert "Seq Scan" not in plan, plan               # ...and nothing falling back

    started = time.time()
    for i in range(CHECKS):
        rows = s.search_watchlist(match.query_tokens(f"Mohammed Rahman {i}"))
        match.rank("Mohammed Rahman", "1975", rows)
    elapsed = time.time() - started

    assert elapsed < 100, f"{CHECKS} checks took {elapsed:.1f}s"
    print(f"\n{CHECKS} checks against 50k rows: {elapsed:.2f}s total, "
          f"{elapsed / CHECKS * 1000:.1f}ms per check")


def test_jurisdiction_rules_and_tenant_selection_round_trip(sql_store):
    """G5.4: a TEXT[] rule row and the tenant's selection of it. Both are read
    on every level write, so a mapping that only works in memory would let a
    level break a regulator's rule the moment it ran on Postgres."""
    from app.compliance.jurisdictions import SEED

    s = sql_store
    s.put("jurisdictionRules", "BD", SEED["BD"])
    rule = s.get("jurisdictionRules", "BD")
    assert rule["required_steps"] == ["document", "face", "screening"]
    assert rule["required_doc_classes"] == ["bd_nid_smart", "bd_nid_old", "passport"]
    assert rule["retention_min_days"] == 1825 and rule["notes"]

    s.put("customers", "cus_t", {**s.get("customers", "cus_t"), "compliance_jurisdictions": ["BD"]})
    assert s.get("customers", "cus_t")["compliance_jurisdictions"] == ["BD"]

    # An unset selection stays absent rather than arriving as [], so a tenant
    # that never opted in reads the same on both stores.
    s.put("customers", "cus_t", {"name": "T", "retentionDays": 90})
    assert "compliance_jurisdictions" not in s.get("customers", "cus_t")


def test_a_refused_shrink_leaves_the_live_list_untouched(sql_store):
    """The guard raises before the DELETE and inside the transaction, so a
    refusal on Postgres has to leave every previous row exactly where it was --
    the one thing worse than an empty sanctions list is half of one."""
    s = sql_store
    full = [{"entry_id": str(i), "names": [f"name {i}"], "dob": "", "meta": {}} for i in range(40)]
    s.load_watchlist("shrinkage", "v1", full)

    with pytest.raises(ValueError, match="refusing to shrink"):
        s.load_watchlist("shrinkage", "v2-empty", [])

    assert {r["list"]: r["rows"] for r in s.watchlist_status()}["shrinkage"] == 40
    assert s.get("watchlistEntries", "shrinkage:0")["names"] == ["name 0"]


def test_a_repeated_entry_id_does_not_abort_the_load_on_postgres(sql_store):
    """id is the primary key, so an undeduped repeat aborts the whole insert and
    wedges the daily refresh for that list until the source fixes itself."""
    s = sql_store
    rows = [{"entry_id": "9", "names": ["first"], "dob": "", "meta": {}},
            {"entry_id": "9", "names": ["second"], "dob": "", "meta": {}}]

    assert s.load_watchlist("dupes", "v1", rows) == {"rows": 1, "reloaded": True}
    assert s.get("watchlistEntries", "dupes:9")["names"] == ["first"]


def test_credential_registry_round_trips(sql_store):
    """G6.1: the doc<->row mapping against real column types. The in-memory
    store accepts anything; JSONB claims, a SMALLINT trust level and the unique
    status-list index are only enforced here."""
    s = sql_store
    doc = {
        "vc_id": "vc_1", "subject_id": "sub_1", "customer_id": "cus_t", "session_id": "vs_1",
        "live": False, "issuer_did": "did:web:example.com", "payload_jwt": "ey.ey.sig",
        "claims": {"full_name": "A B", "date_of_birth": "1990-01-01"}, "trust_level": 3,
        "issued_at": "2026-08-21T10:00:00.000001Z", "expires_at": "2028-08-21T10:00:00.000001Z",
        "revoked": False, "status_list_index": 7,
    }
    s.put("credentials", "vc_1", doc)
    assert s.get("credentials", "vc_1") == doc
    assert [r["vc_id"] for r in s.list_by_customer("credentials", "cus_t")] == ["vc_1"]

    # Revoking updates the row a verifier already holds the id of.
    s.put("credentials", "vc_1", {**doc, "revoked": True, "revoked_at": "2026-09-01T00:00:00.000000Z"})
    back = s.get("credentials", "vc_1")
    assert back["revoked"] is True and back["revoked_at"] == "2026-09-01T00:00:00.000000Z"

    # Two credentials cannot share a bit in the published status list.
    with pytest.raises(Exception):
        s.put("credentials", "vc_2", {**doc, "vc_id": "vc_2"})


def test_billing_tenants_lists_only_the_ones_with_a_stripe_customer(sql_store):
    """The metering job runs over every tenant on the platform, so the filter
    has to be in SQL — and it has to return the same three fields the
    in-memory store returns, or the job passes locally and reads nothing here."""
    sql_store.put("customers", "cus_billed", {"name": "Billed", "plan": "growth", "stripe_customer_id": "cus_SA"})
    sql_store.put("customers", "cus_unbilled", {"name": "Unbilled"})

    assert sql_store.billing_tenants() == [
        {"id": "cus_billed", "stripe_customer_id": "cus_SA", "plan": "growth"}
    ]
    # And the default plan is what a tenant created before G7.1 reads as.
    assert sql_store.get("customers", "cus_unbilled")["plan"] == "starter"
