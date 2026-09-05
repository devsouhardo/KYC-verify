"""veritas-face: portrait crop + embed (embed A), liveness + match.

Reads doc/selfie objects from the uploads bucket, writes crops to evidence,
caches embed A per session in memory keyed by session id (Cloud Run instance
affinity is not assumed: on a cache miss the portrait step recomputes; the
pipeline doc budgets ~2 s for that inside S8).

Model files are baked into the image at /models. Without them (local dev) the
endpoints answer 503 FaceModelUnavailable and the API's stub client is used
instead, so nothing upstream hard-depends on weights being present.
"""

import io
import threading
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.challenge import challenge_verdict
from app.config import settings
from app.doc_quality import score_doc_quality
from app.insightface_adapter import FaceModelUnavailable, InsightFaceAdapter
from app.matching import cosine_similarity
from app.pad_adapter import MiniFasNetOnnxAdapter, PassivePadUnavailable
from app.tamper import detect_tamper_regions, score_tamper

app = FastAPI(title="veritas-face", docs_url=None, redoc_url=None, openapi_url=None)

_adapter = InsightFaceAdapter(settings())
_embed_cache: dict[str, np.ndarray] = {}
_cache_lock = threading.Lock()


def _pad_available() -> bool:
    p = settings().passive_pad_model_path
    return settings().enable_passive_pad and bool(p) and Path(p).is_file()


@app.on_event("startup")
def _warn_pad_fallback() -> None:
    """A model-less image silently scores 'liveness' from detector confidence,
    which a printed photo maxes out. Shout at boot so it can't run unnoticed;
    every /liveness-match response also carries the active `pad` mode."""
    if not _pad_available():
        import logging

        logging.getLogger("veritas-face").warning(
            "PAD model missing (passive_pad_model_path=%r): passive liveness falls back to detector confidence",
            settings().passive_pad_model_path,
        )


def _gcs():
    import os

    from google.cloud import storage

    if os.environ.get("STORAGE_EMULATOR_HOST"):
        from google.auth.credentials import AnonymousCredentials

        return storage.Client(project=settings().project or "local", credentials=AnonymousCredentials())
    return storage.Client(project=settings().project or None)


def _load_image(bucket: str, path: str) -> np.ndarray:
    from PIL import Image

    blob = _gcs().bucket(bucket).blob(path)
    img = Image.open(io.BytesIO(blob.download_as_bytes())).convert("RGB")
    return np.asarray(img)


def _largest_face(faces):
    """Multiple faces on a doc = main portrait + ghost image; take the largest
    (spec: face pipeline, portrait detect)."""
    if not faces:
        return None
    return max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))


PORTRAIT_MIN_PX = 112  # spec face chain: reject smaller portrait crops
GHOST_MIN_PX = 48  # below this the ghost-image embed is noise; skip the check
MAX_FRAMES = 64  # hard cap on frames scored per call (matches the API's cap)
# Frame quality floors before an embed may contribute a match score. ponytail:
# calibration knobs — raise blur floor if soft honest frames still slip through.
MIN_SELFIE_FACE_PX = 80
BLUR_VAR_MIN = 40.0


def _frame_quality_ok(face) -> bool:
    """Only sharp, big-enough face crops may contribute match: tiny or blurred
    crops produce noisy embeddings that drag honest scores down and gift the
    occasional lucky cosine to impostors."""
    crop = face.crop_rgb
    if min(crop.shape[:2]) < MIN_SELFIE_FACE_PX:
        return False
    import cv2

    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var()) >= BLUR_VAR_MIN


