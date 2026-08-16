"""Schemas and internal records for face verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel

FaceDecision = Literal[
    "match",
    "no_match",
    "manual_review",
    "retake_selfie",
    "document_portrait_not_found",
]


@dataclass(frozen=True)
class DetectedFace:
    bbox: list[int]
    landmarks: list[list[float]]
    confidence: float
    embedding: np.ndarray
    crop_rgb: np.ndarray
    aligned_rgb: np.ndarray | None = None


@dataclass(frozen=True)
class FaceQuality:
    quality_score: float
    detection_confidence: float
    size_ratio: float
    blur_score: float
    brightness_score: float
    contrast_score: float
    warnings: list[str]

    def to_response(self) -> dict[str, object]:
        return {
            "quality_score": self.quality_score,
            "detection_confidence": self.detection_confidence,
            "size_ratio": self.size_ratio,
            "blur_score": self.blur_score,
            "brightness_score": self.brightness_score,
            "contrast_score": self.contrast_score,
            "warnings": self.warnings,
        }


class FaceQualityResponse(BaseModel):
    detected: bool
    bbox: list[int] | None = None
    landmarks: list[list[float]]
    confidence: float
    quality_score: float
    warnings: list[str]
    detection_confidence: float | None = None
    size_ratio: float | None = None
    blur_score: float | None = None
    brightness_score: float | None = None
    contrast_score: float | None = None


class FaceThresholdsResponse(BaseModel):
    match: float
    manual_review: float


class FaceDebugOutputsResponse(BaseModel):
    document_face_crop_url: str | None = None
    document_aligned_face_url: str | None = None
    selfie_face_crop_url: str | None = None
    selfie_aligned_face_url: str | None = None


class FaceModelResponse(BaseModel):
    name: str
    provider: str


class FaceVerifyResponse(BaseModel):
    success: Literal[True]
    face_verification_version: Literal["face-match-v0.1"]
    decision: FaceDecision
    similarity_score: float | None
    thresholds: FaceThresholdsResponse
    document_face: FaceQualityResponse
    selfie_face: FaceQualityResponse
    warnings: list[str]
    blocking_reasons: list[str]
    debug_outputs: FaceDebugOutputsResponse
    model: FaceModelResponse

