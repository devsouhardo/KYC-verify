"""G7.2 — the nightly usage report.

Stripe is a mock transport that behaves like the real one: subscriptions carry
items keyed by price lookup_key, usage records land against an item, and the
summary endpoint answers with a period total. Every assertion is on the request
the job actually built.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.billing import metering, stripe_api
from app.config import settings
from app.db import store
from app.main import app

client = TestClient(app)


class FakeStripe:
    """Just enough Stripe to bill against, and a record of every call."""

    def __init__(self, *, items: dict[str, str], period_total: int | None = 0):
        self.items = items          # lookup_key -> subscription item id
        self.period_total = period_total
        self.calls: list[httpx.Request] = []
        self.usage: list[tuple[str, str, str]] = []   # (item, quantity, idempotency-key)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if path == "/v1/subscriptions":
            return httpx.Response(200, json={"data": [{
                "items": {"data": [
                    {"id": item, "price": {"lookup_key": key}} for key, item in self.items.items()
                ]},
            }]})
        if path.endswith("/usage_records"):
            item = path.split("/")[3]
            form = dict(httpx.QueryParams(request.content.decode()))
            self.usage.append((item, form["quantity"], request.headers["idempotency-key"]))
            return httpx.Response(200, json={"id": "mbur_1", "quantity": form["quantity"]})
        if path.endswith("/usage_record_summaries"):
            if self.period_total is None:
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"data": [{"total_usage": self.period_total}]})
        raise AssertionError(f"unexpected Stripe call: {path}")


@pytest.fixture()
def stripe(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_api_key", "test-api-key-not-a-real-one")

    def install(fake: FakeStripe) -> FakeStripe:
        transport = httpx.MockTransport(fake)
        monkeypatch.setattr(
            stripe_api, "_client",
            lambda: httpx.Client(transport=transport, base_url=settings().stripe_api_base, timeout=5),
        )
        return fake

    return install


def _billable(cid: str, *, sessions: int = 0, fast_pass: int = 0) -> str:
    store().put("customers", cid, {"name": "Metered", "stripe_customer_id": f"cus_stripe_{cid}"})
    for _ in range(sessions):
        store().bump_usage(cid, "sessions_created")
    for _ in range(fast_pass):
        store().bump_usage(cid, "fast_pass_sessions")
    return cid


ITEMS = {"veritas_verification": "si_verif", "veritas_fast_pass": "si_fast"}


def _reported(fake: FakeStripe, cid: str) -> list[tuple[str, str, str]]:
    """This tenant's usage records — (metric, quantity, idempotency key).

    Filtered by tenant because the in-memory store is process-global: every
    billable tenant an earlier test created is still billable in this one, and
    they all report against the same subscription item ids.
    """
    out = []
    for _item, qty, key in fake.usage:
        _, _, tid, metric, _day = key.split("-")
        if tid == cid:
            out.append((metric, qty, key))
    return out


def test_the_job_reports_each_metric_against_its_own_price(stripe):
    fake = stripe(FakeStripe(items=ITEMS, period_total=None))
    cid = _billable("cus_m_both", sessions=7, fast_pass=3)

    out = metering.report_usage()
    assert out["failed"] == []

    # A fast pass is a different price, not a discounted verification.
    assert {metric: qty for metric, qty, _ in _reported(fake, cid)} == {
        "sessions_created": "7", "fast_pass_sessions": "3",
    }
    items = {item for item, _qty, key in fake.usage if f"-{cid}-" in key}
    assert items == {"si_verif", "si_fast"}


def test_a_rerun_on_the_same_day_repeats_the_call_verbatim_so_stripe_records_nothing_new(stripe):
    fake = stripe(FakeStripe(items=ITEMS, period_total=None))
    cid = _billable("cus_m_rerun", sessions=4)

    metering.report_usage()
    after_one = _reported(fake, cid)
    metering.report_usage()
    after_two = _reported(fake, cid)

    assert len(after_two) == 2 * len(after_one), "the second run did call Stripe"
    # ...and said exactly the same thing. Same quantity because the job sends
    # the month-to-date total, same key because it is derived from (tenant,
    # metric, day) — so Stripe answers the second call with the first call's
    # record instead of writing another one.
    assert set(after_two) == set(after_one)
    sessions = next(r for r in after_one if r[0] == "sessions_created")
    assert sessions[1] == "4"
    assert sessions[2].startswith("veritas-usage-cus_m_rerun-sessions_created-")


def test_a_tenant_not_on_a_metered_price_is_skipped_not_failed(stripe):
    fake = stripe(FakeStripe(items={}, period_total=None))
    cid = _billable("cus_m_unsubscribed", sessions=5)
    out = metering.report_usage()
    assert out["failed"] == []
    assert _reported(fake, cid) == []


def test_drift_between_our_total_and_stripes_is_logged_and_returned(stripe, caplog):
    # Stripe insists the period holds 99; we counted 2.
    stripe(FakeStripe(items={"veritas_verification": "si_drift"}, period_total=99))
    cid = _billable("cus_m_drift", sessions=2)

    with caplog.at_level("WARNING"):
        out = metering.report_usage()

    mine = [d for d in out["drift"] if d["customer_id"] == cid]
    assert mine == [{"customer_id": cid, "metric": "sessions_created", "ours": 2, "stripe": 99}]
    assert "usage drift" in caplog.text and "aggregate_usage" in caplog.text


def test_agreement_is_silent(stripe, caplog):
    stripe(FakeStripe(items={"veritas_verification": "si_agree"}, period_total=6))
    cid = _billable("cus_m_agree", sessions=6)
    with caplog.at_level("WARNING"):
        out = metering.report_usage()
    assert [d for d in out["drift"] if d["customer_id"] == cid] == []


def test_one_tenants_failure_does_not_stop_the_others(stripe):
    class Flaky(FakeStripe):
        def __call__(self, request):
            if "cus_stripe_cus_m_broken" in str(request.url):
                self.calls.append(request)
                return httpx.Response(500, json={"error": {"message": "nope"}})
            return super().__call__(request)

    stripe(Flaky(items={"veritas_verification": "si_ok"}, period_total=None))
    _billable("cus_m_broken", sessions=1)
    _billable("cus_m_fine", sessions=9)

    out = metering.report_usage()
    assert any(f["customer_id"] == "cus_m_broken" for f in out["failed"])
    assert out["reported"] >= 1


def test_an_environment_without_billing_does_nothing_rather_than_erroring(monkeypatch):
    monkeypatch.setattr(settings(), "stripe_api_key", "")
    out = metering.report_usage()
    assert out == {"reported": 0, "drift": [], "failed": [], "skipped": "billing not configured"}


def test_the_cron_route_runs_the_job():
    """Local mode leaves the scheduler check open, as the other crons do."""
    r = client.post("/internal/cron/report-usage")
    assert r.status_code == 200
    assert "reported" in r.json()


def test_only_tenants_with_a_stripe_customer_are_billable():
    store().put("customers", "cus_m_nostripe", {"name": "Never billed"})
    _billable("cus_m_hasstripe")
    ids = {t["id"] for t in store().billing_tenants()}
    assert "cus_m_hasstripe" in ids and "cus_m_nostripe" not in ids
    assert all(t["stripe_customer_id"] for t in store().billing_tenants())
