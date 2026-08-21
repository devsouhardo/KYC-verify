"""Stripe's door into the API (G7.1).

Its own path and its own signature check, deliberately apart from the tenant
webhooks in app/webhooks.py: those are outbound and signed with a secret the
tenant chose, this one is inbound and verified against a secret Stripe issued
for this endpoint. Sharing either the path or the verifier would mean one
compromised tenant secret speaks for Stripe.
"""

import hashlib
import hmac
import json
import time

from fastapi import APIRouter, Header, HTTPException, Request

from app.config import settings
from app.db import store

router = APIRouter(prefix="/billing")

# How far a timestamp may sit from now. Stripe's own recommended default;
# short enough that a captured request stops being replayable quickly.
TOLERANCE_S = 300


def verify(secret: str, header: str, body: bytes, *, tolerance_s: int = TOLERANCE_S) -> bool:
    """Check a `Stripe-Signature` header against the raw body.

    Same scheme as our outbound signature — `t=<unix>,v1=hex(hmac_sha256(secret,
    "<t>.<body>"))` — but not app.webhooks.verify, for one reason: Stripe sends
    *several* `v1=` values while an endpoint secret is being rotated, one per
    live secret, and a parser that folds the header into a dict keeps only the
    last of them. Whichever secret we hold has to be allowed to match any of
    them, or the rotation window is an outage.
    """
    pairs = [p.strip().split("=", 1) for p in header.split(",") if "=" in p]
    stamp = next((v for k, v in pairs if k == "t"), None)
    if stamp is None or not stamp.lstrip("-").isdigit():
        return False
    if abs(time.time() - int(stamp)) > tolerance_s:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(v, expected) for k, v in pairs if k == "v1")


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request, stripe_signature: str = Header(default="")):
    """Record a verified Stripe event, once.

    Recording is the whole job for now: nothing in G7.1 has a subscription to
    act on, and a handler written before there is a thing to handle is a
    handler nobody tests. G7.2 and G7.3 hang the payment-failure and plan-change
    behaviour off these events.
    """
    secret = settings().stripe_webhook_secret
    if not secret:
        # Closed, not open. An endpoint that accepts unverified bodies because
        # it was not configured is worse than one that is plainly switched off.
        raise HTTPException(503, {"error": {"code": "billing_not_configured", "message": "Stripe webhooks are not configured for this environment."}})

    body = await request.body()
    if not verify(secret, stripe_signature, body):
        raise HTTPException(400, {"error": {"code": "invalid_signature", "message": "Stripe signature did not verify."}})

    try:
        event = json.loads(body)
    except ValueError:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Body is not JSON."}})

    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Event has no id."}})
    if store().get("audit", event_id):
        # Stripe retries until it gets a 2xx, so a redelivery is normal traffic,
        # not an error. The event id is the audit row's id precisely so the
        # second copy has nowhere to land.
        return {"received": True, "duplicate": True}

    obj = (event.get("data") or {}).get("object") or {}
    store().put("audit", event_id, {
        "type": f"stripe.{event.get('type', 'unknown')}",
        # ponytail: the tenant is resolvable from stripe_customer_id (unique on
        # tenants) but there is no reverse lookup on the Store yet, and G7.1 has
        # nothing that reads this back. Add customer_by_stripe_id when G7.2
        # needs to attribute a payment failure.
        "customer_id": None,
        "stripe_customer_id": obj.get("customer") if isinstance(obj.get("customer"), str) else None,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    return {"received": True}
