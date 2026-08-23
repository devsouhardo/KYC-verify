#!/usr/bin/env python3
"""Validate the synthetic tamper fixture manifest (ground truth for G2 evals)."""

import argparse
import json
import sys
from pathlib import Path

TAMPER_CLASSES = ("splice", "clone_stamp", "recompression", "screenshot",
                  "photo_splice", "photo_clone_stamp")
REQUIRED_FIELDS = ("file", "tampered", "tamper_types", "regions", "tamper_class", "provenance")
MIN_PER_CLASS = 10


def validate(manifest_path):
    root = manifest_path.parent
    root_resolved = root.resolve()
    errors = []
    counts = {name: {"tampered": 0, "genuine": 0} for name in TAMPER_CLASSES}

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

    for index, entry in enumerate(entries):
        prefix = f"entry {index}"
        if not isinstance(entry, dict):
            errors.append(f"{prefix} must be a JSON object")
            continue

        missing = [field for field in REQUIRED_FIELDS if field not in entry]
        if missing:
            errors.append(f"{prefix} missing required field(s): {', '.join(missing)}")

        if entry.get("provenance") != "synthetic":
            errors.append(
                f"{prefix} has invalid provenance {entry.get('provenance')!r}; "
                "every fixture must be synthetic"
            )

        file_value = entry.get("file")
        if not isinstance(file_value, str) or not file_value or Path(file_value).is_absolute():
            errors.append(f"{prefix} file must be a non-empty relative path")
        else:
            referenced = (root / file_value).resolve()
            try:
                referenced.relative_to(root_resolved)
            except ValueError:
                errors.append(f"{prefix} file escapes the tamper fixture directory: {file_value}")
            else:
                if not referenced.is_file():
                    errors.append(f"{prefix} referenced file does not exist: {file_value}")

        tampered = entry.get("tampered")
        if not isinstance(tampered, bool):
            errors.append(f"{prefix} tampered must be a boolean")

        tamper_class = entry.get("tamper_class")
        if tamper_class not in TAMPER_CLASSES:
            errors.append(f"{prefix} has unsupported tamper_class: {tamper_class!r}")
        elif isinstance(tampered, bool):
            counts[tamper_class]["tampered" if tampered else "genuine"] += 1

        types = entry.get("tamper_types")
        regions = entry.get("regions")
        if not isinstance(types, list) or not isinstance(regions, list):
            errors.append(f"{prefix} tamper_types and regions must be lists")
            continue
        if tampered and (not types or not regions):
            errors.append(f"{prefix} is tampered but has no tamper_types/regions")
        if tampered is False and (types or regions):
            errors.append(f"{prefix} is genuine but declares tamper_types/regions")
        for region in regions:
            if (not isinstance(region, list) or len(region) != 4
                    or not all(isinstance(value, int) and value >= 0 for value in region)):
                errors.append(f"{prefix} region must be [x, y, w, h] of non-negative ints: {region!r}")

    for name in TAMPER_CLASSES:
        for label in ("tampered", "genuine"):
            if counts[name][label] < MIN_PER_CLASS:
                errors.append(
                    f"class {name} has {counts[name][label]} {label} image(s); "
                    f"at least {MIN_PER_CLASS} are required"
                )

    return errors, counts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate e2e synthetic tamper fixtures")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parent / "manifest.json",
        help="path to manifest.json (default: e2e/fixtures/tamper/manifest.json)",
    )
    args = parser.parse_args(argv)
    errors, counts = validate(args.manifest.resolve())

    if errors:
        print("Tamper manifest validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    total = sum(sum(value.values()) for value in counts.values())
    summary = ", ".join(
        f"{name}={counts[name]['tampered']}T/{counts[name]['genuine']}G" for name in TAMPER_CLASSES
    )
    print(f"OK: validated {total} synthetic tamper fixtures ({summary}); "
          "all referenced files exist and provenance is synthetic")
    return 0


if __name__ == "__main__":
    sys.exit(main())
