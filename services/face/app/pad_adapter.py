"""Pluggable passive PAD adapters for browser liveness verification."""

from __future__ import annotations

import json
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

from app.config import Settings
from app.liveness_schemas import AnalyzedLivenessFrame, PadResult


class PassivePadUnavailable(RuntimeError):
    """Raised when passive PAD is required but its provider cannot be initialized."""


class PassivePadAdapter(Protocol):
    model_name: str
    provider_name: str

    def ensure_ready(self) -> None:
        ...

    def evaluate(self, frames: list[AnalyzedLivenessFrame]) -> PadResult:
        ...


class MockPassivePadAdapter:
    model_name = "mock-pad-v0"
    provider_name = "mock"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def ensure_ready(self) -> None:
        return None

    def evaluate(self, frames: list[AnalyzedLivenessFrame]) -> PadResult:
        if not self.settings.enable_passive_pad:
            return PadResult(
                enabled=False,
                provider=self.provider_name,
                score=None,
                decision="not_run",
                model=self.model_name,
                warnings=[],
            )
        return PadResult(
            enabled=True,
            provider=self.provider_name,
            score=None,
            decision="inconclusive",
            model=self.model_name,
            warnings=["passive_pad_mock_provider"],
        )


@dataclass(frozen=True)
class MiniFasModelConfig:
    model_name: str
    crop_scale: float = 2.7
    color_order: str = "BGR"
    live_class_index: int = 1
    output_kind: str = "logits"


class MiniFasNetOnnxAdapter:
    provider_name = "minifasnet"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model_path = Path(settings.passive_pad_model_path) if settings.passive_pad_model_path else None
        self.model_name = self.model_path.stem if self.model_path else "minifasnet-unconfigured"
        self._session: Any | None = None
        self._input_name = ""
        self._output_name = ""
        self._input_width = 0
        self._input_height = 0
        self._config: MiniFasModelConfig | None = None
        self._load_error: str | None = None
        self._lock = threading.Lock()

    def ensure_ready(self) -> None:
        self._load()

    def evaluate(self, frames: list[AnalyzedLivenessFrame]) -> PadResult:
        self._load()
        scores: list[float] = []
        warnings: list[str] = []
        for frame in frames:
            try:
                score = self._score_frame(frame)
            except (ValueError, RuntimeError, cv2.error):
                warnings.append("passive_pad_frame_failed")
                continue
            if math.isfinite(score):
                scores.append(float(np.clip(score, 0.0, 1.0)))
            else:
                warnings.append("passive_pad_non_finite_output")

        if len(scores) < 2:
            return PadResult(
                enabled=True,
                provider=self.provider_name,
                score=None,
                decision="inconclusive",
                model=self.model_name,
                warnings=list(dict.fromkeys([*warnings, "passive_pad_insufficient_frames"])),
            )

        score = float(np.median(np.asarray(scores, dtype=np.float32)))
        if score >= self.settings.liveness_passive_pad_threshold:
            decision = "live"
        elif score < self.settings.liveness_review_threshold:
            decision = "spoof"
        else:
            decision = "inconclusive"
        return PadResult(
            enabled=True,
            provider=self.provider_name,
            score=round(score, 6),
            decision=decision,
            model=self.model_name,
            warnings=list(dict.fromkeys(warnings)),
        )

    def _load(self) -> None:
        if self._session is not None:
            return
        if self._load_error:
            raise PassivePadUnavailable(self._load_error)
        with self._lock:
            if self._session is not None:
                return
            try:
                if self.model_path is None:
                    raise ValueError("PASSIVE_PAD_MODEL_PATH is required for the minifasnet provider.")
                if not self.model_path.is_file():
                    raise ValueError(f"Passive PAD model was not found: {self.model_path}")
                import onnxruntime as ort

                session = ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])
                inputs = session.get_inputs()
                outputs = session.get_outputs()
                if len(inputs) != 1 or not outputs:
                    raise ValueError("MiniFASNet ONNX must have exactly one input and at least one output.")
                shape = inputs[0].shape
                if len(shape) != 4 or not isinstance(shape[2], int) or not isinstance(shape[3], int):
                    raise ValueError("MiniFASNet ONNX input must have a static NCHW shape.")
                if shape[1] not in (3, "3"):
                    raise ValueError("MiniFASNet ONNX input must have three channels.")
                config = self._load_config(self.model_path)
                self._session = session
                self._input_name = inputs[0].name
                self._output_name = outputs[0].name
                self._input_height = int(shape[2])
                self._input_width = int(shape[3])
                self._config = config
                self.model_name = config.model_name
            except Exception as exc:
                self._load_error = f"Passive PAD model load failed: {exc}"
                raise PassivePadUnavailable(self._load_error) from exc

    def _load_config(self, model_path: Path) -> MiniFasModelConfig:
        candidates = [model_path.with_suffix(".json"), Path(f"{model_path}.json")]
        manifest_path = next((path for path in candidates if path.is_file()), None)
        if manifest_path is None:
            return MiniFasModelConfig(model_name=model_path.stem)
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        config = MiniFasModelConfig(
            model_name=str(payload.get("model_name") or model_path.stem),
            crop_scale=float(payload.get("crop_scale", 2.7)),
            color_order=str(payload.get("color_order", "BGR")).upper(),
            live_class_index=int(payload.get("live_class_index", 1)),
            output_kind=str(payload.get("output_kind", "logits")).lower(),
        )
        if config.crop_scale < 1.0:
            raise ValueError("MiniFASNet crop_scale must be at least 1.0.")
        if config.color_order not in {"RGB", "BGR"}:
            raise ValueError("MiniFASNet color_order must be RGB or BGR.")
        if config.output_kind not in {"logits", "probabilities"}:
            raise ValueError("MiniFASNet output_kind must be logits or probabilities.")
        return config

    def _score_frame(self, frame: AnalyzedLivenessFrame) -> float:
        if self._session is None or self._config is None:
            raise RuntimeError("Passive PAD model is not loaded.")
        crop = expanded_face_crop(frame.image_rgb, frame.face.bbox, self._config.crop_scale)
        resized = cv2.resize(crop, (self._input_width, self._input_height), interpolation=cv2.INTER_LINEAR)
        if self._config.color_order == "BGR":
            resized = cv2.cvtColor(resized, cv2.COLOR_RGB2BGR)
        tensor = np.transpose(resized.astype(np.float32) / 255.0, (2, 0, 1))[None, ...]
        raw = np.asarray(
            self._session.run([self._output_name], {self._input_name: tensor})[0],
            dtype=np.float32,
        ).reshape(-1)
        if raw.size <= self._config.live_class_index:
            raise ValueError("MiniFASNet output does not contain the configured live class.")
        probabilities = softmax(raw) if self._config.output_kind == "logits" else raw
        return float(probabilities[self._config.live_class_index])


