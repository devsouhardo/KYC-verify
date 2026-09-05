"""Customer-facing /v1 API (see the API reference doc)."""

import base64
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field, field_validator

from app import billing, state
from app.auth import scoped, security_event
from app.openapi import ERROR_RESPONSES
from app.config import settings
from app.db import store
from app.ids import new_id, new_session_token
from app.pipeline import MAX_SELFIE_FRAMES, expire_if_due, is_jpeg, run_extraction, run_face, thin
from app.storage import DOC_BACK, DOC_FRONT, objects, selfie_frame
from app.vc.fastpass import mode_of
from app.webhooks import emit

router = APIRouter(prefix="/v1", responses=ERROR_RESPONSES)


def _now() -> str:
    # Microseconds: created_at doubles as the pagination cursor, so
    # same-second rows must still order (and cursor) unambiguously.
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _cursor(row: dict) -> str:
    """The opaque next-page token: the row's whole ordering key.

    created_at alone leaves two rows minted in the same microsecond fighting
    over one cursor position, and the loser is skipped (db.py _before). The id
    settles it. A cursor issued before this carried no id and still pages, one
    row of slack at the seam."""
    return base64.urlsafe_b64encode(f"{row['created_at']}|{row['id']}".encode()).decode().rstrip("=")


def _uncursor(c: str) -> tuple[str, str | None]:
    try:
        created, sep, row_id = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode().partition("|")
    except Exception:
        raise HTTPException(400, {"error": {"code": "invalid_cursor", "message": "Malformed cursor."}})
    return created, (row_id if sep else None)


