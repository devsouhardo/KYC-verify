"""Tenant policy and best-effort notification orchestration."""

import logging

from app import state
from app.db import store
from app.notify.delivery import queue_email, queue_sms
from app.notify.templates import applicant_result, review_alert

log = logging.getLogger("veritas.notify")


def tenant_config(customer: dict) -> dict:
    """Stable defaults for old tenants whose metadata predates notifications."""
    configured = (customer.get("metadata") or {}).get("notifications") or {}
    return {
        "notifications_enabled": bool(configured.get("notifications_enabled", False)),
        "review_alert_email": configured.get("review_alert_email", ""),
        "sms_notifications_enabled": bool(configured.get("sms_notifications_enabled", False)),
    }


def notify_session(session: dict) -> int:
    """Queue notifications appropriate for the session's new final state.

    This is deliberately exception-proof: queue/config/template failures are
    logged for operators but the decision has already landed through the CAS.
    """
    try:
        customer = store().get("customers", session["customer_id"]) or {}
        config = tenant_config(customer)
        if not config["notifications_enabled"]:
            return 0

        if session["status"] == state.REVIEW:
            recipient = config["review_alert_email"]
            if not recipient:
                return 0
            message = review_alert(
                customer_name=customer.get("name", ""),
                session_id=session["id"],
                reference=session.get("reference", ""),
            )
            return int(queue_email(recipient, message))

        if session["status"] not in (state.APPROVED, state.DECLINED):
            return 0
        recipient = ((session.get("metadata") or {}).get("notifications") or {})
        email = recipient.get("email", "")
        phone = recipient.get("phone", "")
        from app.theme import email_theme

        branding = email_theme(session["customer_id"], customer)
        message = applicant_result(
            customer_name=customer.get("name", ""),
            outcome=session["status"],
            reference=session.get("reference", ""),
            logo_url=branding["logo_url"],
            primary_color=branding["primary_color"],
        )
        queued = int(bool(email) and queue_email(email, message))
        if config["sms_notifications_enabled"] and phone:
            queued += int(queue_sms(phone, message.text))
        return queued
    except Exception:
        log.warning("notification not queued for %s", session.get("id", "unknown"), exc_info=True)
        return 0
