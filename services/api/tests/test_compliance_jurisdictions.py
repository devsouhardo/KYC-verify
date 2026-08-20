"""G5.4: the jurisdiction rules registry, level validation, and the /d/settings
selection.

Own customer throughout, because selecting a jurisdiction changes what every
level under that tenant is allowed to be."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.compliance import jurisdictions
from app.db import store
from app.main import app
from app.routers import dashboard

client = TestClient(app)

ADMIN = {"X-Dev-Customer": "cus_jur"}
COMPLIANT_LEVEL = {
    "name": "bd", "documents": ["bd_nid_smart"],
    "steps": ["document", "face", "screening"], "auto_approve": True,
}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_jur", {"name": "Jurisdiction Co", "retentionDays": 1825})
    return mint_key("cus_jur", live=False)


def _auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _select(jurisdictions_: list[str]):
    return client.patch("/d/settings", json={"compliance_jurisdictions": jurisdictions_}, headers=ADMIN)


# ---------- the rules themselves ----------

def test_no_selection_binds_nobody():
    """Shipping this registry must not retroactively invalidate every level and
    retention setting already in the system."""
    assert jurisdictions.effective([]) == []
    assert jurisdictions.rules_for([]) == []
    assert jurisdictions.violations({"steps": [], "documents": []}, []) == []


def test_selecting_one_jurisdiction_pulls_in_the_baseline():
    assert jurisdictions.effective(["BD"]) == ["BD", "FATF"]
    assert {r["jurisdiction"] for r in jurisdictions.rules_for(["BD"])} == {"BD", "FATF"}


def test_seeding_never_overwrites_an_operator_edit():
    """The table is the source of truth; a deploy must not undo a correction."""
    jurisdictions.rules_for(["BD"])  # force the seed
    edited = {**store().get("jurisdictionRules", "SG"), "retention_min_days": 2555}
    store().put("jurisdictionRules", "SG", edited)

    jurisdictions._seeded = False  # simulate the next cold start
    jurisdictions.rules_for(["SG"])

    assert store().get("jurisdictionRules", "SG")["retention_min_days"] == 2555


def test_violations_name_the_rule_they_broke():
    rules = jurisdictions.rules_for(["BD"])
    broken = jurisdictions.violations({"steps": ["document", "face"], "documents": ["bd_dl"]}, rules)

    assert any("screening" in m and "Bangladesh (BD)" in m for m in broken), broken
    assert any("bd_nid_smart" in m for m in broken), broken


def test_one_accepted_document_class_is_enough():
    """required_doc_classes is "at least one of these", not "all of these" — a
    regulator wants an acceptable identity document, not every one of them."""
    rules = jurisdictions.rules_for(["BD"])
    assert jurisdictions.violations(COMPLIANT_LEVEL, rules) == []


def test_retention_floor_is_the_strictest_of_the_applicable_rules():
    assert jurisdictions.retention_floor(jurisdictions.rules_for(["BD"])) == 1825
    assert jurisdictions.retention_floor([]) == 0


# ---------- /d/settings ----------

def test_admin_can_select_jurisdictions(key):
    r = _select(["bd"])          # normalized to upper case
    assert r.status_code == 200, r.text
    assert r.json()["compliance_jurisdictions"] == ["BD"]
    assert r.json()["retention_min_days"] == 1825
    assert client.get("/d/settings", headers=ADMIN).json()["compliance_jurisdictions"] == ["BD"]


def test_a_viewer_cannot_select_jurisdictions(key, monkeypatch):
    """Local mode hands every caller the admin role, so the role gate itself is
    what is under test here — not the claim plumbing."""
    monkeypatch.setattr(dashboard, "_dashboard_auth", lambda *a, **k: {"customer_id": "cus_jur", "role": "viewer"})
    r = _select(["BD"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


def test_an_unregistered_jurisdiction_is_refused(key):
    r = _select(["BD", "ZZ"])
    assert r.status_code == 400
    assert "ZZ" in r.json()["error"]["message"]
    # ...and the earlier selection survives a rejected write.
    assert client.get("/d/settings", headers=ADMIN).json()["compliance_jurisdictions"] == ["BD"]


def test_retention_below_the_floor_is_refused(key):
    r = client.patch("/d/settings", json={"retention_days": 90}, headers=ADMIN)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "jurisdiction_rule"
    assert "1825" in r.json()["error"]["message"]


def test_dropping_the_jurisdiction_and_lowering_retention_together_is_allowed(key):
    """The two constrain each other, so they are checked as a pair after both
    land — leaving a market and shortening retention is one decision."""
    r = client.patch("/d/settings", json={"compliance_jurisdictions": [], "retention_days": 90}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["retention_days"] == 90 and r.json()["retention_min_days"] == 0

    # Restore for the level tests below — retention first, or re-selecting BD
    # trips the very floor this test just proved. Asserted rather than assumed:
    # a silent 400 here would leave every test after it running unbound.
    assert client.patch("/d/settings", json={"retention_days": 1825}, headers=ADMIN).status_code == 200
    assert _select(["BD"]).status_code == 200


# ---------- level validation ----------

def test_a_level_breaking_a_rule_is_refused_and_says_which(key):
    r = client.post("/v1/levels", json={**COMPLIANT_LEVEL, "steps": ["document", "face"]}, headers=_auth(key))

    assert r.status_code == 400
    error = r.json()["error"]
    assert error["code"] == "jurisdiction_rule"
    assert "Bangladesh (BD)" in error["message"] and "screening" in error["message"]
    assert error["violations"]


def test_a_level_with_no_accepted_document_class_is_refused(key):
    r = client.post("/v1/levels", json={**COMPLIANT_LEVEL, "documents": ["bd_dl"]}, headers=_auth(key))
    assert r.status_code == 400 and "bd_nid_smart" in r.json()["error"]["message"]


def test_a_compliant_level_is_created(key):
    r = client.post("/v1/levels", json=COMPLIANT_LEVEL, headers=_auth(key))
    assert r.status_code == 201, r.text
    assert r.json()["steps"] == ["document", "face", "screening"]


def test_patching_a_level_out_of_compliance_is_refused(key):
    lid = client.post("/v1/levels", json=COMPLIANT_LEVEL, headers=_auth(key)).json()["id"]

    r = client.patch(f"/v1/levels/{lid}", json={"steps": ["document"]}, headers=_auth(key))

    assert r.status_code == 400 and r.json()["error"]["code"] == "jurisdiction_rule"
    assert store().get("levels", lid)["steps"] == ["document", "face", "screening"], "rejected patch was written anyway"


def test_a_tenant_with_no_jurisdictions_can_still_create_a_bare_level():
    store().put("customers", "cus_nojur", {"name": "No Rules", "retentionDays": 90})
    bare = mint_key("cus_nojur", live=False)

    r = client.post("/v1/levels", json={"name": "bare", "documents": ["passport"], "steps": ["document"]},
                    headers=_auth(bare))

    assert r.status_code == 201, r.text


# ---------- GET /v1/compliance/rules ----------

def test_rules_endpoint_returns_exactly_the_effective_rules(key):
    r = client.get("/v1/compliance/rules", headers=_auth(key))

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["selected"] == ["BD"]
    assert [rule["jurisdiction"] for rule in body["data"]] == ["BD", "FATF"]
    bd = next(rule for rule in body["data"] if rule["jurisdiction"] == "BD")
    assert "screening" in bd["required_steps"] and bd["retention_min_days"] == 1825
    assert bd["notes"]


def test_rules_endpoint_needs_the_compliance_scope(key):
    narrow = mint_key("cus_jur", live=False, scopes=["levels"])
    r = client.get("/v1/compliance/rules", headers=_auth(narrow))
    assert r.status_code == 403 and r.json()["error"]["code"] == "insufficient_scope"


# ---------- the selection is validated against existing levels ----------

def test_selecting_a_jurisdiction_your_levels_break_is_refused():
    """G5.4 validated level writes against the selection but never the reverse,
    so a tenant could declare a market and be silently non-compliant on every
    level already in place — with verifications skipping the screening step
    that market requires."""
    store().put("customers", "cus_pre", {"name": "Pre-existing", "retentionDays": 1825})
    key = mint_key("cus_pre", live=False)
    admin = {"X-Dev-Customer": "cus_pre"}

    # A level created while no jurisdiction was selected: legal at the time.
    lid = client.post("/v1/levels", json={"name": "loose", "documents": ["bd_dl"], "steps": ["document"]},
                      headers=_auth(key)).json()["id"]

    r = client.patch("/d/settings", json={"compliance_jurisdictions": ["BD"]}, headers=admin)

    assert r.status_code == 400
    error = r.json()["error"]
    assert error["code"] == "jurisdiction_rule"
    assert lid in error["message"] and "screening" in error["message"]
    assert [lv["level"] for lv in error["levels"]] == [lid]
    # The selection must not have been written despite the refusal.
    assert client.get("/d/settings", headers=admin).json()["compliance_jurisdictions"] == []


def test_fixing_the_level_lets_the_selection_through():
    store().put("customers", "cus_fix", {"name": "Fixable", "retentionDays": 1825})
    key = mint_key("cus_fix", live=False)
    admin = {"X-Dev-Customer": "cus_fix"}
    lid = client.post("/v1/levels", json={"name": "loose", "documents": ["bd_dl"], "steps": ["document"]},
                      headers=_auth(key)).json()["id"]
    assert client.patch("/d/settings", json={"compliance_jurisdictions": ["BD"]}, headers=admin).status_code == 400

    client.patch(f"/v1/levels/{lid}", json={"documents": ["bd_nid_smart"],
                                            "steps": ["document", "face", "screening"]}, headers=_auth(key))

    r = client.patch("/d/settings", json={"compliance_jurisdictions": ["BD"]}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["compliance_jurisdictions"] == ["BD"]


def test_every_offending_level_is_named_not_just_the_first():
    """The reply is a work list: an operator adopting a market wants all of it."""
    store().put("customers", "cus_many", {"name": "Many", "retentionDays": 1825})
    key = mint_key("cus_many", live=False)
    ids = sorted(
        client.post("/v1/levels", json={"name": f"l{i}", "documents": ["bd_dl"], "steps": ["document"]},
                    headers=_auth(key)).json()["id"]
        for i in range(3)
    )

    r = client.patch("/d/settings", json={"compliance_jurisdictions": ["BD"]},
                     headers={"X-Dev-Customer": "cus_many"})

    assert r.status_code == 400
    assert [lv["level"] for lv in r.json()["error"]["levels"]] == ids


def test_an_unrelated_settings_change_is_not_blocked_by_a_stale_level():
    """Only the selection write is gated. Blocking a notification-email change
    because of a level it has nothing to do with would be its own bug."""
    store().put("customers", "cus_unrel", {"name": "Unrelated", "retentionDays": 1825,
                                           "compliance_jurisdictions": ["BD"]})
    key = mint_key("cus_unrel", live=False)
    store().put("levels", "lv_unrel_bad", {
        "id": "lv_unrel_bad", "customer_id": "cus_unrel", "documents": ["bd_dl"],
        "steps": ["document"], "thresholds": {}, "auto_approve": True,
    })

    r = client.patch("/d/settings", json={"review_alert_email": "ops@example.com"},
                     headers={"X-Dev-Customer": "cus_unrel"})

    assert r.status_code == 200, r.text