class CreateSession(BaseModel):
    level: str
    reference: str = ""
    redirect_url: str = ""
    locale: str = "en"
    expires_in: int = Field(default=0, ge=0)
    cancel_existing: bool = False
    # G6.5. "fast_pass" abbreviates the journey to a single selfie, scored
    # against the biometric binding behind the presented credential. The
    # document leg is what the credential replaces; the live human is not.
    mode: str = "full"
    credential: str = ""
    applicant_email: str = Field(default="", max_length=254)
    applicant_phone: str = Field(default="", max_length=16)

    @field_validator("applicant_email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip()
        if value and (value.count("@") != 1 or "." not in value.rsplit("@", 1)[1]):
            raise ValueError("applicant_email must be a valid email address")
        return value

    @field_validator("applicant_phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        import re

        value = value.strip()
        if value and not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
            raise ValueError("applicant_phone must be E.164 (for example +15551234567)")
        return value


def _over_cap(customer_id: str, live: bool, n: int) -> bool:
    """Would `n` more sessions cross this tenant's monthly ceiling?

    **Sandbox never does.** A test-key verification runs stub extraction and
    canned face scores, so there is no spend to bound, and the traffic is
    mostly our own: `e2e/run.sh` is the post-deploy gate and every deploy
    replays it. Counting it would walk a tenant's own gate into a 429 that
    fails every later deploy — the same self-poisoning shape as #149, one
    counter along — and bill them for testing besides.

    The plan sets the ceiling; `customers.monthly_cap` overrides it (G7.3).

    Both session counters count, and adding them double-counts nothing: they
    are disjoint at the source (#215), so the sum is every live session this
    month. A fast pass skips extraction but still runs a face call, so it is
    spend the ceiling exists to bound.
    """
    if not live:
        return False
    cap = billing.cap_for(store().get("customers", customer_id) or {})
    if cap is None:
        return False
    usage = store().get("usage", f"{customer_id}_{time.strftime('%Y%m')}") or {}
    return usage.get("sessions_created", 0) + usage.get("fast_pass_sessions", 0) + n > cap


def create_session_for(customer_id: str, live: bool, body: "CreateSession") -> dict:
    """Shared by /v1 (key auth) and /d (dashboard auth) link creation."""
    key = {"customer_id": customer_id, "live": live}
    level = store().get("levels", body.level)
    if not level or level.get("customer_id") not in (key["customer_id"], None):
        raise HTTPException(400, {"error": {"code": "invalid_level", "message": "Level missing or not yours."}})
    customer = store().get("customers", key["customer_id"]) or {}
    if body.redirect_url:
        allowed = customer.get("redirect_domains", [])
        host = body.redirect_url.split("//", 1)[-1].split("/", 1)[0].split(":")[0]
        domain_ok = any(host == d or host.endswith("." + d) for d in allowed)
        if not body.redirect_url.startswith("https://") or not domain_ok:
            raise HTTPException(400, {"error": {"code": "redirect_domain_not_allowed", "message": "redirect_url must be https and its domain pre-registered in your dashboard allowlist."}})

    # Per-customer monthly cap (hardening: a leaked key cannot run unbounded
    # spend).
    if _over_cap(key["customer_id"], key["live"], 1):
        raise HTTPException(429, {"error": {"code": "usage_cap_exceeded", "message": "Monthly verification cap reached; raise it in the dashboard."}})

    if body.cancel_existing and body.reference:
        # Same mode only: a test key retrying a reference must never cancel a
        # live applicant's session (the sandbox/live boundary is the key's).
        for s in store().list_sessions(key["customer_id"], None, 100, live=key["live"]):
            if s["reference"] == body.reference and s["status"] not in state.TERMINAL:
                try:
                    state.transition(store(), s["id"], state.CANCELED)
                except state.BadTransition:
                    pass  # deciding: the machine is mid-verdict; leave it to finish

    if body.mode not in ("full", "fast_pass"):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "mode must be full or fast_pass."}})
    fast_pass = None
    if body.mode == "fast_pass":
        from app.vc.fastpass import present

        if not body.credential:
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": "fast_pass needs the applicant's credential."}})
        # Validated at creation, not at the selfie: a tenant integrating this
        # deserves to find out their applicant's credential is expired while
        # they are still in a server-to-server call, not after the applicant
        # has opened the link and pointed a camera at their face.
        fast_pass = present(body.credential, live=key["live"])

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
        "erased": False,  # present-at-creation so the cron sweeps can query it
        "attempts": {},
        "created_at": _now(),
        "expires_at_epoch": time.time() + expires_in,
        # Frozen at creation (G10.8): the pipeline decides against this copy,
        # never the live level, so an operator's mid-flight edit can't change
        # the rules an in-flight applicant is judged by. `level` above is
        # already loaded and validated, so this costs no extra read.
        "level_snapshot": level,
        **({"fast_pass": fast_pass} if fast_pass else {}),
        "metadata": {
            "notifications": {
                **({"email": body.applicant_email} if body.applicant_email else {}),
                **({"phone": body.applicant_phone} if body.applicant_phone else {}),
            }
        },
    }
    store().put("sessions", sid, doc)
    store().put("tokens", token, {"session_id": sid})
    # G10.4: a tenant with a provisioned custom domain (Terraform cert-map
    # entry, see infra/terraform/hosting.tf) gets its own hosted-journey URL;
    # everyone else keeps the shared default.
    base_url = f"https://{customer['custom_domain']}" if customer.get("custom_domain") else settings().verify_base_url
    if key["live"]:
        # Live only, for the reason _over_cap() gives: these two counters are
        # exactly what the nightly job reports to Stripe (billing/metering.py
        # METERED), so a sandbox session bumping them is an invoice line for
        # work nobody did.
        #
        # One or the other, never both (#215). Each counter is its own Stripe
        # price, so a fast pass that bumped both would bill as a fast pass *and*
        # as a full verification — the opposite of why it is metered apart,
        # which is that it costs one face call and no extraction. Disjoint also
        # means they add: their sum is every live session, which is what the cap
        # and the dashboard's usage bar both read.
        store().bump_usage(key["customer_id"], "fast_pass_sessions" if fast_pass else "sessions_created")
    return {
        "id": sid,
        **({"mode": "fast_pass"} if fast_pass else {}),
        "status": doc["status"],
        "url": f"{base_url}/s/{token}",
        "reference": doc["reference"],
        "level": doc["level"],
        "created_at": doc["created_at"],
    }


@router.post("/sessions", status_code=201)
def create_session(body: CreateSession, key=Depends(scoped("sessions"))):
    return create_session_for(key["customer_id"], key["live"], body)


BATCH_MAX = 1000


class BatchBody(BaseModel):
    sessions: list[CreateSession] = Field(min_length=1, max_length=BATCH_MAX)


