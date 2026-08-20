"""Applicant journey endpoints (/j/*), session-token authed. This is the
orchestration described in the runtime-pipeline doc: signed uploads, the
extraction ladder, portrait prefetch, liveness + match, decision, webhook."""

import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import state
from app.auth import require_session_token
from app.config import settings
from app.db import store
from app.decisions import decide
from app.extraction import extractor, gate, ExtractionFailed, WrongDocument
from app.face import face_client
from app.risk import client_ip, network_facts
from app.risk.aggregate import aggregate, vector as risk_vector
from app.risk.velocity import device_hash, features as risk_features
from app.storage import DOC_BACK, DOC_FRONT, objects, selfie_frame
from app.webhooks import emit

router = APIRouter(prefix="/j")


class TokenBody(BaseModel):
    token: str


def _session(token: str) -> dict:
    doc = require_session_token(token)
    if doc["status"] not in state.TERMINAL and time.time() > doc["expires_at_epoch"]:
        doc = state.transition(store(), doc["id"], state.EXPIRED)
        emit(doc["customer_id"], "verification.expired", _thin(doc), live=doc.get("live", True))
    return doc


def _thin(doc: dict) -> dict:
    return {"session_id": doc["id"], "reference": doc["reference"], "status": doc["status"]}


def _attempt(doc: dict, stage: str) -> int:
    """Bump and return the attempt count for a stage; caller enforces the cap."""
    def apply(d: dict) -> dict:
        d["attempts"][stage] = d["attempts"].get(stage, 0) + 1
        return d
    return store().update_session(doc["id"], apply)["attempts"][stage]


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


QUALITY_MIN_DEFAULT = 0.55  # PDF: below this the capture is not worth an OCR call
CLASSIFY_MIN_DEFAULT = 0.60  # below this, doc-type classification is unreliable -> review, not a retake


class QualityRejected(Exception):
    """Capture too poor to extract from; str() is the retake reason."""


def _doc_quality(session_id: str) -> dict | None:
    """Pre-OCR retake gate. The CV deps live in the face container (the API
    stays OpenCV-free), so this is an HTTP hop; None = not scoreable here
    (local/stub) and the ladder proceeds as before. A failed gate call never
    strands an applicant — a missed check costs one OCR call, nothing more."""
    if settings().local or not settings().face_service_url:
        return None
    from app.face import HttpFaceClient

    try:
        # ponytail: reaches into the face client for its OIDC header rather
        # than growing the FaceClient protocol for one caller; fold it into
        # FaceClient if a second call site ever needs doc quality.
        r = httpx.post(
            f"{settings().face_service_url}/doc-quality",
            json={"session_id": session_id},
            headers=HttpFaceClient()._headers(),
            timeout=30,
        )
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def _tamper_signals(session_id: str) -> dict | None:
    """Fused tamper_probability (G2.4) from the face service's per-signal
    scores. Same fail-open contract as _doc_quality: a missed call costs
    nothing but the fraud signal, never strands the applicant."""
    if settings().local or not settings().face_service_url:
        return None
    from app.tamper import fuse

    try:
        raw = face_client().tamper_signals(session_id)
        return {"probability": fuse(raw["signals"]), "signals": raw["signals"], "regions": raw["regions"]}
    except Exception:
        return None


