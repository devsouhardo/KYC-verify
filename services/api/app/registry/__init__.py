"""Data-driven document registry (spec: G11.1).

Each `*.json` file in this directory is one document type: fields, MRZ
format, per-country metadata, extraction and classification hints. Loaded
and schema-validated once at import — a malformed entry fails loud at
startup instead of surfacing as a confusing KeyError deep in the pipeline
later.

Coverage ships country by country behind `enabled` (spec: G11.2). An entry
lands disabled with its fixtures, prompt and parser, gets evaluated against
the eval bar, and only then flips to `enabled: true` — at which point
customers may name it in a level. Disabled entries stay visible to the
classifier and the eval harness, which is what makes the pre-flip eval run
possible in the first place.

Wired into the classifier (`app.classify.DOC_TYPES`/`DOC_COUNTRY`), the
extraction ladder (`app.extraction.DOC_MARKERS`), and level create/patch
(`unknown_ids()` in `routers/v1.py`, 400 on an unrecognized document id).
"""

import json
from pathlib import Path

_DIR = Path(__file__).parent
_VALID_TYPES = {"string", "date"}
_VALID_CLASSES = {"national_id", "passport", "drivers_license", "utility_bill", "refugee_card", "tribal_certificate"}
# Classes that are not a government identity document (G11.3). They prove an
# address or a status, not an identity a face can be bound to, so a session
# verified on one earns a doc-only credential at most (app.vc.trust_level).
NON_GOVERNMENT_CLASSES = frozenset({"utility_bill", "refugee_card", "tribal_certificate"})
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
    if "enabled" in entry and not isinstance(entry["enabled"], bool):
        raise RegistryError(f"{path.name}: 'enabled' must be a bool, got {entry['enabled']!r}")
    countries = entry.get("countries")
    if countries is not None:
        if not isinstance(countries, list) or not countries:
            raise RegistryError(f"{path.name}: 'countries' must be a non-empty list when present")
        bad = [c for c in countries if not isinstance(c, str) or len(c) != 2 or not c.isupper()]
        if bad:
            raise RegistryError(f"{path.name}: 'countries' must be ISO-3166 alpha-2 upper-case codes, got {bad}")
    hints = entry.get("classify_hints") or {}
    # `accent` is the hue the offline classifier keys on; `accent2` (G11.6) is
    # an optional second ink colour that lets two documents share a primary.
    for key in ("accent", "accent2"):
        accent = hints.get(key)
        if accent is None:
            continue
        if (not isinstance(accent, list) or len(accent) != 3
                or any(not isinstance(c, int) or not 0 <= c <= 255 for c in accent)):
            raise RegistryError(f"{path.name}: 'classify_hints.{key}' must be three ints 0-255, got {accent!r}")
        if max(accent) - min(accent) < 25:
            raise RegistryError(
                f"{path.name}: 'classify_hints.{key}' {accent!r} is too grey to identify a document "
                "— the classifier keys on its hue"
            )
    if hints.get("accent2") is not None and hints.get("accent") is None:
        raise RegistryError(f"{path.name}: 'classify_hints.accent2' needs an 'accent' to be second to")
    issuers = entry.get("issuers")
    if issuers is not None and (not isinstance(issuers, list) or not issuers
                                or any(not isinstance(i, str) or not i.strip() for i in issuers)):
        raise RegistryError(f"{path.name}: 'issuers' must be a non-empty list of names when present")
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
    """Every entry, enabled or not — the classifier and the eval harness need
    to see a document before its coverage flag is flipped."""
    return sorted(REGISTRY)


def enabled_ids() -> list[str]:
    """The customer-facing catalogue: what a level may name today."""
    return sorted(d for d, e in REGISTRY.items() if e.get("enabled", True))


def describe(doc_id: str) -> dict | None:
    """What a client needs to present a document without its own catalogue
    (G11.5/#251): the registry name, country, class and sides. `name` is the
    document's real-world name ("Philippine National ID (PhilSys)"), so it is
    fit for an applicant as well as an operator — no separate label field."""
    entry = REGISTRY.get(doc_id)
    if entry is None:
        return None
    return {k: entry[k] for k in ("id", "name", "country", "class", "sides")}


def catalogue() -> list[dict]:
    """Every enabled document, described — the dashboard's level editor."""
    return [describe(d) for d in enabled_ids()]


def countries(doc_id: str) -> list[str]:
    """Countries this entry covers. A per-country document answers with its own
    country; a generic one (passport — one ICAO TD3 parser for every issuer)
    answers with its `countries` allowlist, which is where wave-by-wave country
    coverage is switched on."""
    entry = REGISTRY.get(doc_id)
    if entry is None:
        return []
    listed = entry.get("countries")
    return sorted(listed) if listed else [entry["country"]]


def required_fields(doc_id: str) -> list[str]:
    """The fields an extraction must carry to clear the ladder's gate: those the
    entry marks `required`. A utility bill has no date of birth, so the gate
    cannot be one list for every document (G11.3)."""
    entry = REGISTRY.get(doc_id)
    if entry is None:
        return ["full_name", "date_of_birth", "id_number"]
    return [f["name"] for f in entry["fields"] if "required" in f.get("validators", [])]


def issuers(doc_id: str) -> list[str]:
    """The fuzzy allowlist of issuing bodies for a document that has one (a
    bill's utilities, a tribal certificate's authorities); empty otherwise."""
    entry = REGISTRY.get(doc_id)
    return list(entry.get("issuers") or []) if entry else []


def is_government(doc_id: str | None) -> bool:
    """False only for a known entry in a non-government class. An unknown or
    unset document keeps the pre-wave-2 behaviour, which is no cap."""
    entry = REGISTRY.get(doc_id or "")
    return entry is None or entry["class"] not in NON_GOVERNMENT_CLASSES


def unknown_ids(doc_ids: list[str]) -> list[str]:
    """Doc ids a level may not name — absent from the registry, or present but
    not yet enabled. A document whose coverage flag is off does not exist as far
    as a customer is concerned, so both cases get the same 400 at level
    create/patch rather than leaking the roadmap through a distinct error."""
    live = set(enabled_ids())
    return [d for d in doc_ids if d not in live]
