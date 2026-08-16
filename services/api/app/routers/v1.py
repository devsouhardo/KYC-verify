"""Customer-facing /v1 API (see the API reference doc)."""

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import state
from app.auth import require_key
from app.config import settings
from app.db import store
from app.ids import new_id, new_session_token
from app.storage import objects
from app.webhooks import emit

router = APIRouter(prefix="/v1")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class CreateSession(BaseModel):
    level: str
    reference: str = ""
    redirect_url: str = ""
    locale: str = "en"
    expires_in: int = Field(default=0, ge=0)
    cancel_existing: bool = False


@router.post("/sessions", status_code=201)
def create_session(body: CreateSession, key=Depends(require_key)):
    level = store().get("levels", body.level)
    if not level or level.get("customer_id") not in (key["customer_id"], None):
        raise HTTPException(400, {"error": {"code": "invalid_level", "message": "Level missing or not yours."}})
    if body.redirect_url and not body.redirect_url.startswith("https://"):
        raise HTTPException(400, {"error": {"code": "redirect_domain_not_allowed", "message": "redirect_url must be https and on your allowlist."}})

    if body.cancel_existing and body.reference:
        for s in store().list_sessions(key["customer_id"], None, 100):
            if s["reference"] == body.reference and s["status"] not in state.TERMINAL:
                state.transition(store(), s["id"], state.CANCELED)

    expires_in = min(body.expires_in or settings().session_expiry_default_s, settings().session_expiry_max_s)
    if not key["live"] and "expire" in body.reference:
        expires_in = 60  # sandbox fixture: forced fast expiry
    sid, token = new_id("vs"), new_session_token()
    doc = {
        "id": sid,
        "customer_id": key["customer_id"],
        "live": key["live"],
        "level": body.level,
        "reference": body.reference,
        "redirect_url": body.redirect_url,
        "locale": body.locale,
        "status": state.CREATED,
        "attempts": {},
        "created_at": _now(),
        "expires_at_epoch": time.time() + expires_in,
    }
    store().put("sessions", sid, doc)
    store().put("tokens", token, {"session_id": sid})
    store().bump_usage(key["customer_id"], "sessions_created")
    return {
        "id": sid,
        "status": doc["status"],
        "url": f"{settings().verify_base_url}/s/{token}",
        "reference": doc["reference"],
        "level": doc["level"],
        "created_at": doc["created_at"],
    }


def _own_session(session_id: str, key: dict) -> dict:
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    return doc


@router.get("/sessions/{session_id}")
def get_session(session_id: str, key=Depends(require_key)):
    doc = _own_session(session_id, key)
    return {k: doc[k] for k in ("id", "status", "reference", "level", "created_at")}


@router.get("/sessions/{session_id}/result")
def get_result(session_id: str, key=Depends(require_key)):
    doc = _own_session(session_id, key)
    if doc["status"] not in state.TERMINAL | {state.REVIEW}:
        raise HTTPException(409, {"error": {"code": "result_not_ready", "message": f"Session is {doc['status']}."}})
    evidence = {}
    for name, rec in (doc.get("evidence_paths") or {}).items():
        evidence[name] = {
            "url": objects().signed_get_url(rec["bucket"], rec["path"]),
            "file_id": rec["file_id"],
        }
    return {
        "id": doc["id"],
        "status": doc["status"],
        "decision": doc.get("decision", {}),
        "document": doc.get("extraction", {}),
        "face": doc.get("face", {}),
        "reference": doc["reference"],
        "evidence": evidence,
    }


@router.get("/sessions")
def list_sessions(status: str | None = None, limit: int = 50, key=Depends(require_key)):
    rows = store().list_sessions(key["customer_id"], status, min(limit, 100))
    return {"data": [{k: s[k] for k in ("id", "status", "reference", "level", "created_at")} for s in rows], "next_cursor": None}


@router.post("/sessions/{session_id}/cancel")
def cancel(session_id: str, key=Depends(require_key)):
    doc = _own_session(session_id, key)
    if doc["status"] in state.TERMINAL:
        raise HTTPException(409, {"error": {"code": "session_terminal", "message": "Already final."}})
    state.transition(store(), session_id, state.CANCELED)
    return {"id": session_id, "status": state.CANCELED}


