#!/usr/bin/env python3
"""Fetch a slice of the MIDV-2020 public dataset for offline evals.

MIDV-2020 (Bulatov et al.) is 1000 mock identity documents — synthetic
personal data, GAN faces — photographed, scanned and filmed for exactly the
kind of capture-pipeline research our quality/rectify gates need. License:
CC-BY-SA 2.5, faces via Generated Photos. Nothing here is committed; data
lands in e2e/fixtures/midv/data/ (gitignored) and evals point at it.

The parts are huge (photo.tar alone is 4 GB), so by default this STREAMS the
tar over FTP and stops after the first MIDV_FETCH_LIMIT images (env — Doppler
manages it, `doppler run -- …`; default 40) — a few dozen MB on the wire, no
archive on disk. Note the slice is the front of the archive, so it spans few
document templates; raise the limit (or pass --limit 0 for the md5-verified
full download) when diversity matters.

  .venv/bin/python e2e/fixtures/midv/fetch_midv.py                 # photo, ~40 images
  .venv/bin/python e2e/fixtures/midv/fetch_midv.py --limit 0       # full 4 GB part

Then: .venv/bin/python services/face/eval/run_midv_eval.py
"""

import argparse
import hashlib
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

MIDV_ROOT = Path(__file__).resolve().parent
DATA_DIR = MIDV_ROOT / "data"
BASE_URL = "ftp://smartengines.com/midv-2020/dataset"
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".tif")

# md5s pinned from ftp://smartengines.com/midv-2020/md5.txt (2021-06 release)
PARTS = {
    "photo": ("e716b2044a0af872cb21c9dc2f51d752", "4.0 GB"),
    "scan_upright": ("f6e0aeb6981a89aa2dfc717575fcea28", "1.1 GB"),
    "templates": ("5bf6bd22df4808d4c8df9500e01f4f0a", "0.9 GB"),
}


def _default_limit() -> int:
    return int(os.environ.get("MIDV_FETCH_LIMIT", "40"))


def stream_slice(url: str, dest: Path, limit: int) -> int:
    """Stream the tar and extract the first `limit` images, then hang up."""
    extracted = 0
    with urllib.request.urlopen(url) as resp, tarfile.open(fileobj=resp, mode="r|") as tar:
        for member in tar:
            if not member.isfile() or not member.name.lower().endswith(IMAGE_SUFFIXES):
                continue
            tar.extract(member, dest, filter="data")
            extracted += 1
            sys.stderr.write(f"\r{extracted}/{limit} images")
            if extracted >= limit:
                break
    sys.stderr.write("\n")
    return extracted


def fetch_full(url: str, dest: Path, expected_md5: str) -> bool:
    tar_path = DATA_DIR / "download.tar"
    with urllib.request.urlopen(url) as resp, tar_path.open("wb") as out:
        done = 0
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            sys.stderr.write(f"\r{done / (1 << 30):.2f} GB")
    sys.stderr.write("\nverifying md5 …\n")
    digest = hashlib.md5()
    with tar_path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != expected_md5:
        print(f"md5 mismatch for {tar_path} — delete it and re-run", file=sys.stderr)
        return False
    with tarfile.open(tar_path) as tar:
        tar.extractall(dest, filter="data")
    tar_path.unlink()
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=sorted(PARTS), default="photo")
    parser.add_argument("--limit", type=int, default=_default_limit(),
                        help="images to stream-extract (0 = full md5-verified download)")
    args = parser.parse_args()
    expected_md5, size = PARTS[args.part]

    dest = DATA_DIR / args.part
    dest.mkdir(parents=True, exist_ok=True)
    url = f"{BASE_URL}/{args.part}.tar"

    if args.limit:
        print(f"streaming first {args.limit} images of {args.part}.tar ({size} total, only the slice is transferred)")
        extracted = stream_slice(url, dest, args.limit)
        print(f"done: {extracted} images under {dest}")
        return 0 if extracted else 1

    print(f"downloading {url} ({size}) — one-time, be patient")
    if not fetch_full(url, dest, expected_md5):
        return 1
    print(f"done: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