@router.post("/sessions/batch")
def create_sessions_batch(body: BatchBody, key=Depends(scoped("sessions"))):
    """Bulk invites for back-office work (G4.4): one request, up to 1000 rows,
    one result per row in the order sent. A bad row fails alone — a typo in row
    400 must not cost the other 999 links."""
    # The cap is checked once for the whole batch, before anything is created:
    # per-row checks would let a batch walk past the limit one row at a time,
    # and a half-created batch is worse than a rejected one.
    if _over_cap(key["customer_id"], key["live"], len(body.sessions)):
        raise HTTPException(429, {"error": {"code": "usage_cap_exceeded", "message": "This batch would exceed your monthly verification cap; raise it in the dashboard or send fewer."}})

    # ponytail: row at a time, four small writes each — 13.3 s for a full 1000
    # against Postgres, comfortably inside the request timeout for a back-office
    # call. A single multi-row insert is the upgrade if bulk invites ever become
    # a hot path.
    data = []
    for row in body.sessions:
        try:
            data.append(create_session_for(key["customer_id"], key["live"], row))
        except HTTPException as exc:
            data.append(exc.detail if isinstance(exc.detail, dict) else {"error": {"code": "invalid_request", "message": str(exc.detail)}})
    created = sum(1 for r in data if "id" in r)
    return {"data": data, "created": created, "failed": len(data) - created}


def _own_session(session_id: str, key: dict) -> dict:
    doc = store().get("sessions", session_id)
    if not doc or doc["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such session."}})
    if doc.get("live", True) != key["live"]:
        raise HTTPException(403, {"error": {"code": "forbidden_environment", "message": "This session belongs to the other environment (test vs live)."}})
    return doc


# API-only integrators own the capture UI, so they hand us bytes instead of the
# applicant. Uploads are accepted before consent (their consent, their record)
# and on a retake after a failed extraction, which lands back in doc_captured.
DOCUMENT_UPLOAD_STATES = {state.CREATED, state.DOC_CAPTURED}
SIDE_PATHS = {"front": DOC_FRONT, "back": DOC_BACK}  # same object layout as the journey's signed PUTs


@router.post("/sessions/{session_id}/documents")
async def upload_documents(
    session_id: str,
    front: UploadFile = File(...),
    back: UploadFile | None = File(default=None),
    doc_type: str = Form(default=""),
    key=Depends(scoped("sessions")),
):
    """Direct document upload for integrations that never show our hosted
    journey (G4.1). Same bucket layout, same validation, and the same pipeline
    the browser path runs — only the door differs."""
    doc = expire_if_due(_own_session(session_id, key))
    if doc["status"] not in DOCUMENT_UPLOAD_STATES:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot upload documents from {doc['status']}."}})

    sides = {"front": await front.read()}
    if back is not None and back.filename:
        sides["back"] = await back.read()
    # Validate both sides before writing either: a rejected back must not leave
    # a half-uploaded document behind.
    for side, data in sides.items():
        if len(data) > settings().upload_max_bytes:
            raise HTTPException(413, {"error": {"code": "invalid_request", "message": f"Document {side} exceeds {settings().upload_max_bytes // (1024 * 1024)} MB."}})
        if not is_jpeg(data):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Document {side} must be a JPEG."}})
    for side, data in sides.items():
        objects().write(settings().uploads_bucket, f"{session_id}/{SIDE_PATHS[side]}", data)

    if doc_type:
        doc = store().update_session(session_id, lambda d: {**d, "doc_type": doc_type})
    store().append_event(session_id, {"type": "documents_uploaded", "via": "api", "sides": sorted(sides)})
    if doc["status"] == state.CREATED:
        doc = state.transition(store(), session_id, state.DOC_CAPTURED, expect=state.CREATED)
        emit(doc["customer_id"], "verification.started", thin(doc), live=doc.get("live", True))

    out = run_extraction(doc)
    body = {"id": session_id, "status": out["status"]}
    if "fields" in out:
        body["document"] = {"fields": out["fields"]}
    # Retake guidance, same codes the journey shows: reason plus how many tries
    # are left before the session goes to a human.
    body.update({k: out[k] for k in ("reason", "quality_reason", "attempts_left") if k in out})
    return body


FRAME_MAX_BYTES = 1024 * 1024  # a selfie frame is ~60 KB; 1 MB is already generous


