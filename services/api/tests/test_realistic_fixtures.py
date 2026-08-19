"""Integrity of the realistic fixture set (e2e/fixtures/realistic/) — the
manifest and files, not the pixels: the renders target the real models
(Gemini/DocAI/InsightFace), which no CI threshold is tuned against."""

import json
from pathlib import Path

REALISTIC = Path(__file__).resolve().parents[3] / "e2e" / "fixtures" / "realistic"
DOC_TYPES = {"bd_nid_smart", "bd_nid_old", "passport", "bd_dl"}


def _manifest():
    return json.loads((REALISTIC / "manifest.json").read_text())


def test_every_entry_is_synthetic_and_exists():
    entries = _manifest()
    assert entries
    for entry in entries:
        assert entry["provenance"] == "synthetic", entry["file"]
        assert (REALISTIC / entry["file"]).is_file(), entry["file"]


def test_documents_cover_all_types_in_both_tiers():
    docs = [e for e in _manifest() if e["kind"] == "document"]
    for doc_type in DOC_TYPES:
        tiers = {e["quality_tier"] for e in docs if e["doc_type"] == doc_type}
        assert tiers == {"clean", "captured"}, doc_type


def test_selfies_pair_with_document_portraits():
    entries = _manifest()
    portrait_ids = {e["face_id"] for e in entries if e["kind"] == "document" and e["face_id"] is not None}
    selfies = [e for e in entries if e["kind"] == "selfie"]
    assert selfies
    for selfie in selfies:
        assert (REALISTIC / "faces" / f"face_{selfie['face_id']:02d}.jpg").is_file()
    # every selfie identity that appears on a document forms a match pair
    assert portrait_ids <= {s["face_id"] for s in selfies}
