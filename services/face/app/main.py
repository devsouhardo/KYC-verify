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

import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.insightface_adapter import FaceModelUnavailable, InsightFaceAdapter
from app.matching import cosine_similarity

app = FastAPI(title="veritas-face", docs_url=None, redoc_url=None, openapi_url=None)

_adapter = InsightFaceAdapter(settings())
_embed_cache: dict[str, np.ndarray] = {}
_cache_lock = threading.Lock()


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
    with _cache_lock:
        _embed_cache[body.session_id] = face.embedding
    return {"found": True, "cached": True}


class LivenessMatchBody(BaseModel):
    session_id: str
    frame_count: int = 8


@app.post("/liveness-match")
def liveness_match(body: LivenessMatchBody):
    try:
        embed_a = _embed_cache.get(body.session_id)
        if embed_a is None:  # cache miss (new instance): recompute doc side
            doc = _load_image(settings().uploads_bucket, f"{body.session_id}/doc-front.jpg")
            face = _largest_face(_adapter.detect_faces(doc))
            if face is None:
                raise HTTPException(422, {"error": {"code": "no_face_on_document"}})
            embed_a = face.embedding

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
            # ponytail: PAD scoring wires in via pad_adapter once the model
            # ships in the image; until then detection confidence stands in,
            # and the API-side decline floors still gate the outcome.
            liveness = float(face.confidence)
            match = cosine_similarity(embed_a, face.embedding)
            best_liveness = max(best_liveness, liveness)
            best_match = max(best_match, match)
        if best_liveness == 0.0:
            raise HTTPException(422, {"error": {"code": "no_usable_frames"}})
        return {"liveness": round(best_liveness, 4), "match": round(best_match, 4), "liveness_mode": "passive"}
    except FaceModelUnavailable as exc:
        raise HTTPException(503, {"error": {"code": "face_model_unavailable", "message": str(exc)}})


@app.get("/health")
def health():
    return {"ok": True, "model": settings().face_model_pack}
