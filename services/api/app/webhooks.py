"""Webhook signing + delivery. Payloads are thin (ids + outcome, no PII).
Signature: Veritas-Signature: t=<unix>,v1=hex(hmac_sha256(secret, f"{t}.{body}")).
Delivery goes through Cloud Tasks in the cloud; locally it is recorded on the
store so tests can assert on it."""

import hashlib
import hmac
import json
import time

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


def emit(customer_id: str, event_type: str, data: dict) -> dict:
    """Store the event (always — the log is the source of truth), then deliver
    if the customer's config wants this type."""
    event = {
        "id": new_id("ev"),
        "type": event_type,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "data": data,
    }
    store().put("events", event["id"], {"customer_id": customer_id, **event})
    deliver(customer_id, event)
    return event


def deliver(customer_id: str, event: dict) -> bool:
    """Push one event at the customer's endpoint (used by emit and by
    /v1/events/{id}/redeliver). Honors the config's events filter; test.ping
    always delivers so the test endpoint works regardless of filters."""
    config = store().get("webhookConfig", customer_id)
    if not config or not config.get("url"):
        return False
    wanted = config.get("events") or []
    if wanted and event["type"] not in wanted and event["type"] != "test.ping":
        return False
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
