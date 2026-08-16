"""Face image quality scoring."""

from __future__ import annotations

import cv2
import numpy as np

from app.config import Settings
from app.schemas import DetectedFace, FaceQuality


def score_face_quality(face: DetectedFace, image_shape: tuple[int, ...], settings: Settings) -> FaceQuality:
    image_height, image_width = image_shape[:2]
    x1, y1, x2, y2 = _clip_bbox(face.bbox, image_width, image_height)
    width = max(0, x2 - x1)
    height = max(0, y2 - y1)
    image_area = max(1, image_width * image_height)
    size_ratio = (width * height) / image_area

    crop = face.crop_rgb
    if crop.size == 0:
        crop = np.zeros((1, 1, 3), dtype=np.uint8)
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)

    laplacian_variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    blur_score = _clamp(laplacian_variance / 250.0)
    brightness = float(gray.mean()) / 255.0
    brightness_score = _clamp(1.0 - (abs(brightness - 0.5) / 0.5))
    contrast_score = _clamp(float(gray.std()) / 64.0)
    detection_score = _clamp(face.confidence)
    size_score = _clamp(size_ratio / max(settings.face_min_size_ratio, 0.001))

    quality_score = round(
        detection_score * 0.30
        + size_score * 0.20
        + blur_score * 0.20
        + brightness_score * 0.15
        + contrast_score * 0.15,
        4,
    )
    if blur_score < 0.08 and contrast_score < 0.12:
        quality_score = min(quality_score, 0.40)
    warnings: list[str] = []
    if face.confidence < settings.face_min_detection_confidence:
        warnings.append("low_detection_confidence")
    if size_ratio < settings.face_min_size_ratio:
        warnings.append("face_too_small")
    if blur_score < 0.18:
        warnings.append("face_blurry")
    if brightness < 0.20:
        warnings.append("face_too_dark")
    if brightness > 0.86:
        warnings.append("face_overexposed")
    if contrast_score < 0.20:
        warnings.append("low_contrast")

    return FaceQuality(
        quality_score=quality_score,
        detection_confidence=round(face.confidence, 4),
        size_ratio=round(size_ratio, 4),
        blur_score=round(blur_score, 4),
        brightness_score=round(brightness_score, 4),
        contrast_score=round(contrast_score, 4),
        warnings=warnings,
    )


def _clip_bbox(bbox: list[int], image_width: int, image_height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = bbox
    return (
        max(0, min(image_width, int(x1))),
        max(0, min(image_height, int(y1))),
        max(0, min(image_width, int(x2))),
        max(0, min(image_height, int(y2))),
    )


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
