"""G7.1 — the tenant's plan and its Stripe identity.

Stripe is never called for real: the client's transport is swapped for one that
answers from this file, so what gets asserted is the request the module itself
builds — path, form body, idempotency key — rather than a mock's idea of it.
"""

import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import billing
from app.billing import stripe_api, webhook
from app.config import settings
from app.db import store
from app.main import app

client = TestClient(app)

WHSEC = "whsec_test_secret"


@pytest.fixture()
def stripe(monkeypatch):
    """A Stripe that records what it was sent and answers like the real one."""
    monkeypatch.setattr(settings(), "stripe_api_key", "test-api-key-not-a-real-one")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"id": f"cus_stripe{len(calls)}", "object": "customer"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        stripe_api, "_client",
        lambda: httpx.Client(transport=transport, base_url=settings().stripe_api_base, timeout=5),
    )
    return calls


def _tenant(cid: str, **doc) -> str:
    store().put("customers", cid, {"name": "Acme", "retentionDays": 90, **doc})
    return cid


def _signed(body: bytes, secret: str = WHSEC, *, at: int | None = None) -> str:
    t = int(time.time()) if at is None else at
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def _event(event_id: str, event_type: str = "invoice.payment_failed", customer: str = "cus_stripe1") -> bytes:
    return json.dumps({
        "id": event_id, "object": "event", "type": event_type,
        "data": {"object": {"id": "in_1", "customer": customer}},
    }).encode()


# ---------- plan ----------

def test_plan_defaults_to_starter_and_an_unknown_one_reads_as_the_default():
    assert billing.plan_of({}) == "starter"
    assert billing.plan_of({"plan": "growth"}) == "growth"
    # A value the DDL check should have stopped must not take a request down.
    assert billing.plan_of({"plan": "platinum"}) == "starter"


def test_the_plan_list_and_the_ddl_check_agree():
    """Two places name the three plans; a third value added to one and not the
    other is a row the app accepts and Postgres rejects."""
    from pathlib import Path

    sql = (Path(__file__).parents[3] / "migrations" / "0001_init.sql").read_text()
    in_sql = sql.split("CHECK (plan IN (", 1)[1].split("))", 1)[0]
    assert sorted(v.strip("' ") for v in in_sql.split(",")) == sorted(billing.PLANS)


# ---------- lazy Stripe customer ----------

def test_the_first_billing_action_creates_the_customer_and_the_second_reuses_it(stripe):
    cid = _tenant("cus_bill_lazy")

    first = billing.customer_id_for(cid)
    assert first == "cus_stripe1"
    assert len(stripe) == 1

    request = stripe[0]
    assert request.method == "POST" and request.url.path == "/v1/customers"
    assert request.headers["authorization"] == "Bearer test-api-key-not-a-real-one"
    # Derived from the tenant, never random: a retry of this exact call has to
    # be the same call to Stripe, or a crash mid-create mints a second customer.
    assert request.headers["idempotency-key"] == f"veritas-customer-{cid}"
    assert dict(httpx.QueryParams(request.content.decode())) == {
        "name": "Acme", "metadata[veritas_customer_id]": cid,
    }

    # Second billing action: the id is on the tenant, so there is nothing to ask.
    assert billing.customer_id_for(cid) == "cus_stripe1"
    assert len(stripe) == 1
    assert store().get("customers", cid)["stripe_customer_id"] == "cus_stripe1"


def test_an_existing_stripe_id_is_never_re_created(stripe):
    cid = _tenant("cus_bill_known", stripe_customer_id="cus_already_there")
    assert billing.customer_id_for(cid) == "cus_already_there"
    assert stripe == []


