"""G3.6: every manual decision becomes one append-only training label, and the
admin export hands them over as CSV."""

import csv
import io
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

ADMIN = {"X-Dev-Customer": "cus_lbl"}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_lbl", {"name": "Labels"})
    store().put("levels", "lv_lbl", {
        "id": "lv_lbl", "customer_id": "cus_lbl",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        # auto_approve off, so every journey lands in the review queue and a
        # human has to resolve it — which is exactly the path being tested.
        "thresholds": {}, "auto_approve": False,
    })
    return mint_key("cus_lbl", live=False)


def _reviewed(key: str, reference: str, outcome: str, note: str = "") -> str:
    r = client.post("/v1/sessions", json={"level": "lv_lbl", "reference": reference}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token, "signals": {"user_agent": "Chrome/124", "cores": 8}})
    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert client.post("/j/face", json={"token": token}).json()["status"] == "review"
    r = client.post(f"/d/sessions/{sid}/decision", json={"outcome": outcome, "note": note}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return sid


def _labels() -> list[dict]:
    return store().list_by_customer("riskLabels", "cus_lbl")


def test_a_resolved_review_writes_exactly_one_label(key):
    sid = _reviewed(key, "lbl-1", "approved", note="ID checked by hand")
    rows = [r for r in _labels() if r["session_id"] == sid]
    assert len(rows) == 1
    row = rows[0]
    # The label: what the human decided.
    assert row["outcome"] == "approved"
    # The error signal: what the machine had decided, and why.
    assert row["auto_outcome"] == "review"
    assert row["reasons"] == ["auto_approve_disabled"]
    assert row["note"] == "ID checked by hand"
    # The features the machine saw, so a model can learn from the same view.
    assert "attempts_total" in row["features"]
    assert row["risk_score"] is not None and isinstance(row["risk_flags"], list)


def test_labels_append_and_never_overwrite(key):
    before = len(_labels())
    a = _reviewed(key, "lbl-2", "declined")
    b = _reviewed(key, "lbl-3", "approved")
    rows = _labels()
    assert len(rows) == before + 2
    by_session = {r["session_id"]: r["outcome"] for r in rows}
    assert by_session[a] == "declined" and by_session[b] == "approved"
    # Ids are unique, which is what makes the put() an append rather than an
    # upsert over an existing row.
    assert len({r["id"] for r in rows}) == len(rows)


def test_export_returns_csv_with_the_features_spread_into_columns(key):
    _reviewed(key, "lbl-4", "approved")
    r = client.get("/d/risk-labels.csv", headers=ADMIN)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "veritas-risk-labels.csv" in r.headers["content-disposition"]

    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == len(_labels())
    assert {"outcome", "auto_outcome", "risk_score", "risk_flags", "session_id"} <= set(rows[0])
    # Feature vector spread flat, so the file loads without a JSON step.
    assert "attempts_total" in rows[0]
    assert all(row["outcome"] in ("approved", "declined") for row in rows)
    # Newest first.
    assert [r["at"] for r in rows] == sorted((r["at"] for r in rows), reverse=True)


def test_export_neutralises_formulas_in_reviewer_notes(key):
    """A note is free text a reviewer types; a spreadsheet would run it."""
    sid = _reviewed(key, "lbl-6", "declined", note='=cmd|\' /c calc\'!A1')
    rows = list(csv.DictReader(io.StringIO(client.get("/d/risk-labels.csv", headers=ADMIN).text)))
    note = next(r["note"] for r in rows if r["session_id"] == sid)
    assert note.startswith("'=")
    # Scores stay numeric — the guard only touches text.
    assert float(next(r["risk_score"] for r in rows if r["session_id"] == sid)) >= 0


def test_export_is_admin_only(key):
    store().put("customers", "cus_other_lbl", {"name": "Other"})
    r = client.get("/d/risk-labels.csv")  # no identity at all
    assert r.status_code == 401
    # ...and admin-only means the role, not merely a signed-in tenant. The
    # endpoint did not read X-Dev-Role at all, so this test's name was a claim
    # it never checked: every local caller arrived as admin by default.
    assert client.get("/d/risk-labels.csv", headers={**ADMIN, "X-Dev-Role": "reviewer"}).status_code == 403
    # And one customer's labels never appear in another's export.
    rows = list(csv.DictReader(io.StringIO(client.get("/d/risk-labels.csv", headers={"X-Dev-Customer": "cus_other_lbl"}).text)))
    assert rows == []


def test_a_broken_label_write_never_blocks_the_reviewer(key, monkeypatch):
    """Losing one training row costs a row. Blocking the review queue costs a
    customer, so the label write is best-effort by design."""
    from app.routers import dashboard

    real = store().put
    monkeypatch.setattr(
        type(store()), "put",
        lambda self, c, i, d: (_ for _ in ()).throw(RuntimeError("boom")) if c == "riskLabels" else real(c, i, d),
    )
    sid = _reviewed(key, "lbl-5", "declined")
    monkeypatch.undo()
    assert store().get("sessions", sid)["status"] == "declined"
    assert [r for r in _labels() if r["session_id"] == sid] == []
    assert dashboard.LABEL_COLUMNS  # the export still describes the same shape
