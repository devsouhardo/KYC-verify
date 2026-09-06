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
from app.decisions import DEFAULT_THRESHOLDS, decide
from app import registry
from app.extraction import ExtractionFailed, WrongDocument, extractor, gate, issuer_check
from app.face import face_client
from app.ids import new_id
from app.risk.aggregate import FACE_EVIDENCE_FLAGS, aggregate, score_excluding, vector as risk_vector
from app.risk.velocity import features as risk_features
from app.storage import DOC_BACK, DOC_FRONT, objects, selfie_frame
from app.webhooks import emit

QUALITY_MIN_DEFAULT = 0.55  # PDF: below this the capture is not worth an OCR call
CLASSIFY_MIN_DEFAULT = 0.60  # below this, doc-type classification is unreliable -> review, not a retake
MAX_SELFIE_FRAMES = 64  # hold-still 8 + 3 challenge bursts x 12, with headroom

# The signed PUT (journey) and the multipart form (API) both pin a content type,
# but only the bytes themselves prove JPEG.
JPEG_MAGIC = b"\xff\xd8\xff"


def is_jpeg(data: bytes) -> bool:
    return data.startswith(JPEG_MAGIC)


def session_level(doc: dict) -> dict:
    """The level config a session is decided against: the snapshot taken at
    creation (create_session_for), not the live level a dashboard edit can
    change mid-flight (G10.8). Every decide-path read of "levels" for an
    existing session must route through here, never through store() directly.
    ponytail: sessions created before this shipped have no snapshot, so they
    fall back to the live level — a live read has always been their behavior
    and nothing on deploy should strand one mid-flight."""
    return doc.get("level_snapshot") or store().get("levels", doc["level"]) or {}


def thin(doc: dict) -> dict:
    """The no-PII session summary every webhook payload is built from. A fast
    pass is marked, because a customer reconciling their bill needs to tell the
    two apart from the webhook alone (G6.5/G7)."""
    from app.vc.fastpass import mode_of

    mode = mode_of(doc)
    return {
        "session_id": doc["id"], "reference": doc["reference"], "status": doc["status"],
        **({"mode": mode} if mode != "full" else {}),
    }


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

    level = session_level(doc)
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
        doc_type = doc.get("doc_type", "bd_nid_smart")
        result = chosen.extract(doc_type, images)
        if not gate(result, thresholds.get("ocr_conf_min", 0.85), registry.required_fields(doc_type)):
            raise ExtractionFailed("all tiers below gate")
        issuer_check(doc_type, result)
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


def evidence_paths(session_id: str, customer_id: str) -> dict:
    """Record what evidence exists (bucket+path per artifact) and mint fl_
    records so /v1/files can serve audited signed URLs."""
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


CHALLENGE_PROMPTS = ("turn_left", "turn_right")  # verifiable from head yaw
# A prompt is only scoreable briefly: past this, /j/face re-mints instead of
# scoring, so a prompt leaked early can't be answered with prepared footage
# at leisure. Generous enough for slow networks + the 0.9 s get-ready beat.
CHALLENGE_TTL_S = 60

# Sandbox face templates. Without a stored embedding a sandbox verification can
# only ever earn trust level 2, which would make the credential fast pass (G6.5)
# impossible to try before going live — a feature nobody can rehearse is one
# nobody integrates. These are fixtures in exactly the sense the canned scores
# below are: two orthogonal unit vectors, so "the same person" and "somebody
# else" are both exercisable, and a `decline` reference is the second one.
SANDBOX_EMBED = [1.0, 0.0, 0.0, 0.0]
SANDBOX_OTHER_EMBED = [0.0, 1.0, 0.0, 0.0]

RETURNING_SIM = 0.65  # ponytail: selfie-vs-selfie cosine; calibrate on real repeat traffic
FACE_REUSE_SIM = 0.70  # stricter than RETURNING_SIM: this one flags fraud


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


