"""Billing: the tenant's plan and its Stripe identity (G7.1).

Two things live here and nothing else yet. The plan is ours — a label on the
tenant that the rest of the platform reads. The Stripe customer is theirs — an
id we hold so the metering and portal work later in G7 have something to talk
to. Caps and feature flags derive from the plan in G7.3; this module only says
which plans exist and refuses the ones that don't.
"""

# Ordered cheapest-first; the order is not load-bearing, but a set would make
# the DDL CHECK and this list drift apart unnoticed.
PLANS = ("starter", "growth", "enterprise")
DEFAULT_PLAN = "starter"


def plan_of(customer: dict) -> str:
    """The tenant's plan, defaulting for rows written before plans existed.

    Anything unrecognised reads as the default rather than raising: a plan
    string that somehow got past the DDL check must not take a verification
    down, and the cheapest plan is the safe way to be wrong.
    """
    plan = customer.get("plan")
    return plan if plan in PLANS else DEFAULT_PLAN


from app.billing.stripe_api import StripeError, customer_id_for  # noqa: E402

__all__ = ["PLANS", "DEFAULT_PLAN", "plan_of", "StripeError", "customer_id_for"]
