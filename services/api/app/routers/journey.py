"""Applicant journey endpoints (/j/*), session-token authed. This is the
orchestration described in the runtime-pipeline doc: signed uploads, the
extraction ladder, portrait prefetch, liveness + match, decision, webhook.

The pipeline steps themselves live in app/pipeline.py — the API-only door
(POST /v1/sessions/{id}/documents) runs the same ones."""

import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import state
from app.auth import require_session_token
from app.config import settings
from app.db import store
from app.decisions import decide
from app.face import face_client
from app.pipeline import attempt as _attempt, expire_if_due, run_extraction, thin as _thin
from app.risk import client_ip, network_facts
from app.risk.aggregate import aggregate, vector as risk_vector
from app.risk.velocity import device_hash, features as risk_features
from app.storage import DOC_BACK, DOC_FRONT, objects, selfie_frame
from app.webhooks import emit

router = APIRouter(prefix="/j")


class TokenBody(BaseModel):
    token: str


def _session(token: str) -> dict:
    return expire_if_due(require_session_token(token))


@router.get("/session")
def bootstrap(token: str):
    doc = _session(token)
    level = store().get("levels", doc["level"]) or {}
    return {
        "status": doc["status"],
        "locale": doc["locale"],
        "documents": level.get("documents", []),
        "steps": level.get("steps", ["document", "face"]),
        "redirect_url": doc["redirect_url"],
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
    emit(doc["customer_id"], "verification.started", _thin(doc), live=doc.get("live", True))
    return {"status": doc["status"]}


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
MAX_SELFIE_FRAMES = 64  # hold-still 8 + 3 challenge bursts x 12, with headroom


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
    from app.storage import emulated

    if settings().local or emulated():
        # Browser PUTs to the API stand-in instead of GCS (see upload-local):
        # in-memory locally, real (emulated) GCS via the server in compose mode.
        return {"url": f"/j/upload-local/{body.kind}?token={body.token}&frame={body.frame}", "path": path}
    return {
        "url": objects().signed_put_url(settings().uploads_bucket, f"{doc['id']}/{path}"),
        "path": path,
        # V4-signed headers: the browser must send these on the PUT verbatim.
        "headers": {"x-goog-content-length-range": f"0,{settings().upload_max_bytes}"},
    }


@router.put("/upload-local/{kind}")
async def upload_local(kind: str, token: str, request: Request, frame: int = 0):
    """Local-mode stand-in for the direct-to-GCS PUT so the browser journey
    works end to end without cloud credentials. Cloud uploads never touch the
    API (pipeline doc); this route 404s outside VERITAS_LOCAL."""
    from app.storage import emulated

    if not (settings().local or emulated()):
        raise HTTPException(404, {"error": {"code": "not_found", "message": "Local mode only."}})
    doc = _session(token)
    _gate_upload(doc, kind, frame)
    path = {"doc-front": DOC_FRONT, "doc-back": DOC_BACK, "selfie": selfie_frame(frame)}[kind]
    objects().write(settings().uploads_bucket, f"{doc['id']}/{path}", await request.body())
    return {"ok": True}


@router.post("/extract")
def extract(body: TokenBody):
    return run_extraction(_session(body.token))


def _evidence_paths(session_id: str, customer_id: str) -> dict:
    """Record what evidence exists (bucket+path per artifact) and mint fl_
    records so /v1/files can serve audited signed URLs."""
    from app.ids import new_id

    candidates = {
        "doc_front": (settings().evidence_bucket, f"{session_id}/doc-front-rect.jpg"),
        "doc_back": (settings().evidence_bucket, f"{session_id}/doc-back-rect.jpg"),
        "doc_front_raw": (settings().uploads_bucket, f"{session_id}/{DOC_FRONT}"),
        "selfie": (settings().uploads_bucket, f"{session_id}/{selfie_frame(0)}"),
    }
    out = {}
    for name, (bucket, path) in candidates.items():
        if objects().exists(bucket, path):
            fid = new_id("fl")
            store().put("files", fid, {"customer_id": customer_id, "session_id": session_id, "bucket": bucket, "path": path})
            out[name] = {"bucket": bucket, "path": path, "file_id": fid}
    return out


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


CHALLENGE_PROMPTS = ("turn_left", "turn_right")  # verifiable from head yaw
# A prompt is only scoreable briefly: past this, /j/face re-mints instead of
# scoring, so a prompt leaked early can't be answered with prepared footage
# at leisure. Generous enough for slow networks + the 0.9 s get-ready beat.
CHALLENGE_TTL_S = 60


def _issue_challenge(doc: dict, previous: str | None = None, issue: str | None = None, observed: str | None = None) -> dict:
    """Mint a fresh random turn prompt and hand the session back to
    FACE_PENDING for another guided burst. Repeats are allowed on retry: with
    two prompts, excluding the failed one made every retry 100% predictable."""
    import secrets as _secrets

    prompt = _secrets.choice(CHALLENGE_PROMPTS)
    store().update_session(doc["id"], lambda d: {**d, "face_challenge": {"prompt": prompt, "issued_at": time.time()}})
    store().append_event(doc["id"], {"type": "liveness_challenge", "prompt": prompt, "issue": issue, "observed": observed})
    state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.DECIDING)
    out: dict = {"status": "challenge", "prompt": prompt}
    if issue:
        out["reason"] = issue
        out["observed"] = observed
        out["expected"] = (previous or "").removeprefix("turn_")
    return out