def _score_under_prompt(doc: dict, frame_count: int, prompt: str) -> dict:
    """Score a guided burst against the prompt it was captured under, with the
    turn verdict already folded into `liveness`.

    Shared by the full journey and an escalated fast pass. One copy on purpose:
    the retry cap, the decline floor when the attempts run out, and the floor a
    verified turn earns are the same rules through either door, and the
    runtime-pipeline doc describes one ladder, not two.
    """
    try:
        scores = face_client().liveness_match(doc["id"], frame_count, challenge=prompt)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 422:
            raise
        # No usable frames (no face at all): same retry path as a bad turn.
        scores = {"liveness": 0.0, "match": 0.0, "liveness_mode": "active",
                  "challenge": {"ok": False, "observed": "none", "issue": "no_face"}}
    verdict = scores.get("challenge") or {}
    if not verdict.get("ok"):
        if attempt(doc, "face_challenge") < settings().max_attempts_per_stage:
            return _issue_challenge(doc, previous=prompt, issue=verdict.get("issue") or "no_turn", observed=verdict.get("observed"))
        # Out of attempts: cap liveness at the decline floor so decide()
        # routes to human review (or decline on a clear mismatch) — a
        # failed active check must never silently approve.
        from app.decisions import LIVENESS_DECLINE_FLOOR as _floor

        scores["liveness"] = min(scores["liveness"], _floor)
    else:
        # A verified head turn is stronger anti-spoof evidence than a
        # passive score over moving frames; floor it above liveness_min.
        scores["liveness"] = max(scores["liveness"], 0.95)
    return scores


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


def run_face(doc: dict, frame_count: int, *, active: bool = True) -> dict:
    """The face leg: liveness + match over the uploaded burst, then the
    decision, evidence, webhook. `active` is the door's capability, not a
    policy knob — the hosted journey can show a turn prompt and capture a
    guided burst under it, a server-to-server caller cannot (G4.2), so the
    API-only path scores one passive burst and lets the decision table route
    what the journey would have re-challenged."""
    if doc["status"] != state.FACE_PENDING:
        raise HTTPException(409, {"error": {"code": "bad_state", "message": f"Cannot run face from {doc['status']}."}})
    doc = state.transition(store(), doc["id"], state.DECIDING, expect=state.FACE_PENDING)
    try:
        return _face_run(doc, frame_count, active)
    except Exception:
        # Any crash mid-check must hand the session back to face_pending, or
        # every retry 409s against a stuck `deciding` and the caller's
        # "Try again" goes nowhere. No-op if the state already moved on.
        try:
            state.transition(store(), doc["id"], state.FACE_PENDING, expect=state.DECIDING)
        except Exception:
            pass
        raise


