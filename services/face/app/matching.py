"""Embedding comparison helpers."""

from __future__ import annotations

import numpy as np

from app.schemas import FaceDecision


def normalized(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        return vector.astype(np.float32)
    return (vector / norm).astype(np.float32)


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    left_norm = normalized(left)
    right_norm = normalized(right)
    return round(float(np.dot(left_norm, right_norm)), 6)


def decision_for_similarity(score: float, pass_threshold: float, review_threshold: float) -> FaceDecision:
    if score >= pass_threshold:
        return "match"
    if score >= review_threshold:
        return "manual_review"
    return "no_match"