@router.post("/sessions/{session_id}/liveness")
async def submit_liveness(
    session_id: str,
    frames: list[UploadFile] = File(...),
    key=Depends(scoped("sessions")),
):
    """Server-side liveness + match for API-only integrations (G4.2). Passive
    only: a turn challenge needs a screen to show the prompt on and a burst
    captured under it, which a server-to-server caller has neither of. Scores
    the journey would have re-challenged go to the decision table instead, so
    borderline liveness lands in review rather than approving quietly."""
    doc = expire_if_due(_own_session(session_id, key))
    # Same gate as the journey's selfie uploads: frames only while a face step
    # is open, so evidence can never be overwritten after a decision.
    if doc["status"] != state.FACE_PENDING:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot run face from {doc['status']}."}})
    if not 1 <= len(frames) <= MAX_SELFIE_FRAMES:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Send between 1 and {MAX_SELFIE_FRAMES} frames."}})

    burst = [await f.read() for f in frames]
    for i, data in enumerate(burst):
        if len(data) > FRAME_MAX_BYTES:
            raise HTTPException(413, {"error": {"code": "invalid_request", "message": f"Frame {i} exceeds {FRAME_MAX_BYTES // 1024} KB."}})
        if not is_jpeg(data):
            raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Frame {i} must be a JPEG."}})
    for i, data in enumerate(burst):
        objects().write(settings().uploads_bucket, f"{session_id}/{selfie_frame(i)}", data)

    run_face(doc, len(burst), active=False)
    # Read the decision back rather than returning what run_face hands the
    # journey: that payload is applicant-facing and must never carry reasons.
    fresh = store().get("sessions", session_id) or doc
    return {"id": session_id, "status": fresh["status"], "decision": fresh.get("decision", {})}


@router.get("/sessions/{session_id}")
def get_session(session_id: str, key=Depends(scoped("sessions"))):
    doc = _own_session(session_id, key)
    return {k: doc[k] for k in ("id", "status", "reference", "level", "created_at")}


@router.get("/sessions/{session_id}/result")
def get_result(session_id: str, key=Depends(scoped("sessions"))):
    doc = _own_session(session_id, key)
    if doc["status"] not in state.TERMINAL | {state.REVIEW}:
        raise HTTPException(409, {"error": {"code": "result_not_ready", "message": f"Session is {doc['status']}."}})
    evidence = {}
    for name, rec in (doc.get("evidence_paths") or {}).items():
        evidence[name] = {
            "url": objects().signed_get_url(rec["bucket"], rec["path"]),
            "file_id": rec["file_id"],
        }
    # The aggregate score and the rules behind it (G3.4/G3.5). Flags are the
    # score's derivation, not a summary of it, so a customer can act on the
    # number without having to guess what produced it. The velocity feature
    # counts stay internal — those are our working, not the customer's record.
    risk = doc.get("risk_features") or {}
    return {
        "id": doc["id"],
        "status": doc["status"],
        "decision": doc.get("decision", {}),
        "document": doc.get("extraction", {}),
        "face": doc.get("face", {}),
        "tamper": doc.get("tamper", {}),
        "risk": {k: risk[k] for k in ("risk_score", "risk_flags", "fraud_category") if k in risk},
        "reference": doc["reference"],
        "mode": mode_of(doc),
        "evidence": evidence,
    }


@router.get("/sessions/{session_id}/report")
def get_report(session_id: str, key=Depends(scoped("sessions"))):
    """The signed PDF record of a verification (G4.3): decision, checks,
    evidence thumbnails, timeline, and an Ed25519 signature over the file. Also
    filed as evidence, so the same bytes are retrievable later by file id."""
    from fastapi.responses import Response

    from app import report

    doc = _own_session(session_id, key)
    if doc["status"] not in state.TERMINAL | {state.REVIEW}:
        raise HTTPException(409, {"error": {"code": "result_not_ready", "message": f"Session is {doc['status']}."}})
    pdf = report.render(doc, store().events(session_id))
    path = f"{session_id}/report.pdf"
    objects().write(settings().evidence_bucket, path, pdf)
    # One file id per session, reused on regeneration: a fresh fl_ per download
    # would grow the file table for nothing and give auditors two names for the
    # same record.
    existing = (doc.get("evidence_paths") or {}).get("report")
    file_id = existing["file_id"] if existing else new_id("fl")
    store().put("files", file_id, {"customer_id": doc["customer_id"], "session_id": session_id, "bucket": settings().evidence_bucket, "path": path})
    if not existing:
        rec = {"bucket": settings().evidence_bucket, "path": path, "file_id": file_id}
        store().update_session(session_id, lambda d: {**d, "evidence_paths": {**(d.get("evidence_paths") or {}), "report": rec}})
    store().append_event(session_id, {"type": "report_issued", "file": file_id})
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="veritas-report-{session_id}.pdf"',
            "X-Veritas-File-Id": file_id,
        },
    )


