#!/usr/bin/env python3
"""Run an offline document-classification evaluation.

The evaluator deliberately knows nothing about a model.  A real classifier
can be passed to :func:`run_evaluation` later as a callable accepting an image
path and returning a document-type string.
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_MANIFEST = "e2e/fixtures/docs/manifest.json"
DEFAULT_FIXTURES_DIR = "e2e/fixtures/docs"


def dummy_classify(image_path):
    """Return a deterministic, dependency-free dummy document prediction.

    The checksum makes predictions depend on the input filename while keeping
    the classifier intentionally simple and imperfect.  It is useful for
    proving the evaluation harness end to end before a model is available.
    """

    classes = tuple(_registry().all_ids())
    checksum = sum((index + 1) * ord(character)
                   for index, character in enumerate(Path(image_path).name))
    return classes[checksum % len(classes)]


def _registry():
    """The document registry, imported by path off the API service."""

    import sys

    api_dir = str(REPO_ROOT / "services" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    from app import registry

    return registry


def real_classify(image_path):
    """Classify with the shipping `app.classify` implementation (G1.2).

    Imported lazily and by path so the face service's eval harness does not
    take a build-time dependency on the API service.
    """

    import sys

    api_dir = str(REPO_ROOT / "services" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    from app.classify import classify

    return classify(Path(image_path).read_bytes())


def extended_classify(extra_registry_dir):
    """The offline classifier over the shipped registry PLUS the entries in
    `extra_registry_dir` (G11.6: a wave's experiment twins), without touching
    what production classifies against."""
    reg = _registry()
    from app.classify import OfflineClassifier

    entries = {**reg.REGISTRY, **reg.load(extra_registry_dir)}
    offline = OfflineClassifier(entries)
    return lambda image_path: offline.classify(Path(image_path).read_bytes())


def _repo_path(path_value, repo_root=REPO_ROOT):
    """Resolve a CLI path relative to the repository root when needed."""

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
        if not isinstance(entry.get("doc_type"), str) or not entry["doc_type"]:
            raise ValueError("manifest entry %d must contain a non-empty 'doc_type'" % index)
    return entries


def _image_path(fixtures_dir, file_value):
    """Resolve an entry's file under the fixture directory.

    The fallback to the basename accommodates manifests that include a
    ``docs/`` prefix while the caller already supplied ``e2e/fixtures/docs``.
    """

    file_path = Path(file_value)
    if file_path.is_absolute():
        return file_path

    candidate = fixtures_dir / file_path
    if candidate.exists() or not (fixtures_dir / file_path.name).exists():
        return candidate
    return fixtures_dir / file_path.name


def run_evaluation(entries, fixtures_dir, classify):
    """Classify every manifest entry and return ``(results, correct_count)``.

    ``classify`` is the swap point for a real implementation: it receives a
    :class:`~pathlib.Path` and returns the predicted document type.
    """

    results = []
    correct_count = 0
    for entry in entries:
        image_path = _image_path(fixtures_dir, entry["file"])
        prediction = classify(image_path)
        if isinstance(prediction, dict):
            predicted = prediction.get("doc_type")
            predicted_side = prediction.get("side")
        else:
            predicted, predicted_side = prediction, None
        if not isinstance(predicted, str) or not predicted:
            raise ValueError("classifier must return a non-empty document-type string")
        actual = entry["doc_type"]
        correct = predicted == actual
        correct_count += int(correct)
        results.append({
            "file": entry["file"],
            "true": actual,
            "predicted": predicted,
            "correct": correct,
            "true_side": entry.get("side"),
            "predicted_side": predicted_side,
            "tier": entry.get("quality_tier"),
        })
    return results, correct_count


def _print_report(results, correct_count, min_accuracy=None):
    """Print accuracy and a deterministic text confusion matrix.

    Returns the process exit code: non-zero when ``min_accuracy`` is given and
    either accuracy falls under it. That is the G11 eval gate — a document type
    does not get its registry `enabled` flag flipped until the run passes."""

    total = len(results)
    accuracy = (correct_count / total * 100) if total else 0.0
    labels = sorted({result["true"] for result in results} |
                    {result["predicted"] for result in results})
    matrix = defaultdict(Counter)
    for result in results:
        matrix[result["true"]][result["predicted"]] += 1

    sided = [r for r in results
             if r.get("true_side") and r.get("predicted_side")]
    side_correct = sum(r["predicted_side"] == r["true_side"] for r in sided)

    print("Evaluated %d samples" % total)
    print("Doc-type accuracy: %.2f%% (%d/%d)" % (accuracy, correct_count, total))
    if sided:
        print("Side accuracy: %.2f%% (%d/%d)"
              % (side_correct / len(sided) * 100, side_correct, len(sided)))
    else:
        print("Side accuracy: n/a (classifier predicts no side)")
    print()
    print("Confusion matrix (rows=true doc_type, cols=predicted doc_type):")
    if not labels:
        print("(no entries)")
        return _gate(accuracy, side_correct, sided, min_accuracy)

    row_label = "true\\predicted"
    widths = [len(row_label)] + [len(label) for label in labels]
    widths[0] = max(widths[0], max(len(label) for label in labels))
    header = "  ".join([row_label.ljust(widths[0])] +
                       [label.rjust(widths[index + 1])
                        for index, label in enumerate(labels)])
    print(header)
    for true_label in labels:
        row = [true_label.ljust(widths[0])]
        row.extend(str(matrix[true_label][predicted_label]).rjust(widths[index + 1])
                   for index, predicted_label in enumerate(labels))
        print("  ".join(row))

    per_doc = defaultdict(lambda: [0, 0])
    for result in results:
        bucket = per_doc[result["true"]]
        bucket[0] += int(result["correct"])
        bucket[1] += 1
    tiers = defaultdict(lambda: [0, 0])
    for result in results:
        if result.get("tier"):
            tiers[result["tier"]][0] += int(result["correct"])
            tiers[result["tier"]][1] += 1
    if tiers:
        print()
        print("Per-quality-tier accuracy:")
        for tier in sorted(tiers):
            hit, seen = tiers[tier]
            print("  %-8s %6.2f%% (%d/%d)" % (tier, hit / seen * 100, hit, seen))
    print()
    print("Per-document accuracy:")
    for label in sorted(per_doc):
        hit, seen = per_doc[label]
        print("  %-16s %6.2f%% (%d/%d)" % (label, hit / seen * 100, hit, seen))

    return _gate(accuracy, side_correct, sided, min_accuracy)


def _gate(accuracy, side_correct, sided, min_accuracy):
    """Compare the run against the bar and print the verdict."""

    if min_accuracy is None:
        return 0
    bar = min_accuracy * 100
    side_accuracy = (side_correct / len(sided) * 100) if sided else 100.0
    print()
    if accuracy < bar or side_accuracy < bar:
        print("Eval gate: FAIL (bar %.0f%%) — doc-type %.2f%%, side %.2f%%"
              % (bar, accuracy, side_accuracy))
        return 1
    print("Eval gate: PASS (bar %.0f%%)" % bar)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        default=DEFAULT_MANIFEST,
        help="manifest JSON path (relative to repo root by default)",
    )
    parser.add_argument(
        "--fixtures-dir",
        default=DEFAULT_FIXTURES_DIR,
        help="directory containing fixture images (relative to repo root by default)",
    )
    parser.add_argument(
        "--dummy",
        action="store_true",
        help="use the built-in deterministic dummy classifier",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        help="fail (exit 1) below this doc-type and side accuracy, e.g. 0.95",
    )
    parser.add_argument(
        "--classifier",
        choices=("dummy", "real"),
        help="dummy = built-in stub; real = services/api app.classify (G1.2)",
    )
    parser.add_argument(
        "--registry-extra",
        help="directory of extra registry entries to classify against, on top of the shipped ones (G11.6 experiments)",
    )
    args = parser.parse_args(argv)

    if args.classifier == "real" and args.registry_extra:
        classify = extended_classify(_repo_path(args.registry_extra))
    elif args.classifier == "real":
        classify = real_classify
    elif args.dummy or args.classifier == "dummy":
        classify = dummy_classify
    else:
        parser.error("a classifier is not configured; pass --dummy or --classifier=real")

    manifest_path = _repo_path(args.manifest)
    fixtures_dir = _repo_path(args.fixtures_dir)
    with manifest_path.open(encoding="utf-8") as manifest_file:
        entries = _manifest_entries(json.load(manifest_file))

    if args.min_accuracy is not None and not 0.0 < args.min_accuracy <= 1.0:
        parser.error("--min-accuracy must be a fraction in (0, 1]")

    results, correct_count = run_evaluation(entries, fixtures_dir, classify)
    return _print_report(results, correct_count, args.min_accuracy)


if __name__ == "__main__":
    raise SystemExit(main())
