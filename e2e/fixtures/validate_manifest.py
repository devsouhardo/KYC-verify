#!/usr/bin/env python3
"""Validate the synthetic document fixture manifest."""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _supported_doc_types():
    """The document registry is the catalogue — including entries whose coverage
    flag is still off, since a document needs its fixtures before it can be
    evaluated and enabled (spec: G11.2)."""
    api_dir = str(REPO_ROOT / "services" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    from app import registry

    return tuple(registry.all_ids())


SUPPORTED_DOC_TYPES = _supported_doc_types()
QUALITY_TIERS = ("clean", "blur", "glare", "crop")
REQUIRED_FIELDS = ("file", "doc_type", "side", "quality_tier", "provenance")


def validate(manifest_path):
    docs_root = manifest_path.parent
    errors = []
    counts = {doc_type: 0 for doc_type in SUPPORTED_DOC_TYPES}
    quality_tiers = {doc_type: set() for doc_type in SUPPORTED_DOC_TYPES}

    try:
        with manifest_path.open(encoding="utf-8") as manifest_file:
            entries = json.load(manifest_file)
    except FileNotFoundError:
        return [f"manifest file does not exist: {manifest_path}"], counts
    except json.JSONDecodeError as exc:
        return [f"manifest is not valid JSON: {exc}"], counts
    except OSError as exc:
        return [f"could not read manifest {manifest_path}: {exc}"], counts

    if not isinstance(entries, list):
        return ["manifest root must be a JSON array"], counts

    docs_root_resolved = docs_root.resolve()
    for index, entry in enumerate(entries):
        prefix = f"entry {index}"
        if not isinstance(entry, dict):
            errors.append(f"{prefix} must be a JSON object")
            continue

        missing_fields = [field for field in REQUIRED_FIELDS if field not in entry]
        if missing_fields:
            errors.append(f"{prefix} missing required field(s): {', '.join(missing_fields)}")

        provenance = entry.get("provenance")
        if provenance != "synthetic":
            errors.append(
                f"{prefix} has invalid provenance {provenance!r}; every fixture must be synthetic"
            )

        file_value = entry.get("file")
        if not isinstance(file_value, str) or not file_value:
            errors.append(f"{prefix} file must be a non-empty relative path")
        else:
            file_path = Path(file_value)
            if file_path.is_absolute():
                errors.append(f"{prefix} file must be relative: {file_value}")
            else:
                referenced_path = (docs_root / file_path).resolve()
                try:
                    referenced_path.relative_to(docs_root_resolved)
                except ValueError:
                    errors.append(f"{prefix} file escapes the docs fixture directory: {file_value}")
                else:
                    if not referenced_path.is_file():
                        errors.append(f"{prefix} referenced file does not exist: {file_value}")

        doc_type = entry.get("doc_type")
        if doc_type not in SUPPORTED_DOC_TYPES:
            errors.append(f"{prefix} has unsupported doc_type: {doc_type!r}")
        else:
            counts[doc_type] += 1

        quality_tier = entry.get("quality_tier")
        if quality_tier not in QUALITY_TIERS:
            errors.append(f"{prefix} has unsupported quality_tier: {quality_tier!r}")
        elif doc_type in SUPPORTED_DOC_TYPES:
            quality_tiers[doc_type].add(quality_tier)

    for doc_type in SUPPORTED_DOC_TYPES:
        if counts[doc_type] < 15:
            errors.append(
                f"doc_type {doc_type} has {counts[doc_type]} image(s); at least 15 are required"
            )
        if len(quality_tiers[doc_type]) < 3:
            tiers = ", ".join(sorted(quality_tiers[doc_type])) or "none"
            errors.append(
                f"doc_type {doc_type} spans {len(quality_tiers[doc_type])} quality tier(s) ({tiers}); at least 3 are required"
            )

    return errors, counts


def main():
    parser = argparse.ArgumentParser(description="Validate e2e synthetic document fixtures")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parent / "docs" / "manifest.json",
        help="path to manifest.json (default: e2e/fixtures/docs/manifest.json)",
    )
    args = parser.parse_args()
    errors, counts = validate(args.manifest.resolve())

    if errors:
        print("Manifest validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    total = sum(counts.values())
    count_summary = ", ".join(f"{doc_type}={counts[doc_type]}" for doc_type in SUPPORTED_DOC_TYPES)
    print(f"OK: validated {total} synthetic images ({count_summary}); all referenced files exist and provenance is synthetic")
    return 0


if __name__ == "__main__":
    sys.exit(main())