@router.post("/extract")
def extract(body: TokenBody):
    doc = _session(body.token)
    if doc["status"] == state.DOC_CAPTURED:
        doc = state.transition(store(), doc["id"], state.EXTRACTING, expect=state.DOC_CAPTURED)
    elif doc["status"] != state.EXTRACTING:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot extract from {doc['status']}."}})

    level = store().get("levels", doc["level"]) or {}
    thresholds = level.get("thresholds", {})

    # Sandbox fixtures (API doc): test-key sessions short-circuit by reference.
    if not doc.get("live", True):
        fixture = _sandbox_extract(doc)
        if fixture is not None:
            return fixture

    try:
        if doc.get("live", True):
            # Always rectify: browser quad when captured, server-side corner
            # detection otherwise (the docaligner fallback). Corners are stored
            # flat (Firestore); the face service wants [[x,y]x4].
            quads = {
                kind: [flat[i : i + 2] for i in range(0, len(flat), 2)]
                for kind, flat in doc.get("corners", {}).items()
            }
            face_client().rectify(doc["id"], quads)
            # Readability gate BEFORE the ladder: an unreadable capture costs a
            # Laplacian here instead of a Document AI call.
            quality = _doc_quality(doc["id"])
            if quality and quality["quality_score"] < thresholds.get("quality_min", QUALITY_MIN_DEFAULT):
                raise QualityRejected(quality["reason"])
            # Raw upload bytes (pre-rectify, pre-quality-regrade): fused score
            # stored now so decide() has it once face scoring completes.
            tamper = _tamper_signals(doc["id"])
            if tamper:
                store().update_session(doc["id"], lambda d: {**d, "tamper": tamper})
        images = _load_doc_images(doc["id"])
        # Magic-byte validation (hardening ph2): the signed PUT pins the
        # content-type header, but only the bytes themselves prove JPEG.
        if any(not img.startswith(b"\xff\xd8\xff") for img in images):
            raise ExtractionFailed("not a JPEG")
        # One classify() call on the captured front feeds two consequences off
        # the same thresholds.classify_min bar (G1.4 + G1.5): at/above it the
        # classifier is trusted enough to auto-skip the document picker's job
        # on multi-doc levels (correct doc_type here instead of bouncing the
        # applicant back to a picker — the manual choice still wins below the
        # bar); below it extraction still runs, but the low-confidence call is
        # flagged after extraction (below) so decide() routes to manual review.
        classification = None
        if doc.get("live", True) and images:
            from app.classify import classify

            # Fail open like _doc_quality: classification is a nicety, so a
            # Gemini hiccup must never 500 the mandatory extract path. None =
            # no correction and no review flag — the applicant's choice stands.
            try:
                classification = classify(images[0])
            except Exception:
                classification = None
        conf_min = thresholds.get("classify_min", CLASSIFY_MIN_DEFAULT)
        offered = level.get("documents", [])
        if (
            classification
            and classification["confidence"] >= conf_min
            and len(offered) > 1
            and classification["doc_type"] in offered
            and classification["doc_type"] != doc.get("doc_type")
        ):
            doc = store().update_session(doc["id"], lambda d: {**d, "doc_type": classification["doc_type"]})
        from app.extraction import StubExtractor

        chosen = extractor() if doc.get("live", True) else StubExtractor()
        # Portrait crop + ghost check overlap the OCR ladder instead of
        # following it — the two only share the rectified front, already
        # written above. Shaves the whole face-service leg off the wait.
        portrait_future = None
        if doc.get("live", True):
            from concurrent.futures import ThreadPoolExecutor

            _pp = ThreadPoolExecutor(max_workers=1)
            portrait_future = _pp.submit(_portrait_fetch, doc["id"])
            _pp.shutdown(wait=False)
        result = chosen.extract(doc.get("doc_type", "bd_nid_smart"), images)
        if not gate(result, thresholds.get("ocr_conf_min", 0.85)):
            raise ExtractionFailed("all tiers below gate")
        # Low-confidence doc-type classification isn't grounds for a retake
        # (extraction already succeeded) — it routes to manual review instead.
        if classification and classification["confidence"] < conf_min:
            result["checks"]["classification"] = "fail"
    except QualityRejected as exc:
        attempts = _attempt(doc, "extract")
        doc = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(doc, attempts, "quality_rejected", str(exc))
    except WrongDocument:
        attempts = _attempt(doc, "extract")
        doc = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(doc, attempts, "wrong_document")
    except ExtractionFailed:
        attempts = _attempt(doc, "extract")
        doc = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(doc, attempts, "unreadable")

    # id_number_key powers the returning-applicant fast pass and the
    # same-face-different-ID review flag at the face step.
    id_no = str((result["fields"].get("id_number") or {}).get("value") or "").strip()
    store().update_session(doc["id"], lambda d: {**d, "extraction": result, **({"id_number_key": id_no} if id_no else {})})
    store().bump_usage(doc["customer_id"], f"extraction_{result['path']}")  # tier-rate metric
    doc = state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.EXTRACTING)
    portrait_data, ghost = portrait_future.result(timeout=90) if portrait_future else (None, None)
    if ghost:
        # Smart-NID ghost cross-check verdict: the decision engine turns a
        # "fail" into a doc_portrait_mismatch review.
        store().update_session(
            doc["id"],
            lambda d: {**d, "extraction": {**d["extraction"], "checks": {**d["extraction"].get("checks", {}), "ghost_portrait": ghost}}},
        )
    return {"status": doc["status"], "fields": result["fields"], "portrait": portrait_data}


