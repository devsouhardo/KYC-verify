#!/usr/bin/env python3
"""Fetch GAN-generated faces (thispersondoesnotexist.com) for the realistic
fixture set. These are faces of people who do not exist — safe to commit.

One-time tool: the committed faces/face_NN.jpg are the stable source assets;
generate_realistic.py derives card portraits and selfies from them
deterministically. Re-running this replaces the identities, which regenerates
the whole realistic set — only do that on purpose.

Usage: .venv/bin/python e2e/fixtures/realistic/fetch_faces.py [--count 6]
"""

import argparse
import hashlib
import io
import time
import urllib.request
from pathlib import Path

from PIL import Image

FACES_DIR = Path(__file__).resolve().parent / "faces"
URL = "https://thispersondoesnotexist.com/random-person.jpeg"
SIZE = 512


def fetch_one() -> Image.Image:
    req = urllib.request.Request(URL, headers={"User-Agent": "veritas-fixture-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return Image.open(io.BytesIO(resp.read())).convert("RGB")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=6)
    args = parser.parse_args()

    FACES_DIR.mkdir(parents=True, exist_ok=True)
    seen = set()
    index = 0
    while index < args.count:
        image = fetch_one()
        digest = hashlib.sha256(image.tobytes()).hexdigest()
        if digest in seen:  # the site serves one face per interval; wait it out
            time.sleep(1.5)
            continue
        seen.add(digest)
        out = FACES_DIR / f"face_{index:02d}.jpg"
        image.resize((SIZE, SIZE), Image.LANCZOS).save(out, format="JPEG", quality=90)
        print(f"wrote {out}")
        index += 1
        time.sleep(1.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
