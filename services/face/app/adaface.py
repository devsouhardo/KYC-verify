"""AdaFace embedder: the recognition model built for low-quality faces —
exactly the old/grainy NID-portrait regime (spec: hard cases). Detection and
landmark alignment stay with RetinaFace; only the embedding model swaps.

Activation is config: FACE_EMBEDDER=adaface + ADAFACE_ONNX_PATH pointing at
licensed weights baked into the image. Without the file, the service falls
back to ArcFace and reports the active embedder via /health, never silently.

Weights licensing (spec: model licensing): AdaFace's published weights are
trained on research-licensed data. Ship prod weights only under the signed
commercial license — the phase 5 gate."""

from pathlib import Path

import numpy as np

_session = None


def available(path: str) -> bool:
    return bool(path) and Path(path).is_file()


def _norm(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return (v / n).astype(np.float32) if n > 0 else v.astype(np.float32)


def embed(image_rgb: np.ndarray, landmarks: list[list[float]], onnx_path: str) -> np.ndarray:
    """Landmark-align to the 112x112 ArcFace template (AdaFace uses the same
    alignment), normalize BGR [-1,1], run the ONNX session, L2-normalize."""
    global _session
    import cv2
    from insightface.utils import face_align

    if _session is None:
        import onnxruntime as ort

        _session = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])

    aligned = face_align.norm_crop(image_rgb, np.asarray(landmarks, dtype=np.float32))
    bgr = cv2.cvtColor(aligned, cv2.COLOR_RGB2BGR).astype(np.float32)
    tensor = ((bgr / 255.0) - 0.5) / 0.5
    tensor = tensor.transpose(2, 0, 1)[None, ...]
    out = _session.run(None, {_session.get_inputs()[0].name: tensor})[0][0]
    return _norm(np.asarray(out, dtype=np.float32))