@router.delete("/sessions/{session_id}/data", status_code=202)
def erase_session_data(session_id: str, key=Depends(require_key)):
    """Erasure with tombstone (data-protection doc): PII gone, audit intact."""
    doc = _own_session(session_id, key)
    deleted = objects().delete_prefix(settings().uploads_bucket, f"{session_id}/") if hasattr(objects(), "delete_prefix") else 0
    deleted += objects().delete_prefix(settings().evidence_bucket, f"{session_id}/")

    def tombstone(d: dict) -> dict:
        return {
            "id": d["id"], "customer_id": d["customer_id"], "reference": d["reference"],
            "level": d["level"], "status": d["status"], "created_at": d["created_at"],
            "expires_at_epoch": d["expires_at_epoch"], "live": d.get("live", True),
            "attempts": {}, "redirect_url": "", "locale": d["locale"],
            "decision": {"outcome": d.get("decision", {}).get("outcome")},
            "erased": True,
        }

    store().update_session(session_id, tombstone)
    store().append_event(session_id, {"type": "erasure", "objects_deleted": deleted, "actor": "api_key"})
    emit(key["customer_id"], "verification.data_deleted", {"session_id": session_id, "reference": doc["reference"]})
    return {"id": session_id, "erased": True}


class LevelBody(BaseModel):
    name: str
    documents: list[str]
    steps: list[str] = ["document", "face"]
    thresholds: dict = {}
    auto_approve: bool = True


@router.post("/levels", status_code=201)
def create_level(body: LevelBody, key=Depends(require_key)):
    lid = new_id("lv")
    doc = {"id": lid, "customer_id": key["customer_id"], **body.model_dump()}
    store().put("levels", lid, doc)
    return doc


@router.get("/levels")
def list_levels(key=Depends(require_key)):
    rows = store().list_by_customer("levels", key["customer_id"])
    return {"data": rows, "next_cursor": None}


@router.patch("/levels/{level_id}")
def patch_level(level_id: str, body: dict, key=Depends(require_key)):
    doc = store().get("levels", level_id)
    if not doc or doc["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    allowed = {"name", "documents", "steps", "thresholds", "auto_approve"}
    doc.update({k: v for k, v in body.items() if k in allowed})
    store().put("levels", level_id, doc)
    store().put("audit", new_id("ev"), {"type": "level_changed", "level": level_id, "customer_id": key["customer_id"], "at": _now()})
    return doc


class WebhookBody(BaseModel):
    url: str
    events: list[str] = []


@router.get("/webhook")
def get_webhook(key=Depends(require_key)):
    doc = store().get("webhookConfig", key["customer_id"]) or {}
    return {"url": doc.get("url"), "events": doc.get("events", [])}


@router.patch("/webhook")
def set_webhook(body: WebhookBody, key=Depends(require_key)):
    if not body.url.startswith("https://"):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook URL must be https."}})
    import ipaddress
    import socket

    try:
        host = body.url.split("//", 1)[1].split("/", 1)[0].split(":")[0]
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook host must resolve to a public IP."}})
    except (socket.gaierror, IndexError):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook host does not resolve."}})

    import secrets

    secret = "whsec_" + secrets.token_urlsafe(24)  # reissued on every URL change
    store().put("webhookConfig", key["customer_id"], {"url": body.url, "events": body.events, "secret": secret})
    return {"url": body.url, "events": body.events, "secret": secret}


@router.post("/webhook/test")
def webhook_test(key=Depends(require_key)):
    return emit(key["customer_id"], "test.ping", {})


@router.get("/events")
def list_events(limit: int = 50, key=Depends(require_key)):
    rows = [
        {k: v for k, v in e.items() if k != "customer_id"}
        for e in store().list_by_customer("events", key["customer_id"])
    ]
    rows.sort(key=lambda e: e["created_at"], reverse=True)
    return {"data": rows[: min(limit, 100)], "next_cursor": None}


@router.get("/files/{file_id}")
def get_file(file_id: str, key=Depends(require_key)):
    from fastapi.responses import RedirectResponse

    rec = store().get("files", file_id)
    if not rec or rec["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such file."}})
    store().append_event(rec["session_id"], {"type": "evidence_url_issued", "file": file_id})
    return RedirectResponse(objects().signed_get_url(rec["bucket"], rec["path"]), status_code=302)
