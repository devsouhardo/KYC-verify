#!/usr/bin/env python3
"""Run an offline tamper-detection evaluation over a threshold sweep.

The evaluator knows nothing about a detector.  A real one can be passed to
:func:`run_evaluation` later as a callable accepting an image path and
returning a tamper score in ``[0, 1]``.
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MANIFEST = "e2e/fixtures/tamper/manifest.json"
DEFAULT_FIXTURES_DIR = "e2e/fixtures/tamper"
DEFAULT_THRESHOLDS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def dummy_detect(image_path):
    """Return a deterministic, dependency-free dummy tamper score in [0, 1].

    Derived from the filename only, so the harness can be proven end to end
    (and its numbers reproduced) before any detector exists.
    """

    checksum = sum((index + 1) * ord(character)
                   for index, character in enumerate(Path(image_path).name))
    return (checksum % 1000) / 1000.0


_FUSED_MODULES = {}


def _cross_service_module(name, path):
    """Load a module by file path, not import: services/face and services/api
    each have their own app.tamper, so a plain `import app.tamper` would be
    ambiguous (same pattern services/api/tests/test_journey_quality.py uses
    for the reverse direction)."""
    if name not in _FUSED_MODULES:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod  # tamper.py's @dataclass needs self in sys.modules to resolve
        spec.loader.exec_module(mod)
        _FUSED_MODULES[name] = mod
    return _FUSED_MODULES[name]


def fused_detect(image_path):
    """The real G2.4 detector: services/face's six per-signal scores
    (app.tamper.score_tamper), fused by services/api's weighted-max combine
    (app.tamper.fuse) -- the exact pipeline /j/extract runs."""
    face_tamper = _cross_service_module("face_tamper_signals", REPO_ROOT / "services" / "face" / "app" / "tamper.py")
    api_tamper = _cross_service_module("api_tamper_fusion", REPO_ROOT / "services" / "api" / "app" / "tamper.py")
    return api_tamper.fuse(face_tamper.score_tamper(Path(image_path).read_bytes()))


def _repo_path(path_value, repo_root=REPO_ROOT):
    path = Path(path_value)
    return path if path.is_absolute() else repo_root / path


def _manifest_entries(manifest):
    """Extract and validate entries from either a list or ``{"entries": []}``."""

    entries = manifest.get("entries") if isinstance(manifest, dict) else manifest
    if not isinstance(entries, list):
        raise ValueError("manifest must be a JSON list or an object with an 'entries' list")

    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError("manifest entry %d must be an object" % index)
        if not isinstance(entry.get("file"), str) or not entry["file"]:
            raise ValueError("manifest entry %d must contain a non-empty 'file'" % index)
        if not isinstance(entry.get("tampered"), bool):
            raise ValueError("manifest entry %d must contain a boolean 'tampered'" % index)
    return entries


def run_evaluation(entries, fixtures_dir, detect):
    """Score every manifest entry; return ``[(tampered, score, tamper_class), ...]``.

    ``detect`` is the swap point for a real implementation: it receives a
    :class:`~pathlib.Path` and returns a float tamper score in ``[0, 1]``.
    """

    scored = []
    for entry in entries:
        score = detect(fixtures_dir / entry["file"])
        if not isinstance(score, (int, float)) or not 0.0 <= score <= 1.0:
            raise ValueError("detector must return a tamper score in [0, 1]")
        scored.append((entry["tampered"], float(score), entry.get("tamper_class", "-")))
    return scored


def sweep(scored, thresholds):
    """Return one ``(threshold, tp, fp, fn, precision, recall, f1)`` row per threshold."""

    rows = []
    for threshold in thresholds:
        true_positive = sum(1 for tampered, score, _ in scored if tampered and score >= threshold)
        false_positive = sum(1 for tampered, score, _ in scored
                             if not tampered and score >= threshold)
        false_negative = sum(1 for tampered, score, _ in scored if tampered and score < threshold)
        precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
        recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        rows.append((threshold, true_positive, false_positive, false_negative, precision, recall, f1))
    return rows


def _print_report(scored, rows):
    tampered_count = sum(1 for tampered, _, _ in scored if tampered)
    print("Evaluated %d samples (%d tampered, %d genuine)"
          % (len(scored), tampered_count, len(scored) - tampered_count))
    print()
    print("Precision/recall sweep:")
    print("threshold     TP     FP     FN  precision  recall      F1")
    for threshold, true_positive, false_positive, false_negative, precision, recall, f1 in rows:
        print("%9.2f  %5d  %5d  %5d  %9.3f  %6.3f  %6.3f"
              % (threshold, true_positive, false_positive, false_negative, precision, recall, f1))
    print()
    print("Per-class recall at 0.50:")
    classes = sorted({tamper_class for tampered, _, tamper_class in scored if tampered})
    for tamper_class in classes:
        subset = [score for tampered, score, name in scored
                  if tampered and name == tamper_class]
        detected = sum(1 for score in subset if score >= 0.5)
        print("  %-14s %d/%d" % (tamper_class, detected, len(subset)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST,
                        help="manifest JSON path (relative to repo root by default)")
    parser.add_argument("--fixtures-dir", default=DEFAULT_FIXTURES_DIR,
                        help="directory containing fixture images (relative to repo root by default)")
    parser.add_argument("--dummy", action="store_true",
                        help="use the built-in deterministic dummy detector")
    parser.add_argument("--fused", action="store_true",
                        help="use the real G2.4 fused detector (score_tamper + fuse)")
    args = parser.parse_args(argv)

    if not (args.dummy or args.fused):
        parser.error("a tamper detector is not configured; pass --dummy or --fused")

    manifest_path = _repo_path(args.manifest)
    with manifest_path.open(encoding="utf-8") as manifest_file:
        entries = _manifest_entries(json.load(manifest_file))

    detect = fused_detect if args.fused else dummy_detect
    scored = run_evaluation(entries, _repo_path(args.fixtures_dir), detect)
    _print_report(scored, sweep(scored, DEFAULT_THRESHOLDS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