def expanded_face_crop(image_rgb: np.ndarray, bbox: list[int], scale: float) -> np.ndarray:
    height, width = image_rgb.shape[:2]
    x1, y1, x2, y2 = [float(value) for value in bbox]
    box_width = max(1.0, x2 - x1)
    box_height = max(1.0, y2 - y1)
    center_x = (x1 + x2) / 2.0
    center_y = (y1 + y2) / 2.0
    half_width = min(width / 2.0, box_width * scale / 2.0)
    half_height = min(height / 2.0, box_height * scale / 2.0)
    left = max(0, int(round(center_x - half_width)))
    top = max(0, int(round(center_y - half_height)))
    right = min(width, int(round(center_x + half_width)))
    bottom = min(height, int(round(center_y + half_height)))
    crop = image_rgb[top:bottom, left:right]
    if crop.size == 0:
        raise ValueError("Passive PAD face crop is empty.")
    return crop


def softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - np.max(values)
    exponentials = np.exp(shifted)
    denominator = float(np.sum(exponentials))
    if not math.isfinite(denominator) or denominator <= 0:
        raise ValueError("Passive PAD output cannot be normalized.")
    return exponentials / denominator


def build_pad_adapter(settings: Settings) -> PassivePadAdapter:
    provider = settings.passive_pad_provider.strip().lower()
    if not settings.enable_passive_pad or provider == "mock":
        if provider not in {"mock", "minifasnet"}:
            raise PassivePadUnavailable(f"Unsupported passive PAD provider: {provider}")
        return MockPassivePadAdapter(settings)
    if provider == "minifasnet":
        return MiniFasNetOnnxAdapter(settings)
    raise PassivePadUnavailable(f"Unsupported passive PAD provider: {provider}")
