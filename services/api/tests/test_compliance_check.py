"""G5.3: GET /v1/watchlists/check, and screening as a pipeline step.

Uses its own customer so the seeded hit never leaks into another module's
journey, and its own list key so it never collides with the ingestion tests."""

import os

os.environ["VERITAS_LOCAL"] = "1"

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import SCOPES, mint_key
from app.compliance.names import normalize
from app.db import store
from app.main import app
from app.screening import FLAG, STEP

client = TestClient(app)

# The name the stub extractor puts on every sandbox document, so a session run
# through the pipeline lands on this entry.
STUB_NAME = "Md. Example Name"


def _list_entry(entry_id: str, primary: str, dobs: list[str]) -> dict:
    return {
        "entry_id": entry_id, "names": [normalize(primary)], "dob": dobs[0] if dobs else "",
        "meta": {"primary_name": primary, "aliases": [], "dobs": dobs,
                 "type": "individual", "programs": ["TEST-PROGRAM"]},
    }


@pytest.fixture(scope="module")
def keys() -> dict:
    store().put("customers", "cus_chk", {"name": "Checker", "retentionDays": 90})
    # Two levels: one that screens, one that does not — the gate is the point.
    store().put("levels", "lv_chk", {
        "id": "lv_chk", "customer_id": "cus_chk", "documents": ["bd_nid_smart"],
        "steps": ["document", "face", STEP], "thresholds": {}, "auto_approve": True,
    })
    store().put("levels", "lv_chk_off", {
        "id": "lv_chk_off", "customer_id": "cus_chk", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    store().load_watchlist("test-list", "n2-check", [
        _list_entry("hit-1", STUB_NAME, ["1990-01-31"]),
        _list_entry("hit-2", "Владимир Петров", ["1971-03-09"]),
    ])
    return {
        "full": mint_key("cus_chk", live=False),
        "compliance": mint_key("cus_chk", live=False, scopes=["compliance"]),
        "sessions": mint_key("cus_chk", live=False, scopes=["sessions"]),
    }


def _check(key: str, **params):
    return client.get("/v1/watchlists/check", params=params, headers={"Authorization": f"Bearer {key}"})


# ---------- the endpoint ----------

def test_a_key_without_the_compliance_scope_is_refused(keys):
    r = _check(keys["sessions"], name="Vladimir Petrov")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "insufficient_scope"


def test_no_key_at_all_is_unauthorized():
    assert client.get("/v1/watchlists/check", params={"name": "x"}).status_code == 401


def test_a_scoped_key_gets_candidates_with_scores_and_provenance(keys):
    r = _check(keys["compliance"], name="Vladimir Petrov", dob="1971-03-09")
    assert r.status_code == 200, r.text
    body = r.json()

    hit = next(h for h in body["hits"] if h["entry_id"] == "hit-2")
    assert 0 < hit["score"] <= 1.0
    assert hit["list"] == "test-list"
    assert hit["name"] == "Владимир Петров"      # the raw name, not the folded one
    assert hit["programs"] == ["TEST-PROGRAM"]
    assert hit["dob"] == "1971-03-09"


def test_the_lists_consulted_come_back_even_with_no_hits(keys):
    """A clean result has to be falsifiable: "no hits" means nothing without
    what was searched and how fresh it was."""
    body = _check(keys["compliance"], name="Zzyzx Nobody").json()

    assert body["hits"] == []
    assert "test-list" in [entry["list"] for entry in body["lists"]]
    assert all(entry["version"] and entry["loaded_at"] for entry in body["lists"])


def test_a_blank_name_is_a_bad_request(keys):
    r = _check(keys["compliance"], name="   ")
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"


def test_a_full_access_key_still_works(keys):
    assert _check(keys["full"], name="Vladimir Petrov").status_code == 200


# ---------- the pipeline step ----------

def _run(key: str, level: str, reference: str) -> tuple[str, dict]:
    r = client.post("/v1/sessions", json={"level": level, "reference": reference},
                    headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    final = client.post("/j/face", json={"token": token}).json()
    if final.get("status") == "challenge":
        final = client.post("/j/face", json={"token": token}).json()
    return sid, final


def test_a_seeded_hit_sends_the_session_to_review_with_the_flag(keys):
    sid, final = _run(keys["full"], "lv_chk", "screen-hit")

    doc = store().get("sessions", sid)
    assert doc["status"] == "review"
    assert FLAG in doc["decision"]["reasons"]
    assert final["status"] == "review"

    screening = doc["screening"]
    assert screening["checked"] is True and screening["provider"] == "watchlist"
    assert [h["entry_id"] for h in screening["hits"]] == ["hit-1"]
    assert screening["flags"] == [FLAG]


def test_the_applicant_never_sees_screening_vocabulary(keys):
    """The golden rule. Applicant copy is keyed on status alone, so the journey
    response must carry the status and nothing that explains it."""
    _, final = _run(keys["full"], "lv_chk", "screen-copy")

    assert final["status"] == "review"
    assert "reasons" not in final and "screening" not in final
    blob = repr(final).casefold()
    for word in ("watchlist", "sanction", "screen", "ofac", "hit", "score", "match"):
        assert word not in blob, f"{word!r} leaked to the applicant: {final}"


def test_a_level_without_the_step_is_not_screened_at_all(keys):
    """The gate is level config, not a global switch: the same name that lands
    in review above sails through a level that does not screen."""
    sid, final = _run(keys["full"], "lv_chk_off", "screen-off")

    doc = store().get("sessions", sid)
    assert doc["status"] == "approved"
    assert FLAG not in doc["decision"]["reasons"]
    assert "screening" not in doc, "screening ran on a level that never asked for it"


def test_a_clean_name_still_files_that_we_looked(keys):
    """"We screened and found nothing" and "we never screened" are different
    facts, and the audit export (G5.5) has to be able to tell them apart."""
    sid, _ = _run(keys["full"], "lv_chk", "screen-clean")
    store().update_session(sid, lambda d: d)  # no-op; read the filed outcome back

    screening = store().get("sessions", sid)["screening"]
    assert screening["checked"] is True
    assert screening["lists"], "no provenance filed"


# ---------- the docs contract ----------

def test_every_scope_is_documented(keys):
    """docs/ is the source of truth (CLAUDE.md), so a scope the code enforces
    and the reference never mentions is a broken promise, not a typo."""
    api_html = (Path(__file__).resolve().parents[3] / "docs" / "api.html").read_text()
    for scope in SCOPES:
        assert f"<code>{scope}</code>" in api_html, f"scope {scope!r} missing from docs/api.html"


# ---------- the endpoint has to be honest about whether it checked ----------

def test_the_response_says_whether_anything_was_actually_searched(keys):
    """An empty hits list next to an empty lists block reads exactly like a
    clean result to any caller that did not know to look at `lists`. Before a
    first refresh completes, or after one that was refused, that is precisely
    the state — so it has to say so in a field, not by implication."""
    body = _check(keys["compliance"], name="Nobody At All").json()

    assert body["checked"] is True          # this module seeded a list
    assert body["hits"] == []


def test_an_unloaded_table_reports_not_checked_rather_than_clean(keys, monkeypatch):
    from app.compliance import screen as screen_mod

    monkeypatch.setattr(screen_mod, "store", lambda: type("S", (), {
        "watchlist_status": staticmethod(lambda: []),
        "search_watchlist": staticmethod(lambda *a, **k: []),
    })())

    body = _check(keys["compliance"], name="Vladimir Petrov").json()

    assert body["checked"] is False, "an unscreened name came back looking clean"
    assert body["lists"] == [] and body["hits"] == []


def test_the_pipeline_outcome_carries_the_same_flag(keys):
    """screen() used to derive `checked` separately from check(); one source
    keeps the endpoint and the filed session record from disagreeing."""
    from app.screening import screen

    out = screen("Nobody At All", "1990-01-01")
    assert out["checked"] is True and out["provider"] == "watchlist"


@pytest.mark.parametrize("length, expected", [(300, 200), (301, 400)])
def test_a_name_is_length_capped(keys, length, expected):
    r = _check(keys["compliance"], name="A" * length)
    assert r.status_code == expected