def _detect_with_fallback(image_rgb: np.ndarray):
    """RetinaFace first; on zero detections, Haar locates a candidate region
    and RetinaFace re-runs on the zoomed crop (the doc-portrait fallback —
    small laminated portraits often detect once magnified)."""
    faces = _adapter.detect_faces(image_rgb)
    if faces:
        return _largest_face(faces), image_rgb
    import cv2

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    boxes = cascade.detectMultiScale(gray, 1.1, 4, minSize=(40, 40))
    if len(boxes) == 0:
        return None, image_rgb
    x, y, w, h = max(boxes, key=lambda b: b[2] * b[3])
    m = int(0.4 * max(w, h))  # margin so alignment landmarks fit
    crop = image_rgb[max(0, y - m):y + h + m, max(0, x - m):x + w + m]
    zoomed = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) if max(crop.shape[:2]) < 300 else crop
    faces = _adapter.detect_faces(zoomed)
    return (_largest_face(faces), zoomed) if faces else (None, image_rgb)


def _adaface_active() -> bool:
    from app import adaface

    return settings().face_embedder == "adaface" and adaface.available(settings().adaface_onnx_path)


def _embedding(image_rgb: np.ndarray, face) -> np.ndarray:
    """Active embedder's vector for a detected face. AdaFace re-embeds from
    landmarks (its own alignment); ArcFace ships with the detection."""
    if _adaface_active() and face.landmarks:
        from app import adaface

        return adaface.embed(image_rgb, face.landmarks, settings().adaface_onnx_path)
    return face.embedding


class RectifyBody(BaseModel):
    session_id: str
    corners: dict = {}  # {"doc-front": [[x,y]x4], ...}; empty = detect server-side


def _order_quad(quad: np.ndarray) -> np.ndarray:
    """Order arbitrary 4 points as tl, tr, br, bl — browser quads and detected
    contours arrive in any winding."""
    s = quad.sum(axis=1)
    d = np.diff(quad, axis=1).ravel()
    return np.array(
        [quad[np.argmin(s)], quad[np.argmin(d)], quad[np.argmax(s)], quad[np.argmax(d)]],
        dtype=np.float32,
    )


def _quad_candidates(mask, area_min: float, area_max: float):
    """4-point candidates from one binary mask: convex hull of the biggest
    contours, approximated with escalating tolerance, minAreaRect fallback."""
    import cv2

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:6]:
        hull = cv2.convexHull(c)
        hull_area = cv2.contourArea(hull)
        if hull_area < area_min:
            break
        if hull_area > area_max:
            continue
        peri = cv2.arcLength(hull, True)
        quad = None
        for eps in (0.02, 0.04, 0.08):
            approx = cv2.approxPolyDP(hull, eps * peri, True)
            if len(approx) == 4:
                quad = approx.reshape(4, 2).astype(np.float32)
                break
        if quad is None:
            rect = cv2.minAreaRect(hull)
            if hull_area / max(rect[1][0] * rect[1][1], 1.0) >= 0.85:
                quad = cv2.boxPoints(rect).astype(np.float32)
        if quad is not None:
            yield quad, hull_area


def _edge_coverage(grad_mag: np.ndarray, quad: np.ndarray) -> float:
    """Fraction of the quad perimeter sitting on a real gradient edge — what
    separates a document boundary from a background blob that happens to
    approximate to four points."""
    grad_hits = border = total = 0
    gh, gw = grad_mag.shape
    for i in range(4):
        p0, p1 = quad[i], quad[(i + 1) % 4]
        for t in np.linspace(0.08, 0.92, 24):
            x, y = p0 * (1 - t) + p1 * t
            xi, yi = int(round(x)), int(round(y))
            total += 1
            # a boundary running along the frame edge can't show a gradient
            if xi < 6 or yi < 6 or xi >= gw - 6 or yi >= gh - 6:
                border += 1
            elif grad_mag[max(0, yi - 5):yi + 6, max(0, xi - 5):xi + 6].max() > 40:
                grad_hits += 1
    if not total:
        return 0.0
    if border / total >= 0.9:
        return 1.0  # full-frame scan: the whole perimeter rides the frame edge
    inland = total - border
    return grad_hits / inland if inland else 0.0


