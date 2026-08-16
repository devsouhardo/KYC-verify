"""API key + session token auth. Keys are vk_live_/vk_test_ + 32 urlsafe chars;
stored as sha256(pepper + key) under the key's 8-char prefix (high-entropy keys
need no bcrypt work factor). Session tokens authenticate the journey."""

import hashlib
import secrets

from fastapi import Header, HTTPException

from app.config import settings
from app.db import store


def hash_key(key: str) -> str:
    return hashlib.sha256((settings().api_key_pepper + key).encode()).hexdigest()


def mint_key(customer_id: str, live: bool) -> str:
    """Create + persist a key; the raw key is returned once and never stored."""
    raw = ("vk_live_" if live else "vk_test_") + secrets.token_urlsafe(24)
    prefix = raw[:16]
    store().put("apiKeys", prefix, {
        "prefix": prefix,
        "customer_id": customer_id,
        "hash": hash_key(raw),
        "live": live,
        "revoked": False,
    })
    return raw


def require_key(authorization: str = Header(default="")) -> dict:
    """FastAPI dependency -> {customer_id, live}. 401 on any failure, with an
    identical body whether the key is absent, unknown, or revoked."""
    unauthorized = HTTPException(401, {"error": {"code": "unauthorized", "message": "Invalid API key."}})
    if not authorization.startswith("Bearer "):
        raise unauthorized
    raw = authorization.removeprefix("Bearer ")
    rec = store().get("apiKeys", raw[:16])
    if not rec or rec["revoked"] or rec["hash"] != hash_key(raw):
        raise unauthorized
    return {"customer_id": rec["customer_id"], "live": rec["live"]}


def require_session_token(token: str) -> dict:
    sid = store().get("tokens", token)
    if not sid:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "Unknown session link."}})
    doc = store().get("sessions", sid["session_id"])
    if not doc:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "Unknown session link."}})
    return doc