@router.get("/report-key")
def report_key():
    """The public half of the report signing key — unauthenticated on purpose:
    a signature nobody can check is not a signature. Pin the key_id, not the
    URL, if you archive reports."""
    from app import report

    return {"alg": "Ed25519", "key_id": report.key_id(), "public_key": report.public_key_b64()}


@router.get("/sessions")
def list_sessions(status: str | None = None, created_after: str | None = None, limit: int = 50, cursor: str | None = None, key=Depends(scoped("sessions"))):
    limit = max(1, min(limit, 100))  # 0 or negative used to index rows[-1] on an empty page: 500
    before_created, before_id = _uncursor(cursor) if cursor else (None, None)
    rows = store().list_sessions(
        key["customer_id"], status, limit,
        live=key["live"], before_created=before_created, before_id=before_id,
    )
    next_cursor = _cursor(rows[-1]) if len(rows) == limit else None
    if created_after:
        rows = [s for s in rows if s["created_at"] > created_after]
    return {"data": [{k: s[k] for k in ("id", "status", "reference", "level", "created_at")} for s in rows], "next_cursor": next_cursor}


@router.post("/sessions/{session_id}/cancel")
def cancel(session_id: str, key=Depends(scoped("sessions"))):
    doc = _own_session(session_id, key)
    if doc["status"] in state.TERMINAL:
        raise HTTPException(409, {"error": {"code": "session_terminal", "message": "Already final."}})
    try:
        state.transition(store(), session_id, state.CANCELED)
    except state.BadTransition:
        # `deciding` is the one non-terminal status with no cancel edge: the
        # verdict is being written this instant. Used to be an unhandled 500.
        raise HTTPException(409, {"error": {"code": "bad_state", "message": "Session is deciding; read its result instead."}})
    return {"id": session_id, "status": state.CANCELED}


@router.delete("/sessions/{session_id}/data", status_code=202)
def erase_session_data(session_id: str, key=Depends(scoped("erasure"))):
    """Erasure with tombstone (data-protection doc): PII gone, audit intact."""
    from app.erasure import erase_session

    _own_session(session_id, key)
    erase_session(session_id, actor="api_key")
    return {"id": session_id, "erased": True}


class LevelBody(BaseModel):
    name: str
    documents: list[str]
    steps: list[str] = ["document", "face"]
    thresholds: dict = {}
    auto_approve: bool = True
    # G6.3. Off unless asked for: a credential is a durable statement about a
    # person, so minting them is a decision a customer makes, not a default
    # they discover. An empty claim list means the issuer's default subset.
    issue_credential: bool = False
    credential_claims: list[str] = []


def _enforce_jurisdictions(customer_id: str, level: dict) -> None:
    """400 if the level breaks a rule of a jurisdiction the tenant operates in.

    Enforced at the write rather than at decision time: a level that cannot
    satisfy a regulator should never come into existence, and finding out at
    the first live verification is the expensive way to learn it."""
    from app.compliance.jurisdictions import rules_for, violations

    customer = store().get("customers", customer_id) or {}
    broken = violations(level, rules_for(customer.get("compliance_jurisdictions", [])))
    if broken:
        raise HTTPException(400, {"error": {
            "code": "jurisdiction_rule",
            "message": " ".join(broken),
            "violations": broken,
        }})


def _enforce_documents(level: dict) -> None:
    """400 if the level names a document id the registry doesn't recognize."""
    from app import registry

    unknown = registry.unknown_ids(level["documents"])
    if unknown:
        raise HTTPException(400, {"error": {
            "code": "unknown_document",
            "message": f"Unknown document id(s): {', '.join(unknown)}",
            "documents": unknown,
        }})


@router.post("/levels", status_code=201)
def create_level(body: LevelBody, key=Depends(scoped("levels"))):
    lid = new_id("lv")
    doc = {"id": lid, "customer_id": key["customer_id"], **body.model_dump()}
    _enforce_documents(doc)
    _enforce_jurisdictions(key["customer_id"], doc)
    store().put("levels", lid, doc)
    return doc


@router.get("/levels")
def list_levels(key=Depends(scoped("levels"))):
    rows = store().list_by_customer("levels", key["customer_id"])
    return {"data": rows, "next_cursor": None}


