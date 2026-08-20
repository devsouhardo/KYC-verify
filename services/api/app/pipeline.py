"""The verification pipeline itself, independent of who triggers it.

Two front doors run the same steps: the hosted journey (`/j/extract`, browser
with a session token) and API-only integrators (`POST /v1/sessions/{id}/documents`,
server-to-server with an API key). Everything they share lives here so the two
can never drift — the runtime-pipeline doc describes one ladder, not two.
"""

import base64
import time

import httpx
from fastapi import HTTPException

from app import state
from app.config import settings
from app.db import store
from app.extraction import ExtractionFailed, WrongDocument, extractor, gate
from app.face import face_client
from app.storage import DOC_BACK, DOC_FRONT, objects
from app.webhooks import emit

QUALITY_MIN_DEFAULT = 0.55  # PDF: below this the capture is not worth an OCR call
CLASSIFY_MIN_DEFAULT = 0.60  # below this, doc-type classification is unreliable -> review, not a retake

# The signed PUT (journey) and the multipart form (API) both pin a content type,
# but only the bytes themselves prove JPEG.
JPEG_MAGIC = b"\xff\xd8\xff"


def is_jpeg(data: bytes) -> bool:
    return data.startswith(JPEG_MAGIC)


def thin(doc: dict) -> dict:
    """The no-PII session summary every webhook payload is built from."""
    return {"session_id": doc["id"], "reference": doc["reference"], "status": doc["status"]}


def expire_if_due(doc: dict) -> dict:
    """Lapse a session whose window has closed. Every entry point calls this
    before acting on a session, so an expired link is dead on both doors."""
    if doc["status"] not in state.TERMINAL and time.time() > doc["expires_at_epoch"]:
        doc = state.transition(store(), doc["id"], state.EXPIRED)
        emit(doc["customer_id"], "verification.expired", thin(doc), live=doc.get("live", True))
    return doc


def attempt(doc: dict, stage: str) -> int:
    """Bump and return the attempt count for a stage; caller enforces the cap."""
    def apply(d: dict) -> dict:
        d["attempts"][stage] = d["attempts"].get(stage, 0) + 1
        return d
    return store().update_session(doc["id"], apply)["attempts"][stage]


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


def run_extraction(doc: dict) -> dict:
    """The document leg: rectify, quality gate, tamper scan, classify, extract,
    portrait prefetch. Returns the journey's response shape — `status` plus
    either `fields`/`portrait` (advanced to face_pending) or `reason` (sent back
    to capture, or to review once attempts run out)."""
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
        if any(not is_jpeg(img) for img in images):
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
        attempts = attempt(doc, "extract")
        doc = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(doc, attempts, "quality_rejected", str(exc))
    except WrongDocument:
        attempts = attempt(doc, "extract")
        doc = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
        return _extract_failed(doc, attempts, "wrong_document")
    except ExtractionFailed:
        attempts = attempt(doc, "extract")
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
            attempts = attempt(doc, "extract")
            d = state.transition(store(), doc["id"], state.EXTRACTION_FAILED)
            return _extract_failed(d, attempts, "quality_rejected", kind)
    if "wrongdoc" in ref:
        attempts = attempt(doc, "extract")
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
        emit(doc["customer_id"], "verification.review.opened", thin(doc), live=doc.get("live", True))
        return {"status": doc["status"], "reason": reason, **extra}
    # Back to capture for another try.
    doc = state.transition(store(), doc["id"], state.DOC_CAPTURED)
    return {"status": doc["status"], "reason": reason, **extra, "attempts_left": settings().max_attempts_per_stage - attempts}
