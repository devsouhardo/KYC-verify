"""Metadata + recompression tamper signals (G2.2). Cheapest strong signals
first, before any tier-3 identity-processor spend.

Each signal is an independent function of shape ``(TamperContext) -> float``
scoring 0-1, higher = more suspicious. ``SIGNALS`` registers them; add a new
one by writing the function and appending it there — ``score_tamper()`` and
the eval harness pick it up with no other change (this is where the next
G2 tamper issue hangs its own signals).

Live vs dormant on the current journey capture path: every in-journey
capture is painted to a ``<canvas>`` and emitted via ``canvas.toBlob(...,
"image/jpeg", 0.9)`` client-side (``frontend/src/lib/camera.ts``,
``frontend/src/routes/journey/CaptureDocument.tsx``) — canvas re-encoding
strips ALL EXIF, camera tags included. So ``double_compression`` and
``ela_hotspot`` (pixel/JPEG-structure only) are live on every upload today;
``exif_software`` and ``missing_camera_metadata`` (EXIF-dependent) are
dormant — they never see a populated EXIF block on this path and will
score 0.0/opt-out accordingly. They reactivate once a path exists that
forwards the applicant's original file bytes (a file-upload fallback or a
desktop handoff), not before.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from PIL import Image
from PIL.ExifTags import TAGS

# EXIF Software/ProcessingSoftware substrings that name an editing tool
# rather than camera/phone firmware. ponytail: static list, extend as
# eval false-negatives surface real-world tool names.
EDIT_SOFTWARE_MARKERS = (
    "photoshop", "gimp", "lightroom", "snapseed", "picsart", "faceapp",
    "pixlr", "affinity photo", "paint.net", "luminar", "capture one",
    "canva", "photoscape", "fotor",
)

CAMERA_EXIF_TAGS = ("Make", "Model")  # presence proxy for "shot on a camera"

# Double-compression: read the JPEG's own embedded luma quantization table
# rather than reconstruct one from pixels — a second, coarser encode pass
# leaves its quantization step directly in the file, no estimation needed.
# ponytail: floor/span calibrated against e2e/fixtures/tamper/recompression
# (genuine single-pass ~25, tampered double-pass 40-64); retune if the
# journey's client-side re-encode target quality changes.
QUANT_STEP_FLOOR = 30.0
QUANT_STEP_SPAN = 30.0

# ELA: resave well below the document's own quality and compare each 8x8
# block's error to the image's median block error — a block whose error
# deviates sharply (either a spliced-in patch that hadn't been through this
# compression history yet, or one over-compressed earlier) stands out
# regardless of direction. ponytail: resave quality and floor/span tuned
# against a synthetic splice fixture (see tests); retune against real
# eval false-negatives once volume exists.
ELA_RESAVE_QUALITY = 50
ELA_BLOCK = 8
ELA_RATIO_FLOOR = 6.0
ELA_RATIO_SPAN = 6.0


@dataclass
class TamperContext:
    """Image decoded once; every signal reads from this, never the raw bytes.
    ``expect_camera`` is caller-supplied context, not something derivable
    from the image itself — default False: a caller must opt in to assert
    that the bytes it is handing over still carry the applicant's original
    camera EXIF, since this journey's own capture path (canvas re-encode)
    never does."""

    image: Image.Image  # RGB, EXIF intact
    array: np.ndarray  # RGB uint8, HxWx3
    expect_camera: bool = False


def _context(raw_bytes: bytes, *, expect_camera: bool = False) -> TamperContext:
    image = Image.open(io.BytesIO(raw_bytes))
    rgb = image.convert("RGB")
    return TamperContext(image=image, array=np.asarray(rgb), expect_camera=expect_camera)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _exif_tag(image: Image.Image, name: str) -> str | None:
    exif = image.getexif()
    if not exif:
        return None
    for tag_id, value in exif.items():
        if TAGS.get(tag_id) == name and value not in (None, ""):
            return str(value)
    return None


def exif_software_signal(ctx: TamperContext) -> float:
    """1.0 if the EXIF Software/ProcessingSoftware tag names a known editing
    tool (Photoshop, GIMP, ...); 0.0 otherwise, including no tag at all."""
    software = _exif_tag(ctx.image, "Software") or _exif_tag(ctx.image, "ProcessingSoftware")
    if not software:
        return 0.0
    lowered = software.lower()
    return 1.0 if any(marker in lowered for marker in EDIT_SOFTWARE_MARKERS) else 0.0


def missing_camera_metadata_signal(ctx: TamperContext) -> float:
    """Only meaningful when the bytes we're scoring are the applicant's
    ORIGINAL file — a capture that should carry camera Make/Model but
    carries none is consistent with a re-saved/edited file replacing the
    original. Off (``expect_camera=False``, the default) for this journey's
    own capture path: every in-journey upload is client-side canvas
    re-encoded (``canvas.toBlob``), which strips ALL EXIF unconditionally,
    so "no camera tags" there is the universal, meaningless-as-a-signal
    baseline, not evidence of tampering.
    ponytail: reactivate (pass expect_camera=True) the day a path exists
    that forwards the applicant's original file bytes intact — a
    file-upload fallback or a desktop handoff — not before."""
    if not ctx.expect_camera:
        return 0.0
    present = sum(1 for tag in CAMERA_EXIF_TAGS if _exif_tag(ctx.image, tag))
    return _clamp(1.0 - present / len(CAMERA_EXIF_TAGS))


def double_compression_signal(ctx: TamperContext) -> float:
    """JPEG's own embedded DCT quantization table, decoded: a coarser final
    table than this journey's expected single-pass baseline is consistent
    with a second, later, lower-quality re-save."""
    quantization = getattr(ctx.image, "quantization", None)
    if not quantization:
        return 0.0
    luma = quantization.get(0) or next(iter(quantization.values()))
    mean_step = sum(luma) / len(luma)
    return _clamp((mean_step - QUANT_STEP_FLOOR) / QUANT_STEP_SPAN)


def ela_hotspot_signal(ctx: TamperContext) -> float:
    """Error Level Analysis: re-save well below the image's own quality and
    compare each block's error to the image's median — a spliced or cloned
    patch carries a different compression history than its surroundings and
    its error deviates from the rest of the document, hot or cold."""
    import cv2

    bgr = cv2.cvtColor(ctx.array, cv2.COLOR_RGB2BGR)
    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, ELA_RESAVE_QUALITY])
    if not ok:
        return 0.0
    resaved = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    diff = cv2.absdiff(bgr, resaved).astype(np.float64).sum(axis=2)
    h, w = diff.shape
    h, w = h - h % ELA_BLOCK, w - w % ELA_BLOCK
    if h == 0 or w == 0:
        return 0.0
    blocks = diff[:h, :w].reshape(h // ELA_BLOCK, ELA_BLOCK, w // ELA_BLOCK, ELA_BLOCK).mean(axis=(1, 3))
    deviation = np.abs(blocks - np.median(blocks))
    typical = np.median(deviation)
    if typical < 1e-6:
        return 0.0
    ratio = float(deviation.max() / typical)
    return _clamp((ratio - ELA_RATIO_FLOOR) / ELA_RATIO_SPAN)


SIGNALS = {
    "exif_software": exif_software_signal,
    "missing_camera_metadata": missing_camera_metadata_signal,
    "double_compression": double_compression_signal,
    "ela_hotspot": ela_hotspot_signal,
}


def score_tamper(raw_bytes: bytes, *, expect_camera: bool = False) -> dict[str, float]:
    """Run every registered signal over one image; a signal that raises
    (corrupt/unreadable input) scores 0.0 rather than failing the whole
    call — absence of a signal is not evidence either way."""
    ctx = _context(raw_bytes, expect_camera=expect_camera)
    scores = {}
    for name, signal in SIGNALS.items():
        try:
            scores[name] = round(float(signal(ctx)), 4)
        except Exception:
            scores[name] = 0.0
    return scores