def _document_prior(small: np.ndarray, gray: np.ndarray, quad: np.ndarray) -> float:
    """How much the quad interior looks like a document: bright and
    unsaturated. Kills the confident wrong grabs (keyboards, wood, skin)."""
    import cv2

    mask = np.zeros(gray.shape, np.uint8)
    cv2.fillConvexPoly(mask, quad.astype(np.int32), 255)
    mean_gray = cv2.mean(gray, mask=mask)[0]
    if mean_gray < 90:
        return 0.0
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    mean_sat = cv2.mean(hsv[..., 1], mask=mask)[0]
    return (mean_gray / 255.0) * max(0.0, 1.0 - mean_sat / 140.0)


def _detect_document_quad(image_rgb: np.ndarray) -> np.ndarray | None:
    """Classical corner detection: the docaligner-fallback for uploads without
    a capture-time quad (spec: where docaligner went). Candidates from several
    binarizations, scored by perimeter-edge coverage x document prior x size;
    None beats a confident wrong quad (downstream falls back to the raw frame).
    Calibrated against MIDV-2020 photos via services/face/eval/run_midv_eval.py."""
    import cv2

    h, w = image_rgb.shape[:2]
    scale = min(1.0, 800.0 / max(h, w))
    small = cv2.resize(image_rgb, (int(w * scale), int(h * scale)),
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else image_rgb
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = cv2.magnitude(gx, gy)

    edges = cv2.Canny(blur, 50, 150)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
    _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    # ponytail: 8% floor — hand-held cards at arm's length sit well under 25%;
    # raise it back if background clutter starts winning the contour race.
    area_min, area_max = 0.08 * sh * sw, 0.995 * sh * sw
    best, best_score = None, 0.0
    for mask in (edges, otsu, cv2.bitwise_not(otsu)):
        for quad, hull_area in _quad_candidates(mask, area_min, area_max):
            rect = cv2.minAreaRect(quad)
            long_side, short_side = max(rect[1]), min(rect[1])
            if short_side < 1 or not (1.1 <= long_side / short_side <= 3.0):
                continue
            coverage = _edge_coverage(grad_mag, quad)
            if coverage < 0.55:
                continue
            prior = _document_prior(small, gray, quad)
            if prior <= 0.0:
                continue
            score = coverage * (hull_area / (sh * sw)) ** 0.5 * prior
            if score > best_score:
                best, best_score = quad, score
    return best / scale if best is not None else None


def _warp(image_rgb: np.ndarray, quad) -> np.ndarray | None:
    import cv2

    src = _order_quad(np.array(quad, dtype=np.float32))
    w = int(max(np.linalg.norm(src[1] - src[0]), np.linalg.norm(src[2] - src[3])))
    h = int(max(np.linalg.norm(src[3] - src[0]), np.linalg.norm(src[2] - src[1])))
    if w < 100 or h < 100:
        return None  # degenerate quad: raw image is the safer input
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    return cv2.warpPerspective(image_rgb, cv2.getPerspectiveTransform(src, dst), (w, h))


def _rectify_side(session_id: str, side: str, quad) -> bool:
    import cv2

    image = _load_image(settings().uploads_bucket, f"{session_id}/{side}.jpg")
    if quad is None or len(quad) != 4:
        quad = _detect_document_quad(image)
        if quad is None:
            return False
    warped = _warp(image, quad)
    if warped is None:
        return False
    ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(warped, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92])
    if ok:
        _write_object(settings().evidence_bucket, f"{session_id}/{side}-rect.jpg", jpeg.tobytes())
        return True
    return False


@app.post("/rectify")
def rectify(body: RectifyBody):
    """Perspective-crop each doc side flat: browser corner quad when supplied,
    server-side corner detection otherwise. Writes <side>-rect.jpg to evidence;
    extraction and the portrait crop both prefer the rectified object."""
    done = {}
    for side in ("doc-front", "doc-back"):
        try:
            if _rectify_side(body.session_id, side, body.corners.get(side)):
                done[side] = True
        except Exception:
            continue  # side not uploaded or unreadable: downstream uses raw
    return {"rectified": done}


