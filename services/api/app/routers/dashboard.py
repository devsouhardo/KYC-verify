"""Dashboard endpoints (/d/*), Identity Platform ID-token authed. The GUI
reads everything through these endpoints (the list polls) — lists, detail,
evidence URLs, reviewer decisions, insights."""

import logging
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, File, Header, HTTPException, UploadFile

from app import screening, state
from app.auth import security_event
from app.config import settings
from app.db import store
from app.erasure import screening_record
from app.ids import new_id
from app.storage import objects, selfie_frame
from app.webhooks import emit

router = APIRouter(prefix="/d")
log = logging.getLogger("veritas.dashboard")


def _dashboard_auth(authorization: str = "", dev_customer: str = "", dev_role: str = "") -> dict:
    """-> {customer_id, role}. Local mode trusts X-Dev-Customer (and optionally
    X-Dev-Role, default admin, so the /d access matrix is testable hermetically);
    cloud verifies the Firebase/Identity Platform ID token and reads custom claims."""
    if settings().local:
        if not dev_customer:
            raise HTTPException(401, {"error": {"code": "unauthorized", "message": "X-Dev-Customer required locally."}})
        return {"customer_id": dev_customer, "role": dev_role or "admin"}
    if not authorization.startswith("Bearer "):
        security_event("dashboard_auth_failed", reason="missing")
        raise HTTPException(401, {"error": {"code": "unauthorized", "message": "Sign in required."}})
    import google.auth.transport.requests
    import google.oauth2.id_token

    try:
        claims = google.oauth2.id_token.verify_firebase_token(
            authorization.removeprefix("Bearer "),
            google.auth.transport.requests.Request(),
            audience=settings().project,
        )
    except Exception:
        security_event("dashboard_auth_failed", reason="invalid_token")
        raise HTTPException(401, {"error": {"code": "unauthorized", "message": "Sign in required."}})
    if not claims or "customerId" not in claims:
        security_event("dashboard_auth_failed", reason="no_customer_claim", uid=(claims or {}).get("sub"))
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "No customer claim on this account."}})
    _reject_revoked(claims)
    return {"customer_id": claims["customerId"], "role": claims.get("role", "viewer")}


_VALID_SINCE_TTL_S = 60
_valid_since_cache: dict[str, tuple[int, float]] = {}


def _reject_revoked(claims: dict) -> None:
    """S-3 (#275): a token whose signature verifies but that was minted before
    the account's password changed or an admin revoked it is refused. The GUI
    treats the 401 as any other: one forced refresh, then sign-out — and the
    refresh fails too, because revocation also killed the refresh token."""
    if int(claims.get("auth_time", 0)) < _ip_valid_since(claims["sub"]):
        security_event("dashboard_auth_failed", reason="revoked", uid=claims["sub"])
        raise HTTPException(401, {"error": {"code": "unauthorized", "message": "Sign in required."}})


