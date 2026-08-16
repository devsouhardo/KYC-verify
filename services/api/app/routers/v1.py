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
    if doc.get("evidence_paths"):
        evidence = {
            name: objects().signed_get_url(settings().evidence_bucket, path)
            for name, path in doc["evidence_paths"].items()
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


@router.post("/webhook/test")
def webhook_test(key=Depends(require_key)):
    return emit(key["customer_id"], "test.ping", {})