def test_billing_without_a_configured_key_refuses_rather_than_calling(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_api_key", "")
    _tenant("cus_bill_unconfigured")
    with pytest.raises(billing.StripeError):
        billing.customer_id_for("cus_bill_unconfigured")


def test_an_unknown_tenant_is_an_error_not_a_new_stripe_customer(stripe):
    with pytest.raises(billing.StripeError):
        billing.customer_id_for("cus_does_not_exist")
    assert stripe == []


def test_a_stripe_failure_does_not_leave_a_half_written_tenant(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_api_key", "test-api-key-not-a-real-one")
    transport = httpx.MockTransport(lambda r: httpx.Response(402, json={"error": {"message": "card"}}))
    monkeypatch.setattr(stripe_api, "_client", lambda: httpx.Client(transport=transport, base_url="https://api.stripe.com"))
    cid = _tenant("cus_bill_fails")
    with pytest.raises(billing.StripeError):
        billing.customer_id_for(cid)
    assert "stripe_customer_id" not in store().get("customers", cid)


# ---------- inbound webhook ----------

def test_an_unsigned_or_wrongly_signed_event_is_rejected(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_webhook_secret", WHSEC)
    body = _event("evt_reject")

    assert client.post("/billing/stripe/webhook", content=body).status_code == 400
    assert client.post("/billing/stripe/webhook", content=body,
                       headers={"Stripe-Signature": _signed(body, "whsec_someone_elses")}).status_code == 400
    # Right secret, wrong body — the signature covers the bytes, not the header.
    assert client.post("/billing/stripe/webhook", content=_event("evt_other"),
                       headers={"Stripe-Signature": _signed(body)}).status_code == 400
    assert store().get("audit", "evt_reject") is None


def test_a_stale_timestamp_is_rejected_even_with_a_valid_mac(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_webhook_secret", WHSEC)
    body = _event("evt_stale")
    old = _signed(body, at=int(time.time()) - webhook.TOLERANCE_S - 60)
    assert client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": old}).status_code == 400


def test_a_signed_event_is_accepted_and_recorded(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_webhook_secret", WHSEC)
    body = _event("evt_good")
    r = client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": _signed(body)})
    assert r.status_code == 200 and r.json() == {"received": True}

    row = store().get("audit", "evt_good")
    assert row["type"] == "stripe.invoice.payment_failed"
    assert row["stripe_customer_id"] == "cus_stripe1"


def test_rotation_sends_several_signatures_and_ours_only_has_to_be_one_of_them(monkeypatch):
    """Stripe signs with every live endpoint secret while one is being rotated.
    Keeping only the last v1 would make the rotation window an outage."""
    monkeypatch.setattr(settings(), "stripe_webhook_secret", WHSEC)
    body = _event("evt_rotating")
    t = int(time.time())
    ours = hmac.new(WHSEC.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    header = f"t={t},v1={ours},v1={'0' * 64}"
    r = client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": header})
    assert r.status_code == 200


def test_a_redelivered_event_lands_once(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_webhook_secret", WHSEC)
    body = _event("evt_twice")
    first = client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": _signed(body)})
    second = client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": _signed(body)})
    assert first.json() == {"received": True}
    assert second.status_code == 200 and second.json() == {"received": True, "duplicate": True}


def test_an_unconfigured_endpoint_is_closed_not_open(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_webhook_secret", "")
    body = _event("evt_unconfigured")
    r = client.post("/billing/stripe/webhook", content=body, headers={"Stripe-Signature": _signed(body)})
    assert r.status_code == 503
    assert store().get("audit", "evt_unconfigured") is None


# ---------- the customer portal (G7.4) ----------

def _portal_stripe(monkeypatch, *, url: str | None = "https://billing.stripe.com/p/session_123", status: int = 200):
    monkeypatch.setattr(settings(), "stripe_api_key", "test-api-key-not-a-real-one")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v1/customers":
            return httpx.Response(200, json={"id": "cus_stripe_portal", "object": "customer"})
        if status >= 400:
            return httpx.Response(status, json={"error": {"message": "no"}})
        return httpx.Response(200, json={"id": "bps_1", "url": url} if url else {"id": "bps_1"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(stripe_api, "_client",
                        lambda: httpx.Client(transport=transport, base_url=settings().stripe_api_base, timeout=5))
    return calls


def test_the_portal_endpoint_returns_a_url_and_creates_the_customer_on_the_way(monkeypatch):
    """Opening the billing page is, for most tenants, the first billing action
    there has ever been — which is the moment G7.1 said the Stripe customer
    should appear."""
    calls = _portal_stripe(monkeypatch)
    store().put("customers", "cus_portal", {"name": "Portal"})

    r = client.post("/d/billing/portal", headers={"X-Dev-Customer": "cus_portal"})
    assert r.status_code == 200
    assert r.json() == {"url": "https://billing.stripe.com/p/session_123"}

    paths = [c.url.path for c in calls]
    assert paths == ["/v1/customers", "/v1/billing_portal/sessions"]
    assert store().get("customers", "cus_portal")["stripe_customer_id"] == "cus_stripe_portal"

    form = dict(httpx.QueryParams(calls[1].content.decode()))
    assert form["customer"] == "cus_stripe_portal"
    # Fixed, not echoed from the request: a caller-set return_url is an open
    # redirect wearing Stripe's domain on the way out.
    assert form["return_url"].endswith("/dashboard/billing")
    # A portal session is a short-lived URL, so there is no second thing a
    # repeat could create, and no key that could hand back an expired one.
    assert "idempotency-key" not in calls[1].headers


def test_a_second_visit_reuses_the_stripe_customer(monkeypatch):
    calls = _portal_stripe(monkeypatch)
    store().put("customers", "cus_portal_2", {"name": "Portal2", "stripe_customer_id": "cus_known"})
    assert client.post("/d/billing/portal", headers={"X-Dev-Customer": "cus_portal_2"}).status_code == 200
    assert [c.url.path for c in calls] == ["/v1/billing_portal/sessions"]


def test_stripe_being_down_is_a_502_not_a_500(monkeypatch):
    """The tenant is told to try again, which is true, rather than being told we
    lost their billing data, which is not."""
    _portal_stripe(monkeypatch, status=503)
    store().put("customers", "cus_portal_3", {"name": "Portal3", "stripe_customer_id": "cus_known3"})
    r = client.post("/d/billing/portal", headers={"X-Dev-Customer": "cus_portal_3"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "billing_unavailable"


def test_a_portal_session_without_a_url_is_an_error_not_an_empty_link(monkeypatch):
    _portal_stripe(monkeypatch, url=None)
    store().put("customers", "cus_portal_4", {"name": "Portal4", "stripe_customer_id": "cus_known4"})
    assert client.post("/d/billing/portal", headers={"X-Dev-Customer": "cus_portal_4"}).status_code == 502


def test_the_portal_needs_billing_configured(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_api_key", "")
    store().put("customers", "cus_portal_5", {"name": "Portal5"})
    assert client.post("/d/billing/portal", headers={"X-Dev-Customer": "cus_portal_5"}).status_code == 502
