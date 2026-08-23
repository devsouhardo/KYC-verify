"""G5.5: the regulator audit export.

Own customer, and the volume test builds its own store rather than filling the
shared one — ten thousand sessions in the process-wide MemoryStore would slow
every other module's velocity scan for the rest of the run."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.compliance import export
from app.db import store
from app.main import app

client = TestClient(app)

DAY = "2026-05-14"
OUTSIDE = "2026-05-20"


def _session(sid: str, *, created: str, status="approved", erased=False, **extra) -> dict:
    doc = {
        "id": sid, "customer_id": "cus_exp", "live": False, "level": "lv_exp",
        "reference": f"ref-{sid}", "redirect_url": "", "locale": "en",
        "status": status, "erased": erased, "attempts": {},
        "created_at": created, "expires_at_epoch": 1_800_000_000.0,
        **extra,
    }
    return doc


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_exp", {"name": "Exporter", "retentionDays": 90})
    store().put("levels", "lv_exp", {
        "id": "lv_exp", "customer_id": "cus_exp", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    rows = [
        _session("vs_exp_a", created=f"{DAY}T09:00:00.000001Z",
                 decision={"outcome": "approved", "reasons": [], "decided_by": "auto",
                           "decided_at": f"{DAY}T09:00:05Z"},
                 extraction={"fields": {
                     "full_name": {"value": "Md. Example Name", "confidence": 0.98, "edited": False},
                     "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": False},
                     "id_number": {"value": "1990123456789", "confidence": 0.99, "edited": False},
                 }},
                 doc_type="bd_nid_smart",
                 risk_features={"risk_score": 0.3, "risk_flags": ["id_number_reused"]},
                 screening={"checked": True, "provider": "watchlist", "flags": [],
                            "lists": [{"list": "ofac", "version": "n2-x", "loaded_at": "x"}], "hits": []}),
        _session("vs_exp_b", created=f"{DAY}T10:00:00.000001Z", status="review",
                 decision={"outcome": "review", "reasons": ["watchlist_hit"], "decided_by": "reviewer",
                           "decided_at": f"{DAY}T11:00:00Z",
                           # A reviewer's free text is third-party input: it must
                           # not become a formula in the auditor's spreadsheet.
                           "reviewer_note": "=cmd|'/c calc'!A1"},
                 screening={"checked": True, "provider": "watchlist", "flags": ["watchlist_hit"],
                            "lists": [{"list": "un", "version": "n2-y", "loaded_at": "y"}],
                            "hits": [{"list": "un", "entry_id": "7000001", "score": 0.94}]}),
        # Erased: the tombstone app/erasure.py leaves behind, nothing more.
        {"id": "vs_exp_c", "customer_id": "cus_exp", "reference": "ref-vs_exp_c",
         "level": "lv_exp", "status": "declined", "created_at": f"{DAY}T11:00:00.000001Z",
         "expires_at_epoch": 1_800_000_000.0, "live": False, "attempts": {},
         "redirect_url": "", "locale": "en", "decision": {"outcome": "declined"}, "erased": True},
        _session("vs_exp_out", created=f"{OUTSIDE}T09:00:00.000001Z"),
    ]
    for doc in rows:
        store().put("sessions", doc["id"], doc)
    return mint_key("cus_exp", live=False, scopes=["compliance"])


@pytest.fixture(autouse=True)
def _fresh_export_window():
    """The concurrency guard is a shared window counter, so without this every
    case would inherit the previous one's export and get a 429. The guard has
    its own test below, on its own tenant."""
    limits = store()._data.get("rateLimits", {})
    for k in [k for k in limits if k.startswith("export:")]:
        del limits[k]


def _export(key: str, **params):
    return client.get("/v1/compliance/report",
                      params={"from": DAY, "to": DAY, **params},
                      headers={"Authorization": f"Bearer {key}"})


def _rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


# ---------- content ----------

def test_the_range_exports_exactly_its_sessions(key):
    rows = _rows(_export(key).text)

    assert [r["session_id"] for r in rows] == ["vs_exp_c", "vs_exp_b", "vs_exp_a"]  # newest first
    assert "vs_exp_out" not in _export(key).text, "a session outside the range was exported"


def test_a_bare_to_date_covers_the_whole_day(key):
    """"January to March" means through the end of March. An exclusive upper
    bound silently drops the last day of every range anyone asks for."""
    lower, upper = export.bounds(DAY, DAY)
    assert lower == f"{DAY}T00:00:00.000000Z"
    assert upper > f"{DAY}T23:59:00Z"


def test_decisions_screening_and_reviewer_actions_are_all_in_the_row(key):
    rows = {r["session_id"]: r for r in _rows(_export(key).text)}

    approved = rows["vs_exp_a"]
    assert approved["outcome"] == "approved" and approved["decided_by"] == "auto"
    assert approved["full_name"] == "Md. Example Name" and approved["id_number"] == "1990123456789"
    assert approved["screening_checked"] == "True" and approved["screening_lists"] == "ofac"
    assert approved["screening_hits"] == ""
    assert approved["risk_score"] == "0.3" and approved["risk_flags"] == "id_number_reused"

    reviewed = rows["vs_exp_b"]
    assert reviewed["decided_by"] == "reviewer" and reviewed["reasons"] == "watchlist_hit"
    assert reviewed["screening_hits"] == "un:7000001"


def test_an_erased_session_is_a_redacted_row_not_a_gap(key):
    """Regulators notice gaps. The tombstone still carries the decision, so the
    row says plainly that this existed and its personal data was erased."""
    row = next(r for r in _rows(_export(key).text) if r["session_id"] == "vs_exp_c")

    assert row["erased"] == "True"
    assert row["outcome"] == "declined"                 # the decision survives erasure
    assert row["created_at"].startswith(DAY)
    assert row["full_name"] == export.REDACTED
    assert row["date_of_birth"] == export.REDACTED and row["id_number"] == export.REDACTED


def test_a_reviewer_note_cannot_become_a_spreadsheet_formula(key):
    row = next(r for r in _rows(_export(key).text) if r["session_id"] == "vs_exp_b")
    assert row["reviewer_note"].startswith("'="), row["reviewer_note"]


def test_json_format_streams_the_same_rows(key):
    body = json.loads(_export(key, format="json").text)
    assert [r["session_id"] for r in body["data"]] == ["vs_exp_c", "vs_exp_b", "vs_exp_a"]
    assert body["data"][0]["erased"] is True


# ---------- guards ----------

def test_the_export_needs_the_compliance_scope():
    narrow = mint_key("cus_exp", live=False, scopes=["sessions"])
    assert _export(narrow).status_code == 403


def test_a_second_export_for_the_same_tenant_is_refused(key):
    solo = mint_key("cus_solo", live=False, scopes=["compliance"])
    store().put("customers", "cus_solo", {"name": "Solo", "retentionDays": 90})

    first = _export(solo)
    second = _export(solo)

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "export_in_progress"


def test_a_missing_or_backwards_range_is_refused(key):
    auth = {"Authorization": f"Bearer {key}"}
    assert client.get("/v1/compliance/report", params={"from": DAY}, headers=auth).status_code == 400
    assert client.get("/v1/compliance/report", params={"from": OUTSIDE, "to": DAY}, headers=auth).status_code == 400
    assert _export(key, format="pdf").status_code == 400


# ---------- volume ----------

class _PagedStore:
    """A store that pages the way SQLStore does: ORDER BY created_at DESC LIMIT n.

    MemoryStore copies and sorts every session on every call — fine for a dev
    store, but it would make the measurement below about the store rather than
    about the export. SQLStore issues a real LIMIT (app/db.py list_sessions),
    and that is the behaviour the streaming claim actually rests on."""

    def __init__(self, n: int) -> None:
        self.n = n
        self.queries = 0

    def at(self, i: int) -> str:
        # Strictly descending, so index order is newest-first like the real query.
        return f"{DAY}T00:00:00.{999_999 - i:06d}Z"

    def list_sessions(self, customer_id, status, limit, *, live=None, before_created=None, before_id=None):
        self.queries += 1
        first = 0
        while first < self.n and before_created is not None and self.at(first) >= before_created:
            first += 1
        return [
            {"id": f"vs_vol_{i:05d}", "customer_id": customer_id, "live": False, "level": "lv_vol",
             "reference": f"ref-{i}", "redirect_url": "", "locale": "en", "status": "approved",
             "erased": False, "attempts": {}, "created_at": self.at(i),
             "expires_at_epoch": 1_800_000_000.0,
             "decision": {"outcome": "approved", "reasons": [], "decided_by": "auto", "decided_at": "x"}}
            for i in range(first, min(first + limit, self.n))
        ]


def test_a_ten_thousand_row_export_streams_in_constant_memory(monkeypatch):
    """The whole point of the paging. A materialized export holds every row at
    once; this asserts peak memory stays near a single page while the file
    itself is megabytes, so the assertion fails the moment anyone replaces the
    generator with a list."""
    import time
    import tracemalloc

    paged = _PagedStore(10_000)
    monkeypatch.setattr(export, "store", lambda: paged)

    start, end = export.bounds(DAY, DAY)
    tracemalloc.start()
    started = time.time()
    written = lines = 0
    for chunk in export.csv_stream(export.rows("cus_vol", live=False, start=start, end=end)):
        written += len(chunk)
        lines += chunk.count("\n")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    elapsed = time.time() - started

    assert lines == 10_001, lines                       # 10k rows plus the header
    assert written > 700_000, written                   # a genuinely large file
    queries = paged.queries
    assert queries == 21, queries                        # 20 pages of 500, then the empty one

    # Measured against the thing this replaces rather than against a magic
    # number: collect the same export into a list and compare peaks. A constant
    # cannot say whether 1 MB is good, and it drifts with the row shape.
    tracemalloc.start()
    materialized = list(export.rows("cus_vol", live=False, start=start, end=end))
    "".join(export.csv_stream(iter(materialized)))
    greedy_peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    assert len(materialized) == 10_000
    assert peak * 5 < greedy_peak, f"streaming peak {peak} vs materialized {greedy_peak}"
    print(f"\n10,000 rows: {written:,} bytes in {elapsed:.2f}s across {queries} queries "
          f"of {export.PAGE}\n  peak memory: streaming {peak / 1024:.0f} KB vs "
          f"materialized {greedy_peak / 1024:.0f} KB ({greedy_peak / peak:.1f}x)")


# ---------- the guard must not become a lockout ----------

def test_the_export_guard_releases_with_the_window():
    """rate_count's second argument is the window's bucket id, not its length.
    Passing the length made the bucket a constant, so the counter had no time
    component, only ever incremented, and one export locked a tenant out of the
    endpoint forever -- durably, because SQLStore persists the row."""
    import time

    from app.routers import v1

    store().put("customers", "cus_win", {"name": "Window", "retentionDays": 90})
    key = mint_key("cus_win", live=False, scopes=["compliance"])

    assert _export(key).status_code == 200
    assert _export(key).status_code == 429          # same window: still guarded

    # The next window is a different bucket, so the tenant is free again.
    later = int(time.time()) // v1.EXPORT_WINDOW_S + 1
    store().rate_count(f"export:cus_win", later)     # what the next minute does
    counter = store()._data["rateLimits"]
    assert f"export:cus_win_{later}" in counter, "the bucket id has no time component"
    assert counter[f"export:cus_win_{later}"]["n"] == 1, "a new window starts from zero"


def test_the_bucket_id_matches_the_reference_caller():
    """middleware.py is the correct use of rate_count; this endpoint must agree
    with it or the counter means something different in the two places."""
    import inspect

    from app import middleware
    from app.routers import v1

    assert "int(time.time()) // RATE_WINDOW_S" in inspect.getsource(middleware)
    assert "int(time.time()) // EXPORT_WINDOW_S" in inspect.getsource(v1)


# ---------- a bad range must fail loudly ----------

@pytest.mark.parametrize("label, params", [
    ("garbage", {"from": "not-a-date", "to": "also-bad"}),
    ("impossible date", {"from": "2026-13-45", "to": "2026-12-01"}),
    ("single character", {"from": "x", "to": "y"}),
    ("timestamp not a date", {"from": "2026-01-01T00:00:00Z", "to": "2026-02-01"}),
    ("slashes", {"from": "2026/01/01", "to": "2026/02/01"}),
])
def test_a_range_that_is_not_a_date_is_refused(label, params):
    """These strings are used as raw ordering cursors, so an unparseable one
    compared as a string, matched nothing, and produced a header-only CSV with
    a 200. A regulator export that is silently empty is worse than one that
    fails."""
    store().put("customers", f"cus_bad_{label[:4]}", {"name": "Bad", "retentionDays": 90})
    key = mint_key(f"cus_bad_{label[:4]}", live=False, scopes=["compliance"])

    r = client.get("/v1/compliance/report", params=params, headers={"Authorization": f"Bearer {key}"})

    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "invalid_request"


def test_the_download_filename_cannot_carry_an_injected_header_parameter():
    """The filename is interpolated from from/to. Before the dates were
    validated, a quote in one of them closed the filename and opened a second
    parameter."""
    store().put("customers", "cus_inj", {"name": "Inj", "retentionDays": 90})
    key = mint_key("cus_inj", live=False, scopes=["compliance"])

    r = client.get("/v1/compliance/report",
                   params={"from": '2026-01-01"; evil="x', "to": "2026-01-02"},
                   headers={"Authorization": f"Bearer {key}"})

    assert r.status_code == 400
    assert "evil" not in (r.headers.get("content-disposition") or "")


# ---------- erasure and the AML record ----------

def test_erasure_keeps_the_proof_of_screening_and_drops_who_was_screened(key):
    """The two obligations meet here. Before this, the tombstone kept only
    decision.outcome, so the audit export told a regulator that a screened
    session had never been screened -- the opposite of what erasure should
    cost."""
    from app.erasure import erase_session

    sid = "vs_exp_erase"
    store().put("sessions", sid, _session(
        sid, created=f"{DAY}T12:00:00.000001Z", status="review",
        decision={"outcome": "review", "reasons": ["watchlist_hit"], "decided_by": "reviewer",
                  "decided_at": f"{DAY}T13:00:00Z", "reviewer_note": "spoke to the applicant by phone"},
        extraction={"fields": {"full_name": {"value": "Md. Example Name", "confidence": 0.9, "edited": False}}},
        screening={"checked": True, "provider": "watchlist", "checked_at": f"{DAY}T12:00:05Z",
                   "name": "Md. Example Name", "dob": "1990-01-31",
                   "lists": [{"list": "un", "version": "n2-y", "loaded_at": "y"}],
                   "hits": [{"list": "un", "entry_id": "7000001", "score": 0.94}],
                   "flags": ["watchlist_hit"]}))

    erase_session(sid, actor="test")
    doc = store().get("sessions", sid)

    # Kept: that we screened, against what, and what it found.
    assert doc["screening"]["checked"] is True
    assert doc["screening"]["lists"] == [{"list": "un", "version": "n2-y", "loaded_at": "y"}]
    assert doc["screening"]["hits"][0]["entry_id"] == "7000001"
    assert doc["decision"]["reasons"] == ["watchlist_hit"]
    assert doc["decision"]["decided_by"] == "reviewer"
    # Dropped: who we screened, and the reviewer's prose about them.
    assert "name" not in doc["screening"] and "dob" not in doc["screening"]
    assert "reviewer_note" not in doc["decision"]
    assert "extraction" not in doc


def test_the_export_row_for_an_erased_session_still_proves_the_screening(key):
    row = next(r for r in _rows(_export(key).text) if r["session_id"] == "vs_exp_erase")

    assert row["erased"] == "True"
    assert row["screening_checked"] == "True"
    assert row["screening_hits"] == "un:7000001"
    assert row["reasons"] == "watchlist_hit" and row["decided_by"] == "reviewer"
    assert row["full_name"] == export.REDACTED
    assert row["reviewer_note"] == ""


# ---------- the cursor ----------

def test_two_sessions_in_the_same_microsecond_both_export(monkeypatch):
    """The page boundary that used to lose a row.

    created_at is minted with microsecond precision so it can double as a
    cursor, but precision is not uniqueness — a burst puts two sessions on the
    same timestamp. Paged on created_at alone, the last row of a page sets the
    cursor and `created_at < cursor` then excludes its twin along with itself,
    so the twin is never returned by any page. The id half of the cursor is
    what makes each row's position unique."""
    store().put("customers", "cus_tie", {"name": "Tie", "retentionDays": 90})
    tied = f"{DAY}T12:00:00.000001Z"
    for sid, created in (("vs_tie_a", tied), ("vs_tie_b", tied), ("vs_tie_c", f"{DAY}T11:59:59.000001Z")):
        doc = _session(sid, created=created)
        doc["customer_id"] = "cus_tie"
        store().put("sessions", sid, doc)

    monkeypatch.setattr(export, "PAGE", 1)  # every row is a page boundary
    start, end = export.bounds(DAY, DAY)
    got = [row["session_id"] for row in export.rows("cus_tie", live=False, start=start, end=end)]

    assert sorted(got) == ["vs_tie_a", "vs_tie_b", "vs_tie_c"]
    assert len(got) == len(set(got)), "a row was exported twice"


# ---------- required vs checked ----------

def test_a_screening_that_was_owed_and_never_ran_says_so(key):
    """"Not checked" is only half an answer. A level that never asked for
    screening and one that asked and did not get it both read screening_checked
    false, and a regulator reads those two facts very differently."""
    store().put("customers", "cus_owed", {"name": "Owed", "retentionDays": 90})
    for sid, snapshot in (
        ("vs_owed_yes", {"steps": ["document", "face", "screening"]}),
        ("vs_owed_no", {"steps": ["document", "face"]}),
    ):
        doc = _session(sid, created=f"{DAY}T13:00:00.000001Z", status="review")
        doc["customer_id"], doc["level_snapshot"] = "cus_owed", snapshot
        store().put("sessions", sid, doc)

    start, end = export.bounds(DAY, DAY)
    rows = {r["session_id"]: r for r in export.rows("cus_owed", live=False, start=start, end=end)}

    assert rows["vs_owed_yes"]["screening_required"] is True
    assert rows["vs_owed_yes"]["screening_checked"] is False
    assert rows["vs_owed_no"]["screening_required"] is False