def _face_run(doc: dict, frame_count: int, active: bool) -> dict:
    if not doc.get("live", True) and doc.get("fast_pass"):
        # Sandbox fast pass: canned liveness, but a real anchor comparison, so
        # a customer rehearsing the flow sees a mismatch behave the way it will
        # in production rather than passing on a fixture.
        from app.vc.fastpass import anchor_embedding

        ref = doc.get("reference", "")
        embed = SANDBOX_OTHER_EMBED if "decline" in ref else SANDBOX_EMBED
        liveness = 0.95 if "decline" in ref else 0.97
        # Same fixture vocabulary the full journey uses, so an escalated fast
        # pass is rehearsable without a face service (G6.T7).
        if "challenge" in ref and not doc.get("face_challenge"):
            liveness = 0.65
        scores = {"liveness": liveness, "liveness_mode": "passive", "embed": embed}
        sim = _cosine(embed, anchor_embedding(doc))
        scores["match"] = round(sim, 4) if sim is not None else 0.0
        scores["fast_pass_match"] = scores["match"]
    elif doc.get("live", True) and doc.get("fast_pass"):
        # The whole check, and mandatory: the credential says a document was
        # verified and a live person stood behind it, and says nothing about
        # who is holding this phone now. Above the active/passive split
        # because it is the same computation through either door — a fast pass
        # has no document portrait for the face service to score against, so
        # the passive path would otherwise match a selfie against nothing.
        #
        # Normally one passive pass and no prompt: the anchor is a stronger
        # claim than a prompt, and a second hurdle on a flow whose whole point
        # is being short buys nothing. The exception is an escalation — the
        # gate below issues a prompt when the passive score is borderline or
        # the risk aggregator says something is off, and a burst captured
        # under one has to be scored against it or the prompt was theatre
        # (G6.T7).
        from app.vc.fastpass import anchor_embedding

        challenge = doc.get("face_challenge")
        # A prompt is only scoreable within its TTL: stale ones re-mint so a
        # leaked prompt can't be answered with prepared footage at leisure.
        if challenge and time.time() - challenge.get("issued_at", 0) > CHALLENGE_TTL_S:
            return _issue_challenge(doc, previous=challenge["prompt"], issue="expired")
        if challenge:
            scores = _score_under_prompt(doc, frame_count, challenge["prompt"])
            if "status" in scores:
                return scores  # a re-issued prompt, not a score
        else:
            scores = face_client().liveness_match(doc["id"], frame_count)
        sim = _cosine(scores.get("embed"), anchor_embedding(doc))
        # No usable similarity is a failed match, never a pass: absence of
        # evidence cannot be evidence here, because this match is the only
        # identity check the session has.
        scores["match"] = round(sim, 4) if sim is not None else 0.0
        scores["fast_pass_match"] = scores["match"]
    elif doc.get("live", True) and not active:
        # One passive pass, no prompt loop: there is no screen to show a prompt
        # on and no burst captured under it. Everything after this point is
        # identical to the journey's, including the fraud gates.
        scores = face_client().liveness_match(doc["id"], frame_count)
    elif doc.get("live", True):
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
                    candidate = face_client().liveness_match(doc["id"], frame_count)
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
            scores = _score_under_prompt(doc, frame_count, challenge["prompt"])
            if "status" in scores:
                return scores  # a re-issued prompt, not a score
    else:
        # Sandbox: canned scores, no face-service call (API doc: fixtures).
        scores = {"liveness": 0.97, "match": 0.90, "liveness_mode": "passive", "embed": SANDBOX_EMBED}
        ref = doc.get("reference", "")
        if "decline" in ref:
            scores = {"liveness": 0.95, "match": 0.10, "liveness_mode": "passive", "embed": SANDBOX_OTHER_EMBED}
        elif "review" in ref:
            scores = {"liveness": 0.95, "match": 0.35, "liveness_mode": "passive"}
        elif "challenge" in ref and not doc.get("face_challenge"):
            scores = {"liveness": 0.65, "match": 0.92, "liveness_mode": "passive"}
        if "tamper" in ref:
            doc = {**doc, "tamper": {"probability": 0.95, "signals": {}, "regions": []}}
        if "slow" in ref:
            time.sleep(min(30, 5))  # ponytail: 5 s locally; enough to exercise pending UI

    embed = scores.pop("embed", None)
    level = session_level(doc)
    level_t = level.get("thresholds", {})
    edited = sum(1 for f in doc["extraction"]["fields"].values() if f.get("edited"))

    # Risk is scored BEFORE the decision, because the decision table reads it
    # (G3.5). Frozen here rather than recomputed on read: the velocity counts
    # keep moving, and the decision has to stay auditable against the numbers
    # it was actually made on (G3.3).
    #
    # Ahead of the challenge gate below, because a fast pass escalates on this
    # score. ponytail: that means the reuse scan and the velocity query also
    # run on the session that then gets a prompt instead of a decision — once,
    # on a rare path, which is cheaper than a second partial risk path to keep
    # in step with this one.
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
            level_t,
            level.get("risk_weights", {}),
        ),
    }

    # One randomized active challenge, then decide regardless (UX flow S7).
    # Two ways in. A borderline passive liveness score, on any journey; and,
    # for a fast pass only, a risk score the aggregator put above the level's
    # threshold — a new device, an odd network, anything it weighs (G6.T7).
    #
    # The risk arm is fast-pass only because a first-time face on a full
    # journey is challenged unconditionally already, and widening it would put
    # a second prompt on the returning-applicant path, which is a different
    # mechanism and a different question.
    #
    # Not available server-to-server: there the same score goes to the table,
    # which routes it to a human rather than silently approving.
    from app.decisions import LIVENESS_DECLINE_FLOOR

    borderline = LIVENESS_DECLINE_FLOOR <= scores["liveness"] < level_t.get("liveness_min", 0.90)
    # Risk about the circumstances rather than about the face: the device, the
    # network, the velocity. The face-derived flags are excluded because a
    # prompt gathers that same evidence again, so escalating on them would be
    # circular — a mismatched selfie has to decline, not earn a retry.
    circumstantial = score_excluding(risk["risk_flags"], FACE_EVIDENCE_FLAGS, level.get("risk_weights"))
    risky_pass = bool(doc.get("fast_pass")) and circumstantial >= level_t.get(
        "fast_pass_challenge_risk", DEFAULT_THRESHOLDS["fast_pass_challenge_risk"]
    )
    if active and not doc.get("face_challenge") and (borderline or risky_pass):
        scores["embed"] = embed  # put it back; this burst is not the one we score
        return _issue_challenge(doc, issue="fast_pass_risk" if risky_pass and not borderline else None)

    outcome, reasons = decide(doc["extraction"], scores, level_t, edited, doc.get("tamper", {}), risk)
    if not level.get("auto_approve", True) and outcome == "approved":
        outcome, reasons = "review", ["auto_approve_disabled"]
    # Gates outside the decision table because they can only ever demote.
    from app import screening

    extra: list[str] = []
    screened: dict = {}
    # The same face approved under a different ID number (G3.5). Live only:
    # every sandbox session shares one stub portrait by design.
    if doc.get("live", True) and reused:
        extra.append("face_reuse")
    # Watchlist screening (G5.3), gated on the level's steps rather than on
    # live: the lists are local and free, and a customer has to be able to
    # prove their compliance wiring works in sandbox before going live.
    if screening.STEP in level.get("steps", []):
        fields = doc["extraction"]["fields"]
        screened = screening.screen(
            (fields.get("full_name") or {}).get("value"),
            (fields.get("date_of_birth") or {}).get("value"),
        )
        extra += screened["flags"]
    if extra:
        reasons = [*reasons, *extra]
        if outcome == "approved":
            outcome = "review"

    decision = {"outcome": outcome, "reasons": reasons, "decided_by": "auto", "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    evidence = evidence_paths(doc["id"], doc["customer_id"])
    store().update_session(
        doc["id"],
        lambda d: {
            **d, "face": scores, "decision": decision, "evidence_paths": evidence,
            "risk_features": risk,
            # Filed whenever screening ran, hit or no hit: the audit export
            # (G5.5) has to be able to show a regulator that we looked.
            **({"screening": screened} if screened else {}),
            **({"face_embed": embed} if embed else {}),
            **({"tamper": doc["tamper"]} if "tamper" in doc else {}),
        },
    )
    doc = state.transition(store(), doc["id"], {"approved": state.APPROVED, "review": state.REVIEW, "declined": state.DECLINED}[outcome])
    from app.notify import notify_session

    notify_session(doc)
    if outcome == "approved":
        # Before the completion event below, so that a customer acting on
        # verification.completed already finds credential_issued on the
        # session. Never raises — see vc.issue.on_approved.
        from app.vc.issue import on_approved

        on_approved(doc)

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
        {**thin(doc), "outcome": outcome, "decided_by": "auto",
         "risk_score": risk["risk_score"], "risk_flags": risk["risk_flags"]},
        live=doc.get("live", True),
    )
    return {"status": doc["status"], "redirect_url": doc["redirect_url"]}


