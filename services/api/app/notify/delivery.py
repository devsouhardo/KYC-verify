"""Queue provider requests; provider failures happen outside the API request.

Cloud Tasks calls SendGrid or Twilio directly. A provider 5xx therefore uses
the queue retry policy and can never roll back a verification decision. Local
mode records the provider request in an outbox for hermetic tests.
"""

import base64
import json
from urllib.parse import urlencode

from app.config import settings
from app.db import store
from app.ids import new_id
from app.notify.templates import Message

SENDGRID_URL = "https://api.sendgrid.com/v3/mail/send"


def _enqueue(*, provider: str, url: str, headers: dict[str, str], body: bytes) -> bool:
    cfg = settings()
    if cfg.local:
        task_id = new_id("nt")
        store().put("notificationOutbox", task_id, {
            "provider": provider,
            "url": url,
            "headers": {k: v for k, v in headers.items() if k.lower() != "authorization"},
            "body": body.decode(),
        })
        return True
    if not cfg.notification_queue:
        return False

    from google.cloud import tasks_v2  # lazy: local tests need no credentials

    tasks_v2.CloudTasksClient().create_task(
        parent=cfg.notification_queue,
        task={
            "http_request": {
                "http_method": tasks_v2.HttpMethod.POST,
                "url": url,
                "headers": headers,
                "body": body,
            }
        },
    )
    return True


def queue_email(to: str, message: Message) -> bool:
    cfg = settings()
    if not cfg.local and (not cfg.sendgrid_api_key or not cfg.notification_from_email):
        return False
    body = json.dumps({
        "personalizations": [{"to": [{"email": to}]}],
        "from": {"email": cfg.notification_from_email or "notifications@veritas.local", "name": "Veritas"},
        "subject": message.subject,
        "content": [
            {"type": "text/plain", "value": message.text},
            {"type": "text/html", "value": message.html},
        ],
    }, separators=(",", ":")).encode()
    return _enqueue(
        provider="sendgrid",
        url=SENDGRID_URL,
        headers={"Authorization": f"Bearer {cfg.sendgrid_api_key}", "Content-Type": "application/json"},
        body=body,
    )


def queue_sms(to: str, text: str) -> bool:
    cfg = settings()
    if not cfg.twilio_enabled:
        return False
    if not all((cfg.twilio_account_sid, cfg.twilio_auth_token, cfg.twilio_from_number)):
        return False
    auth = base64.b64encode(f"{cfg.twilio_account_sid}:{cfg.twilio_auth_token}".encode()).decode()
    body = urlencode({"To": to, "From": cfg.twilio_from_number, "Body": text}).encode()
    return _enqueue(
        provider="twilio",
        url=f"https://api.twilio.com/2010-04-01/Accounts/{cfg.twilio_account_sid}/Messages.json",
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
        body=body,
    )
