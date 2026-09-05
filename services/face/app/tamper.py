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
    paste_regions: list[dict] | None = None  # lazy cache, see _regions_for()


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



# Copy-move + splicing (G2.3): both are pastes, and a paste betrays itself at
# its boundary — the patch rectangle's edge is a hard 1-2px step cutting
# across content, where the document's own printed edges arrive antialiased
# through capture/rescale. The detector finds lone hard-step seam runs
# (a drawn line has TWO parallel step edges 1-3px apart; a paste seam has
# one), assembles candidate rectangles from paired/single seams, and keeps a
# candidate only if (a) most of its perimeter sits on contained seams — the
# steps stop at the rect's corners instead of continuing along a longer
# genuine line, (b) at least 3 of its 4 edges show some seam evidence — two
# perfect parallel edges alone are usually borrowed from facing design
# elements, (c) content just inside vs just outside the boundary disagrees —
# a genuine printed line separates content that continues across it, and
# (d) no full-length interior seam parallel to the boundary — that means the
# "rect" is really several smaller design elements grouped. Each surviving
# rect is then template-matched against the rest of the image: exactly one
# strong second location = the clone's source (kind copy_move); several
# disjoint locations = a repeating design element, dropped; none = foreign
# content (kind splicing).
# ponytail: thresholds tuned against the real e2e/fixtures/tamper set. The
# first tuning (PASTE_STEP_MIN=13, PASTE_STEP_QUIET unused) localized 19/40
# real tampered fixtures but flagged 14/60 genuine photo-tier fixtures —
# capture blur turns high-contrast printed edges into 2-3px ramps whose
# CENTER pixel still clears the hard-step ratio test even though its
# immediate neighbor carries real gradient of its own, unlike a true 1px
# digital paste seam which sits in noise-level gradient on both sides. The
# G2.3 fix wired PASTE_STEP_QUIET in as a PER-PIXEL floor on that neighbor,
# which cleared every false positive (0/60) but cost recall: 9/40, and no
# clean-tier splice at all. G2.7 found why the asymmetry ran that way: the
# per-pixel floor rejects a seam pixel whenever a text stroke happens to sit
# beside it, and a paste on a flat (unblurred) render sits among sharp
# text, while a paste applied to a *photo* sits on blurred, quiet
# surroundings — so only photographed pastes survived. The ratio and quiet
# tests are now judged per RUN (the median along a hard-jump run) instead
# of per pixel: a seam beside sparse text passes, because most of its
# length is quiet; a capture-blurred printed edge still fails, because its
# neighbour carries gradient along its whole length. 15/40 localize at
# IoU>=0.3 (clean tier 3 -> 8, photo tier 6 -> 7), still 0/60 on the
# genuine set — every genuine paste signal stays under 0.45, and the fused
# score under 0.5. The looser gate does leave a weak candidate on most
# genuine fixtures (40/60 score something, none above 0.44) where the
# per-pixel gate left none, which is why the perfect path's single seam is
# never allowed to flag on its own. Ceiling on this set: PASTE_STEP_QUIET=34
# is still clean, 40 flags five genuine fixtures — 30 keeps the margin. Zero
# false positives on a KYC path outranks recall.
PASTE_STEP_MIN = 24.0        # min luma jump for a hard step
PASTE_STEP_CTX = 2.0         # step's run-median must exceed ctx * the run-median neighboring gradient
PASTE_STEP_QUIET = 30.0      # ...and the run-median neighbouring gradient must be under this: a
                             # 1px digital paste seam sits in noise-level
                             # gradient, while a genuine high-contrast edge
                             # blurred by capture optics spreads into its
                             # neighbors along its whole length
PASTE_RUN_MIN = 10           # min seam run length (px)
PASTE_MAX_FRAC = 0.6         # seam/rect longer than this fraction of the dim = card frame
PASTE_LONE_GAP = 3           # companion step within this many px = drawn line, not a seam
PASTE_LONE_COMPANION = 0.3
PASTE_SWEEP_H = (8, 12, 16, 20, 24, 28, 32)
PASTE_SWEEP_W = (16, 24, 32, 44, 60, 76, 88)
PASTE_PAIR_DY = (6, 48)      # plausible pasted-field heights
PASTE_COV_EDGE = 0.35        # per-edge seam coverage to count as strong
PASTE_COV_TOTAL = 0.35       # mean perimeter coverage to keep a candidate
PASTE_CONTAIN_MARGIN = 4     # containment window offset past the rect corner
PASTE_CONTAIN_MAX = 0.25     # max step density just past the corners
PASTE_MISMATCH_MIN = 25.0    # min inside-vs-outside boundary disagreement; the one
                             # genuine photo fixture the run-level gate let
                             # through had three quiet seams and a mismatch of 23
