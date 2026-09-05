"""Webhook signing + delivery. Payloads are thin (ids + outcome, no PII).
Signature: Veritas-Signature: t=<unix>,v1=hex(hmac_sha256(secret, f"{t}.{body}")).
Delivery goes through Cloud Tasks in the cloud; locally it is recorded on the
store so tests can assert on it."""

import hashlib
import hmac
import ipaddress
import json
import socket
import time
from datetime import datetime, timezone

from app.config import settings
from app.db import store
from app.ids import new_id


def sign(secret: str, t: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def verify(secret: str, header: str, body: bytes, *, window_s: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    if abs(time.time() - int(parts["t"])) > window_s:
        return False
    expected = sign(secret, int(parts["t"]), body).split("v1=")[1]
    return hmac.compare_digest(parts.get("v1", ""), expected)


def check_host_public(url: str) -> None:
    """SSRF guard (threat model W-2), shared by config time and delivery time.
    Raises ValueError when the URL's host resolves to a private, loopback or
    link-local address — the metadata server, a Cloud SQL proxy, another
    tenant's Cloud Run — and socket.gaierror when it does not resolve at all."""
    host = url.split("//", 1)[1].split("/", 1)[0].split(":")[0]
    for info in socket.getaddrinfo(host, None):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise ValueError(f"{host} resolves to {ip}")


def config_id(customer_id: str, live: bool) -> str:
    """Test and live keys configure independent endpoints (Persona/Sumsub-style
    env split) — a test.ping can never hit a production handler."""
    return f"{customer_id}_{'live' if live else 'test'}"


def emit(customer_id: str, event_type: str, data: dict, *, live: bool) -> dict:
    """Store the event (always — the log is the source of truth), then deliver
    if the customer's config for that environment wants this type."""
    event = {
        "id": new_id("ev"),
        "type": event_type,
        "live": live,
        # Microsecond precision: created_at is also the pagination cursor, so
        # same-second events must still order (and cursor) unambiguously.
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "data": data,
    }
    store().put("events", event["id"], {"customer_id": customer_id, **event})
    deliver(customer_id, event, live=live)
    return event


def deliver(customer_id: str, event: dict, *, live: bool) -> bool:
    """Push one event at the customer's endpoint (used by emit and by
    /v1/events/{id}/redeliver). Honors the config's events filter; test.ping
    always delivers so the test endpoint works regardless of filters."""
    config = store().get("webhookConfig", config_id(customer_id, live)) or store().get("webhookConfig", customer_id)
    if not config or not config.get("url"):
        return False
    wanted = config.get("events") or []
    if wanted and event["type"] not in wanted and event["type"] != "test.ping":
        return False
    try:
        check_host_public(config["url"])
    except ValueError as exc:
        # The host answered public at config time and private now: DNS
        # rebinding. Never post; say so, so #274's event log can count it.
        print(json.dumps({"event": "webhook_blocked", "customer_id": customer_id, "event_id": event["id"], "reason": str(exc)}), flush=True)
        return False
    except (socket.gaierror, IndexError):
        pass  # unresolvable: nothing internal to reach; a dead host surfaces as webhook-dlq
    body = json.dumps(event).encode()
    header = sign(config["secret"], int(time.time()), body)

    if settings().local or not settings().webhook_queue:
        store().put("outbox", event["id"], {"url": config["url"], "signature": header, "body": body.decode()})
        return True

    from google.cloud import tasks_v2  # lazy

    client = tasks_v2.CloudTasksClient()
    client.create_task(
        parent=settings().webhook_queue,
        task={
            "http_request": {
                "http_method": tasks_v2.HttpMethod.POST,
                "url": config["url"],
                "headers": {"Content-Type": "application/json", "Veritas-Signature": header},
                "body": body,
            }
        },
    )
    return True
