#!/usr/bin/env python3
"""Render a fake camera feed for the browser journey's e2e.

Chromium can be handed a Y4M file as its camera
(`--use-file-for-fake-video-capture`), which is the only way to drive the real
`getUserMedia` path in `frontend/src/lib/camera.ts`: the video element gets
these frames, `grabFrame` paints them to a canvas, and the on-device quality
gate scores what comes out. Without this the capture screens cannot be tested
at all — a headless Chromium's default fake camera is a rolling colour bar,
which every quality gate correctly rejects.

The frames come from the same `capture_sim.capture()` the tamper and realistic
fixture generators use, so what the browser "photographs" is a phone
photograph of a rendered card, with perspective, lens blur, illumination ramp
and sensor noise — not a flat PNG that only passes because it is perfect.

    ./e2e/fixtures/make-camera-feed.py --doc bd_nid_smart --side front
    ./e2e/fixtures/make-camera-feed.py --tier blur -o /tmp/blurry.y4m

Output lands in e2e/fixtures/camera/ (gitignored — regenerate, don't commit).
"""

import argparse
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture_sim import capture  # noqa: E402

HERE = Path(__file__).resolve().parent
# A phone camera in portrait. Both even, because I420 subsamples 2x2.
DEFAULT_W, DEFAULT_H = 720, 1280


def _frame_to_i420(img: Image.Image) -> bytes:
    """RGB -> planar I420 (Y plane, then half-resolution U and V).

    PIL's YCbCr is full-range JPEG YCbCr, which is what Chromium's fake capture
    device expects for C420. Chroma is box-averaged over each 2x2 block rather
    than point-sampled, so a subsampled edge does not shimmer between frames
    and re-trigger the blur gate.
    """
    ycbcr = np.asarray(img.convert("YCbCr"), dtype=np.uint16)
    y, cb, cr = ycbcr[..., 0], ycbcr[..., 1], ycbcr[..., 2]
    box = lambda p: ((p[0::2, 0::2] + p[0::2, 1::2] + p[1::2, 0::2] + p[1::2, 1::2]) // 4).astype("uint8")
    return y.astype("uint8").tobytes() + box(cb).tobytes() + box(cr).tobytes()


def build(source: Path, out: Path, width: int, height: int, frames: int, seed: int, blur: float = 0.0) -> None:
    card = Image.open(source).convert("RGB")
    rng = random.Random(seed)

    # One simulated photograph, letterboxed into the sensor frame. Every frame
    # is the same photograph: a real hand shakes, but a moving target makes the
    # quality gate's verdict a coin flip and the test flaky. Motion belongs in
    # a test that is *about* motion, not in the fixture every other test uses.
    photo = capture(card, rng)
    if blur:
        # An explicit, unambiguous defocus for the adversarial spec. The
        # fixture *tiers* (clean/blur/glare) are graded server-side on the
        # full-size image; the on-device gate scores a 320 px analysis crop,
        # where downscaling recovers enough edge energy that a "blur" tier can
        # still clear capture_blur_min. Blurring here is a statement about the
        # gate with a knob we control, not a tier we hope is bad enough.
        photo = photo.filter(ImageFilter.GaussianBlur(blur))
    photo.thumbnail((width, height), Image.LANCZOS)
    sensor = Image.new("RGB", (width, height), (18, 19, 22))
    sensor.paste(photo, ((width - photo.width) // 2, (height - photo.height) // 2))
    plane = _frame_to_i420(sensor)

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        fh.write(f"YUV4MPEG2 W{width} H{height} F30:1 Ip A1:1 C420\n".encode())
        for _ in range(frames):
            fh.write(b"FRAME\n")
            fh.write(plane)
    print(f"{out} ({out.stat().st_size // 1024} KiB, {width}x{height}, {frames} frames, from {source.name})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doc", default="bd_nid_smart")
    ap.add_argument("--side", default="front", choices=["front", "back"])
    ap.add_argument("--tier", default="clean", help="clean | blur | glare | crop — clean is what the gate must accept")
    ap.add_argument("--index", default="00", help="fixture index; front is 00/01, back is 02/03")
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--width", type=int, default=DEFAULT_W)
    ap.add_argument("--height", type=int, default=DEFAULT_H)
    # Two frames is enough for a stream that never ends: Chromium loops the
    # file. One frame works too, but some builds skip a single-frame file.
    ap.add_argument("--frames", type=int, default=2)
    ap.add_argument("--seed", type=int, default=7, help="fixed so a rerun photographs the card identically")
    ap.add_argument("--blur", type=float, default=0.0,
                    help="extra Gaussian defocus, in px. 8 is far below any sane capture_blur_min "
                         "(the client default is 180 Laplacian variance on a 320px crop)")
    args = ap.parse_args()

    if args.width % 2 or args.height % 2:
        print("width and height must be even (I420 subsamples 2x2)", file=sys.stderr)
        return 2

    name = f"{args.doc}_{args.side}_{args.tier}_{args.index}.png"
    source = HERE / "docs" / args.doc / name
    if not source.exists():
        print(f"no fixture at {source}\nGenerate the set first: ./e2e/fixtures/generate_docs.py", file=sys.stderr)
        return 1

    suffix = args.tier if not args.blur else f"defocus{args.blur:g}"
    build(source, args.out or HERE / "camera" / f"{args.doc}-{args.side}-{suffix}.y4m",
          args.width, args.height, args.frames, args.seed, args.blur)
    return 0


if __name__ == "__main__":
    sys.exit(main())