RETURNING_SIM = 0.65  # ponytail: selfie-vs-selfie cosine; calibrate on real repeat traffic
FACE_REUSE_SIM = 0.70  # stricter than RETURNING_SIM: this one flags fraud


def _bucket(v: float) -> int:
    return min(9, max(0, int(v * 10)))


def _cosine(a: list[float] | None, b: list[float] | None) -> float | None:
    if not a or not b or len(a) != len(b):
        return None
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na < 1e-9 or nb < 1e-9:
        return None
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def _prior_approved(doc: dict) -> dict | None:
    """An approved session of this customer with the same ID number and a
    stored selfie embedding — the anchor for the returning fast pass."""
    key = doc.get("id_number_key")
    if not key:
        return None
    try:
        rows = store().list_sessions(doc["customer_id"], state.APPROVED, 100)
    except Exception:
        return None
    for s in rows:
        if s["id"] != doc["id"] and s.get("id_number_key") == key and s.get("face_embed"):
            return s
    return None


def _face_reuse(doc: dict, embed: list[float]) -> bool:
    """Same face already approved under a DIFFERENT ID number → fraud smell,
    route to review. Same ID number is the legitimate returning case."""
    key = doc.get("id_number_key")
    try:
        rows = store().list_sessions(doc["customer_id"], state.APPROVED, 100)
    except Exception:
        return False
    for s in rows:
        if s["id"] == doc["id"] or s.get("id_number_key") == key:
            continue
        sim = _cosine(embed, s.get("face_embed"))
        if sim is not None and sim >= FACE_REUSE_SIM:
            return True
    return False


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
    # describing the burst that actually got scored.
    facts = network_facts(client_ip(request))
    if facts:
        _merge_signals(doc["id"], network_at_face=facts)
    doc = state.transition(store(), doc["id"], state.DECIDING, expect=state.FACE_PENDING)
    try:
        return _face_run(doc, body)
    except Exception:
        # Any crash mid-check must hand the session back to face_pending, or
        # every retry 409s against a stuck `deciding` and the applicant's
        # "Try again" goes nowhere. No-op if the state already moved on.
        try:
            state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.DECIDING)
        except Exception:
            pass
        raise