def _ip_valid_since(uid: str) -> int:
    """The account's tokensValidAfterTime — Identity Toolkit's `validSince`,
    epoch seconds, 0 when never revoked. Cached per uid for a minute so the
    dashboard's list polls do not become one admin-API call each; the price is
    that a revocation reaches other Cloud Run instances up to a minute late.
    A lookup failure is a 401, not a pass: the same fail-closed answer the
    signature check gives when it cannot verify."""
    hit = _valid_since_cache.get(uid)
    if hit and time.monotonic() - hit[1] < _VALID_SINCE_TTL_S:
        return hit[0]
    import httpx

    try:
        headers, project = _ip_headers()
        r = httpx.post(f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:lookup", headers=headers, json={"localId": [uid]})
        r.raise_for_status()
        users = r.json().get("users", [])
    except Exception:
        raise HTTPException(401, {"error": {"code": "unauthorized", "message": "Sign in required."}})
    since = int(users[0].get("validSince", 0)) if users else 0
    _valid_since_cache[uid] = (since, time.monotonic())
    return since


def _auth(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")) -> dict:
    return _dashboard_auth(authorization, x_dev_customer)


class CreateLinkBody(dict):
    pass


@router.post("/sessions/create", status_code=201)
def create_link(body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Create a hosted verification link from the dashboard (the old product's
    'create link' flow). Dashboard-created sessions are live."""
    from app.routers.v1 import CreateSession, create_session_for

    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] not in ("admin", "reviewer"):
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Reviewer role required."}})
    return create_session_for(user["customer_id"], True, CreateSession(**body))


@router.get("/settings")
def get_settings(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    from app.notify.service import tenant_config

    user = _dashboard_auth(authorization, x_dev_customer)
    doc = store().get("customers", user["customer_id"]) or {}
    return {
        "name": doc.get("name", ""),
        "redirect_domains": doc.get("redirect_domains", []),
        "retention_days": doc.get("retentionDays", 90),
        "monthly_cap": doc.get("monthly_cap"),
        **_plan_settings(doc),
        "review_sla_hours": _review_sla_hours(user["customer_id"]),
        **_compliance_settings(doc),
        **tenant_config(doc),
        **_theme_settings(user["customer_id"], doc),
    }


@router.patch("/settings")
def patch_settings(body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Tenant self-service (admin): the redirect_url allowlist, evidence
    retention, and the monthly spend cap — previously console-only."""
    import re

    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    doc = store().get("customers", user["customer_id"])
    if not doc:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such customer."}})

    if "redirect_domains" in body:
        domains = body["redirect_domains"]
        if not isinstance(domains, list) or not all(
            isinstance(d, str) and re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", d)
            for d in domains
        ):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "redirect_domains must be bare hostnames (no scheme or path)."}})
        doc["redirect_domains"] = domains
    if "retention_days" in body:
        if not isinstance(body["retention_days"], int) or not 1 <= body["retention_days"] <= 3650:
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "retention_days must be 1-3650."}})
        doc["retentionDays"] = body["retention_days"]
    if "monthly_cap" in body:
        cap = body["monthly_cap"]
        if cap is not None and (not isinstance(cap, int) or cap < 0):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "monthly_cap must be a non-negative integer or null."}})
        if cap is None:
            doc.pop("monthly_cap", None)
        else:
            doc["monthly_cap"] = cap
    if "review_sla_hours" in body:
        sla = body["review_sla_hours"]
        if sla is not None and (not isinstance(sla, (int, float)) or isinstance(sla, bool) or sla <= 0):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "review_sla_hours must be a positive number or null."}})
        if sla is None:
            doc.pop("review_sla_hours", None)
        else:
            doc["review_sla_hours"] = sla
    if "notifications_enabled" in body and not isinstance(body["notifications_enabled"], bool):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "notifications_enabled must be a boolean."}})
    if "sms_notifications_enabled" in body and not isinstance(body["sms_notifications_enabled"], bool):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "sms_notifications_enabled must be a boolean."}})
    if "review_alert_email" in body:
        email = body["review_alert_email"]
        if not isinstance(email, str) or len(email) > 254 or (email and (email.count("@") != 1 or "." not in email.rsplit("@", 1)[1])):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "review_alert_email must be a valid email address or empty."}})
    if "compliance_jurisdictions" in body:
        doc["compliance_jurisdictions"] = _validated_jurisdictions(body["compliance_jurisdictions"])
        # Only when the selection itself is being written: an unrelated settings
        # change must not be blocked by a level it has nothing to do with.
        _check_existing_levels(user["customer_id"], doc)
    if {"primary_color", "accent_color"} & body.keys():
        _apply_theme_colors(doc, body)
    # Retention and jurisdictions constrain each other, so check the pair after
    # both have been applied — lowering retention and dropping the jurisdiction
    # that required it is a legitimate single request.
    _check_retention_floor(doc)

    notification_fields = {"notifications_enabled", "review_alert_email", "sms_notifications_enabled"}
    if notification_fields & body.keys():
        metadata = doc.setdefault("metadata", {})
        configured = metadata.setdefault("notifications", {})
        configured.update({k: body[k].strip() if k == "review_alert_email" else body[k] for k in notification_fields & body.keys()})

    store().put("customers", user["customer_id"], doc)
    store().append_event("settings", {"type": "settings_changed", "customer_id": user["customer_id"], "fields": sorted(set(body) & {"redirect_domains", "retention_days", "monthly_cap", "review_sla_hours", "compliance_jurisdictions", "primary_color", "accent_color", *notification_fields})})
    from app.notify.service import tenant_config

    return {
        "name": doc.get("name", ""),
        "redirect_domains": doc.get("redirect_domains", []),
        "retention_days": doc.get("retentionDays", 90),
        "monthly_cap": doc.get("monthly_cap"),
        **_plan_settings(doc),
        "review_sla_hours": _review_sla_hours(user["customer_id"]),
        **_compliance_settings(doc),
        **tenant_config(doc),
        **_theme_settings(user["customer_id"], doc),
    }


def _apply_theme_colors(doc: dict, body: dict) -> None:
    """primary_color/accent_color (G10.3): plan-gated the moment either is
    actually written, same as compliance_jurisdictions above — an unrelated
    settings PATCH from a starter tenant must not 402 on a field it never
    touched."""
    from app import billing
    from app import theme as theme_mod

    billing.require_feature(doc, "white_label")
    theme = doc.setdefault("theme", {})
    for key in ("primary_color", "accent_color"):
        if key not in body:
            continue
        value = body[key]
        if value is None:
            theme.pop(key, None)
        elif not (isinstance(value, str) and theme_mod.valid_hex_color(value)):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"{key} must be a #rrggbb hex color or null."}})
        else:
            theme[key] = value


def _plan_settings(doc: dict) -> dict:
    """What the plan gives this tenant, read-only.

    `monthly_cap` beside it stays the tenant's own override — null there means
    "whatever the plan says", which is `effective_monthly_cap`. The plan itself
    is not patchable: it changes when a subscription changes, in Stripe (G7.3).
    """
    from app import billing

    return {
        "plan": billing.plan_of(doc),
        "effective_monthly_cap": billing.cap_for(doc),
        "features": billing.features_for(doc),
    }


def _compliance_settings(doc: dict) -> dict:
    """The jurisdiction selection plus the retention floor it implies (G5.4).

    The floor is returned alongside the selection because a number an operator
    cannot see is a number they will trip over: picking a jurisdiction can make
    the current retention setting illegal, and the UI has to be able to say so
    before the save fails."""
    from app.compliance.jurisdictions import retention_floor, rules_for

    selected = doc.get("compliance_jurisdictions", [])
    return {
        "compliance_jurisdictions": selected,
        "retention_min_days": retention_floor(rules_for(selected)),
    }


def _theme_settings(customer_id: str, doc: dict) -> dict:
    """The tenant's own white-label theme (G10.3), read-only-plan-independent:
    an admin on starter still sees what they'd set, disabled in the UI until
    they upgrade — same story as every other plan-gated field here."""
    from app import theme as theme_mod

    return theme_mod.dashboard_theme(customer_id, doc)


