"""Extraction ladder (spec: three tiers, cheapest first, hard gates).

v1 of this file ships tier boundaries + the stub provider so the whole journey
runs end to end; the Document AI / Gemini providers land in phase 3 behind
OCR_PROVIDER=docai. The gate logic is real now so phase 3 only swaps providers.
"""

from typing import Protocol

from app import registry
from app.config import settings

# Marker tokens per doc type drive the wrong-document fast-fail — sourced
# from each entry's extraction_hints in the registry (spec: G11.1).
DOC_MARKERS = {doc_id: registry.get(doc_id)["extraction_hints"]["markers"] for doc_id in registry.all_ids()}

REQUIRED_FIELDS = ["full_name", "date_of_birth", "id_number"]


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
        return {
            "fields": {
                "full_name": {"value": "Md. Example Name", "confidence": 0.98, "edited": False},
                "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": False},
                "id_number": {"value": "1990123456789", "confidence": 0.99, "edited": False},
                "expires": {"value": "2030-05-01", "confidence": 0.97, "edited": False},
            },
            "path": "stub",
            "checks": {"mrz_checksum": "pass", "cross_zone": "pass", "doc_expiry": "pass"},
        }


def extractor() -> Extractor:
    if settings().ocr_provider == "stub":
        return StubExtractor()
    from app.extraction_docai import DocAiExtractor  # phase 3

    return DocAiExtractor()


def gate(result: dict, ocr_conf_min: float) -> bool:
    """True = good enough to proceed; False = escalate to the next tier."""
    fields = result["fields"]
    if any(f not in fields or fields[f]["value"] in (None, "") for f in REQUIRED_FIELDS):
        return False
    confidences = [f["confidence"] for f in fields.values()]
    if sum(confidences) / len(confidences) < ocr_conf_min:
        return False
    if result["checks"].get("mrz_checksum") == "fail":
        return False
    return True
