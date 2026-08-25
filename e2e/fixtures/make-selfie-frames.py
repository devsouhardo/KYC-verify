#!/usr/bin/env python3
"""Render a selfie burst the face service can actually detect.

`realistic/faces/face_NN.jpg` is a 512x512 GAN portrait cropped to the face —
the head fills the entire frame. SCRFD (buffalo_l's detector) misses a face that
large relative to its input: measured against the running container, the same
image scores 0 detections at 100% of frame and 0.88-0.90 once padded to 67% or
less. That is why `realistic/selfies/*.jpg`, which are the same tight crops,
made /liveness-match answer `no_usable_frames` every time — the detector was
fine, the fixture was not shaped like a selfie.

So: letterbox the portrait into a phone-shaped frame with real headroom, which
is what a front camera actually produces.

    ./e2e/fixtures/make-selfie-frames.py --face 00 --frames 2

Output lands in e2e/fixtures/selfies/ (gitignored — regenerate, don't commit).
Face identity is the manifest's `face_id`, so face 00 is the cardholder of
docs/bd_nid_smart/bd_nid_smart_front_captured_00.jpg and 01 is a stranger.
"""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
# 3:4 portrait, and the head ~45% of the frame height: inside SCRFD's range at
# both ends, and close to what a phone held at arm's length actually frames.
FRAME_W, FRAME_H = 960, 1280
HEAD_FRACTION = 0.45


def build(face: str, frames: int, out_dir: Path) -> list[Path]:
    src = HERE / "realistic" / "faces" / f"face_{face}.jpg"
    if not src.exists():
        raise SystemExit(f"no such face fixture: {src}")
    portrait = Image.open(src).convert("RGB")
    side = int(FRAME_H * HEAD_FRACTION)
    portrait = portrait.resize((side, side), Image.LANCZOS)

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    rng = np.random.default_rng(int(face))
    for n in range(frames):
        # A flat grey ground plus per-frame sensor noise. The jitter matters:
        # identical frames would let a burst that only ever reads frame 0 pass,
        # and passive PAD reads across frames.
        canvas = np.full((FRAME_H, FRAME_W, 3), 118, np.uint8)
        noise = rng.normal(0, 3.0, canvas.shape)
        canvas = np.clip(canvas.astype(np.int16) + noise, 0, 255).astype(np.uint8)
        frame = Image.fromarray(canvas)
        # Slight per-frame drift, as a hand-held camera has.
        dx = int(rng.integers(-6, 7))
        dy = int(rng.integers(-6, 7))
        frame.paste(portrait, ((FRAME_W - side) // 2 + dx, int(FRAME_H * 0.18) + dy))
        path = out_dir / f"selfie-{n:03d}.jpg"
        frame.save(path, quality=92)
        written.append(path)
    return written


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--face", default="00", help="face_id from realistic/manifest.json")
    ap.add_argument("--frames", type=int, default=2)
    ap.add_argument("-o", "--out", type=Path, default=None)
    args = ap.parse_args()
    out = args.out or (HERE / "selfies" / f"face_{args.face}")
    for p in build(args.face, args.frames, out):
        print(p)