@router.patch("/levels/{level_id}")
def patch_level(level_id: str, body: dict, key=Depends(scoped("levels"))):
    doc = store().get("levels", level_id)
    if not doc or doc["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such level."}})
    allowed = {"name", "documents", "steps", "thresholds", "auto_approve", "issue_credential", "credential_claims"}
    doc.update({k: v for k, v in body.items() if k in allowed})
    _enforce_documents(doc)
    _enforce_jurisdictions(key["customer_id"], doc)
    store().put("levels", level_id, doc)
    store().put("audit", new_id("ev"), {"type": "level_changed", "level": level_id, "customer_id": key["customer_id"], "at": _now()})
    if "thresholds" in body:  # the dashboard's flow-builder save routes through here too
        security_event("thresholds_changed", customer_id=key["customer_id"], level_id=level_id, keys=sorted(body["thresholds"]))
    return doc


class WebhookBody(BaseModel):
    url: str
    events: list[str] = []


@router.get("/webhook")
def get_webhook(key=Depends(scoped("webhooks"))):
    """Webhook config is per environment: the key's env (test/live) selects it,
    so integrating against vk_test_ can never touch the production endpoint."""
    from app.webhooks import config_id

    doc = store().get("webhookConfig", config_id(key["customer_id"], key["live"])) or store().get("webhookConfig", key["customer_id"]) or {}
    return {"url": doc.get("url"), "events": doc.get("events", [])}


@router.patch("/webhook")
def set_webhook(body: WebhookBody, key=Depends(scoped("webhooks"))):
    if not body.url.startswith("https://"):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook URL must be https."}})
    import secrets
    import socket

    from app.webhooks import check_host_public, config_id

    try:
        check_host_public(body.url)  # deliver() runs the same check again before every post (W-2)
    except ValueError:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook host must resolve to a public IP."}})
    except (socket.gaierror, IndexError):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "Webhook host does not resolve."}})

    secret = "whsec_" + secrets.token_urlsafe(24)  # reissued on every URL change
    store().put("webhookConfig", config_id(key["customer_id"], key["live"]), {"url": body.url, "events": body.events, "secret": secret})
    security_event("webhook_config_changed", customer_id=key["customer_id"], live=key["live"], host=body.url.split("//", 1)[1].split("/", 1)[0])
    return {"url": body.url, "events": body.events, "secret": secret}


@router.post("/webhook/test")
def webhook_test(key=Depends(scoped("webhooks"))):
    return emit(key["customer_id"], "test.ping", {}, live=key["live"])


@router.get("/events")
def list_events(limit: int = 50, cursor: str | None = None, key=Depends(scoped("events"))):
    limit = max(1, min(limit, 100))  # 0 or negative used to index rows[-1] on an empty page: 500
    before_created, before_id = _uncursor(cursor) if cursor else (None, None)
    rows = store().list_events(
        key["customer_id"], key["live"], limit,
        before_created=before_created, before_id=before_id,
    )
    next_cursor = _cursor(rows[-1]) if len(rows) == limit else None
    return {"data": [{k: v for k, v in e.items() if k != "customer_id"} for e in rows], "next_cursor": next_cursor}


@router.post("/events/{event_id}/redeliver")
def redeliver_event(event_id: str, key=Depends(scoped("events"))):
    """Replay a stored event through the delivery path (webhooks doc: DLQ
    recovery). Same signature scheme, fresh timestamp."""
    from app.webhooks import deliver

    rec = store().get("events", event_id)
    if not rec or rec["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such event."}})
    event = {k: v for k, v in rec.items() if k != "customer_id"}
    delivered = deliver(key["customer_id"], event, live=rec.get("live", key["live"]))
    return {"id": event_id, "redelivered": delivered}


@router.get("/files/{file_id}")
def get_file(file_id: str, key=Depends(scoped("files"))):
    from fastapi.responses import RedirectResponse

    rec = store().get("files", file_id)
    if not rec or rec["customer_id"] != key["customer_id"]:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such file."}})
    store().append_event(rec["session_id"], {"type": "evidence_url_issued", "file": file_id})
    security_event("evidence_url_issued", customer_id=key["customer_id"], session_id=rec["session_id"], file=file_id, actor="api_key")
    return RedirectResponse(objects().signed_get_url(rec["bucket"], rec["path"]), status_code=302)


# Long enough for the longest real name on any of the lists, with room to spare.
MAX_SCREEN_NAME = 300


class WatchlistCheck(BaseModel):
    name: str
    dob: str = ""