def _extract_failed(doc: dict, attempts: int, reason: str, quality_reason: str | None = None) -> dict:
    # quality_reason is a code (blur|glare|crop) the UI maps to copy — never a
    # score, never system vocabulary (UX flow: applicants see instructions).
    extra = {"quality_reason": quality_reason} if quality_reason else {}
    if attempts >= settings().max_attempts_per_stage:
        from app import screening

        # This session stops here, so nothing downstream will ever record why
        # it is in the queue. Left blank, the reviewer's own resolution copies
        # an empty reasons list forward (dashboard.reviewer_decision) and the
        # regulator export shows a review with no grounds at all.
        #
        # The screening record is the other half of the same honesty. There is
        # no name to screen — extraction is what failed — but a level that asks
        # for screening still asked, and the not-checked record is what says
        # so: an absent one would claim screening was never owed. It is the
        # same shape the fail-open path files (screening.screen), so the export
        # and the erasure tombstone need no special case for it.
        owed = screening.STEP in session_level(doc).get("steps", [])
        decision = {
            "outcome": "review", "reasons": [reason], "decided_by": "auto",
            "decided_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        store().update_session(doc["id"], lambda d: {
            **d, "decision": decision,
            **({"screening": screening.screen(None, None)} if owed else {}),
        })
        doc = state.transition(store(), doc["id"], state.REVIEW)
        from app.notify import notify_session

        notify_session(doc)
        emit(doc["customer_id"], "verification.review.opened", thin(doc), live=doc.get("live", True))
        return {"status": doc["status"], "reason": reason, **extra}
    # Back to capture for another try.
    doc = state.transition(store(), doc["id"], state.DOC_CAPTURED)
    return {"status": doc["status"], "reason": reason, **extra, "attempts_left": settings().max_attempts_per_stage - attempts}
