#!/usr/bin/env python3
"""Doc-quality gate eval over MIDV-2020 (real photographs of mock IDs).

Mirrors the journey's actual path: rectify (the face service's document-quad
detect + warp) and grade the rectified card, falling back to the raw frame
when no quad is found — exactly what /doc-quality does via _doc_image. The
synthetic fixture tiers prove the gate's ordering; this proves its
calibration against genuinely photographed documents: a healthy gate should
PASS the large majority of MIDV photos (they are all usable captures), so a
low pass rate here means the rectifier or the doc_quality knobs are rejecting
real-world uploads.

Needs the dataset fetched first (e2e/fixtures/midv/fetch_midv.py) and the
vision deps (cv2/numpy/Pillow — the face venv or the face image).

The dataset is huge, so only a small sample is graded: MIDV_EVAL_LIMIT (env
— Doppler manages it, `doppler run -- …`; default 10) or --limit sets how
many; 0 means everything.

  .venv/bin/python services/face/eval/run_midv_eval.py
  .venv/bin/python services/face/eval/run_midv_eval.py --limit 300
"""

import argparse
import os
import random
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "services" / "face"))

from app.doc_quality import score_doc_quality  # noqa: E402
from app.main import _detect_document_quad, _warp  # noqa: E402

DEFAULT_DIR = REPO_ROOT / "e2e" / "fixtures" / "midv" / "data" / "photo"


def _default_limit() -> int:
    return int(os.environ.get("MIDV_EVAL_LIMIT", "10"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--limit", type=int, default=_default_limit(), help="images to sample (0 = all)")
    parser.add_argument("--quality-min", type=float, default=0.55, help="journey gate (level thresholds.quality_min)")
    parser.add_argument("--seed", type=int, default=20260820)
    args = parser.parse_args()

    import numpy as np
    from PIL import Image

    files = sorted(p for ext in ("*.jpg", "*.jpeg", "*.png", "*.tif") for p in args.dir.rglob(ext))
    if not files:
        print(f"no images under {args.dir} — run e2e/fixtures/midv/fetch_midv.py first", file=sys.stderr)
        return 1
    if args.limit and len(files) > args.limit:
        files = random.Random(args.seed).sample(files, args.limit)

    scores, reasons, worst, rectified = [], Counter(), [], 0
    for path in files:
        image = np.asarray(Image.open(path).convert("RGB"))
        quad = _detect_document_quad(image)
        card = _warp(image, quad) if quad is not None else None
        if card is not None:
            rectified += 1
        out = score_doc_quality(card if card is not None else image, rectified=card is not None)
        scores.append(out["quality_score"])
        if out["quality_score"] < args.quality_min:
            reasons[out["reason"]] += 1
            worst.append((out["quality_score"], str(path.relative_to(args.dir)), out["reason"]))

    passed = sum(1 for s in scores if s >= args.quality_min)
    print(f"{len(scores)} images   rectified {rectified / len(scores):.1%}   "
          f"pass rate {passed / len(scores):.1%}   "
          f"mean {sum(scores) / len(scores):.3f}   min {min(scores):.3f}")
    if reasons:
        print("fail reasons:", dict(reasons.most_common()))
        print("worst 10:")
        for score, name, reason in sorted(worst)[:10]:
            print(f"  {score:.3f}  {reason:<6} {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