def _face_run(doc: dict, body: FaceBody) -> dict:
    import httpx

    if doc.get("live", True):
        challenge = doc.get("face_challenge")
        # A prompt is only scoreable within its TTL: stale ones re-mint so a
        # leaked prompt can't be answered with prepared footage at leisure.
        if challenge and time.time() - challenge.get("issued_at", 0) > CHALLENGE_TTL_S:
            return _issue_challenge(doc, previous=challenge["prompt"], issue="expired")
        if not challenge:
            # Returning applicant: same ID number as a prior approved session.
            # Score the hold-still burst passively; if the fresh selfie matches
            # that session's stored selfie embedding, skip the turn challenge —
            # the earlier verification vouches doc-vs-face, and passive
            # liveness (plus the borderline re-challenge below) still gates.
            scores = None
            prior = _prior_approved(doc)
            if prior is not None:
                try:
                    candidate = face_client().liveness_match(doc["id"], body.frame_count)
                except Exception:
                    candidate = None
                if candidate:
                    sim = _cosine(candidate.get("embed"), prior.get("face_embed"))
                    if sim is not None and sim >= RETURNING_SIM:
                        candidate["returning_match"] = round(sim, 4)
                        candidate["match"] = max(candidate["match"], round(sim, 4))
                        scores = candidate
            if scores is None:
                # Active liveness is mandatory for first-time faces: this call
                # only mints the turn prompt; scoring happens on the guided burst.
                return _issue_challenge(doc)
        else:
            try:
                scores = face_client().liveness_match(doc["id"], body.frame_count, challenge=challenge["prompt"])
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 422:
                    raise
                # No usable frames (no face at all): same retry path as a bad turn.
                scores = {"liveness": 0.0, "match": 0.0, "liveness_mode": "active",
                          "challenge": {"ok": False, "observed": "none", "issue": "no_face"}}
            verdict = scores.get("challenge") or {}
            if not verdict.get("ok"):
                if _attempt(doc, "face_challenge") < settings().max_attempts_per_stage:
                    return _issue_challenge(doc, previous=challenge["prompt"], issue=verdict.get("issue") or "no_turn", observed=verdict.get("observed"))
                # Out of attempts: cap liveness at the decline floor so decide()
                # routes to human review (or decline on a clear mismatch) — a
                # failed active check must never silently approve.
                from app.decisions import LIVENESS_DECLINE_FLOOR as _floor

                scores["liveness"] = min(scores["liveness"], _floor)
            else:
                # A verified head turn is stronger anti-spoof evidence than a
                # passive score over moving frames; floor it above liveness_min.
                scores["liveness"] = max(scores["liveness"], 0.95)
    else:
        # Sandbox: canned scores, no face-service call (API doc: fixtures).
        scores = {"liveness": 0.97, "match": 0.90, "liveness_mode": "passive"}
        ref = doc.get("reference", "")
        if "decline" in ref:
            scores = {"liveness": 0.95, "match": 0.10, "liveness_mode": "passive"}
        elif "review" in ref:
            scores = {"liveness": 0.95, "match": 0.35, "liveness_mode": "passive"}
        elif "challenge" in ref and not doc.get("face_challenge"):
            scores = {"liveness": 0.65, "match": 0.92, "liveness_mode": "passive"}
        if "tamper" in ref:
            doc = {**doc, "tamper": {"probability": 0.95, "signals": {}, "regions": []}}
        if "slow" in ref:
            time.sleep(min(30, 5))  # ponytail: 5 s locally; enough to exercise pending UI

    # Borderline passive liveness -> one randomized active challenge (UX flow
    # S7): a fresh burst under an unpredictable prompt, then decide regardless.
    level_t = (store().get("levels", doc["level"]) or {}).get("thresholds", {})
    liveness_min = level_t.get("liveness_min", 0.90)
    from app.decisions import LIVENESS_DECLINE_FLOOR

    if (
        LIVENESS_DECLINE_FLOOR <= scores["liveness"] < liveness_min
        and not doc.get("face_challenge")
    ):
        import secrets as _secrets

        prompt = _secrets.choice(CHALLENGE_PROMPTS)
        store().update_session(doc["id"], lambda d: {**d, "face_challenge": {"prompt": prompt, "issued_at": time.time()}})
        store().append_event(doc["id"], {"type": "liveness_challenge", "prompt": prompt})
        doc = state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.DECIDING)
        return {"status": "challenge", "prompt": prompt}
    embed = scores.pop("embed", None)
    level = store().get("levels", doc["level"]) or {}
    edited = sum(1 for f in doc["extraction"]["fields"].values() if f.get("edited"))

    # Risk is scored BEFORE the decision, because the decision table reads it
    # (G3.5). Frozen here rather than recomputed on read: the velocity counts
    # keep moving, and the decision has to stay auditable against the numbers
    # it was actually made on (G3.3).
    reused = doc.get("live", True) and bool(embed) and _face_reuse(doc, embed)
    fresh = store().get("sessions", doc["id"]) or doc
    velocity = risk_features(fresh, face_reuse=reused, returning="returning_match" in scores)
    risk = {
        "features": velocity,
        **aggregate(
            risk_vector(
                extraction=doc["extraction"], face=scores, tamper=doc.get("tamper", {}),
                signals=fresh.get("signals", {}), velocity=velocity,
            ),
            level.get("thresholds", {}),
            level.get("risk_weights", {}),
        ),
    }

    outcome, reasons = decide(doc["extraction"], scores, level.get("thresholds", {}), edited, doc.get("tamper", {}), risk)
    if not level.get("auto_approve", True) and outcome == "approved":
        outcome, reasons = "review", ["auto_approve_disabled"]
    if doc.get("live", True):
        # Gates outside the decision table because they can only ever demote:
        # the same face approved under a different ID number, and sanctions/PEP
        # screening (a no-op until SCREENING_URL is configured).
        from app.screening import screen

        extra = ["face_reuse"] if reused else []
        fields = doc["extraction"]["fields"]
        extra += screen((fields.get("full_name") or {}).get("value"), (fields.get("date_of_birth") or {}).get("value"))
        if extra:
            reasons = [*reasons, *extra]
            if outcome == "approved":
                outcome = "review"

    decision = {"outcome": outcome, "reasons": reasons, "decided_by": "auto", "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    evidence = _evidence_paths(doc["id"], doc["customer_id"])
    store().update_session(
        doc["id"],
        lambda d: {
            **d, "face": scores, "decision": decision, "evidence_paths": evidence,
            "risk_features": risk,
            **({"face_embed": embed} if embed else {}),
            **({"tamper": doc["tamper"]} if "tamper" in doc else {}),
        },
    )
    doc = state.transition(store(), doc["id"], {"approved": state.APPROVED, "review": state.REVIEW, "declined": state.DECLINED}[outcome])
    from app.notify import notify_session

    notify_session(doc)

    store().bump_usage(doc["customer_id"], f"decisions_{outcome}")
    # Score histograms per outcome (0.1-wide buckets): the calibration loop for
    # match/liveness thresholds, visible in /d/insights usage.
    store().bump_usage(doc["customer_id"], f"hist_match_{outcome}_{_bucket(scores['match'])}")
    store().bump_usage(doc["customer_id"], f"hist_liveness_{outcome}_{_bucket(scores['liveness'])}")
    event = "verification.review.opened" if outcome == "review" else "verification.completed"
    # risk_score/risk_flags ride along so a customer can triage from the
    # webhook alone. Still no PII in the payload (webhooks doc): a score and a
    # list of rule names say nothing about who the applicant is.
    emit(
        doc["customer_id"], event,
        {**_thin(doc), "outcome": outcome, "decided_by": "auto",
         "risk_score": risk["risk_score"], "risk_flags": risk["risk_flags"]},
        live=doc.get("live", True),
    )
    return {"status": doc["status"], "redirect_url": doc["redirect_url"]}
