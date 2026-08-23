"""G7.3 — what a plan buys, and what happens at its edges.

Two failure shapes that must not be confused: 429 is volume (come back when the
month rolls, or raise the cap), 402 is entitlement (no amount of waiting helps).
"""

import time

import pytest
from fastapi.testclient import TestClient

from app import billing
from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)


@pytest.fixture()
def tenant():
    """A fresh tenant per test — the in-memory store outlives each one.

    Live keys: the cap counts live verifications only, so the sandbox is where
    this feature is *absent* (see the sandbox test at the end of the cap block).
    """
    made = []

    def make(cid: str, **doc) -> str:
        store().put("customers", cid, {"name": "Planned", **doc})
        store().put("levels", f"lv_{cid}", {
            "id": f"lv_{cid}", "customer_id": cid, "documents": ["bd_nid_smart"],
            "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
        })
        made.append(cid)
        return mint_key(cid, live=True)

    yield make
    for cid in made:
        store().put("usage", f"{cid}_{time.strftime('%Y%m')}", {})


def _used(cid: str, n: int) -> None:
    store().put("usage", f"{cid}_{time.strftime('%Y%m')}", {"sessions_created": n})


def _counters(cid: str) -> dict:
    return store().get("usage", f"{cid}_{time.strftime('%Y%m')}") or {}


def _create(key: str, cid: str):
    return client.post("/v1/sessions", json={"level": f"lv_{cid}"}, headers={"Authorization": f"Bearer {key}"})


# ---------- the table ----------

def test_every_plan_answers_every_feature_and_has_a_ceiling():
    assert set(billing.PLAN_DEFAULTS) == set(billing.PLANS)
    for plan, defaults in billing.PLAN_DEFAULTS.items():
        assert set(defaults["features"]) == set(billing.FEATURES), plan
    # Cheapest capped, dearest not — the direction is the product, not a detail.
    assert billing.PLAN_DEFAULTS["starter"]["monthly_cap"] < billing.PLAN_DEFAULTS["growth"]["monthly_cap"]
    assert billing.PLAN_DEFAULTS["enterprise"]["monthly_cap"] is None


# ---------- the cap ----------

def test_a_starter_tenant_at_its_plan_cap_is_refused(tenant):
    cid = "cus_plan_starter"
    key = tenant(cid)                       # no monthly_cap, no plan -> starter
    _used(cid, billing.PLAN_DEFAULTS["starter"]["monthly_cap"])

    r = _create(key, cid)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "usage_cap_exceeded"


def test_one_below_the_plan_cap_still_works(tenant):
    cid = "cus_plan_under"
    key = tenant(cid)
    _used(cid, billing.PLAN_DEFAULTS["starter"]["monthly_cap"] - 1)
    assert _create(key, cid).status_code == 201


def test_an_explicit_override_beats_the_plan_default_upwards(tenant):
    """A starter tenant with a negotiated ceiling gets the ceiling."""
    cid = "cus_plan_over"
    key = tenant(cid, monthly_cap=10_000)
    _used(cid, billing.PLAN_DEFAULTS["starter"]["monthly_cap"] + 50)
    assert _create(key, cid).status_code == 201


def test_an_explicit_override_beats_the_plan_default_downwards(tenant):
    """And an enterprise tenant deliberately held down stays held down."""
    cid = "cus_plan_held"
    key = tenant(cid, plan="enterprise", monthly_cap=3)
    _used(cid, 3)
    r = _create(key, cid)
    assert r.status_code == 429 and r.json()["error"]["code"] == "usage_cap_exceeded"


def test_an_explicit_zero_is_a_cap_of_zero_not_an_absent_one(tenant):
    """`0 or default` would hand a paused tenant their plan's allowance."""
    cid = "cus_plan_zero"
    key = tenant(cid, monthly_cap=0)
    assert billing.cap_for({"monthly_cap": 0}) == 0
    assert _create(key, cid).status_code == 429


def test_enterprise_is_uncapped(tenant):
    cid = "cus_plan_ent"
    key = tenant(cid, plan="enterprise")
    _used(cid, 10_000_000)
    assert _create(key, cid).status_code == 201


def test_a_fast_pass_counts_against_the_cap_too(tenant):
    """The ceiling is the sum of both metered counters, not `sessions_created`.

    They are disjoint since #215, so a tenant running entirely on fast passes
    would otherwise get an unbounded month — a fast pass skips extraction but
    still costs a face call — and the dashboard's "left" figure, which adds
    them, would disagree with the number that actually 429s.
    """
    cid = "cus_plan_fastpass"
    key = tenant(cid)
    cap = billing.PLAN_DEFAULTS["starter"]["monthly_cap"]
    # One short of the cap on the sum; reading either counter alone lets this
    # session through.
    store().put("usage", f"{cid}_{time.strftime('%Y%m')}",
                {"sessions_created": cap - 1, "fast_pass_sessions": 1})
    r = _create(key, cid)
    assert r.status_code == 429 and r.json()["error"]["code"] == "usage_cap_exceeded"