def _doc_image(session_id: str) -> tuple[np.ndarray, bool]:
    """The portrait's input: (image, rectified) — rectified front if present
    (rectifying on demand when possible), raw front otherwise. Matching against
    a flat, perspective-corrected portrait is the whole point of the aligner."""
    rect = _gcs().bucket(settings().evidence_bucket).blob(f"{session_id}/doc-front-rect.jpg")
    if not rect.exists():
        try:
            _rectify_side(session_id, "doc-front", None)
        except Exception:
            pass
    if rect.exists():
        return _load_image(settings().evidence_bucket, f"{session_id}/doc-front-rect.jpg"), True
    return _load_image(settings().uploads_bucket, f"{session_id}/doc-front.jpg"), False


def _write_object(bucket: str, path: str, data: bytes) -> None:
    _gcs().bucket(bucket).blob(path).upload_from_string(data)


class PortraitBody(BaseModel):
    session_id: str


@app.post("/doc-quality")
def doc_quality(body: PortraitBody):
    """Pre-OCR retake gate: blur / glare / framing on the rectified front, so
    an unreadable capture costs a Laplacian instead of a Document AI call."""
    image, rectified = _doc_image(body.session_id)
    return score_doc_quality(image, rectified=rectified)


@app.post("/tamper-signals")
def tamper_signals(body: PortraitBody):
    """EXIF/metadata + recompression tamper signals (G2.2) on the applicant's
    raw upload — rectify and doc-quality re-encode through cv2 downstream,
    which strips EXIF and replaces the original compression history, so this
    runs before that happens rather than against the rectified copy.

    Does not opt into ``expect_camera``: this journey's capture path
    re-encodes every document through a client-side canvas
    (``canvas.toBlob``) before upload, which strips EXIF unconditionally —
    absent camera metadata here is the expected baseline for every honest
    applicant, not suspicious, so ``missing_camera_metadata`` stays off for
    this route (see tamper.py's module docstring)."""
    raw = _gcs().bucket(settings().uploads_bucket).blob(f"{body.session_id}/doc-front.jpg").download_as_bytes()
    return {"signals": score_tamper(raw), "regions": detect_tamper_regions(raw)}


@app.post("/warm")
def warm():
    """Model warm-up: the capture screen pings this (via the API) while the
    applicant is still photographing, so rectify/portrait/liveness later hit
    loaded models instead of paying the cold-load tax mid-wait."""
    try:
        _adapter.detect_faces(np.zeros((64, 64, 3), dtype=np.uint8))
    except Exception:
        pass  # warm-up is best-effort by definition
    return {"ok": True}


@app.post("/portrait")
def portrait(body: PortraitBody):
    try:
        image, _ = _doc_image(body.session_id)
        face, image = _detect_with_fallback(image)
    except FaceModelUnavailable as exc:
        raise HTTPException(503, {"error": {"code": "face_model_unavailable", "message": str(exc)}})
    if face is None:
        return {"found": False}
    # A small portrait is weak evidence, not no evidence: still crop, cache and
    # report it (the API decision layer downgrades match to review-only below
    # PORTRAIT_MIN_PX; reviewers and the applicant still get to SEE the pair).
    portrait_px = int(min(face.crop_rgb.shape[:2]))
    name = "adaface" if _adaface_active() else "arcface"
    emb_main = _embedding(image, face)
    with _cache_lock:
        _embed_cache[body.session_id] = (name, emb_main, portrait_px)
    out = {"found": True, "cached": True, "portrait_px": portrait_px, "low_quality": portrait_px < PORTRAIT_MIN_PX}
    try:
        # Ghost cross-check (smart NID authenticity): the card repeats the
        # portrait as a small ghost image — a pasted-over main photo no longer
        # matches it. Best-effort; the API turns a low cosine into review.
        faces = sorted(_adapter.detect_faces(image), key=lambda f: f.crop_rgb.shape[0] * f.crop_rgb.shape[1], reverse=True)
        ghost = next((f for f in faces[1:] if min(f.crop_rgb.shape[:2]) >= GHOST_MIN_PX), None)
        if ghost is not None:
            out["ghost_match"] = round(float(cosine_similarity(emb_main, _embedding(image, ghost))), 4)
    except Exception:
        pass
    try:
        import cv2

        ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(face.crop_rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 95])
        if ok:
            _write_object(settings().evidence_bucket, f"{body.session_id}/portrait.jpg", jpeg.tobytes())
    except Exception:
        pass  # evidence nicety; never fail the prefetch over it
    return out


