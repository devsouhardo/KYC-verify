"""Tenant white-label theme (G10.3): logo + brand colors applied to the hosted
journey and the applicant result email. Gated by billing.require_feature —
see app/billing/plans.py for why 'white_label' exists and what it's worth on
each plan. Storage: the shared assets bucket (non-PII, no retention rule),
under logos/<customer_id>/logo.<ext> — deterministic so a re-upload overwrites
rather than accumulating orphaned files."""

import re

from app.config import settings
from app.storage import objects

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# Anything that would let an uploaded SVG execute script or reach outside its
# own markup when an applicant's browser renders it: <script>, <foreignObject>
# (arbitrary embedded HTML/XHTML), event-handler attributes, javascript: URIs,
# and DOCTYPE/ENTITY (XXE / entity-expansion tricks). One tenant's "logo" is
# never trusted enough to run in another applicant's session, so any of these
# rejects the whole file rather than trying to strip just the offending part —
# a sanitizer that misses one obfuscation is worse than none.
_SVG_DANGEROUS = re.compile(rb"<\s*script|foreignobject|javascript:|on\w+\s*=|<!doctype|<!entity", re.IGNORECASE)

# Long-lived: an emailed logo has to keep rendering whenever the applicant
# opens the message, not just within the short window a browser session
# refreshes its own signed URLs. 7 days is the V4 signing maximum.
EMAIL_LOGO_TTL_S = 7 * 24 * 3600


def valid_hex_color(value: str) -> bool:
    return bool(HEX_COLOR.fullmatch(value))


def is_png(data: bytes) -> bool:
    return data.startswith(PNG_MAGIC)


def is_svg(data: bytes) -> bool:
    return b"<svg" in data[:2048].lower()


def svg_is_safe(data: bytes) -> bool:
    return not _SVG_DANGEROUS.search(data)


def _logo_path(customer_id: str, ext: str) -> str:
    return f"logos/{customer_id}/logo.{ext}"


def write_logo(customer_id: str, ext: str, data: bytes) -> None:
    content_type = "image/png" if ext == "png" else "image/svg+xml"
    objects().write(settings().assets_bucket, _logo_path(customer_id, ext), data, content_type=content_type)


def logo_url(customer_id: str, theme: dict, *, ttl_s: int | None = None) -> str | None:
    ext = theme.get("logo_ext")
    if not ext:
        return None
    return objects().signed_get_url(settings().assets_bucket, _logo_path(customer_id, ext), ttl_s=ttl_s)


def dashboard_theme(customer_id: str, doc: dict) -> dict:
    """What GET/PATCH /d/settings shows the tenant, regardless of plan — an
    admin who can't afford the feature yet should still see what they'd be
    setting, same as every other plan-gated field in this file."""
    t = doc.get("theme", {})
    return {
        "logo_url": logo_url(customer_id, t),
        "primary_color": t.get("primary_color"),
        "accent_color": t.get("accent_color"),
    }


def journey_theme(customer_id: str, customer: dict) -> dict:
    """What GET /j/session hands the applicant's browser. Withheld entirely
    when the plan doesn't include white_label — belt-and-suspenders alongside
    the PATCH gate, so a downgraded tenant's stale theme data stops rendering
    immediately rather than waiting for someone to clear it."""
    from app import billing

    if not billing.has_feature(customer, "white_label"):
        return {"logo_url": None, "primary_color": None, "accent_color": None, "white_label": False}
    t = customer.get("theme", {})
    return {
        "logo_url": logo_url(customer_id, t),
        "primary_color": t.get("primary_color"),
        "accent_color": t.get("accent_color"),
        "white_label": True,
    }


def email_theme(customer_id: str, customer: dict) -> dict:
    """Same shape, long-lived logo URL, for the applicant result email."""
    from app import billing

    if not billing.has_feature(customer, "white_label"):
        return {"logo_url": None, "primary_color": None}
    t = customer.get("theme", {})
    return {
        "logo_url": logo_url(customer_id, t, ttl_s=EMAIL_LOGO_TTL_S),
        "primary_color": t.get("primary_color"),
    }
