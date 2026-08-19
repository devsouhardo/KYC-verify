"""Metadata + recompression tamper signals (G2.2), plus copy-move and
splicing region detection (G2.3). Cheapest strong signals first, before any
tier-3 identity-processor spend.

Each signal is an independent function of shape ``(TamperContext) -> float``
scoring 0-1, higher = more suspicious. ``SIGNALS`` registers them; add a new
one by writing the function and appending it there — ``score_tamper()`` and
the eval harness pick it up with no other change (this is where the next
G2 tamper issue hangs its own signals). ``copy_move`` and ``splicing`` also
have a bounding-box counterpart in ``detect_tamper_regions()`` — the scalar
signal is how strongly the page is flagged, the region is where.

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
desktop handoff), not before. ``copy_move`` and ``splicing`` are pixel/
JPEG-structure only, same as ``ela_hotspot`` — live on every upload today.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import cv2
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


# Copy-move (G2.3): ORB keypoints self-matched within one image, kept only
# when they pass a descriptor-distance cut AND a geometric-consistency cut
# (matches must share one dominant displacement vector — a clone-stamp copy
# is one region moved by one translation, not a scatter of coincidental
# lookalikes). A real ID document's own repeating security graphics
# (guilloche bands, dashed borders) also self-match with a shared
# translation, spread over most of the card, so the dominant-cluster's own
# bounding box must additionally stay small relative to the image
# (``COPY_MOVE_MAX_BBOX_FRAC``) — that is what tells an 80px-wide
# clone-stamped field apart from a 200px-wide repeating background band.
# ponytail: thresholds tuned against a synthetic clone-stamp fixture (see
# tests) and the real e2e/fixtures/tamper genuine set (zero false positives
# there); retune against eval false-negatives once real volume exists.
COPY_MOVE_ORB_FEATURES = 1500
COPY_MOVE_FAST_THRESHOLD = 5
COPY_MOVE_HAMMING_MAX = 40
COPY_MOVE_MIN_SEPARATION = 12.0  # px; a match to a near neighbour isn't a copy
COPY_MOVE_BUCKET_PX = 3          # displacement-vector clustering bucket
COPY_MOVE_MIN_CLUSTER = 6        # matches needed in the dominant bucket to flag
COPY_MOVE_MAX_BBOX_FRAC = 0.2    # dominant cluster's bbox vs image dimension
COPY_MOVE_REGION_MARGIN = 16     # px padding: keypoints sit on a patch's edges/
                                  # corners, not its interior, so pad out to it
COPY_MOVE_SCORE_SPAN = 12.0


def _copy_move_region(gray: np.ndarray) -> tuple[int, tuple[list[int], list[int]] | None]:
    """Return (match count, (source bbox, dest bbox)) for the dominant,
    spatially-compact displacement cluster, or (0, None) if none clears the
    filters. Boxes are ``[x, y, w, h]`` in the image's own pixel space."""
    height, width = gray.shape
    orb = cv2.ORB_create(nfeatures=COPY_MOVE_ORB_FEATURES, fastThreshold=COPY_MOVE_FAST_THRESHOLD)
    keypoints, descriptors = orb.detectAndCompute(gray, None)
    if descriptors is None or len(keypoints) < 4:
        return 0, None

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    matches = matcher.knnMatch(descriptors, descriptors, k=3)  # k=3: index 0 is always self (distance 0)

    buckets: dict[tuple[int, int], list[tuple[np.ndarray, np.ndarray]]] = {}
    for group in matches:
        for candidate in group[1:]:
            if candidate.distance > COPY_MOVE_HAMMING_MAX or candidate.queryIdx >= candidate.trainIdx:
                continue  # queryIdx >= trainIdx drops self-matches and mirrored duplicates
            p1 = np.array(keypoints[candidate.queryIdx].pt)
            p2 = np.array(keypoints[candidate.trainIdx].pt)
            if np.linalg.norm(p1 - p2) < COPY_MOVE_MIN_SEPARATION:
                continue
            dx, dy = p2 - p1
            key = (round(dx / COPY_MOVE_BUCKET_PX), round(dy / COPY_MOVE_BUCKET_PX))
            buckets.setdefault(key, []).append((p1, p2))

    best: tuple[list, list, list] | None = None
    for pairs in buckets.values():
        if len(pairs) < COPY_MOVE_MIN_CLUSTER:
            continue
        source = _padded_bbox([p1 for p1, _ in pairs], width, height)
        dest = _padded_bbox([p2 for _, p2 in pairs], width, height)
        if _too_broad(source, width, height) or _too_broad(dest, width, height):
            continue  # spans too much of the image to be a localized clone
        if best is None or len(pairs) > len(best[0]):
            best = (pairs, source, dest)
    if best is None:
        return 0, None
    pairs, source, dest = best
    return len(pairs), (source, dest)


def _padded_bbox(points: list[np.ndarray], width: int, height: int) -> list[int]:
    pts = np.array(points)
    x0, y0 = pts.min(axis=0) - COPY_MOVE_REGION_MARGIN
    x1, y1 = pts.max(axis=0) + COPY_MOVE_REGION_MARGIN
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(width, int(x1)), min(height, int(y1))
    return [x0, y0, x1 - x0, y1 - y0]


def _too_broad(box: list[int], width: int, height: int) -> bool:
    return box[2] > COPY_MOVE_MAX_BBOX_FRAC * width or box[3] > COPY_MOVE_MAX_BBOX_FRAC * height


