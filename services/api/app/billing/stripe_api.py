"""The tenant's Stripe customer, created the first time billing needs one.

Raw HTTP rather than the `stripe` SDK. SendGrid and Twilio are already wired
this way (app/notify/delivery.py) and the whole surface G7 needs is a handful
of form-encoded POSTs — an SDK here would be the first vendor client in the
repo, carrying its own transport, retry policy and version pins, for that.
Swap it in the day the surface stops being a handful of POSTs.
"""

import httpx

from app.config import settings
from app.db import store


class StripeError(RuntimeError):
    """A Stripe call that did not return what the caller has to have."""


def _client() -> httpx.Client:
    """The HTTP client every Stripe call goes through.

    A function rather than a module-level client so tests can swap the
    transport underneath and still assert on the request this module actually
    builds — headers, form encoding, idempotency key and all.
    """
    return httpx.Client(base_url=settings().stripe_api_base, timeout=15.0)


def post(path: str, form: dict[str, str], *, idempotency_key: str | None = None) -> dict:
    """POST a form-encoded call to Stripe.

    `idempotency_key` is optional because not every POST needs one: it exists so
    a repeat cannot create a second *thing*, and a call whose result is a
    short-lived URL has no second thing to create. Anything that mints or meters
    passes one, derived from what makes the call unique rather than random.
    """
    cfg = settings()
    if not cfg.stripe_api_key:
        raise StripeError("STRIPE_API_KEY is not set; billing is not configured for this environment.")
    headers = {
        "Authorization": f"Bearer {cfg.stripe_api_key}",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    with _client() as client:
        r = client.post(path, data=form, headers=headers)
    if r.status_code >= 400:
        # The message, never the body: a Stripe error body echoes the request,
        # and the request carried the tenant's name.
        raise StripeError(f"Stripe {path} returned {r.status_code}")
    return r.json()


def get(path: str, params: dict[str, str] | None = None) -> dict:
    cfg = settings()
    if not cfg.stripe_api_key:
        raise StripeError("STRIPE_API_KEY is not set; billing is not configured for this environment.")
    with _client() as client:
        r = client.get(path, params=params or {}, headers={"Authorization": f"Bearer {cfg.stripe_api_key}"})
    if r.status_code >= 400:
        raise StripeError(f"Stripe {path} returned {r.status_code}")
    return r.json()


def customer_id_for(customer_id: str) -> str:
    """This tenant's Stripe customer id, creating it on first use.

    Lazily, because most tenants in a sandbox never reach a billing action and
    a Stripe customer for each of them is a record we would then have to keep
    in step with a tenant we never charge.

    Idempotent twice over, which is one more time than it looks like it needs:
    the stored id means the second billing action makes no call at all, and the
    Idempotency-Key — derived from the tenant id, never random — means the
    *first* call is safe to repeat. That covers both the crash between creating
    and persisting, and two concurrent first billing actions: Stripe returns
    the one customer to both instead of minting a second.
    """
    doc = store().get("customers", customer_id)
    if doc is None:
        raise StripeError(f"No such tenant: {customer_id}")
    if doc.get("stripe_customer_id"):
        return doc["stripe_customer_id"]

    created = post(
        "/v1/customers",
        {
            "name": doc.get("name", ""),
            # The link back. Stripe's dashboard is where a payment problem gets
            # looked at, and "which tenant is this" should not need a query.
            "metadata[veritas_customer_id]": customer_id,
        },
        idempotency_key=f"veritas-customer-{customer_id}",
    )
    if not created.get("id"):
        raise StripeError("Stripe created a customer without an id.")
    store().put("customers", customer_id, {**doc, "stripe_customer_id": created["id"]})
    return created["id"]
