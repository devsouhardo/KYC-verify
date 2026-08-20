#!/usr/bin/env python3
"""Offline eval over the golden set (real consented captures — see
e2e/fixtures/golden/README.md for the capture protocol and expected.json).

Per capture: doc-quality gate verdict vs the label, tamper false-positive
check (genuine documents must not trip the tamper score), and — only when
OCR_PROVIDER is a real provider — extracted fields diffed against expected.
Needs the vision deps (cv2/numpy/Pillow): the repo .venv has them.

  .venv/bin/python scripts/golden-eval.py
  .venv/bin/python scripts/golden-eval.py --dir /path/to/captures --quality-min 0.55

ponytail: no face match yet — the InsightFace models live in the face image,
not the venv. Point a --face-url at a running face container when selfie
match becomes the thing being calibrated.
"""

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "services" / "face"))

DEFAULT_DIR = REPO_ROOT / "e2e" / "fixtures" / "golden" / "local"
# services/face/tests/test_tamper.py FLAG_THRESHOLD; genuine captures above it
# are false positives. Reported, not failed — the tamper suite itself carries
# a pinned FP allowlist for photographed genuines, so the golden number is a
# calibration input, not a gate.
TAMPER_FLAG = 0.5


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--quality-min", type=float, default=0.55)
    args = parser.parse_args()

    expected_path = args.dir / "expected.json"
    if not expected_path.is_file():
        print(f"no {expected_path} — follow e2e/fixtures/golden/README.md first", file=sys.stderr)
        return 1
    entries = json.loads(expected_path.read_text())

    import numpy as np
    from PIL import Image

    from app.doc_quality import score_doc_quality
    from app.main import _detect_document_quad, _warp
    from app.tamper import score_tamper

    ocr_provider = os.getenv("OCR_PROVIDER", "stub")
    extract = None
    if ocr_provider != "stub":
        sys.path.insert(0, str(REPO_ROOT / "services" / "api"))
        from app.extraction import extractor  # real provider via ADC
        extract = extractor().extract

    failures = 0
    tamper_fps = []
    for entry in entries:
        path = args.dir / entry["file"]
        raw = path.read_bytes()
        # mirror the journey: rectify when the detector finds the card,
        # grade the raw frame (ring proxy and all) when it doesn't
        image = np.asarray(Image.open(path).convert("RGB"))
        quad = _detect_document_quad(image)
        card = _warp(image, quad) if quad is not None else None
        quality = score_doc_quality(card if card is not None else image, rectified=card is not None)
        should_pass = entry.get("should_pass_quality", True)
        passed = quality["quality_score"] >= args.quality_min
        quality_ok = passed == should_pass

        # Forgery-region signals only: the metadata signals (exif_software,
        # missing_camera_metadata) fire legitimately on platform-stripped
        # uploads and are weighed as policy, not forgery.
        tamper = score_tamper(raw, expect_camera=True)
        tamper_score = max(tamper.get("copy_move", 0.0), tamper.get("splicing", 0.0))
        flagged = tamper_score >= TAMPER_FLAG

        field_notes = ""
        if extract and entry.get("fields"):
            result = extract(entry["doc_type"], [raw])
            diffs = [f"{name}: {result['fields'].get(name, {}).get('value')!r} != {want!r}"
                     for name, want in entry["fields"].items()
                     if result["fields"].get(name, {}).get("value") != want]
            field_notes = "; ".join(diffs) if diffs else "fields ok"
            if diffs:
                failures += 1

        failures += 0 if quality_ok else 1
        tamper_fps.append(entry["file"]) if flagged else None
        reason = f" ({quality['reason']})" if not passed else ""
        print(f"{'PASS' if quality_ok else 'FAIL'}  {entry['file']:<40} "
              f"quality {quality['quality_score']:.3f}{reason} "
              f"{'as expected' if quality_ok else 'UNEXPECTED'}  "
              f"tamper {tamper_score:.2f}{' (would flag)' if flagged else ''}"
              f"{'  ' + field_notes if field_notes else ''}")

    if extract is None:
        print(f"\nextraction diff skipped (OCR_PROVIDER={ocr_provider}) — the stub returns canned values")
    if tamper_fps:
        print(f"tamper would flag {len(tamper_fps)}/{len(entries)} genuine capture(s) — calibration input for G2")
    print(f"{len(entries)} captures, {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