def test_the_batch_check_reads_the_plan_too(tenant):
    """The batch gate is a second call site; a plan that only bound one of them
    would be a cap a bulk caller walks straight past."""
    cid = "cus_plan_batch"
    key = tenant(cid)
    _used(cid, billing.PLAN_DEFAULTS["starter"]["monthly_cap"] - 1)
    r = client.post("/v1/sessions/batch",
                    json={"sessions": [{"level": f"lv_{cid}"} for _ in range(5)]},
                    headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "usage_cap_exceeded"


def test_sandbox_traffic_is_neither_capped_nor_counted(tenant):
    """The deploy gate must not close the door behind itself.

    `e2e/run.sh` replays sandbox journeys on every deploy, so counting them
    walks a tenant into a 429 that fails every later deploy — #149's shape, one
    counter along — and puts test traffic on their invoice besides. A test-key
    verification is stub extraction and canned face scores: no spend to bound.
    """
    cid = "cus_plan_sandbox"
    tenant(cid)
    sandbox = mint_key(cid, live=False)
    over = billing.PLAN_DEFAULTS["starter"]["monthly_cap"] + 100
    _used(cid, over)

    assert _create(sandbox, cid).status_code == 201
    # The batch door is the second call site and has to agree with the first.
    batch = client.post("/v1/sessions/batch",
                        json={"sessions": [{"level": f"lv_{cid}"} for _ in range(5)]},
                        headers={"Authorization": f"Bearer {sandbox}"})
    assert batch.status_code == 200 and batch.json()["created"] == 5
    # Six sandbox sessions later the metered counters have not moved.
    assert _counters(cid) == {"sessions_created": over}


# ---------- the features ----------

def test_a_feature_gated_call_without_the_plan_flag_is_402(tenant):
    from fastapi import HTTPException

    starter = {"plan": "starter"}
    with pytest.raises(HTTPException) as e:
        billing.require_feature(starter, "white_label")
    assert e.value.status_code == 402
    assert e.value.detail["error"]["code"] == "plan_upgrade_required"
    assert "white label" in e.value.detail["error"]["message"]


def test_a_plan_that_includes_the_feature_passes_through():
    assert billing.require_feature({"plan": "growth"}, "flow_builder") is None
    assert billing.has_feature({"plan": "growth"}, "flow_builder")
    assert not billing.has_feature({"plan": "growth"}, "custom_models")


def test_an_unknown_feature_is_a_programming_error_not_a_denial():
    with pytest.raises(KeyError):
        billing.has_feature({"plan": "enterprise"}, "teleportation")


def test_402_and_403_are_the_documented_pair():
    """The error catalog has to carry both, or an integrator reads a 402 as a
    scope problem and mints a new key that changes nothing."""
    from pathlib import Path

    catalog = (Path(__file__).parents[3] / "docs" / "api.html").read_text()
    assert "plan_upgrade_required" in catalog and "<td>402</td>" in catalog
    assert "insufficient_scope" in catalog


# ---------- what the tenant can see ----------

def test_the_dashboard_shows_the_plan_the_effective_cap_and_the_features():
    store().put("customers", "cus_plan_dash", {"name": "Dash", "plan": "growth"})
    r = client.get("/d/settings", headers={"X-Dev-Customer": "cus_plan_dash"})
    assert r.status_code == 200
    body = r.json()
    assert body["plan"] == "growth"
    assert body["effective_monthly_cap"] == billing.PLAN_DEFAULTS["growth"]["monthly_cap"]
    assert body["features"]["white_label"] is True
    # The tenant's own override is still its own field, and still unset here.
    assert body["monthly_cap"] is None


def test_a_tenant_cannot_patch_its_own_plan():
    """The plan follows the subscription, in Stripe. A tenant that could PATCH
    it could hand itself enterprise."""
    store().put("customers", "cus_plan_patch", {"name": "Patch", "plan": "starter"})
    r = client.patch("/d/settings", json={"plan": "enterprise"}, headers={"X-Dev-Customer": "cus_plan_patch"})
    assert r.status_code in (200, 400)
    assert store().get("customers", "cus_plan_patch").get("plan", "starter") == "starter"
    assert client.get("/d/settings", headers={"X-Dev-Customer": "cus_plan_patch"}).json()["plan"] == "starter"
