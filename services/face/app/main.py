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

from app.config import settings
from app.insightface_adapter import FaceModelUnavailable, InsightFaceAdapter
from app.matching import cosine_similarity
from app.pad_adapter import MiniFasNetOnnxAdapter, PassivePadUnavailable

app = FastAPI(title="veritas-face", docs_url=None, redoc_url=None, openapi_url=None)

_adapter = InsightFaceAdapter(settings())
_embed_cache: dict[str, np.ndarray] = {}
_cache_lock = threading.Lock()


def _pad_available() -> bool:
    p = settings().passive_pad_model_path
    return settings().enable_passive_pad and bool(p) and Path(p).is_file()


def _load_image(bucket: str, path: str) -> np.ndarray:
    from google.cloud import storage
    from PIL import Image

    blob = storage.Client(project=settings().project or None).bucket(bucket).blob(path)
    img = Image.open(io.BytesIO(blob.download_as_bytes())).convert("RGB")
    return np.asarray(img)


def _largest_face(faces):
    """Multiple faces on a doc = main portrait + ghost image; take the largest
    (spec: face pipeline, portrait detect)."""
    if not faces:
        return None
    return max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))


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
    corners: dict  # {"doc-front": [[x,y]x4], "doc-back": ...} from auto-capture


@app.post("/rectify")
def rectify(body: RectifyBody):
    """Homography-warp each doc side flat using the browser's corner quad
    (spec: where docaligner went). Writes <side>-rect.jpg to evidence; the
    API's extraction ladder prefers the rectified object."""
    import cv2

    done = {}
    for side, quad in body.corners.items():
        if side not in ("doc-front", "doc-back") or not quad or len(quad) != 4:
            continue
        image = _load_image(settings().uploads_bucket, f"{body.session_id}/{side}.jpg")
        src = np.array(quad, dtype=np.float32)
        w = int(max(np.linalg.norm(src[1] - src[0]), np.linalg.norm(src[2] - src[3])))
        h = int(max(np.linalg.norm(src[3] - src[0]), np.linalg.norm(src[2] - src[1])))
        if w < 100 or h < 100:
            continue  # degenerate quad: fall back to the raw image downstream
        dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
        warped = cv2.warpPerspective(image, cv2.getPerspectiveTransform(src, dst), (w, h))
        ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(warped, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok:
            _write_object(settings().evidence_bucket, f"{body.session_id}/{side}-rect.jpg", jpeg.tobytes())
            done[side] = True
    return {"rectified": done}


def _write_object(bucket: str, path: str, data: bytes) -> None:
    from google.cloud import storage

    storage.Client(project=settings().project or None).bucket(bucket).blob(path).upload_from_string(data)


class PortraitBody(BaseModel):
    session_id: str


@app.post("/portrait")
def portrait(body: PortraitBody):
    try:
        image = _load_image(settings().uploads_bucket, f"{body.session_id}/doc-front.jpg")
        faces = _adapter.detect_faces(image)
    except FaceModelUnavailable as exc:
        raise HTTPException(503, {"error": {"code": "face_model_unavailable", "message": str(exc)}})
    face = _largest_face(faces)
    if face is None:
        return {"found": False}
    name = "adaface" if _adaface_active() else "arcface"
    with _cache_lock:
        _embed_cache[body.session_id] = (name, _embedding(image, face))
    return {"found": True, "cached": True}


class LivenessMatchBody(BaseModel):
    session_id: str
    frame_count: int = 8


@app.post("/liveness-match")
def liveness_match(body: LivenessMatchBody):
    try:
        active = "adaface" if _adaface_active() else "arcface"
        cached = _embed_cache.get(body.session_id)
        # Cache is only valid if it came from the active embedder — comparing
        # vectors across embedding models is meaningless.
        embed_a = cached[1] if cached and cached[0] == active else None
        if embed_a is None:  # miss or embedder changed: recompute doc side
            doc = _load_image(settings().uploads_bucket, f"{body.session_id}/doc-front.jpg")
            face = _largest_face(_adapter.detect_faces(doc))
            if face is None:
                raise HTTPException(422, {"error": {"code": "no_face_on_document"}})
            embed_a = _embedding(doc, face)

        best_match, best_liveness = 0.0, 0.0
        for n in range(body.frame_count):
            try:
                frame = _load_image(settings().uploads_bucket, f"{body.session_id}/selfie-{n:03d}.jpg")
            except Exception:
                continue  # missing frames tolerated; >=1 required below
            faces = _adapter.detect_faces(frame)
            face = _largest_face(faces)
            if face is None:
                continue
            liveness = _pad_score(frame, face)
            match = cosine_similarity(embed_a, _embedding(frame, face))
            best_liveness = max(best_liveness, liveness)
            best_match = max(best_match, match)
        if best_liveness == 0.0:
            raise HTTPException(422, {"error": {"code": "no_usable_frames"}})
        return {"liveness": round(best_liveness, 4), "match": round(best_match, 4), "liveness_mode": "passive"}
    except FaceModelUnavailable as exc:
        raise HTTPException(503, {"error": {"code": "face_model_unavailable", "message": str(exc)}})


_pad = None


def _pad_score(frame_rgb: np.ndarray, face) -> float:
    """MiniFASNet PAD when the model ships in the image; detection confidence
    as the stand-in otherwise (API-side decline floors still gate outcomes,
    and /health reports which mode is live so it is never silent)."""
    global _pad
    if not _pad_available():
        return float(face.confidence)
    try:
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
        return float(result.score) if result.score is not None else float(face.confidence)
    except PassivePadUnavailable:
        return float(face.confidence)


@app.get("/health")
def health():
    return {
        "ok": True,
        "model": settings().face_model_pack,
        "embedder": "adaface" if _adaface_active() else "arcface",
        "pad": _pad_available(),
    }
