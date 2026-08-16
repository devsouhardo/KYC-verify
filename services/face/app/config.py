"""Slim settings for veritas-face — only what the ported adapters read.
Model pack is swappable by config (spec: face model decision path)."""

import os
from functools import lru_cache

from pydantic import BaseModel


class Settings(BaseModel):
    local: bool = os.getenv("VERITAS_LOCAL", "0") == "1"
    project: str = os.getenv("GCP_PROJECT", "")
    uploads_bucket: str = os.getenv("UPLOADS_BUCKET", "veritas-uploads")
    evidence_bucket: str = os.getenv("EVIDENCE_BUCKET", "veritas-evidence")

    face_model_pack: str = os.getenv("FACE_MODEL_PACK", "buffalo_l")
    face_model_root: str = os.getenv("FACE_MODEL_ROOT", "/models")
    # Comma-separated string: the adapter splits it itself.
    face_providers: str = os.getenv("FACE_PROVIDERS", "CPUExecutionProvider")
    face_det_size: tuple[int, int] = (
        int(os.getenv("FACE_DET_SIZE", "640")),
        int(os.getenv("FACE_DET_SIZE", "640")),
    )
    face_min_detection_confidence: float = float(os.getenv("FACE_MIN_DET_CONF", "0.5"))
    face_min_size_ratio: float = float(os.getenv("FACE_MIN_SIZE_RATIO", "0.05"))

    # arcface (buffalo_l embedding) | adaface (old/grainy-portrait specialist)
    face_embedder: str = os.getenv("FACE_EMBEDDER", "arcface")
    adaface_onnx_path: str = os.getenv("ADAFACE_ONNX_PATH", "/models/adaface.onnx")

    enable_passive_pad: bool = os.getenv("ENABLE_PASSIVE_PAD", "1") == "1"
    passive_pad_model_path: str = os.getenv("PASSIVE_PAD_MODEL_PATH", "/models/pad.onnx")
    passive_pad_provider: str = os.getenv("PASSIVE_PAD_PROVIDER", "CPUExecutionProvider")
    liveness_passive_pad_threshold: float = float(os.getenv("PAD_THRESHOLD", "0.70"))
    liveness_review_threshold: float = float(os.getenv("PAD_REVIEW_THRESHOLD", "0.50"))


@lru_cache
def settings() -> Settings:
    return Settings()
