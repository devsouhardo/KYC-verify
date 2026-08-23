"""What a plan buys: a volume ceiling and a set of features (G7.3).

The table is in code rather than the level config, unlike a threshold. A
threshold is a behavioural knob a tenant's risk appetite moves; a plan is a
commercial fact that changes when a price list changes, and having two tenants
on 'growth' mean different things is exactly what this is meant to prevent.

`customers.monthly_cap` stays, as an override. A negotiated ceiling is a real
thing and it has to beat the plan default in both directions — a starter tenant
allowed more, an enterprise one deliberately held down.
"""

from fastapi import HTTPException

# Ordered cheapest-first; the order is not load-bearing, but a set would let
# this list and the DDL CHECK drift apart unnoticed.
PLANS = ("starter", "growth", "enterprise")
DEFAULT_PLAN = "starter"
FEATURES = ("white_label", "custom_models", "flow_builder")

# monthly_cap None = uncapped.
PLAN_DEFAULTS: dict[str, dict] = {
    "starter": {
        "monthly_cap": 500,
        "features": {"white_label": False, "custom_models": False, "flow_builder": False},
    },
    "growth": {
        "monthly_cap": 5_000,
        "features": {"white_label": True, "custom_models": False, "flow_builder": True},
    },
    "enterprise": {
        "monthly_cap": None,
        "features": {"white_label": True, "custom_models": True, "flow_builder": True},
    },
}

assert set(PLAN_DEFAULTS) == set(PLANS), "every plan needs defaults"
assert all(set(p["features"]) == set(FEATURES) for p in PLAN_DEFAULTS.values()), "every plan answers every feature"


def plan_of(customer: dict) -> str:
    """The tenant's plan, defaulting for rows written before plans existed.

    Anything unrecognised reads as the default rather than raising: a plan
    string that somehow got past the DDL check must not take a verification
    down, and the cheapest plan is the safe way to be wrong.
    """
    plan = customer.get("plan")
    return plan if plan in PLANS else DEFAULT_PLAN


def cap_for(customer: dict) -> int | None:
    """This tenant's monthly verification ceiling, or None for uncapped.

    An explicit `monthly_cap` wins, including an explicit 0 — a tenant paused at
    zero is a thing an operator means, and `0 or default` would quietly hand
    them the plan's allowance instead. Absent means the plan decides.
    """
    override = customer.get("monthly_cap")
    if override is not None:
        return override
    return PLAN_DEFAULTS[plan_of(customer)]["monthly_cap"]


def features_for(customer: dict) -> dict[str, bool]:
    return dict(PLAN_DEFAULTS[plan_of(customer)]["features"])


def has_feature(customer: dict, feature: str) -> bool:
    if feature not in FEATURES:
        raise KeyError(f"unknown feature: {feature}")
    return PLAN_DEFAULTS[plan_of(customer)]["features"][feature]


def require_feature(customer: dict, feature: str) -> None:
    """Gate a call on the tenant's plan. 402, not 403.

    403 is "your credential does not carry this right" — a scope problem the
    caller fixes by minting a better key. This is "your plan does not include
    this", which is fixed by paying for it, and Payment Required says that
    without making an integrator hunt through their key scopes first.

    G10.3 (white-label) and G10.6 (flow builder) are the callers; nothing
    shipped is gated today, because gating something already in a tenant's
    hands would be taking it away, not selling it.
    """
    if not has_feature(customer, feature):
        raise HTTPException(402, {"error": {
            "code": "plan_upgrade_required",
            "message": f"Your plan does not include {feature.replace('_', ' ')}.",
        }})