def copy_move_signal(ctx: TamperContext) -> float:
    """1.0-ish if a region of the document matches another region of the
    same document under one translation (a clone-stamped field pasted over
    another) — see the module-level note above for how repeating security
    graphics are told apart from an actual clone."""
    gray = cv2.cvtColor(ctx.array, cv2.COLOR_RGB2GRAY)
    count, _ = _copy_move_region(gray)
    return _clamp(count / COPY_MOVE_SCORE_SPAN)


# Splicing (G2.3): a patch pasted in from elsewhere carries its source's own
# noise floor (sensor noise, prior smoothing/resave), which rarely matches
# the noise floor of the document it lands on — so a block whose local
# noise level (high-pass residual std) sits far from the document's own
# typical level, in a spatially compact patch rather than scattered across
# the page, is the "block-boundary noise inconsistency" splice tell.
# ``SPLICE_STD_MIN`` skips flat/background blocks, whose residual is JPEG-
# blocking noise rather than sensor noise and would otherwise swamp the
# median. ponytail: tuned against a synthetic splice fixture (see tests)
# and the real genuine set (zero false positives); this is a weaker, more
# conservative signal than ela_hotspot (favors missing subtle splices over
# flagging genuine documents) — revisit with real eval false-negatives.
SPLICE_BLOCK = 8
SPLICE_STD_MIN = 20.0
SPLICE_Z_FLOOR = 2.5
SPLICE_Z_SPAN = 5.0
SPLICE_MAX_BBOX_FRAC = 0.6


def _splice_region(gray: np.ndarray) -> tuple[float, list[int] | None]:
    """Return (max z-score, bbox) for the outlier noise-level block cluster,
    or (0.0, None) if nothing clears the filters."""
    residual = gray.astype(np.float64) - cv2.medianBlur(gray, 3).astype(np.float64)
    height, width = gray.shape
    block_h, block_w = height - height % SPLICE_BLOCK, width - width % SPLICE_BLOCK
    if block_h == 0 or block_w == 0:
        return 0.0, None

    grid_shape = (block_h // SPLICE_BLOCK, SPLICE_BLOCK, block_w // SPLICE_BLOCK, SPLICE_BLOCK)
    texture = gray[:block_h, :block_w].astype(np.float64).reshape(grid_shape).std(axis=(1, 3))
    noise = residual[:block_h, :block_w].reshape(grid_shape).std(axis=(1, 3))

    textured = texture >= SPLICE_STD_MIN  # skip flat blocks: JPEG-block noise, not sensor noise
    if textured.sum() < 4:
        return 0.0, None
    typical = np.median(noise[textured])
    mad = np.median(np.abs(noise[textured] - typical)) or 1e-6
    z = np.abs(noise - typical) / mad
    flagged = textured & (z > SPLICE_Z_FLOOR)
    if not flagged.any():
        return 0.0, None

    rows, cols = np.where(flagged)
    x0, y0 = int(cols.min()) * SPLICE_BLOCK, int(rows.min()) * SPLICE_BLOCK
    x1, y1 = (int(cols.max()) + 1) * SPLICE_BLOCK, (int(rows.max()) + 1) * SPLICE_BLOCK
    box = [x0, y0, x1 - x0, y1 - y0]
    if box[2] > SPLICE_MAX_BBOX_FRAC * width or box[3] > SPLICE_MAX_BBOX_FRAC * height:
        return 0.0, None  # spans too much of the page to be a localized splice
    return float(z[flagged].max()), box


def splicing_signal(ctx: TamperContext) -> float:
    """1.0-ish if some region's local noise level breaks sharply from the
    rest of the document — a spliced-in patch carrying a different noise
    history than its surroundings."""
    gray = cv2.cvtColor(ctx.array, cv2.COLOR_RGB2GRAY)
    max_z, _ = _splice_region(gray)
    return _clamp((max_z - SPLICE_Z_FLOOR) / SPLICE_Z_SPAN)


SIGNALS = {
    "exif_software": exif_software_signal,
    "missing_camera_metadata": missing_camera_metadata_signal,
    "double_compression": double_compression_signal,
    "ela_hotspot": ela_hotspot_signal,
    "copy_move": copy_move_signal,
    "splicing": splicing_signal,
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


def detect_tamper_regions(raw_bytes: bytes) -> list[dict]:
    """Copy-move and splicing bounding boxes, in the pixel space of the
    image handed in. Today's caller (/tamper-signals) scores the RAW upload
    — the compression-history signals need pre-rectify bytes — so these
    boxes are raw-upload coordinates; feed the rectified copy instead when
    an overlay needs extraction-box space (G2.4 decides which the pipeline
    stores). Each entry is ``{"kind": "copy_move" | "splicing",
    "bbox": [x, y, w, h], "score": float}``; ``bbox`` covers the flagged
    (destination, for copy-move) region only."""
    ctx = _context(raw_bytes)
    gray = cv2.cvtColor(ctx.array, cv2.COLOR_RGB2GRAY)
    regions = []

    count, boxes = _copy_move_region(gray)
    if boxes is not None:
        _source, dest = boxes
        regions.append({
            "kind": "copy_move",
            "bbox": dest,
            "score": round(_clamp(count / COPY_MOVE_SCORE_SPAN), 4),
        })

    max_z, box = _splice_region(gray)
    if box is not None:
        regions.append({
            "kind": "splicing",
            "bbox": box,
            "score": round(_clamp((max_z - SPLICE_Z_FLOOR) / SPLICE_Z_SPAN), 4),
        })

    return regions