class LivenessMatchBody(BaseModel):
    session_id: str
    frame_count: int = 8
    challenge_prompt: str | None = None  # "turn_left" | "turn_right"


def _frame_yaw(face) -> float | None:
    """Signed yaw proxy from the 5-point landmarks: nose offset from the eye
    midpoint, in inter-eye units. ~0 frontal; positive = subject turned to
    THEIR left (nose moves image-right in the un-mirrored frame)."""
    if not face.landmarks or len(face.landmarks) < 3:
        return None
    (lx, _), (rx, _), (nx, _) = face.landmarks[0], face.landmarks[1], face.landmarks[2]
    eye_dist = rx - lx
    if eye_dist < 1e-3:
        return None
    return (nx - (lx + rx) / 2) / eye_dist


@app.post("/liveness-match")
def liveness_match(body: LivenessMatchBody):
    try:
        active = "adaface" if _adaface_active() else "arcface"
        cached = _embed_cache.get(body.session_id)
        # Cache is only valid if it came from the active embedder — comparing
        # vectors across embedding models is meaningless.
        embed_a = cached[1] if cached and cached[0] == active else None
        portrait_px = cached[2] if cached and cached[0] == active else None
        if embed_a is None:  # miss or embedder changed: recompute doc side
            try:
                doc, _ = _doc_image(body.session_id)
            except Exception:
                # Doc upload missing/unreadable: a clean 422 the API can route,
                # never a 500 that strands the session.
                raise HTTPException(422, {"error": {"code": "no_document_image"}})
            face, doc = _detect_with_fallback(doc)
            if face is None:
                raise HTTPException(422, {"error": {"code": "no_face_on_document"}})
            embed_a = _embedding(doc, face)
            portrait_px = int(min(face.crop_rgb.shape[:2]))

        # Security ordering (spec): score liveness first; only frames that pass
        # the PAD review floor (and basic quality) are eligible to contribute a
        # match score. A spoofed frame can never supply the winning similarity.
        # Frames score in a thread pool: ONNX Runtime releases the GIL during
        # inference, so 4 workers on the 4-vCPU instance overlap detection,
        # PAD and embedding across frames instead of running them serially —
        # the difference between ~25s and single-digit seconds per burst.
        def score_frame(n: int):
            try:
                frame = _load_image(settings().uploads_bucket, f"{body.session_id}/selfie-{n:03d}.jpg")
            except Exception:
                return None  # missing frames tolerated; >=1 scored required below
            faces = _adapter.detect_faces(frame)
            face = _largest_face(faces)
            if face is None:
                return (len(faces), None, None, None, None, None)
            yaw = _frame_yaw(face)
            liveness, pad_mode = _pad_score(frame, face)
            match, emb = 0.0, None
            if liveness >= settings().liveness_review_threshold and _frame_quality_ok(face):
                emb = _embedding(frame, face)
                match = cosine_similarity(embed_a, emb)
            return (len(faces), yaw, liveness, match, emb, pad_mode)

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(score_frame, range(min(body.frame_count, MAX_FRAMES))))

        scored: list[tuple[float, float, object]] = []  # (liveness, match, embed|None)
        yaws: list[float] = []
        face_counts: list[int] = []
        pad_modes: list[str] = []
        for res in results:
            if res is None:
                continue
            count, yaw, liveness, match, emb, pad_mode = res
            face_counts.append(count)
            if liveness is None:
                continue
            if yaw is not None:
                yaws.append(yaw)
            pad_modes.append(pad_mode)
            scored.append((liveness, match, emb))
        if not scored:
            raise HTTPException(422, {"error": {"code": "no_usable_frames"}})
        # Top-k mean, not max: the max over ~20 cosines is selection-biased
        # upward, which gifts impostors near the approve line. k=3 keeps one
        # lucky frame from deciding either signal.
        k = 3
        top_liveness = sorted((l for l, _, _ in scored), reverse=True)[:k]
        eligible = sorted(((m, e) for _, m, e in scored if e is not None), key=lambda t: t[0], reverse=True)
        top_match = [m for m, _ in eligible[:k]]
        out = {
            # Raw PAD aggregate, never floored: the API floors `liveness` to
            # 0.95 after a verified head turn, so THIS is the number to read
            # when asking whether PAD itself believed the frames.
            "pad_score": round(sum(top_liveness) / len(top_liveness), 4),
            "liveness": round(sum(top_liveness) / len(top_liveness), 4),
            "match": round(sum(top_match) / len(top_match), 4) if top_match else 0.0,
            "liveness_mode": "passive",
            # Which PAD actually scored these frames — not which file is on
            # disk. "detector_confidence" here means the fallback ran, whether
            # the model was missing or present-but-silent; both are weak signal
            # and both must be visible.
            "pad": "minifasnet" if "minifasnet" in pad_modes else "detector_confidence",
            # Doc-portrait size: below PORTRAIT_MIN_PX the embedding is weak
            # evidence and the decision layer must not decline on match alone.
            "portrait_px": portrait_px,
            # How many frames actually contributed a match. Zero means the
            # selfies were unusable (dark/blurred/tiny) — absence of evidence,
            # which must review, not decline.
            "eligible_frames": len(eligible),
        }
        if eligible:
            # Best frame's embedding, for returning-applicant / face-reuse
            # comparisons API-side. Selfie-vs-selfie cosine, same model space.
            out["embed"] = [round(float(x), 4) for x in eligible[0][1]]
        if body.challenge_prompt in ("turn_left", "turn_right"):
            out["challenge"] = challenge_verdict(body.challenge_prompt, yaws, face_counts)
            out["liveness_mode"] = "active"
        return out
    except FaceModelUnavailable as exc:
        raise HTTPException(503, {"error": {"code": "face_model_unavailable", "message": str(exc)}})