@router.post("/watchlists/check")
def watchlist_check(body: WatchlistCheck, key=Depends(scoped("compliance"))):
    """Screen a name against the loaded sanctions lists without opening a
    session (G5.3): the door for a customer's own onboarding checks and for
    re-screening an existing book against today's lists.

    POST, not GET, although nothing is created. A query string is copied into
    every access log along the path — uvicorn's own, Cloud Run's request log —
    and those logs are the one place erasure cannot reach (privacy doc: the
    erasure guarantee covers the store and the buckets). A name and a date of
    birth in the URL would outlive the very deletion we promise, in a system
    whose whole subject matter is that data. In a body they are read, matched
    and dropped.

    The lists that were consulted come back even when nothing matched — "no
    hits" is only meaningful next to what was actually searched, and a
    regulator asking "what did you check against on the 3rd" needs the answer
    to be in the response, not inferred."""
    from app.compliance.screen import check

    name, dob = body.name.strip(), body.dob.strip()
    if not name:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "A name is required."}})
    # A person's name is not 60 KB. Unbounded here means every token is
    # tokenized, keyed and scored against every candidate the retrieval returns,
    # which is work a caller should not be able to ask for by the megabyte.
    if len(name) > MAX_SCREEN_NAME:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"name must be at most {MAX_SCREEN_NAME} characters."}})
    return check(name, dob)


@router.get("/compliance/rules")
def compliance_rules(key=Depends(scoped("compliance"))):
    """The jurisdiction rules this tenant's levels are held to (G5.4).

    The FATF baseline is always in the list whether or not it was selected, so
    what comes back is the set a level is actually validated against rather
    than the set somebody remembered to tick."""
    from app.compliance.jurisdictions import rules_for

    customer = store().get("customers", key["customer_id"]) or {}
    selected = customer.get("compliance_jurisdictions", [])
    return {"selected": selected, "data": rules_for(selected)}


# One export per tenant at a time. Implemented with the shared window counter
# rather than a lock row, because that counter is already the cross-instance
# primitive here and a lock needs a table, a TTL and a release path that
# survives a crash. ponytail: the ceiling is that this is really
# one-export-per-minute — a retry straight after a *finished* export is refused
# too. That errs toward refusing a heavy query, which is the safe direction;
# swap in a real lock the day a tenant legitimately needs two a minute.
EXPORT_WINDOW_S = 60


@router.get("/compliance/report")
def compliance_report(
    format: str = "csv",
    from_: str = Query("", alias="from"),
    to: str = "",
    key=Depends(scoped("compliance")),
):
    """The regulator audit export (G5.5): sessions, decisions, screening
    outcomes and reviewer actions over a date range, streamed.

    Environment follows the key, as everywhere else — a sandbox key exports
    sandbox sessions, so test traffic can never contaminate a filing. Erased
    sessions appear as redacted rows rather than gaps; a range with holes in it
    is a question a regulator will ask."""
    from fastapi.responses import StreamingResponse

    from app.compliance.export import bounds, csv_stream, json_stream, rows

    if format not in ("csv", "json"):
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "format must be csv or json."}})
    if not from_ or not to:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "from and to are required (YYYY-MM-DD)."}})
    try:
        start, end = bounds(from_, to)
    except ValueError as exc:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": str(exc)}})
    if start > end:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "from must not be after to."}})
    # rate_count's second argument is the window's *bucket id*, not its length
    # (middleware.py:56 is the reference caller). Passing the length made the
    # bucket a constant, so the counter had no time component, only ever
    # incremented, and one export locked a tenant out of this endpoint forever
    # — durably, since SQLStore persists the row.
    if store().rate_count(f"export:{key['customer_id']}", int(time.time()) // EXPORT_WINDOW_S) > 1:
        raise HTTPException(429, {"error": {
            "code": "export_in_progress",
            "message": "An export is already running for this account. Wait for it to finish and retry.",
        }})

    stream = rows(key["customer_id"], live=key["live"], start=start, end=end)
    if format == "json":
        return StreamingResponse(json_stream(stream), media_type="application/json")
    return StreamingResponse(
        csv_stream(stream),
        media_type="text/csv",
        # Safe by construction: bounds() has already rejected anything that is
        # not YYYY-MM-DD, so neither value can carry the quote that used to
        # close the filename and inject a second header parameter.
        headers={"Content-Disposition": f'attachment; filename="veritas-compliance-{from_}-{to}.csv"'},
    )
