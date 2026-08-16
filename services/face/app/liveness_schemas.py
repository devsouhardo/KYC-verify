"""Schemas and internal records for liveness verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel

from app.face_match.schemas import DetectedFace, FaceQuality

LIVENESS_VERSION = "liveness-v0.1"

PromptType = Literal["look_straight", "turn_left", "turn_right"]
LivenessDecision = Literal["live", "spoof", "inconclusive", "retake"]
PadDecision = Literal["live", "spoof", "inconclusive", "not_run"]


@dataclass(frozen=True)
class LivenessPrompt:
    id: str
    type: PromptType
    label: str
    target: dict[str, float]

    def to_response(self) -> dict[str, object]:
        return {"id": self.id, "type": self.type, "label": self.label, "target": self.target}


@dataclass(frozen=True)
class LivenessFrame:
    prompt_id: str
    prompt_type: PromptType
    frame_index: int
    image_rgb: np.ndarray


@dataclass(frozen=True)
class AnalyzedLivenessFrame:
    prompt_id: str
    prompt_type: PromptType
    frame_index: int
    image_rgb: np.ndarray
    face: DetectedFace
    quality: FaceQuality
    yaw: float


@dataclass(frozen=True)
class PadResult:
    enabled: bool
    provider: str
    score: float | None
    decision: PadDecision
    model: str
    warnings: list[str]

    def to_response(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "score": self.score,
            "decision": self.decision,
            "model": self.model,
            "warnings": self.warnings,
        }


class CaptureSettingsResponse(BaseModel):
    frames_per_prompt: int
    prompt_duration_ms: int
    stable_ms_required: int


class LivenessPromptResponse(BaseModel):
    id: str
    type: PromptType
    label: str
    target: dict[str, float]


class LivenessSessionResponse(BaseModel):
    success: Literal[True]
    liveness_session_id: str
    liveness_version: Literal["liveness-v0.1"]
    expires_in_seconds: int
    capture: CaptureSettingsResponse
    prompts: list[LivenessPromptResponse]


class LivenessVerifyResponse(BaseModel):
    success: Literal[True]
    liveness_version: Literal["liveness-v0.1"]
    decision: LivenessDecision
    liveness_score: float
    challenge: dict[str, object]
    passive_pad: dict[str, object]
    pose: dict[str, object]
    identity_consistency: dict[str, object]
    quality: dict[str, object]
    blocking_reasons: list[str]
    warnings: list[str]
    best_live_frame: dict[str, object]
    debug_outputs: dict[str, object]
