"""Extraction ladder (spec: three tiers, cheapest first, hard gates).

v1 of this file ships tier boundaries + the stub provider so the whole journey
runs end to end; the Document AI / Gemini providers land in phase 3 behind
OCR_PROVIDER=docai. The gate logic is real now so phase 3 only swaps providers.
"""

import difflib
from typing import Protocol

from app import registry
from app.config import settings

# Marker tokens per doc type drive the wrong-document fast-fail — sourced
# from each entry's extraction_hints in the registry (spec: G11.1).
DOC_MARKERS = {doc_id: registry.get(doc_id)["extraction_hints"]["markers"] for doc_id in registry.all_ids()}

# The default gate; a registry entry's own `required` validators override it
# per document (registry.required_fields), since a bill carries no birth date.
REQUIRED_FIELDS = ["full_name", "date_of_birth", "id_number"]

# Similarity an extracted issuer needs to a listed one: one wrong character in
# a five-letter name (0.8) passes, a different utility of the same length does not.
ISSUER_MATCH_MIN = 0.75

# Canned values for fields the classic stub never had: what a non-government
# document's extra fields look like in sandbox (G11.3).
_STUB_EXTRA = {
    "address": "12 Example Road, Example Town",
    "bill_date": "2026-08-01",
    "issued": "2024-03-15",
}


class WrongDocument(Exception):
    pass


class ExtractionFailed(Exception):
    pass


class Extractor(Protocol):
    def extract(self, doc_type: str, images: list[bytes]) -> dict: ...


class StubExtractor:
    """Deterministic local/sandbox extraction, keyed off nothing but doc_type.
    Sandbox fixture behaviors (API doc) are applied by the caller via the
    session reference; this just returns a clean canned result."""

    def extract(self, doc_type: str, images: list[bytes]) -> dict:
        fields = {
            "full_name": {"value": "Md. Example Name", "confidence": 0.98, "edited": False},
            "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": False},
            "id_number": {"value": "1990123456789", "confidence": 0.99, "edited": False},
            "expires": {"value": "2030-05-01", "confidence": 0.97, "edited": False},
        }
        # A document with fields the classic stub never had (a bill's issuer
        # and address) gets them filled too, so its own required set clears
        # the gate and the sandbox walks it end to end like any other.
        for field in (registry.get(doc_type) or {}).get("fields", []):
            name = field["name"]
            if name in fields:
                continue
            if name == "issuer":
                value = (registry.issuers(doc_type) or ["Example Issuer"])[0]
            else:
                value = _STUB_EXTRA.get(name, "2027-01-01" if field["type"] == "date" else "Example")
            fields[name] = {"value": value, "confidence": 0.96, "edited": False}
        return {
            "fields": fields,
            "path": "stub",
            "checks": {"mrz_checksum": "pass", "cross_zone": "pass", "doc_expiry": "pass"},
        }


def extractor() -> Extractor:
    if settings().ocr_provider == "stub":
        return StubExtractor()
    from app.extraction_docai import DocAiExtractor  # phase 3

    return DocAiExtractor()


def gate(result: dict, ocr_conf_min: float, required: list[str] = REQUIRED_FIELDS) -> bool:
    """True = good enough to proceed; False = escalate to the next tier."""
    fields = result["fields"]
    if any(f not in fields or fields[f]["value"] in (None, "") for f in required):
        return False
    confidences = [f["confidence"] for f in fields.values()]
    if sum(confidences) / len(confidences) < ocr_conf_min:
        return False
    if result["checks"].get("mrz_checksum") == "fail":
        return False
    return True


def issuer_check(doc_type: str, result: dict) -> None:
    """Fuzzy-match an extracted `issuer` against the entry's `issuers` list and
    record the verdict in `checks.issuer` (G11.3). Documents without an
    issuers list are untouched. OCR mangles a utility's name a character or
    two at a time and the field may carry extra words ("DESC0 Ltd", "Issued
    by Kenya Power"), so each listed name is scored against the whole value
    and against every same-length window of its words; an issuer nobody
    listed fails and routes the session to review (decisions.REVIEWS) rather
    than declining it."""
    allowed = registry.issuers(doc_type)
    if not allowed:
        return
    value = str((result["fields"].get("issuer") or {}).get("value") or "").casefold()
    words = value.split()

    def similar(name: str) -> bool:
        name = name.casefold()
        k = len(name.split())
        windows = [" ".join(words[i:i + k]) for i in range(len(words) - k + 1)]
        return any(difflib.SequenceMatcher(None, w, name).ratio() >= ISSUER_MATCH_MIN for w in [value] + windows)

    hit = bool(words) and any(similar(name) for name in allowed)
    result.setdefault("checks", {})["issuer"] = "pass" if hit else "fail"