_pad = None


def _pad_score(frame_rgb: np.ndarray, face) -> tuple[float, str]:
    """(score, mode) — MiniFASNet PAD when the model ships in the image AND
    actually returned a score; detection confidence as the stand-in otherwise
    (API-side decline floors still gate outcomes). The mode is derived from the
    scoring attempt, never from file presence: the model sat on disk for months
    while evaluate() returned None on every call, and a `pad` field read off
    Path.is_file() reported "minifasnet" throughout."""
    global _pad
    if not _pad_available():
        return float(face.confidence), "detector_confidence"
    try:
        if _pad is None:
            # Double-checked: frame scoring is multi-threaded now.
            with _cache_lock:
                if _pad is None:
                    _pad = MiniFasNetOnnxAdapter(settings())
                    _pad.ensure_ready()
        from app.liveness_schemas import AnalyzedLivenessFrame
        from app.quality import score_face_quality

        analyzed = AnalyzedLivenessFrame(
            prompt_id="passive", prompt_type="look_straight", frame_index=0,
            image_rgb=frame_rgb, face=face,
            quality=score_face_quality(face, frame_rgb.shape, settings()), yaw=0.0,
        )
        result = _pad.evaluate([analyzed])
        if result.score is not None:
            return float(result.score), "minifasnet"
    except PassivePadUnavailable:
        pass
    return float(face.confidence), "detector_confidence"


@app.get("/health")
def health():
    return {
        "ok": True,
        "model": settings().face_model_pack,
        "embedder": "adaface" if _adaface_active() else "arcface",
        "pad": _pad_available(),
    }
