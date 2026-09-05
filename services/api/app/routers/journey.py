"""Applicant journey endpoints (/j/*), session-token authed. What is left here
is what the browser needs and the API door does not: consent and device
signals, signed upload URLs, the local upload stand-in, field confirmation.

The pipeline itself — extraction ladder, portrait prefetch, liveness + match,
decision, webhook — lives in app/pipeline.py, shared with the API-only door
(POST /v1/sessions/{id}/documents and .../liveness)."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app import registry, state
from app.auth import require_session_token
from app.config import settings
from app.decisions import DEFAULT_THRESHOLDS
from app.db import store
from app.face import face_client
from app.pipeline import MAX_SELFIE_FRAMES, expire_if_due, run_extraction, run_face, thin as _thin
from app.risk import client_ip, network_facts
from app.risk.velocity import device_hash
from app.storage import DOC_BACK, DOC_FRONT, objects, selfie_frame
from app.vc.fastpass import disclosed_extraction, mode_of
from app.webhooks import emit

router = APIRouter(prefix="/j")


class TokenBody(BaseModel):
    token: str


def _session(token: str) -> dict:
    return expire_if_due(require_session_token(token))


@router.get("/session")
def bootstrap(token: str):
    from app import theme as theme_mod

    doc = _session(token)
    level = store().get("levels", doc["level"]) or {}
    customer = store().get("customers", doc["customer_id"]) or {}
    t = {**DEFAULT_THRESHOLDS, **level.get("thresholds", {})}
    mode = mode_of(doc)
    fast = doc.get("fast_pass") or {}
    return {
        "status": doc["status"],
        "locale": doc["locale"],
        "documents": level.get("documents", []),
        # The same list, described from the registry (name, class, sides) so
        # the picker needs no client-side catalogue (G11.5). `documents` stays
        # the id list the native SDK contract reads; this is additive.
        "document_options": [o for o in (registry.describe(d) for d in level.get("documents", [])) if o],
        # A fast pass replaces the document leg, so its steps are the two the
        # applicant actually walks: choose what to share, then the selfie.
        "steps": ["disclose", "face"] if mode == "fast_pass" else level.get("steps", ["document", "face"]),
        "mode": mode,
        # The menu the holder chooses from — their own claims, read back to
        # them. Only what they tick reaches the tenant.
        "disclosure": sorted(fast.get("offered") or {}) if fast else [],
        "redirect_url": doc["redirect_url"],
        # Tenant logo/colors (G10.3) — plan-gated inside journey_theme, so a
        # starter tenant's stray theme data (there shouldn't be any) never
        # reaches an applicant's browser.
        "theme": theme_mod.journey_theme(doc["customer_id"], customer),
        # The client-side capture gate, from level config rather than baked
        # into each SDK build (golden rule: thresholds are never in code or
        # images). Native SDKs have no other way to read the level.
        "quality": {"blur_min": t["capture_blur_min"], "glare_max": t["capture_glare_max"]},
        # G9.2: lets the slow-wait screens tell a resuming applicant they can
        # safely close the tab. True whether the email came from the tenant at
        # session creation (POST /v1/sessions) or from the applicant's own
        # opt-in at consent below — notify_session (app/notify) treats both
        # the same way.
        "notify_opt_in": bool((doc.get("metadata") or {}).get("notifications", {}).get("email")),
    }


class Signals(BaseModel):
    """Device hints the browser reports at the consent step (G3.1) — raw input
    for risk scoring, nothing more. Explicit bounded fields only: pydantic drops
    unknown keys, so an applicant's browser can never write arbitrary data into
    the session, and docs/privacy.html can name every value we keep. None of it
    is a fingerprint (no canvas/WebGL/font/audio probing) and none of it leaves
    this session — see the data inventory in the data-protection doc."""

    user_agent: str = Field(default="", max_length=512)
    platform: str = Field(default="", max_length=64)
    language: str = Field(default="", max_length=32)
    timezone: str = Field(default="", max_length=64)
    timezone_offset: int = Field(default=0, ge=-1440, le=1440)  # minutes from UTC
    screen_w: int = Field(default=0, ge=0, le=100_000)
    screen_h: int = Field(default=0, ge=0, le=100_000)
    pixel_ratio: float = Field(default=0.0, ge=0, le=100)
    # The headless tells: automation flag plus the two properties emulated
    # browsers most often get wrong for the device their UA claims to be.
    webdriver: bool = False
    touch_points: int = Field(default=0, ge=0, le=1000)
    cores: int = Field(default=0, ge=0, le=1024)


class ConsentBody(TokenBody):
    signals: Signals | None = None
    # G9.2: the applicant's own opt-in for a result email, for the hosted link
    # that never carried a tenant-supplied applicant_email (POST /v1/sessions).
    # Email only — SMS needs a phone number and no capture screen in the
    # hosted journey collects one.
    email: str = Field(default="", max_length=254)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip()
        if value and (value.count("@") != 1 or "." not in value.rsplit("@", 1)[1]):
            raise ValueError("email must be a valid email address")
        return value


def _merge_signals(session_id: str, **parts) -> None:
    """Signals accrete from several places (the browser's device hints at
    consent, the network lookup at consent and again at face); each writer
    merges rather than replaces so a session missing one never loses another."""
    store().update_session(session_id, lambda d: {**d, "signals": {**d.get("signals", {}), **parts}})


@router.post("/consent")
def consent(body: ConsentBody, request: Request):
    doc = _session(body.token)
    # Applicant's own address, not the Hosting front end's — the whole point of
    # the XFF hop. The consent record has always wanted the real one.
    ip = client_ip(request)
    store().append_event(doc["id"], {"type": "consent", "text_version": "v1", "ip": ip})
    doc = state.transition(store(), doc["id"], state.DOC_CAPTURED, expect=state.CREATED)
    # After the transition, never before: signals are collected under the
    # consent this call records, and a replayed consent (which fails the CAS
    # above) must not overwrite what the first device reported. The applicant's
    # first contact is also the earliest honest place for the network lookup —
    # /v1/sessions is a server-to-server call and would geolocate the customer.
    parts = {} if body.signals is None else {**body.signals.model_dump()}
    if parts:
        # Written here, not derived at decision time: this is the key the
        # velocity query matches other sessions' rows against (G3.3).
        parts["device_hash"] = device_hash(parts)
    facts = network_facts(ip)
    if facts:
        parts["network"] = facts
    if parts:
        _merge_signals(doc["id"], **parts)
    if body.email:
        # Merged, not replaced, so this can never clobber a contact the tenant
        # already supplied at session creation — same shape as _merge_signals.
        store().update_session(doc["id"], lambda d: {
            **d,
            "metadata": {**d.get("metadata", {}), "notifications": {**(d.get("metadata", {}).get("notifications") or {}), "email": body.email}},
        })
    emit(doc["customer_id"], "verification.started", _thin(doc), live=doc.get("live", True))
    notify_opt_in = bool(body.email or (doc.get("metadata") or {}).get("notifications", {}).get("email"))
    return {"status": doc["status"], "notify_opt_in": notify_opt_in}


class DiscloseBody(TokenBody):
    claims: list[str] = []


@router.post("/disclose")
def disclose(body: DiscloseBody):
    """The holder's selective-disclosure choice, and the only place a fast
    pass decides what the tenant is told.

    Two consents land here, not one. Which claims travel is the choice the
    screen is about; the other is the biometric comparison the fast pass rests
    on, which the screen now names in its own sentence rather than leaving
    implied. It is not refusable while continuing — a fast pass is that
    comparison — so the refusal is to abandon, which the screen says.

    Withholding everything is allowed and means something: the tenant still
    learns that a real, previously verified person is on the other end, which
    is sometimes the entire question. Refusing that choice would make the
    consent theatre.

    A claim the credential does not carry is refused rather than ignored — a
    client sending one has a bug, and silently dropping it would let a tenant
    believe they asked for a field and were given nothing.
    """
    doc = _session(body.token)
    fast = doc.get("fast_pass")
    if not fast:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": "This session is not a fast pass."}})
    if doc["status"] != state.DOC_CAPTURED:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot choose what to share from {doc['status']}."}})
    offered = fast.get("offered") or {}
    unknown = [c for c in body.claims if c not in offered]
    if unknown:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": f"Not in this credential: {', '.join(sorted(unknown))}."}})

    disclosed = {name: offered[name] for name in body.claims}
    store().update_session(doc["id"], lambda d: {
        **d,
        "fast_pass": {**d["fast_pass"], "disclosed": sorted(disclosed)},
        # The credential is this session's document evidence, so the disclosed
        # claims are its extraction. Everything downstream — the decision
        # table, the report, the audit export — then works unchanged.
        "extraction": disclosed_extraction(disclosed),
    })
    store().append_event(doc["id"], {"type": "disclosure", "claims": sorted(disclosed), "withheld": sorted(set(offered) - set(disclosed))})
    # The other thing the holder is agreeing to here, and the one a biometric
    # regime asks about: their face template from an earlier verification is
    # read and scored against the selfie they are about to take. Recorded apart
    # from the claims choice because it is a different consent about a
    # different kind of data, and the claims record cannot stand in for it.
    #
    # The payload names nothing about where the template came from. The
    # presenting tenant reads this stream, and the anchor session and issuing
    # tenant are exactly what they must never learn (T-FP-4).
    store().append_event(doc["id"], {"type": "biometric_consent", "text_version": "v1"})
    # Straight through the extraction leg, which the credential has already
    # done: nothing is read off a photograph here.
    state.transition(store(), doc["id"], state.EXTRACTING, expect=state.DOC_CAPTURED)
    doc = state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.EXTRACTING)
    return {"status": doc["status"], "shared": sorted(disclosed)}


@router.post("/abandon")
def abandon(body: TokenBody):
    """Consent declined (from S1) or explicit exit later in the flow. Either
    way the customer learns via verification.abandoned; nothing more is
    collected."""
    doc = _session(body.token)
    if doc["status"] in state.TERMINAL:
        return {"status": doc["status"]}
    to = state.ABANDONED_CONSENT if doc["status"] == state.CREATED else state.CANCELED
    doc = state.transition(store(), doc["id"], to)
    emit(doc["customer_id"], "verification.abandoned", _thin(doc), live=doc.get("live", True))
    return {"status": doc["status"]}


class UploadUrlBody(TokenBody):
    kind: str  # doc-front | doc-back | selfie
    frame: int = 0
    doc_type: str = ""
    corners: list[list[float]] | None = None


# Uploads are stage-scoped: doc sides only while capturing (incl. retakes, which
# transition back to doc_captured), selfies only while a face step is open.
# Everything else — terminal sessions included — gets a clean 409, so evidence
# can never be overwritten after a decision.
UPLOAD_STATES = {
    "doc-front": {state.DOC_CAPTURED},
    "doc-back": {state.DOC_CAPTURED},
    "selfie": {state.FACE_PENDING},
}


def _gate_upload(doc: dict, kind: str, frame: int) -> None:
    allowed = UPLOAD_STATES.get(kind)
    if allowed is None:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "kind must be doc-front, doc-back, or selfie"}})
    if doc["status"] not in allowed:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot upload {kind} from {doc['status']}."}})
    if kind == "selfie" and not 0 <= frame < MAX_SELFIE_FRAMES:
        raise HTTPException(400, {"error": {"code": "invalid_request", "message": "frame out of range"}})


@router.post("/warmup")
def warmup(body: TokenBody):
    """Fire-and-forget from the capture screen: pulls a face instance out of
    cold start and loads its models while the applicant is still framing the
    photo, so /j/extract hits a warm service. Token-gated to stop drive-by
    instance spinning."""
    _session(body.token)
    try:
        face_client().warm()
    except Exception:
        pass
    return {"ok": True}


@router.post("/upload-url")
def upload_url(body: UploadUrlBody):
    doc = _session(body.token)
    _gate_upload(doc, body.kind, body.frame)
    path = {"doc-front": DOC_FRONT, "doc-back": DOC_BACK, "selfie": selfie_frame(body.frame)}.get(body.kind)
    if body.doc_type:
        store().update_session(doc["id"], lambda d: {**d, "doc_type": body.doc_type})
    if body.corners:
        # The quad is stored flat [x0,y0,x1,y1,...] (a Firestore-era shape kept
        # for compatibility), re-paired in extract() before the face service.
        flat = [c for point in body.corners for c in point]
        store().update_session(doc["id"], lambda d: {**d, "corners": {**d.get("corners", {}), body.kind: flat}})
    if settings().local:
        # Quick mode has no object store at all (MemoryObjects), so there is no
        # URL to sign — the browser PUTs to the API stand-in instead. Compose
        # mode signs for real against the emulator, same as the cloud.
        return {"url": f"/j/upload-local/{body.kind}?token={body.token}&frame={body.frame}", "path": path}
    return {
        "url": objects().signed_put_url(settings().uploads_bucket, f"{doc['id']}/{path}"),
        "path": path,
        # V4-signed headers: the browser must send these on the PUT verbatim.
        "headers": {"x-goog-content-length-range": f"0,{settings().upload_max_bytes}"},
    }


@router.put("/upload-local/{kind}")
async def upload_local(kind: str, token: str, request: Request, frame: int = 0):
    """Quick-mode stand-in for the direct-to-GCS PUT so the browser journey
    works without an object store. Compose and the cloud both sign a real URL
    and never route bytes through the API (pipeline doc); this route 404s
    outside VERITAS_LOCAL."""
    if not settings().local:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "Local mode only."}})
    doc = _session(token)
    _gate_upload(doc, kind, frame)
    path = {"doc-front": DOC_FRONT, "doc-back": DOC_BACK, "selfie": selfie_frame(frame)}[kind]
    objects().write(settings().uploads_bucket, f"{doc['id']}/{path}", await request.body())
    return {"ok": True}


@router.post("/extract")
def extract(body: TokenBody):
    return run_extraction(_session(body.token))


class ConfirmBody(TokenBody):
    edits: dict[str, str] = {}


@router.post("/confirm")
def confirm(body: ConfirmBody):
    doc = _session(body.token)
    if doc["status"] != state.FACE_PENDING:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot confirm from {doc['status']}."}})

    def apply(d: dict) -> dict:
        for field, value in body.edits.items():
            if field in d["extraction"]["fields"]:
                # Edits are honest input, not trusted truth (UX flow S5).
                d["extraction"]["fields"][field] = {"value": value, "confidence": 0.0, "edited": True}
        return d

    store().update_session(doc["id"], apply)
    # Embed-A prefetch happens at extract time now (_portrait_preview); the
    # face step recomputes on a cache miss, so nothing else is needed here.
    return {"status": state.FACE_PENDING}


class FaceBody(TokenBody):
    frame_count: int = 8


@router.post("/face")
def face(body: FaceBody, request: Request):
    doc = _session(body.token)
    if doc["status"] != state.FACE_PENDING:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot run face from {doc['status']}."}})
    # Second lookup, at the submit that decides: an applicant who consented on
    # one network and finished on another is exactly what the aggregator wants
    # to see. Repeat calls in the challenge loop overwrite, so this ends up
    # describing the burst that actually got scored. Journey-only: the API
    # door's request comes from the customer's server, whose address says
    # nothing about the applicant.
    facts = network_facts(client_ip(request))
    if facts:
        _merge_signals(doc["id"], network_at_face=facts)
    return run_face(doc, body.frame_count)
