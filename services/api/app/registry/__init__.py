"""Data-driven document registry (spec: G11.1).

Each `*.json` file in this directory is one document type: fields, MRZ
format, per-country metadata, extraction hints. Loaded and schema-validated
once at import — a malformed entry fails loud at startup instead of
surfacing as a confusing KeyError deep in the pipeline later.

Not yet wired into the classifier / extraction ladder / level create — see
the G11.1 PR for the proposed follow-up interface change (out of this
issue's Boundaries, `routers/v1.py` and `classify.py` are shared/other-lane
paths).
"""

import json
from pathlib import Path

_DIR = Path(__file__).parent
_VALID_TYPES = {"string", "date"}
_VALID_CLASSES = {"national_id", "passport", "drivers_license"}
_VALID_SIDES = {"front", "back"}
_VALID_MRZ_FORMATS = {"td1", "td3"}
_REQUIRED_KEYS = ("id", "name", "country", "class", "sides", "fields")


class RegistryError(ValueError):
    """A registry entry failed schema validation."""


def _validate(path: Path, entry: dict) -> None:
    for key in _REQUIRED_KEYS:
        if key not in entry:
            raise RegistryError(f"{path.name}: missing required field {key!r}")
    if not isinstance(entry["id"], str) or not entry["id"]:
        raise RegistryError(f"{path.name}: 'id' must be a non-empty string")
    if entry["class"] not in _VALID_CLASSES:
        raise RegistryError(f"{path.name}: 'class' must be one of {sorted(_VALID_CLASSES)}, got {entry['class']!r}")
    if not entry["sides"] or any(s not in _VALID_SIDES for s in entry["sides"]):
        raise RegistryError(f"{path.name}: 'sides' must be a non-empty list from {sorted(_VALID_SIDES)}")
    if not isinstance(entry["fields"], list) or not entry["fields"]:
        raise RegistryError(f"{path.name}: 'fields' must be a non-empty list")
    for field in entry["fields"]:
        if not isinstance(field, dict) or "name" not in field or "type" not in field:
            raise RegistryError(f"{path.name}: each entry in 'fields' needs 'name' and 'type'")
        if field["type"] not in _VALID_TYPES:
            raise RegistryError(f"{path.name}: field {field.get('name')!r} has unknown type {field['type']!r}")
    mrz_format = entry.get("mrz_format")
    if mrz_format is not None and mrz_format not in _VALID_MRZ_FORMATS:
        raise RegistryError(
            f"{path.name}: 'mrz_format' must be one of {sorted(_VALID_MRZ_FORMATS)} or omitted, got {mrz_format!r}"
        )


def load(directory: Path | str = _DIR) -> dict[str, dict]:
    """Parse and validate every `*.json` entry in `directory`.

    Raises RegistryError on the first malformed file — startup should fail
    loud rather than serve a partial catalog."""
    directory = Path(directory)
    entries: dict[str, dict] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            entry = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            raise RegistryError(f"{path.name}: invalid JSON ({e})") from e
        _validate(path, entry)
        if entry["id"] != path.stem:
            raise RegistryError(f"{path.name}: 'id' {entry['id']!r} must match filename stem {path.stem!r}")
        if entry["id"] in entries:
            raise RegistryError(f"{path.name}: duplicate id {entry['id']!r}")
        entries[entry["id"]] = entry
    return entries


REGISTRY = load()


def get(doc_id: str) -> dict | None:
    return REGISTRY.get(doc_id)


def all_ids() -> list[str]:
    return sorted(REGISTRY)


def unknown_ids(doc_ids: list[str]) -> list[str]:
    """Doc ids not present in the registry — for a future caller that needs
    to 400 on an unrecognized document type at level create/patch time."""
    return [d for d in doc_ids if d not in REGISTRY]
