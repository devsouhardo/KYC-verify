"""Nightly: what each tenant used, pushed at Stripe (G7.2).

Runs over every tenant that has a Stripe customer, reads the month-to-date
counters the API already keeps in the usage table, and reports them as usage
records against the metered subscription items backing them. Verifications and
fast passes are separate metrics because they are separate prices — a fast pass
is a credential presentation and a face match, not a document pipeline, and
billing them at one rate would charge for work nobody did.

Two prices only works because the counters behind them are **disjoint**: a
session bumps `sessions_created` or `fast_pass_sessions`, never both
(`routers/v1.py`, #215). Every line here bills exactly once.

**What is sent is the month-to-date total, with `action=set`**, not the day's
delta. That makes a re-run — the same numbers, set again — arrive at the same
answer, so the job has no memory to keep in step and no window it can miss.
It does mean the metered prices have to aggregate with `last_during_period`;
under `sum` the totals would compound. The reconciliation pass below is what
notices if they don't.
"""

import logging
import time

from app.billing import stripe_api
from app.billing.stripe_api import StripeError
from app.config import settings
from app.db import store

log = logging.getLogger(__name__)

# Our usage metric -> the `lookup_key` on the Stripe price that bills it. Keyed
# on lookup_key rather than a price id stored per tenant, so moving everyone to
# a new price is a change in Stripe and not a migration here.
METERED = {
    "sessions_created": "veritas_verification",
    "fast_pass_sessions": "veritas_fast_pass",
}


def _subscription_items(stripe_customer_id: str) -> dict[str, str]:
    """lookup_key -> subscription item id, for this customer's active subscription."""
    subs = stripe_api.get("/v1/subscriptions", {"customer": stripe_customer_id, "status": "active", "limit": "10"})
    items: dict[str, str] = {}
    for sub in subs.get("data", []):
        for item in (sub.get("items") or {}).get("data", []):
            key = (item.get("price") or {}).get("lookup_key")
            if key:
                items[key] = item["id"]
    return items


def _stripe_total(item_id: str) -> int | None:
    """Stripe's own total for the current period, or None if it won't say."""
    summaries = stripe_api.get(f"/v1/subscription_items/{item_id}/usage_record_summaries", {"limit": "1"})
    data = summaries.get("data") or []
    return data[0].get("total_usage") if data else None


def report_usage() -> dict:
    """Report month-to-date usage for every billable tenant. Idempotent.

    Returns a summary rather than raising on a single tenant's failure: one
    tenant whose subscription is in a state Stripe won't accept usage for must
    not stop the other tenants being billed, and a nightly job that dies
    halfway is a job that silently under-reports.
    """
    if not settings().stripe_api_key:
        # Not an error. An environment without billing runs this cron too.
        return {"reported": 0, "drift": [], "failed": [], "skipped": "billing not configured"}

    at = time.time()
    month = time.strftime("%Y%m", time.gmtime(at))
    day = time.strftime("%Y%m%d", time.gmtime(at))
    reported, drift, failed = 0, [], []

    for tenant in store().billing_tenants():
        tid = tenant["id"]
        try:
            items = _subscription_items(tenant["stripe_customer_id"])
        except StripeError as e:
            failed.append({"customer_id": tid, "error": str(e)})
            log.warning("usage report: cannot read subscriptions for %s: %s", tid, e)
            continue

        usage = store().get("usage", f"{tid}_{month}") or {}
        for metric, lookup_key in METERED.items():
            item_id = items.get(lookup_key)
            if not item_id:
                continue  # this tenant is not on that price
            total = int(usage.get(metric, 0))
            try:
                stripe_api.post(
                    f"/v1/subscription_items/{item_id}/usage_records",
                    {"quantity": str(total), "timestamp": str(int(at)), "action": "set"},
                    # (tenant, metric, day). A second run on the same day is the
                    # same call, so Stripe returns the first record instead of
                    # writing a second one.
                    idempotency_key=f"veritas-usage-{tid}-{metric}-{day}",
                )
                reported += 1
            except StripeError as e:
                failed.append({"customer_id": tid, "metric": metric, "error": str(e)})
                log.warning("usage report: %s %s failed: %s", tid, metric, e)
                continue

            # Reconciliation, after the write rather than before it: what this
            # is really checking is that Stripe agrees the period total is the
            # number we just set. It won't if the price aggregates by sum, and
            # that misconfiguration is invisible from our side any other way.
            try:
                theirs = _stripe_total(item_id)
            except StripeError as e:
                log.warning("usage report: cannot reconcile %s %s: %s", tid, metric, e)
                continue
            if theirs is not None and theirs != total:
                drift.append({"customer_id": tid, "metric": metric, "ours": total, "stripe": theirs})
                log.warning(
                    "usage drift: %s %s ours=%d stripe=%d — check the price's aggregate_usage",
                    tid, metric, total, theirs,
                )

    return {"reported": reported, "drift": drift, "failed": failed}