@router.post("/settings/logo", status_code=201)
async def upload_logo(
    file: UploadFile = File(...),
    authorization: str = Header(default=""),
    x_dev_customer: str = Header(default=""),
    x_dev_role: str = Header(default=""),
):
    """Tenant logo (G10.3), admin only. Bytes route through here rather than a
    signed direct-to-bucket PUT (the pattern the journey capture steps use)
    because the whole point is server-side validation: PNG accepted as-is,
    SVG only after it fails to contain anything that could execute in an
    applicant's browser."""
    from app import billing
    from app import theme as theme_mod

    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    doc = store().get("customers", user["customer_id"])
    if not doc:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such customer."}})
    billing.require_feature(doc, "white_label")

    data = await file.read()
    if len(data) > settings().upload_max_bytes:
        raise HTTPException(413, {"error": {"code": "invalid_request", "message": f"Logo exceeds {settings().upload_max_bytes // (1024 * 1024)} MB."}})
    if theme_mod.is_png(data):
        ext = "png"
    elif theme_mod.is_svg(data):
        if not theme_mod.svg_is_safe(data):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "SVG logo contains a script, event handler, or embedded HTML and was rejected."}})
        ext = "svg"
    else:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Logo must be a PNG or SVG image."}})

    theme_mod.write_logo(user["customer_id"], ext, data)
    theme = doc.setdefault("theme", {})
    theme["logo_ext"] = ext
    store().put("customers", user["customer_id"], doc)
    store().append_event("settings", {"type": "settings_changed", "customer_id": user["customer_id"], "fields": ["logo"]})
    return {"logo_url": theme_mod.logo_url(user["customer_id"], theme)}


def _validated_jurisdictions(value) -> list[str]:
    from app.compliance.jurisdictions import unknown

    if not isinstance(value, list) or not all(isinstance(j, str) for j in value):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "compliance_jurisdictions must be a list of jurisdiction codes."}})
    selected = sorted({j.strip().upper() for j in value if j.strip()})
    if missing := unknown(selected):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"No rules are registered for: {', '.join(missing)}."}})
    return selected


def _check_existing_levels(customer_id: str, doc: dict) -> None:
    """Refuse a jurisdiction selection the tenant's existing levels cannot meet.

    G5.4 validated level writes against the selection but never the selection
    against the levels, so declaring a market left every level already in place
    silently non-compliant — and the verifications running on them kept skipping
    the screening step that market requires. Saying where you operate is exactly
    the moment that has to be true.

    Every offending level is named rather than just the first, because the reply
    is a work list: an operator adopting a market wants all of it at once."""
    from app.compliance.jurisdictions import rules_for, violations

    rules = rules_for(doc.get("compliance_jurisdictions", []))
    if not rules:
        return
    offending = [
        {"level": level["id"], "name": level.get("name", ""), "violations": broken}
        for level in sorted(store().list_by_customer("levels", customer_id), key=lambda lv: lv["id"])
        if (broken := violations(level, rules))
    ]
    if offending:
        summary = "; ".join(f"{lv['level']} ({' '.join(lv['violations'])})" for lv in offending)
        raise HTTPException(400, {"error": {
            "code": "jurisdiction_rule",
            "message": f"These levels do not satisfy the selected jurisdictions: {summary}",
            "levels": offending,
        }})


def _check_retention_floor(doc: dict) -> None:
    from app.compliance.jurisdictions import retention_floor, rules_for

    floor = retention_floor(rules_for(doc.get("compliance_jurisdictions", [])))
    if doc.get("retentionDays", 90) < floor:
        raise HTTPException(400, {"error": {"code": "jurisdiction_rule", "message": f"Retention must be at least {floor} days for the selected jurisdictions."}})


