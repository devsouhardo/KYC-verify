"""Document capture quality: is this frame readable enough to spend an OCR
call on? Same shape as quality.score_face_quality (Laplacian blur, _clamp,
weighted score, warnings) — the document version of it, deliberately not a
shared abstraction for two callers.

`grade` is pure python so it tests (and imports) without cv2/numpy; `measure`
is the only part that needs them.
"""

from __future__ import annotations

# Calibration knobs, tuned against e2e/fixtures/docs (clean/blur/glare/crop).
BLUR_VAR_FULL = 300.0  # Laplacian variance scoring a full 1.0 (blur tier: <25)
GLARE_FLOOR = 0.10  # saturated-pixel ratio below which a capture is glare-free
GLARE_SPAN = 0.075
BLEED_FLOOR = 20.0  # border-ring std below which nothing runs off the frame
BLEED_SPAN = 25.0
POOR = 0.40  # any axis below this caps the overall score (face-quality idiom)


def grade(blur_variance: float, glare_ratio: float, edge_bleed: float) -> dict:
    """Score the three axes and name the worst one, so the journey can ask for
    a specific retake ("blur" | "glare" | "crop") instead of "try again"."""
    # Order matters: min() breaks ties by first key, and a document running
    # off the frame is the most actionable retake instruction of the three.
    axes = {
        "crop": _clamp(1.0 - (edge_bleed - BLEED_FLOOR) / BLEED_SPAN),
        "blur": _clamp(blur_variance / BLUR_VAR_FULL),
        "glare": _clamp(1.0 - (glare_ratio - GLARE_FLOOR) / GLARE_SPAN),
    }
    quality_score = round(axes["blur"] * 0.45 + axes["glare"] * 0.30 + axes["crop"] * 0.25, 4)
    reason = min(axes, key=lambda k: axes[k])
    if axes[reason] < POOR:
        # One unusable axis is unusable evidence: a sharp, well-framed frame
        # bleached by flash must not average its way past the gate.
        quality_score = min(quality_score, POOR)
    return {
        "quality_score": quality_score,
        "reason": reason,
        "blur_score": round(axes["blur"], 4),
        "glare_score": round(axes["glare"], 4),
        "crop_score": round(axes["crop"], 4),
        "warnings": [name for name, score in axes.items() if score < POOR],
    }


def score_doc_quality(image_rgb, rectified: bool = False) -> dict:
    """rectified=True means the input is already a perspective-cropped card:
    framing is proven by construction, so the border-ring crop proxy (which
    false-fails on content near the card edge) is skipped."""
    blur_variance, glare_ratio, edge_bleed = measure(image_rgb)
    return grade(blur_variance, glare_ratio, 0.0 if rectified else edge_bleed)


def measure(image_rgb) -> tuple[float, float, float]:
    """(Laplacian variance, saturated-pixel ratio, border-ring std).

    Downscales anything larger than 1000px first: Laplacian variance shrinks
    as the same optical sharpness spreads over more pixels, so a sharp 4000px
    phone capture scores 'blurry' against thresholds tuned on card-sized
    renders. Downscale-only — the fixture set stays byte-for-byte comparable."""
    import cv2
    import numpy as np

    h, w = image_rgb.shape[:2]
    if max(h, w) > 1000:
        s = 1000 / max(h, w)
        image_rgb = cv2.resize(image_rgb, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    blur_variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    glare_ratio = float((gray >= 245).mean())
    # ponytail: coverage proxy — a document that runs off the frame paints its
    # own content into the border ring, where a framed capture leaves quiet
    # background. Cheap and blur-robust; swap in the rectify quad's area
    # fraction (_detect_document_quad) if busy backgrounds start false-failing.
    h, w = gray.shape
    t = max(2, int(0.03 * min(h, w)))
    ring = np.concatenate([gray[:t].ravel(), gray[-t:].ravel(), gray[:, :t].ravel(), gray[:, -t:].ravel()])
    return blur_variance, glare_ratio, float(ring.std())


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
