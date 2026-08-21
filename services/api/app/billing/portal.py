"""The Stripe customer portal session (G7.4).

Invoices, receipts, payment methods and plan changes are Stripe's screens, and
they are screens with a payments blast radius. Rebuilding them here would mean
owning PCI-adjacent UI to show a tenant a PDF Stripe already renders. So the
dashboard links out, and this is the link.

Creating the session is also the first thing in the platform that needs a Stripe
customer, which is why G7.1 made that lazy: the record appears the first time a
tenant opens their billing page, not for every sandbox tenant that never bills.
"""

from app.billing import stripe_api
from app.config import settings


def session_url(customer_id: str) -> str:
    """A one-time portal URL for this tenant. Short-lived; never cache it."""
    stripe_customer = stripe_api.customer_id_for(customer_id)
    created = stripe_api.post(
        "/v1/billing_portal/sessions",
        {
            "customer": stripe_customer,
            # Where Stripe sends them back. Fixed, not taken from the request:
            # a return_url a caller can set is an open redirect wearing Stripe's
            # domain on the way out.
            "return_url": f"{settings().verify_base_url.rstrip('/')}/dashboard/billing",
        },
        # No idempotency key: the result is a short-lived URL, so a repeat has
        # no second thing to create, and a key derived from the tenant would
        # hand them back yesterday's expired session.
    )
    url = created.get("url")
    if not url:
        raise stripe_api.StripeError("Stripe returned a portal session without a url.")
    return url