@router.get("/keys")
def list_keys(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    rows = store().list_by_customer("apiKeys", user["customer_id"])
    return {"data": [{"prefix": r.get("prefix") or "", "live": r["live"], "revoked": r["revoked"], "scopes": r.get("scopes", ["*"])} for r in rows]}


@router.post("/keys", status_code=201)
def create_key(body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Mint a key; the raw value appears exactly once in this response."""
    from app.auth import SCOPES, mint_key

    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    scopes = body.get("scopes") or ["*"]
    if scopes != ["*"] and not set(scopes) <= SCOPES:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Unknown scope; valid: {sorted(SCOPES)} or [\"*\"]."}})
    raw = mint_key(user["customer_id"], live=bool(body.get("live", False)), scopes=scopes)
    store().append_event("keys", {"type": "key_created", "customer_id": user["customer_id"], "prefix": raw[:16]})
    security_event("key_created", customer_id=user["customer_id"], prefix=raw[:16], live=bool(body.get("live", False)), scopes=scopes)
    return {"key": raw, "prefix": raw[:16], "scopes": scopes}


@router.post("/keys/{prefix}/revoke")
def revoke_key(prefix: str, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    rec = store().get("apiKeys", prefix)
    if not rec or rec["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such key."}})
    rec["revoked"] = True
    store().put("apiKeys", prefix, rec)
    store().append_event("keys", {"type": "key_revoked", "customer_id": user["customer_id"], "prefix": prefix})
    security_event("key_revoked", customer_id=user["customer_id"], prefix=prefix)
    return {"prefix": prefix, "revoked": True}


@router.get("/levels")
def d_list_levels(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    return {"data": store().list_by_customer("levels", user["customer_id"])}


@router.get("/webhook")
def d_get_webhook(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Both environments' endpoints, for the ops view (config itself is set via
    PATCH /v1/webhook with a key of the matching env)."""
    from app.webhooks import config_id

    user = _dashboard_auth(authorization, x_dev_customer)
    legacy = store().get("webhookConfig", user["customer_id"])
    out = {}
    for env, live in (("live", True), ("test", False)):
        doc = store().get("webhookConfig", config_id(user["customer_id"], live)) or legacy or {}
        out[env] = {"url": doc.get("url"), "events": doc.get("events", [])}
    # Top-level url/events mirror live so the existing dashboard page keeps working.
    return {**out["live"], **out}


@router.get("/sessions")
def list_sessions(status: str | None = None, limit: int = 50, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """List for the ops GUI, which polls it for near-live updates."""
    user = _dashboard_auth(authorization, x_dev_customer)
    rows = store().list_sessions(user["customer_id"], status, min(limit, 100))
    sla_hours = _review_sla_hours(user["customer_id"])
    return {"data": [
        {
            **{k: s.get(k) for k in ("id", "status", "reference", "level", "created_at", "decision")},
            "assigned_to": s.get("assigned_to"),
            "review": _review_sla(s["id"], s["status"], sla_hours),
        }
        for s in rows
    ]}


@router.get("/sessions/{session_id}")
def session_detail(session_id: str, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    evidence = {}
    if not doc.get("erased"):
        # Same naming as _evidence_paths (journey.py): rectified sides are what
        # extraction read; portrait + selfie are the pair the face match
        # compared; raw captures round out the picture. Missing objects are
        # skipped, so in-flight sessions just show less.
        candidates = {
            "doc_front": (settings().evidence_bucket, f"{session_id}/doc-front-rect.jpg"),
            "doc_back": (settings().evidence_bucket, f"{session_id}/doc-back-rect.jpg"),
            "portrait": (settings().evidence_bucket, f"{session_id}/portrait.jpg"),
            "selfie": (settings().uploads_bucket, f"{session_id}/{selfie_frame(0)}"),
            "doc_front_raw": (settings().uploads_bucket, f"{session_id}/doc-front.jpg"),
            "doc_back_raw": (settings().uploads_bucket, f"{session_id}/doc-back.jpg"),
        }
        for name, (bucket, path) in candidates.items():
            if objects().exists(bucket, path):
                store().append_event(session_id, {"type": "evidence_url_issued", "file": name, "actor": user["customer_id"]})
                security_event("evidence_url_issued", customer_id=user["customer_id"], session_id=session_id, file=name, actor="dashboard")
                evidence[name] = objects().signed_get_url(bucket, path)
    return {
        **{k: doc.get(k, {} if k == "tamper" else None) for k in ("id", "status", "reference", "level", "extraction", "face", "decision", "tamper", "created_at", "erased")},
        "assigned_to": doc.get("assigned_to"),
        "review": _review_sla(session_id, doc["status"], _review_sla_hours(doc["customer_id"])),
        # Reviewers get the whole risk record, feature counts included — unlike
        # the customer API, a human resolving a review needs to see the working.
        "risk": doc.get("risk_features") or {},
        # The screening outcome, for the same reason. A watchlist_hit reaches
        # the reviewer as the words "watchlist hit" and nothing else unless the
        # record travels with it, and the compliance doc's promise is that the
        # person deciding has the matched name, the list it came from and the
        # score in front of them. `required` says whether the level asked for
        # screening at all, so "not checked" can be read as the exception it is
        # rather than as an absence.
        "screening": {
            "required": screening.required_by(doc),
            # Read through the same strip erasure applies. check() echoes the
            # name and date of birth it searched back into the record, and a
            # reviewer already has those from the extracted fields — where a
            # session has been erased or swept, they are exactly what must not
            # come back. A hit names an entry on a public sanctions list, not
            # the applicant, so hits survive the strip and reach the reviewer.
            **screening_record(doc.get("screening") or {}),
        },
        "evidence": evidence,
        "events": _session_events(session_id),
        "diagnosis": _diagnosis(doc),
    }


def _session_events(session_id: str) -> list[dict]:
    """Event log with epochs (SQL hands back datetimes, memory floats)."""
    def epoch(v):
        return v.timestamp() if hasattr(v, "timestamp") else v
    return [{**e, "at": epoch(e.get("at"))} for e in store().events(session_id)]


def _diagnosis(doc: dict) -> dict:
    """Everything a reviewer needs to judge whether the pipeline behaved: the
    effective thresholds (level over defaults), the hard decline floors, and
    the derived signals the decision engine actually compared against them."""
    from app.decisions import DEFAULT_THRESHOLDS, LIVENESS_DECLINE_FLOOR, MATCH_DECLINE_FLOOR, portrait_age_years

    level = store().get("levels", doc["level"]) or {}
    extraction = doc.get("extraction") or {}
    fields = extraction.get("fields", {})
    confs = [f["confidence"] for f in fields.values() if not f.get("edited")]
    return {
        "thresholds": {**DEFAULT_THRESHOLDS, **level.get("thresholds", {})},
        "floors": {"match": MATCH_DECLINE_FLOOR, "liveness": LIVENESS_DECLINE_FLOOR},
        "portrait_age_years": portrait_age_years(fields),
        "ocr_mean_confidence": (sum(confs) / len(confs)) if confs else None,
        "extraction_path": extraction.get("path"),
        "checks": extraction.get("checks", {}),
        "attempts": doc.get("attempts", {}),
        "face_challenge": doc.get("face_challenge"),
    }


@router.post("/levels/{level_id}/thresholds")
def d_update_thresholds(level_id: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Tweak decision thresholds from the dashboard (admin only). Only known
    threshold keys are accepted; the change applies to future decisions and is
    stamped on the level doc for the audit trail."""
    from app.decisions import DEFAULT_THRESHOLDS

    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    doc = store().get("levels", level_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    tweaks = {
        k: float(v)
        for k, v in (body.get("thresholds") or {}).items()
        if k in DEFAULT_THRESHOLDS and isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not tweaks:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "No valid threshold values."}})
    doc["thresholds"] = {**doc.get("thresholds", {}), **tweaks}
    doc["thresholds_updated"] = {"at": time.time(), "by": user["customer_id"]}
    store().put("levels", level_id, doc)
    security_event("thresholds_changed", customer_id=user["customer_id"], level_id=level_id, keys=sorted(tweaks))
    return {"id": level_id, "thresholds": doc["thresholds"]}


# ---- Flow builder (G10.6): level-config editor, versioned with rollback ----
# Honest scope (DEVIATIONS.md): steps toggle, doc types, threshold sliders,
# review rules — not an arbitrary DAG. Builder saves reuse v1.patch_level's
# exact validation (allowed-field filter + jurisdiction enforcement) by
# calling that function directly rather than duplicating its rules, so a
# builder save and a hand-written PATCH /v1/levels/{id} with the same payload
# produce byte-identical results, and an invalid config surfaces the exact
# same message. routers/v1.py itself stays untouched (Boundaries).
#
# level_revisions is append-only, like riskLabels: a save snapshots the
# config as it stood BEFORE the change. A level edit only ever writes to
# levels/level_revisions — never sessions — so an in-flight session's own
# stored row is untouched by it; only a future decision on that session reads
# the new config (same as the existing thresholds endpoint above).

_LEVEL_EDIT_FIELDS = ("name", "documents", "steps", "thresholds", "auto_approve", "issue_credential", "credential_claims")


def _record_level_revision(level_id: str, user: dict, prior: dict) -> None:
    rev_id = new_id("lr")
    store().put("levelRevisions", rev_id, {
        "id": rev_id, "customer_id": user["customer_id"], "level_id": level_id,
        "snapshot": {k: prior.get(k) for k in _LEVEL_EDIT_FIELDS},
        "created_by": user["customer_id"],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime()),
    })


@router.patch("/levels/{level_id}")
def d_patch_level(level_id: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Flow builder save."""
    from app.routers.v1 import patch_level as _v1_patch_level

    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    prior = store().get("levels", level_id)
    if not prior or prior["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    _record_level_revision(level_id, user, prior)
    return _v1_patch_level(level_id, body, key={"customer_id": user["customer_id"]})


@router.get("/levels/{level_id}/revisions")
def d_list_level_revisions(level_id: str, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    doc = store().get("levels", level_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    rows = [r for r in store().list_by_customer("levelRevisions", user["customer_id"]) if r["level_id"] == level_id]
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    return {"data": rows}


@router.post("/levels/{level_id}/revisions/{revision_id}/restore")
def d_restore_level_revision(level_id: str, revision_id: str, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Rollback: reapply a past snapshot through the same PATCH validation (a
    snapshot that would now break a jurisdiction rule surfaces that, same as
    any other save), after snapshotting the current config so a restore is
    itself one more undoable revision."""
    from app.routers.v1 import patch_level as _v1_patch_level

    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    prior = store().get("levels", level_id)
    if not prior or prior["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    rev = store().get("levelRevisions", revision_id)
    if not rev or rev["customer_id"] != user["customer_id"] or rev["level_id"] != level_id:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such revision."}})
    _record_level_revision(level_id, user, prior)
    return _v1_patch_level(level_id, rev["snapshot"], key={"customer_id": user["customer_id"]})


@router.post("/sessions/{session_id}/decision")
def reviewer_decision(session_id: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    if user["role"] not in ("admin", "reviewer"):
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Reviewer role required."}})
    outcome = body.get("outcome")
    if outcome not in ("approved", "declined"):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "outcome must be approved or declined."}})
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    if doc["status"] != state.REVIEW:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Session is {doc['status']}, not review."}})

    decision = {
        "outcome": outcome,
        "reasons": doc.get("decision", {}).get("reasons", []),
        "decided_by": "reviewer",
        "reviewer_note": body.get("note", ""),
        "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _write_label(doc, decision, user)
    store().update_session(session_id, lambda d: {**d, "decision": decision})
    doc = state.transition(store(), session_id, state.APPROVED if outcome == "approved" else state.DECLINED, expect=state.REVIEW)
    from app.notify import notify_session

    notify_session(doc)
    if outcome == "approved":
        # The other door to an approval (G6.3). A credential says a person was
        # verified, not that a machine decided it, so a reviewer's approval
        # earns one on exactly the same terms.
        from app.vc.issue import on_approved

        on_approved(doc)
    emit(doc["customer_id"], "verification.review.resolved", {
        "session_id": session_id, "reference": doc["reference"], "status": doc["status"],
        "outcome": outcome, "decided_by": "reviewer",
    }, live=doc.get("live", True))
    return {"id": session_id, "status": doc["status"]}


# ---- Case management (G10.7): assignment, note threads, SLA timer ----
# Ops-internal only — no /j route reads any of this, and nothing here emits a
# webhook (assignment and notes are not a "verification" event a customer
# subscribes to). Neither is a status change, so neither goes through
# state.transition (golden rule): assignment is a plain field mutation via
# update_session, and a note is a session_events entry the same way
# evidence_url_issued already is.

# Customer config, not level config: a review-turnaround SLA is a contract
# term with the customer, not a per-verification-level decision threshold
# (the "thresholds live in level config" golden rule is about match/liveness
# inputs to a decision, which this isn't) — and a customer runs one ops SLA
# across whichever levels they use, not a different one per level.
DEFAULT_REVIEW_SLA_HOURS = 24


def _review_sla_hours(customer_id: str) -> float:
    """This customer's configured review SLA window, falling back to the
    G10.7 default (24h) when unset — same store().get("customers", ...) read
    used by get_settings/patch_settings for other per-customer tunables."""
    hours = (store().get("customers", customer_id) or {}).get("review_sla_hours")
    return hours if isinstance(hours, (int, float)) and not isinstance(hours, bool) and hours > 0 else DEFAULT_REVIEW_SLA_HOURS


def _review_sla(session_id: str, status: str, sla_hours: float) -> dict | None:
    """Age since the session entered review — the {"type": "status", "to":
    "review"} event state.transition always appends. None outside review: a
    resolved or still-in-flight session has no SLA clock running."""
    if status != state.REVIEW:
        return None
    opened = next(
        (e["at"] for e in store().events(session_id) if e.get("type") == "status" and e.get("to") == state.REVIEW),
        None,
    )
    if opened is None:
        return None
    opened_epoch = opened.timestamp() if hasattr(opened, "timestamp") else opened
    age_hours = (time.time() - opened_epoch) / 3600
    return {
        "opened_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(opened_epoch)),
        "age_hours": round(age_hours, 1),
        "breach": age_hours >= sla_hours,
    }


@router.post("/sessions/{session_id}/assign")
def assign_session(session_id: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Case assignment — ops metadata, never a status change. `uid` is a free
    identifier (typically a /d/team uid, not validated against the roster:
    decorative metadata, not an authz boundary); null clears the assignment."""
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] not in ("admin", "reviewer"):
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Reviewer role required."}})
    uid = body.get("uid")
    if uid is not None and (not isinstance(uid, str) or not uid.strip() or len(uid) > 254):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "uid must be a non-empty string (<=254 chars) or null."}})
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    uid = uid.strip() if uid else None
    store().update_session(session_id, lambda d: {**d, "assigned_to": uid})
    return {"id": session_id, "assigned_to": uid}


@router.post("/sessions/{session_id}/notes")
def add_session_note(session_id: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Append-only note thread: a session_events entry typed 'note'. Ops-only —
    never a status change, never surfaced to the applicant."""
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] not in ("admin", "reviewer"):
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Reviewer role required."}})
    text = (body.get("text") or "").strip()
    if not text or len(text) > 2000:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "text must be 1-2000 characters."}})
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != user["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    store().append_event(session_id, {"type": "note", "text": text, "by": user["role"]})
    return {"id": session_id, "text": text, "by": user["role"]}


LABEL_COLUMNS = (
    "id", "at", "session_id", "live", "outcome", "auto_outcome",
    "risk_score", "risk_flags", "reasons", "note",
)

# Excel and Sheets execute any cell whose text starts with one of these, so a
# reviewer note is a formula waiting to run in the admin's spreadsheet. Numbers
# pass through untouched — only free text can carry the trigger.
# The escaping itself lives in app/csvsafe.py — the compliance export needs the
# same guard, and a security fix applied to one copy is not applied.
from app.csvsafe import cell as _csv_cell


def _write_label(doc: dict, decision: dict, user: dict) -> None:
    """One append-only row per manual decision (G3.6): the features the machine
    saw, paired with the verdict a human reached. This is the training set a
    learned risk model needs and does not have yet (DEVIATIONS.md) — collecting
    from the first review is what makes one possible later.

    Best-effort: a reviewer's decision must land even if the label write fails.
    Losing one training row costs a row; blocking the queue costs a customer."""
    from app.ids import new_id

    risk = doc.get("risk_features") or {}
    label_id = new_id("rl")
    try:
        # id lives in the doc as well as being the key: the in-memory store
        # hands back exactly what it was given, so leaving it out would make the
        # export's id column empty locally and populated on Postgres.
        store().put("riskLabels", label_id, {
            "id": label_id,
            "customer_id": doc["customer_id"], "session_id": doc["id"],
            "live": doc.get("live", True),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime()),
            "outcome": decision["outcome"],
            # What the machine had said. The disagreement is the whole signal:
            # a reviewer approving what the rules flagged is a false positive.
            "auto_outcome": doc.get("decision", {}).get("outcome", ""),
            "reasons": doc.get("decision", {}).get("reasons", []),
            "note": decision.get("reviewer_note", ""),
            "risk_score": risk.get("risk_score"),
            "risk_flags": risk.get("risk_flags", []),
            "features": risk.get("features", {}),
        })
    except Exception:
        log.warning("risk label not recorded for %s", doc["id"], exc_info=True)


@router.get("/risk-labels.csv")
def export_risk_labels(authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Reviewer labels as CSV, newest first — the export a future model trains
    on. Admin only: it is every manual decision this customer has ever made.

    Deliberately boring: one flat table, the feature vector spread into its own
    columns so the file loads into anything without a JSON step. No PII in it —
    counts, booleans, an outcome — which is why it can outlive erasure of the
    sessions it describes."""
    import csv
    import io

    from fastapi.responses import StreamingResponse

    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    rows = sorted(store().list_by_customer("riskLabels", user["customer_id"]), key=lambda r: r["at"], reverse=True)
    # Union of every row's features, so a column added mid-history still exports
    # rather than being silently dropped from the older half of the file.
    feature_cols = sorted({k for r in rows for k in (r.get("features") or {})})

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([*LABEL_COLUMNS, *feature_cols])
    for r in rows:
        features = r.get("features") or {}
        w.writerow([
            *(_csv_cell(" ".join(map(str, r[c])) if isinstance(r.get(c), list) else r.get(c)) for c in LABEL_COLUMNS),
            *(_csv_cell(features.get(c, "")) for c in feature_cols),
        ])
    return StreamingResponse(
        iter([out.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="veritas-risk-labels.csv"'},
    )


@router.post("/offboard")
def offboard(authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Account offboarding (data-protection doc): bulk-erase every session's
    PII for this customer, tombstones retained. Admin only, irreversible."""
    from app.erasure import erase_session

    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    erased = sum(
        1 for s in store().list_by_customer("sessions", user["customer_id"])
        if erase_session(s["id"], actor=f"offboard:{user['customer_id']}", notify=False)
    )
    store().append_event("offboard", {"type": "offboard", "customer_id": user["customer_id"], "sessions": erased})
    return {"erased_sessions": erased}


# ---- Team management (G10.5) ----
# Self-serve replacement for scripts/set-dashboard-claims.py (kept, deprecated,
# as a fallback). Members live in customers.metadata.team ({uid: {email, role,
# status}}) rather than a new table — metadata is already a JSONB blob every
# store backend round-trips (see get/patch_settings above), so no migration is
# needed and the whole feature stays inside this router's boundary.

TEAM_ROLES = ("admin", "reviewer", "viewer")


def _valid_team_email(email: str) -> bool:
    return isinstance(email, str) and 0 < len(email) <= 254 and email.count("@") == 1 and "." in email.rsplit("@", 1)[1]


def _team_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _team_dict(doc: dict) -> dict:
    return doc.setdefault("metadata", {}).setdefault("team", {})


def _ip_headers() -> tuple[dict, str]:
    """ADC-authenticated call into Identity Platform's project-scoped admin
    API — the exact pattern scripts/set-dashboard-claims.py already proves.
    The issue pointed at firebase-admin; it isn't a dependency of this service
    and the issue also forbids adding new ones, so this reuses the httpx + ADC
    calls already living in that script instead (deviation noted in the PR)."""
    import google.auth
    import google.auth.transport.requests

    creds, project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    project = settings().project or project
    creds.refresh(google.auth.transport.requests.Request())
    return {"Authorization": f"Bearer {creds.token}", "x-goog-user-project": project}, project


def _ip_lookup(email: str) -> dict | None:
    import httpx

    headers, project = _ip_headers()
    r = httpx.post(f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:lookup", headers=headers, json={"email": [email]})
    r.raise_for_status()
    users = r.json().get("users", [])
    return users[0] if users else None


def _ip_set_claims(uid: str, customer_id: str, role: str) -> None:
    import json

    import httpx

    headers, project = _ip_headers()
    r = httpx.post(
        f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:update",
        headers=headers,
        json={"localId": uid, "customAttributes": json.dumps({"customerId": customer_id, "role": role})},
    )
    r.raise_for_status()


def _ip_revoke_claims(uid: str) -> None:
    """Strip the claims and revoke every refresh token (`validSince` = now, the
    call firebase-admin's revokeRefreshTokens makes), so removal from a team
    is immediate: the member's current ID token fails _reject_revoked on its
    next request instead of living out its hour."""
    import httpx

    headers, project = _ip_headers()
    r = httpx.post(
        f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:update",
        headers=headers,
        json={"localId": uid, "customAttributes": "{}", "validSince": str(int(time.time()))},
    )
    r.raise_for_status()
    _valid_since_cache.pop(uid, None)


def _ip_send_invite(email: str) -> None:
    """Best-effort: accounts:sendOobCode (an Identity Platform email sign-in
    link) targets an account that doesn't exist yet, so there is no localId to
    stamp claims on. ponytail: claims land once an admin re-invites (or sets
    their role) after that first sign-in creates the account — a provisioning
    webhook would close the gap automatically but isn't built."""
    import httpx

    headers, project = _ip_headers()
    httpx.post(
        f"https://identitytoolkit.googleapis.com/v1/projects/{project}/accounts:sendOobCode",
        headers=headers,
        json={"requestType": "EMAIL_SIGNIN", "email": email, "canHandleCodeInApp": True},
    ).raise_for_status()


@router.get("/documents")
def list_documents(authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """The enabled document registry, described (id, name, country, class,
    sides) — what the level editor offers (#251). Any dashboard role: the
    catalogue is public product surface, and editing a level is gated on its
    own PATCH. Adding a country is a registry file; nothing here changes."""
    from app import registry

    _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    return {"data": registry.catalogue()}


@router.get("/team")
def list_team(authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    team = _team_dict(store().get("customers", user["customer_id"]) or {})
    return {"data": sorted(({"uid": uid, **m} for uid, m in team.items()), key=lambda m: m["email"])}


@router.get("/team/assignable")
def list_assignable(authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """The roster a reviewer needs to assign a case (G10.8): uid + email only,
    readable by admin or reviewer. /d/team stays admin-only because it also
    carries each member's role and invite status, which a reviewer picking a
    teammate has no need to see. Assignment itself stays unvalidated against
    this list — see assign_session — so this is discoverability, not authz."""
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] not in ("admin", "reviewer"):
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Reviewer role required."}})
    team = _team_dict(store().get("customers", user["customer_id"]) or {})
    return {"data": sorted(({"uid": uid, "email": m["email"]} for uid, m in team.items()), key=lambda m: m["email"])}


@router.post("/team/invite", status_code=201)
def invite_team_member(body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    """Invite by email and set the customerId/role custom claims that
    _dashboard_auth reads back on the next sign-in. Local mode (no real
    Identity Platform) writes the same shape straight into the store, so the
    flow is hermetically testable; cloud mode looks the user up and stamps
    claims immediately, or emails a sign-in link when no account exists yet."""
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    email = (body.get("email") or "").strip().lower()
    role = body.get("role")
    if not _valid_team_email(email):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "A valid email is required."}})
    if role not in TEAM_ROLES:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"role must be one of {TEAM_ROLES}."}})

    doc = store().get("customers", user["customer_id"])
    if not doc:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such customer."}})
    team = _team_dict(doc)
    if any(m["email"] == email for m in team.values()):
        raise HTTPException(409, {"error": {"code": "conflict", "message": "Already a team member."}})

    if settings().local:
        uid, status = f"local:{email}", "active"
    else:
        existing = _ip_lookup(email)
        if existing:
            uid, status = existing["localId"], "active"
            _ip_set_claims(uid, user["customer_id"], role)
        else:
            uid, status = f"pending:{email}", "invited"
            try:
                _ip_send_invite(email)
            except Exception:
                log.warning("invite email not sent to %s", email, exc_info=True)

    team[uid] = {"email": email, "role": role, "status": status}
    store().put("customers", user["customer_id"], doc)
    store().put("audit", new_id("ev"), {
        "type": "team_invited", "customer_id": user["customer_id"],
        "uid": uid, "email": email, "role": role, "at": _team_now(),
    })
    return {"uid": uid, "email": email, "role": role, "status": status}


@router.post("/team/{uid}/role")
def set_team_role(uid: str, body: dict, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    role = body.get("role")
    if role not in TEAM_ROLES:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"role must be one of {TEAM_ROLES}."}})
    doc = store().get("customers", user["customer_id"])
    member = _team_dict(doc).get(uid) if doc else None
    if not member:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such team member."}})

    if not settings().local and member["status"] == "active":
        _ip_set_claims(uid, user["customer_id"], role)
    member["role"] = role
    store().put("customers", user["customer_id"], doc)
    store().put("audit", new_id("ev"), {
        "type": "team_role_changed", "customer_id": user["customer_id"], "uid": uid, "role": role, "at": _team_now(),
    })
    return {"uid": uid, **member}


@router.post("/team/{uid}/remove")
def remove_team_member(uid: str, authorization: str = Header(default=""), x_dev_customer: str = Header(default=""), x_dev_role: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer, x_dev_role)
    if user["role"] != "admin":
        raise HTTPException(403, {"error": {"code": "forbidden", "message": "Admin role required."}})
    doc = store().get("customers", user["customer_id"])
    team = _team_dict(doc) if doc else {}
    member = team.get(uid)
    if not member:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such team member."}})

    if not settings().local and member["status"] == "active":
        _ip_revoke_claims(uid)
    del team[uid]
    store().put("customers", user["customer_id"], doc)
    store().put("audit", new_id("ev"), {
        "type": "team_removed", "customer_id": user["customer_id"], "uid": uid, "at": _team_now(),
    })
    return {"uid": uid, "removed": True}


@router.post("/billing/portal")
def billing_portal(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """A link into Stripe's customer portal for this tenant (G7.4).

    502 rather than 500 when Stripe is the one that failed: the dashboard tells
    the tenant to try again, which is true, instead of implying we lost their
    billing data."""
    from app.billing import StripeError
    from app.billing.portal import session_url

    user = _dashboard_auth(authorization, x_dev_customer)
    try:
        return {"url": session_url(user["customer_id"])}
    except StripeError as e:
        raise HTTPException(502, {"error": {"code": "billing_unavailable", "message": str(e)}})


@router.get("/insights")
def insights(authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    user = _dashboard_auth(authorization, x_dev_customer)
    key = f"{user['customer_id']}_{time.strftime('%Y%m')}"
    return {"usage": store().get("usage", key) or {}}


def _analytics(metric: str, days: int, authorization: str, x_dev_customer: str):
    from app.analytics import METRICS

    user = _dashboard_auth(authorization, x_dev_customer)
    if metric not in METRICS:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "Unknown analytics series."}})
    if not 1 <= days <= 366:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "days must be 1-366."}})
    since = datetime.now(timezone.utc).date() - timedelta(days=days - 1)
    return {"data": store().analytics(user["customer_id"], since, metric)}


@router.get("/analytics/summary")
def analytics_summary(days: int = 30, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """Daily verification volume and pass rate."""
    return _analytics("summary", days, authorization, x_dev_customer)


@router.get("/analytics/doc-mix")
def analytics_doc_mix(days: int = 30, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    return _analytics("doc-mix", days, authorization, x_dev_customer)


@router.get("/analytics/decision-mix")
def analytics_decision_mix(days: int = 30, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    return _analytics("decision-mix", days, authorization, x_dev_customer)


@router.get("/analytics/risk-distribution")
def analytics_risk_distribution(days: int = 30, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    return _analytics("risk-distribution", days, authorization, x_dev_customer)


@router.get("/analytics/latency")
def analytics_latency(days: int = 30, authorization: str = Header(default=""), x_dev_customer: str = Header(default="")):
    """End-to-end session p50/p95, from creation to terminal status event."""
    return _analytics("latency", days, authorization, x_dev_customer)
