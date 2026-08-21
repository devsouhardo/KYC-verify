"""Billing: the tenant's plan and its Stripe identity (G7).

The plan is ours — a label on the tenant that decides its volume ceiling and
which features it may reach (`plans.py`). The Stripe customer is theirs — an id
we hold so metering and the portal have something to talk to (`stripe_api.py`),
with the nightly usage report in `metering.py`.
"""

from app.billing.plans import (
    DEFAULT_PLAN, FEATURES, PLAN_DEFAULTS, PLANS,
    cap_for, features_for, has_feature, plan_of, require_feature,
)
from app.billing.stripe_api import StripeError, customer_id_for

__all__ = [
    "PLANS", "DEFAULT_PLAN", "plan_of",
    "FEATURES", "PLAN_DEFAULTS", "cap_for", "features_for", "has_feature", "require_feature",
    "StripeError", "customer_id_for",
]