def _portrait_fetch(session_id: str) -> tuple[str | None, str | None]:
    """Runs CONCURRENTLY with the extraction ladder (both only need the
    rectified front): crops + caches the ID portrait (embed-A prefetch) and
    returns (data_url, ghost_verdict). Best-effort — extraction never fails
    over the preview."""
    import base64

    try:
        res = face_client().portrait(session_id)
        gm = res.get("ghost_match")
        verdict = None
        if gm is not None:
            from app.decisions import GHOST_MATCH_FLOOR

            verdict = "fail" if gm < GHOST_MATCH_FLOOR else "pass"
        data = objects().read(settings().evidence_bucket, f"{session_id}/portrait.jpg")
        return "data:image/jpeg;base64," + base64.b64encode(data).decode(), verdict
    except Exception:
        return None, None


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


def _load_doc_images(session_id: str) -> list[bytes]:
    """Rectified evidence first, raw upload as fallback, per side."""
    images: list[bytes] = []
    for name in (DOC_FRONT, DOC_BACK):
        rect = f"{session_id}/{name.replace('.jpg', '-rect.jpg')}"
        if objects().exists(settings().evidence_bucket, rect):
            images.append(objects().read(settings().evidence_bucket, rect))
        elif objects().exists(settings().uploads_bucket, f"{session_id}/{name}"):
            images.append(objects().read(settings().uploads_bucket, f"{session_id}/{name}"))
    return images


def _sandbox_extract(doc: dict) -> dict | None:
    ref = doc.get("reference", "")
    for kind in ("blur", "glare", "crop"):
        if f"{kind}doc" in ref:
            attempts = _attempt(doc, "extract")
            d = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
            return _extract_failed(d, attempts, "quality_rejected", kind)
    if "wrongdoc" in ref:
        attempts = _attempt(doc, "extract")
        d = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(d, attempts, "wrong_document")
    return None  # every other fixture behaves at the face step


def _extract_failed(doc: dict, attempts: int, reason: str, quality_reason: str | None = None) -> dict:
    # quality_reason is a code (blur|glare|crop) the UI maps to copy — never a
    # score, never system vocabulary (UX flow: applicants see instructions).
    extra = {"quality_reason": quality_reason} if quality_reason else {}
    if attempts >= settings().max_attempts_per_stage:
        doc = state.transition(store(), doc["id"], state.REVIEW)
        from app.notify import notify_session

        notify_session(doc)
        emit(doc["customer_id"], "verification.review.opened", _thin(doc), live=doc.get("live", True))
        return {"status": doc["status"], "reason": reason, **extra}
    # Back to capture for another try.
    doc = state.transition(store(), doc["id"], state.DOC_CAPTURED)
    return {"status": doc["status"], "reason": reason, **extra, "attempts_left": settings().max_attempts_per_stage - attempts}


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