PASTE_MIN_W, PASTE_MIN_H, PASTE_MIN_AREA = 16, 9, 250
PASTE_TM_CLONE = 0.90        # template-match score to call the twin a clone source
PASTE_TM_REPEAT = 0.85       # match blobs above this count toward "repeating design"
PASTE_MIN_SEP = 6
PASTE_MAX_RUNS = 400         # cap seam runs on very large images (O(runs^2) pairing)


def _step_maps(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Boolean maps of hard horizontal / vertical steps: runs of a large jump
    between adjacent rows/cols that are NOT part of a wider gradient ramp and
    whose immediate neighbour is quiet — judged per run, not per pixel. A 1px
    digital paste seam sits in noise-level gradient along most of its length
    even where a text stroke touches it here and there; a genuine
    high-contrast edge blurred by capture optics spreads its jump across
    several px along its whole length, so the run-median of its neighbour's
    gradient is high and the run fails. Per-pixel judging (the G2.3 gate)
    threw the seam away at every stroke it passed."""
    dy = np.abs(np.diff(gray, axis=0))
    dx = np.abs(np.diff(gray, axis=1))
    ctx_y = np.maximum(np.roll(dy, 1, axis=0), np.roll(dy, -1, axis=0))
    ctx_x = np.maximum(np.roll(dx, 1, axis=1), np.roll(dx, -1, axis=1))
    height, width = gray.shape
    step_y = np.zeros_like(dy, dtype=bool)
    step_x = np.zeros_like(dx, dtype=bool)
    hard_y, hard_x = dy > PASTE_STEP_MIN, dx > PASTE_STEP_MIN
    for y in range(dy.shape[0]):
        for a, b in _runs_1d(hard_y[y], PASTE_RUN_MIN, int(PASTE_MAX_FRAC * width)):
            if _quiet_run(dy[y, a:b], ctx_y[y, a:b]):
                step_y[y, a:b] = hard_y[y, a:b]
    for x in range(dx.shape[1]):
        for a, b in _runs_1d(hard_x[:, x], max(6, PASTE_RUN_MIN // 2), int(PASTE_MAX_FRAC * height)):
            if _quiet_run(dx[a:b, x], ctx_x[a:b, x]):
                step_x[a:b, x] = hard_x[a:b, x]
    return step_y, step_x


def _quiet_run(jump: np.ndarray, neighbour: np.ndarray) -> bool:
    """The run-level form of the two per-pixel tests: the seam's jump must
    dominate the neighbouring gradient by PASTE_STEP_CTX, and that gradient
    must be quiet, both taken as medians along the run."""
    quiet = float(np.median(neighbour))
    return quiet < PASTE_STEP_QUIET and float(np.median(jump)) > PASTE_STEP_CTX * (quiet + 1)


def _runs_1d(mask: np.ndarray, min_len: int, max_len: int) -> list[tuple[int, int]]:
    """[(start, end)] runs of True (1-px gaps allowed) with length in bounds."""
    out = []
    n = len(mask)
    i = 0
    while i < n:
        if not mask[i]:
            i += 1
            continue
        j = i
        gap = 0
        end = i
        while j < n:
            if mask[j]:
                end = j
                gap = 0
            else:
                gap += 1
                if gap > 1:
                    break
            j += 1
        if min_len <= end - i + 1 <= max_len:
            out.append((i, end + 1))
        i = j
    return out


def _lone_run(step: np.ndarray, idx: int, a0: int, a1: int, horizontal: bool) -> bool:
    """A paste seam is a single step; a drawn line's two edges travel 1-3px
    apart. True when the run has no parallel companion within PASTE_LONE_GAP."""
    lim = step.shape[0] if horizontal else step.shape[1]
    for k in range(max(0, idx - PASTE_LONE_GAP), min(lim, idx + PASTE_LONE_GAP + 1)):
        if k == idx:
            continue
        seg = step[k, a0:a1] if horizontal else step[a0:a1, k]
        if seg.mean() > PASTE_LONE_COMPANION:
            return False
    return True


def _edge_stats(step_map: np.ndarray, line_lo: int, line_hi: int, a0: int, a1: int,
                horizontal: bool) -> tuple[float, float]:
    """(seam coverage along the edge, leakage just past its corners). High
    leakage means the 'edge' is a segment of a longer genuine line."""
    if horizontal:
        strip = step_map[line_lo:line_hi, :].any(axis=0)
    else:
        strip = step_map[:, line_lo:line_hi].any(axis=1)
    n = len(strip)
    inside = strip[a0:a1]
    lo = strip[max(0, a0 - PASTE_CONTAIN_MARGIN - 8):max(0, a0 - PASTE_CONTAIN_MARGIN)]
    hi = strip[min(n, a1 + PASTE_CONTAIN_MARGIN):min(n, a1 + PASTE_CONTAIN_MARGIN + 8)]
    outside = np.concatenate([lo, hi]) if len(lo) or len(hi) else np.zeros(1, bool)
    return (float(inside.mean()) if len(inside) else 0.0, float(outside.mean()))


def _boundary_mismatch(gray: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    """Mean |just inside - just outside| across each edge, offset past the
    1px seam itself. A genuine printed line separates content that continues
    across it; a paste boundary separates unrelated content."""
    height, width = gray.shape
    vals = []
    if y - 4 >= 0:
        vals.append(np.abs(gray[y + 1, x:x + w] - gray[y - 3, x:x + w]))
    if y + h + 3 < height:
        vals.append(np.abs(gray[y + h - 2, x:x + w] - gray[y + h + 2, x:x + w]))
    if x - 4 >= 0:
        vals.append(np.abs(gray[y:y + h, x + 1] - gray[y:y + h, x - 3]))
    if x + w + 3 < width:
        vals.append(np.abs(gray[y:y + h, x + w - 2] - gray[y:y + h, x + w + 2]))
    return float(np.mean([v.mean() for v in vals])) if vals else 0.0


def _paste_candidates(gray: np.ndarray) -> list[tuple[float, list[int]]]:
    """Candidate paste rectangles [(score, [x, y, w, h])], best first."""
    height, width = gray.shape
    step_y, step_x = _step_maps(gray)
    hruns = [(y, x0, x1) for y in range(step_y.shape[0])
             for x0, x1 in _runs_1d(step_y[y], PASTE_RUN_MIN, int(PASTE_MAX_FRAC * width))
             if _lone_run(step_y, y, x0, x1, True)]
    vruns = [(x, y0, y1) for x in range(step_x.shape[1])
             for y0, y1 in _runs_1d(step_x[:, x], max(6, PASTE_RUN_MIN // 2), int(PASTE_MAX_FRAC * height))
             if _lone_run(step_x, x, y0, y1, False)]
    hruns = sorted(hruns, key=lambda r: r[1] - r[2])[:PASTE_MAX_RUNS]
    vruns = sorted(vruns, key=lambda r: r[1] - r[2])[:PASTE_MAX_RUNS]

    seen: set = set()
    out: list[tuple[float, list[int]]] = []

    def add(x: int, y: int, w: int, h: int) -> None:
        x, y = max(0, x), max(0, y)
        w, h = min(w, width - x), min(h, height - y)
        if (w < PASTE_MIN_W or h < PASTE_MIN_H or w * h < PASTE_MIN_AREA
                or w > PASTE_MAX_FRAC * width or h > PASTE_MAX_FRAC * height):
            return
        key = (x // 3, y // 3, w // 3, h // 3)
        if key in seen:
            return
        seen.add(key)
        edges = []
        if y - 1 >= 0:
            edges.append(_edge_stats(step_y, max(0, y - 2), y + 1, x, x + w, True))
        if y + h - 1 < step_y.shape[0]:
            edges.append(_edge_stats(step_y, max(0, y + h - 2), y + h + 1, x, x + w, True))
        if x - 1 >= 0:
            edges.append(_edge_stats(step_x, max(0, x - 2), x + 1, y, y + h, False))
        if x + w - 1 < step_x.shape[1]:
            edges.append(_edge_stats(step_x, max(0, x + w - 2), x + w + 1, y, y + h, False))
        if not edges:
            return
        covs = [c for c, _ in edges]
        strong = sum(1 for c, leak in edges if c >= PASTE_COV_EDGE and leak <= PASTE_CONTAIN_MAX)
        # A paste is a rectangle, so its surviving seams are found on both
        # axes; strong seams on the top and bottom only, with nothing down
        # either side, are the printed rules above and below a form field
        # (the one genuine candidate the run-level gate let through, on five
        # fixtures from the same template). edges[] is ordered top, bottom,
        # left, right, minus any that fall off the image.
        axis = ["y", "y", "x", "x"]
        if y - 1 < 0:
            axis.pop(0)
        if y + h - 1 >= step_y.shape[0]:
            axis.pop(0 if y - 1 < 0 else 1)
        strong_axes = {axis[i] for i, (c, leak) in enumerate(edges) if c >= PASTE_COV_EDGE and leak <= PASTE_CONTAIN_MAX}
        total = float(np.mean(covs))
        support = sum(1 for c in covs if c >= 0.15)
        mismatch = _boundary_mismatch(gray, x, y, w, h)
        # paste candidates must sit within the document: a rect that is, or
        # borders, the dark image surround (tabletop/background in a
        # photographed upload) is the card's own outline territory — its
        # perspective-warped edge renders as a staircase of short hard steps
        # that mimic contained seams. Median over the whole strip, so a small
        # dark design element beside the rect doesn't trigger this.
        interior = gray[y + 2:y + h - 2, x + 2:x + w - 2]
        if interior.size and np.median(interior) < 50:
            return  # the rect itself is mostly dark surround, not document
        for out_strip in (
            gray[y - 5:y - 1, x:x + w] if y - 5 >= 0 else None,
            gray[y + h + 1:y + h + 5, x:x + w] if y + h + 5 <= height else None,
            gray[y:y + h, x - 5:x - 1] if x - 5 >= 0 else None,
            gray[y:y + h, x + w + 1:x + w + 5] if x + w + 5 <= width else None,
        ):
            if out_strip is not None and out_strip.size and np.median(out_strip) < 50:
                return
        # two ways in: the normal path (two strong contained edges + decent
        # perimeter coverage), or one PERFECT contained edge — a full seam
        # the whole length of one side — backed by a higher content-mismatch
        # bar (covers pastes whose other three sides land on similar content)
        support_ok = support >= (len(edges) - 1 if len(edges) >= 3 else len(edges))
        normal_path = (strong >= 2 and len(strong_axes) == 2 and total >= PASTE_COV_TOTAL
                       and mismatch >= PASTE_MISMATCH_MIN and support_ok)
        # exactly ONE near-full edge (contained): two facing near-full edges
        # with nothing on the other sides is the signature of two separate
        # design elements (checkerboard squares) framing empty space, not of
        # a paste — count edges >= 0.9 regardless of leak for that test
        perfect = (sum(1 for c, _ in edges if c >= 0.9) == 1
                   and any(c >= 0.9 and leak <= 0.12 for c, leak in edges))
        perfect_path = perfect and total >= 0.3 and support >= 2 and mismatch >= 18.0
        if not (normal_path or perfect_path):
            return
        inner_y = step_y[y + 2:y + h - 3, x:x + w]
        if inner_y.shape[0] > 0 and (inner_y.mean(axis=1) > 0.8).any():
            return
        inner_x = step_x[y:y + h, x + 2:x + w - 3]
        if inner_x.shape[1] > 0 and (inner_x.mean(axis=0) > 0.8).any():
            return
        out.append((total * min(1.0, mismatch / 30.0), [x, y, w, h], perfect_path and not normal_path))

    for i, (ya, xa0, xa1) in enumerate(hruns):
        for (yb, xb0, xb1) in hruns[i + 1:]:
            dyy = yb - ya
            if not (PASTE_PAIR_DY[0] <= dyy <= PASTE_PAIR_DY[1]):
                continue
            ov = max(0, min(xa1, xb1) - max(xa0, xb0))
            if ov < 0.5 * min(xa1 - xa0, xb1 - xb0):
                continue
            add(min(xa0, xb0), ya + 1, max(xa1, xb1) - min(xa0, xb0), dyy)
        for hh in PASTE_SWEEP_H:
            add(xa0, ya + 1, xa1 - xa0, hh)
            add(xa0, ya - hh + 1, xa1 - xa0, hh)

    for i, (xa, ya0, ya1) in enumerate(vruns):
        for (xb, yb0, yb1) in vruns[i + 1:]:
            dxx = xb - xa
            if not (PASTE_RUN_MIN <= dxx <= int(PASTE_MAX_FRAC * width)):
                continue
            ov = max(0, min(ya1, yb1) - max(ya0, yb0))
            if ov < 0.5 * min(ya1 - ya0, yb1 - yb0):
                continue
            add(xa + 1, min(ya0, yb0), dxx, max(ya1, yb1) - min(ya0, yb0))
        for ww in PASTE_SWEEP_W:
            add(xa + 1, ya0, ww, ya1 - ya0)
            add(xa - ww + 1, ya0, ww, ya1 - ya0)

    out.sort(key=lambda t: -t[0])
    kept: list[tuple[float, list[int], bool]] = []
    for score, box, perfect_only in out:
        if any(_iou(box, k[1]) > 0.2 for k in kept):
            continue
        kept.append((score, box, perfect_only))
    return kept[:4]


def _iou(a: list[int], b: list[int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1 = min(a[0] + a[2], b[0] + b[2])
    iy1 = min(a[1] + a[3], b[1] + b[3])
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union else 0.0


def _classify_paste(gray: np.ndarray, box: list[int]) -> str:
    """'copy_move' if the rect's content has exactly one strong second home
    in the image (the clone's source), 'repeat' if several (a repeating
    design element — not tamper), 'splicing' if none."""
    x, y, w, h = box
    height, width = gray.shape
    tpl = gray[y + 1:y + h - 1, x + 1:x + w - 1]
    tx, ty = x + 1, y + 1
    if tpl.shape[0] >= 6 and tpl.shape[1] >= 6 and tpl.std() < 4:
        # flat interior carries no signature of its own — include a margin of
        # surrounding context so repeated structure shows up as multiplicity
        tx, ty = max(0, x - 3), max(0, y - 3)
        tpl = gray[ty:min(height, y + h + 3), tx:min(width, x + w + 3)]
    if tpl.shape[0] < 6 or tpl.shape[1] < 6:
        return "splicing"
    result = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
    result[max(0, ty - PASTE_MIN_SEP):ty + PASTE_MIN_SEP + 1,
           max(0, tx - PASTE_MIN_SEP):tx + PASTE_MIN_SEP + 1] = -1
    _, best, _, _ = cv2.minMaxLoc(result)
    if best < PASTE_TM_REPEAT:
        return "splicing"
    # one match blob = a clone's single source; several disjoint blobs = a
    # repeating design element (checkerboard squares, tiled art)
    # only near-best matches count as alternative homes: a clone's source
    # scores well above coincidental design lookalikes, while a repeating
    # design element's homes all score about the same — and comparably sized:
    # a sliver a fraction of the main blob's size is a partial lookalike
    # (border strip, half a field), not another instance
    near_best = max(PASTE_TM_REPEAT, best - 0.05)
    n, _, stats, _ = cv2.connectedComponentsWithStats(
        cv2.dilate((result >= near_best).astype(np.uint8), np.ones((5, 5), np.uint8)), 8)
    areas = sorted((stats[i][4] for i in range(1, n)), reverse=True)
    blobs = sum(1 for a in areas if a >= 0.4 * areas[0]) if areas else 0
    if blobs >= 2:
        return "repeat"
    return "copy_move" if best >= PASTE_TM_CLONE else "splicing"


def _detect_paste_regions(gray: np.ndarray) -> list[dict]:
    regions = []
    for score, box, perfect_only in _paste_candidates(gray):
        kind = _classify_paste(gray, box)
        if kind == "repeat":
            continue
        # a perfect-path candidate has only one seam's worth of evidence; if
        # its content also lives elsewhere it is indistinguishable from a
        # two-instance design repeat, so only a no-second-home (splicing)
        # verdict is trustworthy there
        if perfect_only and kind != "splicing":
            continue
        regions.append({"kind": kind, "bbox": box, "score": round(min(1.0, score), 4)})
    return regions


def _regions_for(ctx: TamperContext) -> list[dict]:
    """Detection runs once per decoded image; both scalar signals and
    ``detect_tamper_regions`` read the same cached result."""
    if ctx.paste_regions is None:
        gray = cv2.cvtColor(ctx.array, cv2.COLOR_RGB2GRAY).astype(np.float32)
        ctx.paste_regions = _detect_paste_regions(gray)
    return ctx.paste_regions


def copy_move_signal(ctx: TamperContext) -> float:
    """Strongest detected region whose content also lives elsewhere in the
    same document — a clone-stamped field. See the module note above."""
    scores = [r["score"] for r in _regions_for(ctx) if r["kind"] == "copy_move"]
    return _clamp(max(scores, default=0.0))


def splicing_signal(ctx: TamperContext) -> float:
    """Strongest detected region whose content appears nowhere else in the
    document — a patch pasted in from another source."""
    scores = [r["score"] for r in _regions_for(ctx) if r["kind"] == "splicing"]
    return _clamp(max(scores, default=0.0))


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
    "bbox": [x, y, w, h], "score": float}``."""
    return _regions_for(_context(raw_bytes))
