"""Cron endpoints, called by Cloud Scheduler with an OIDC token. The api
service is publicly invokable (it sits behind the Hosting rewrite), so these
verify the caller's OIDC identity in-app; locally they are open for tests."""

import time

from fastapi import APIRouter, Header, HTTPException

from app import state
from app.config import settings
from app.db import store
from app.erasure import screening_record
from app.storage import objects
from app.webhooks import emit

router = APIRouter(prefix="/internal/cron")


def _require_scheduler(authorization: str = Header(default="")) -> None:
    if settings().local:
        return
    import google.auth.transport.requests
    import google.oauth2.id_token

    try:
        claims = google.oauth2.id_token.verify_oauth2_token(
            authorization.removeprefix("Bearer "),
            google.auth.transport.requests.Request(),
        )
        if not claims.get("email", "").startswith("sa-veritas-scheduler@"):
            raise ValueError("wrong caller")
    except Exception:
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Scheduler only."}})


@router.post("/expire")
def expire_stale(authorization: str = Header(default="")):
    """Sweep expirable sessions past expiry (status+expires_at_epoch index).
    Review/deciding sessions are excluded — they never expire under an operator."""
    _require_scheduler(authorization)
    expired = 0
    for doc in store().sweep_sessions(before_epoch=time.time(), statuses=sorted(state.EXPIRABLE)):
        d = state.transition(store(), doc["id"], state.EXPIRED)
        emit(d["customer_id"], "verification.expired", {"session_id": doc["id"], "reference": d["reference"], "status": d["status"]}, live=d.get("live", True))
        expired += 1
    return {"expired": expired}


@router.post("/report-usage")
def report_usage(authorization: str = Header(default="")):
    """Nightly: month-to-date usage per tenant, pushed at Stripe (G7.2).

    Idempotent by construction — see app/billing/metering.py — so a Scheduler
    retry, or a manual re-run after a bad night, costs nothing."""
    from app.billing.metering import report_usage as run

    _require_scheduler(authorization)
    return run()


@router.post("/purge-sandbox")
def purge_sandbox(authorization: str = Header(default="")):
    """Nightly: sandbox (test-key) sessions are purged after expiry (API doc)."""
    from app.erasure import erase_session

    _require_scheduler(authorization)
    purged = 0
    for doc in store().sweep_sessions(before_epoch=time.time(), live=False, unerased=True):
        erase_session(doc["id"], actor="sandbox_purge", notify=False)
        purged += 1
    return {"purged": purged}


@router.post("/retention")
def retention_sweep(authorization: str = Header(default="")):
    """Delete evidence past each customer's retentionDays (data-protection
    doc). GCS lifecycle rules are the raw-uploads backstop regardless."""
    _require_scheduler(authorization)
    swept = 0
    # ponytail: candidates = every unerased session already past expiry (the
    # live retention window, ~retentionDays of docs); per-customer cutoff and
    # terminal-status checks happen client-side since they can't share one query.
    for doc in store().sweep_sessions(before_epoch=time.time(), unerased=True):
        if doc["status"] not in state.TERMINAL:
            continue
        customer = store().get("customers", doc["customer_id"]) or {}
        retention_s = customer.get("retentionDays", 90) * 86400
        if time.time() - doc["expires_at_epoch"] > retention_s:
            sid = doc["id"]
            objects().delete_prefix(settings().evidence_bucket, f"{sid}/")
            # The screening record is kept but stripped, exactly as the
            # erasure path strips it: what it proves (that we screened, against
            # which lists, and what came back) is the AML obligation, while the
            # name and date of birth we searched are the applicant's own and go
            # with the rest of their data. Clearing extraction and leaving them
            # here would mark the session erased over a copy of the name.
            store().update_session(sid, lambda d: {
                **d, "extraction": {}, "face": {}, "signals": {}, "erased": True,
                **({"screening": screening_record(d["screening"])} if d.get("screening") else {}),
            })
            store().append_event(sid, {"type": "erasure", "actor": "retention_sweep"})
            swept += 1
    return {"swept": swept}


@router.post("/analytics-refresh")
def analytics_refresh(authorization: str = Header(default="")):
    """Nightly tenant/day dashboard rollup. Materialized-view refresh is a
    complete replacement, so Scheduler retries are idempotent."""
    _require_scheduler(authorization)
    return {"tenant_days": store().refresh_analytics()}


