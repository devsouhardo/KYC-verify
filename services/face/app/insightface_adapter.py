"""Lazy InsightFace adapter for local 1:1 face verification."""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Any

import cv2
import numpy as np

from app.config import Settings
from app.matching import normalized
from app.schemas import DetectedFace

logger = logging.getLogger(__name__)


class FaceModelUnavailable(RuntimeError):
    """Raised when the optional InsightFace model cannot be imported or loaded."""


class InsightFaceAdapter:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any | None = None
        self._load_error: str | None = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self.settings.face_model_pack

    @property
    def provider(self) -> str:
        providers = self._providers()
        return providers[0] if providers else "CPUExecutionProvider"

    def detect_faces(self, image_rgb: np.ndarray) -> list[DetectedFace]:
        model = self._load_model()
        image_bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
        raw_faces = model.get(image_bgr)
        faces = [self._normalize_face(raw, image_rgb) for raw in raw_faces]
        return [face for face in faces if face.confidence >= self.settings.face_min_detection_confidence]

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        if self._load_error is not None:
            raise FaceModelUnavailable(self._load_error)

        with self._lock:
            if self._model is not None:
                return self._model
            if self._load_error is not None:
                raise FaceModelUnavailable(self._load_error)
            try:
                app_module = importlib.import_module("insightface.app")
                face_analysis = app_module.FaceAnalysis
                kwargs: dict[str, Any] = {
                    "name": self.settings.face_model_pack,
                    "providers": self._providers(),
                    # Detection (with 5-point kps) + recognition are all we
                    # consume. The pack's genderage + 2 landmark models would
                    # otherwise run on EVERY face — pure waste on a 20-frame
                    # liveness burst.
                    "allowed_modules": ["detection", "recognition"],
                }
                if self.settings.face_model_root:
                    kwargs["root"] = self.settings.face_model_root
                model = face_analysis(**kwargs)
                model.prepare(ctx_id=-1, det_size=self.settings.face_det_size)
            except Exception as exc:
                self._load_error = f"InsightFace model load failed: {exc}"
                logger.warning("face_model_unavailable: %s", self._load_error)
                raise FaceModelUnavailable(self._load_error) from exc
            self._model = model
            return model

    def _providers(self) -> list[str]:
        return [provider.strip() for provider in self.settings.face_providers.split(",") if provider.strip()]

    def _normalize_face(self, raw_face: Any, image_rgb: np.ndarray) -> DetectedFace:
        bbox_raw = _value(raw_face, "bbox")
        landmarks_raw = _value(raw_face, "kps")
        confidence_raw = _value(raw_face, "det_score")
        embedding_raw = _value(raw_face, "normed_embedding")
        if embedding_raw is None:
            embedding_raw = normalized(np.asarray(_value(raw_face, "embedding"), dtype=np.float32))

        height, width = image_rgb.shape[:2]
        bbox = [int(round(value)) for value in np.asarray(bbox_raw, dtype=float).tolist()]
        x1, y1, x2, y2 = _clip_bbox(bbox, width, height)
        crop = image_rgb[y1:y2, x1:x2].copy()
        landmarks = (
            []
            if landmarks_raw is None
            else [[float(x), float(y)] for x, y in np.asarray(landmarks_raw, dtype=float).tolist()]
        )
        return DetectedFace(
            bbox=[x1, y1, x2, y2],
            landmarks=landmarks,
            confidence=float(confidence_raw or 0.0),
            embedding=normalized(np.asarray(embedding_raw, dtype=np.float32)),
            crop_rgb=crop,
            aligned_rgb=None,
        )


def _value(raw_face: Any, name: str) -> Any:
    if isinstance(raw_face, dict):
        return raw_face.get(name)
    return getattr(raw_face, name, None)


def _clip_bbox(bbox: list[int], image_width: int, image_height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = bbox
    return (
        max(0, min(image_width, x1)),
        max(0, min(image_height, y1)),
        max(0, min(image_width, x2)),
        max(0, min(image_height, y2)),
    )