# The api container runs on 512Mi (main.tf). The largest real list is OFAC's SDN
# at roughly 30 MB, so 64 MiB is double the headroom it needs and an eighth of
# the container — while an uncapped read of a hostile or broken response is an
# OOM with no upper bound at all. A list that genuinely outgrows this fails the
# refresh loudly and trips the staleness alert, which is the visible failure.
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024


def _fetch(url: str, timeout: int = 120, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:
    """Isolated so the tests can hand the refresh fixture bytes instead of
    reaching the network. Callers that make several fetches in one request pass
    a smaller budget — the Cloud Run timeout is shared by all of them.

    Streamed rather than read whole, so the cap is enforced as the bytes arrive
    instead of after the container has already swallowed them."""
    import httpx

    chunks: list[bytes] = []
    total = 0
    with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"refusing a response over {max_bytes} bytes from {url}")
            chunks.append(chunk)
    return b"".join(chunks)


@router.post("/geoip-refresh")
def geoip_refresh(authorization: str = Header(default="")):
    """Weekly: rebuild the ip2asn table and the hosting/VPN ASN sets behind
    G3.2's network lookup (app/risk/network.py) into the assets bucket.

    Deliberately not fail-open — unlike the lookup itself, nobody is waiting on
    this, so a bad fetch should surface as a failed Scheduler run and retry
    rather than quietly leaving a stale table in place."""
    import json

    from app.risk import network

    _require_scheduler(authorization)
    bucket = settings().assets_bucket
    rows = network.parse_ip2asn(_fetch(network.IP2ASN_URL))
    blob = network.pack_table(rows)
    table = network.AsnTable.unpack(blob)  # refuse to publish a table we can't read back
    objects().write(bucket, network.TABLE_PATH, blob)

    datacenter = sorted(set(network.parse_bad_asns(_fetch(network.BAD_ASN_URL))) | network.DEFAULT_DATACENTER_ASNS)
    sets = {"datacenter": datacenter, "vpn": sorted(network.DEFAULT_VPN_ASNS)}
    objects().write(bucket, network.ASN_SETS_PATH, json.dumps(sets).encode())

    network.reset_cache()
    return {"ranges": table.count, "datacenter_asns": len(datacenter), "bytes": len(blob)}


# A list that has never loaded is infinitely stale; reporting it as a very
# large age keeps the freshness gauge one number instead of a number plus a
# special case the alert would have to know about.
NEVER_LOADED_AGE_H = 9999.0

# Three downloads share one Cloud Run request (timeout 300s in main.tf), so the
# default 120s budget would let a single hung source eat the whole request and
# take the other two lists down with it — the exact outcome the per-list
# fail-soft below exists to prevent. 3 x 60s leaves room to parse.
WATCHLIST_FETCH_TIMEOUT_S = 60


@router.post("/watchlist-refresh")
def watchlist_refresh(authorization: str = Header(default="")):
    """Daily: reload the free OFAC/UN/EU consolidated lists (G5.1).

    Fail-soft per list — one source being down must not cost the other two
    their refresh — but every list reports its real age afterwards, so a source
    that has been failing quietly still trips the staleness alert instead of
    leaving a stale table looking healthy."""
    import json
    import logging
    from datetime import datetime, timezone

    from app.compliance import lists

    _require_scheduler(authorization)
    log = logging.getLogger("veritas.compliance")
    loaded: dict[str, dict] = {}
    for name, (url, parse) in lists.SOURCES.items():
        try:
            raw = _fetch(url, WATCHLIST_FETCH_TIMEOUT_S)
            loaded[name] = store().load_watchlist(name, lists.version_of(raw), parse(raw))
        except Exception as exc:
            log.warning("watchlist refresh failed for %s: %s", name, exc)

    now = datetime.now(timezone.utc)
    status = {row["list"]: row for row in store().watchlist_status()}
    out = []
    for name in lists.SOURCES:
        row = status.get(name)
        entry = {
            "list": name,
            "rows": row["rows"] if row else 0,
            "reloaded": loaded.get(name, {}).get("reloaded", False),
            "age_hours": round((now - datetime.fromisoformat(row["loaded_at"])).total_seconds() / 3600, 2)
            if row else NEVER_LOADED_AGE_H,
        }
        # One structured line per list. monitoring.tf turns jsonPayload.age_hours
        # into the freshness gauge the staleness alert reads — a plain-text log
        # would arrive as textPayload and the extractor would find nothing.
        print(json.dumps({"event": "watchlist_freshness", **entry}), flush=True)
        out.append(entry)
    return {"lists": out}
