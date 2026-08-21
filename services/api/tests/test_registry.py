"""G11.1: the data-driven document registry loader."""

import json

import pytest
from app import registry
from app.classify import DOC_COUNTRY, DOC_TYPES
from app.extraction import DOC_MARKERS


def test_all_existing_doc_types_resolve_from_registry():
    for doc_id in DOC_TYPES:
        entry = registry.get(doc_id)
        assert entry is not None, f"{doc_id} missing from registry"
        assert entry["country"] == DOC_COUNTRY[doc_id]


def test_registry_ids_match_classifier_doc_types():
    assert registry.all_ids() == sorted(DOC_TYPES)


def test_extraction_markers_match_registry_hints():
    for doc_id, markers in DOC_MARKERS.items():
        assert registry.get(doc_id)["extraction_hints"]["markers"] == markers


def test_mrz_formats_are_the_two_supported_by_app_mrz():
    formats = {registry.get(d).get("mrz_format") for d in DOC_TYPES}
    assert formats == {None, "td1", "td3"}


def test_unknown_ids_reports_only_unrecognized():
    assert registry.unknown_ids(["passport", "bd_dl"]) == []
    assert registry.unknown_ids(["passport", "made_up_doc"]) == ["made_up_doc"]


def test_get_missing_id_returns_none():
    assert registry.get("nonexistent") is None


@pytest.fixture
def scratch_dir(tmp_path):
    return tmp_path


def _write(directory, filename, payload: dict | str):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (directory / filename).write_text(text)


def test_loader_rejects_invalid_json(scratch_dir):
    _write(scratch_dir, "broken.json", "{not json")
    with pytest.raises(registry.RegistryError, match="broken.json.*invalid JSON"):
        registry.load(scratch_dir)


def test_loader_rejects_missing_required_field(scratch_dir):
    _write(scratch_dir, "incomplete.json", {"id": "incomplete", "name": "x"})
    with pytest.raises(registry.RegistryError, match="missing required field"):
        registry.load(scratch_dir)


def test_loader_rejects_unknown_class(scratch_dir):
    _write(
        scratch_dir,
        "badclass.json",
        {
            "id": "badclass",
            "name": "x",
            "country": "BD",
            "class": "utility_bill",
            "sides": ["front"],
            "fields": [{"name": "full_name", "type": "string"}],
        },
    )
    with pytest.raises(registry.RegistryError, match="'class' must be one of"):
        registry.load(scratch_dir)


def test_loader_rejects_unknown_field_type(scratch_dir):
    _write(
        scratch_dir,
        "badfield.json",
        {
            "id": "badfield",
            "name": "x",
            "country": "BD",
            "class": "passport",
            "sides": ["front"],
            "fields": [{"name": "full_name", "type": "integer"}],
        },
    )
    with pytest.raises(registry.RegistryError, match="unknown type"):
        registry.load(scratch_dir)


def test_loader_rejects_id_filename_mismatch(scratch_dir):
    _write(
        scratch_dir,
        "wrong_name.json",
        {
            "id": "not_wrong_name",
            "name": "x",
            "country": "BD",
            "class": "passport",
            "sides": ["front"],
            "fields": [{"name": "full_name", "type": "string"}],
        },
    )
    with pytest.raises(registry.RegistryError, match="must match filename stem"):
        registry.load(scratch_dir)


def test_loader_rejects_bad_mrz_format(scratch_dir):
    _write(
        scratch_dir,
        "badmrz.json",
        {
            "id": "badmrz",
            "name": "x",
            "country": "BD",
            "class": "passport",
            "sides": ["front"],
            "fields": [{"name": "full_name", "type": "string"}],
            "mrz_format": "td2",
        },
    )
    with pytest.raises(registry.RegistryError, match="'mrz_format' must be one of"):
        registry.load(scratch_dir)


def test_loader_accepts_a_minimal_valid_entry(scratch_dir):
    _write(
        scratch_dir,
        "ok.json",
        {
            "id": "ok",
            "name": "x",
            "country": "BD",
            "class": "passport",
            "sides": ["front"],
            "fields": [{"name": "full_name", "type": "string"}],
        },
    )
    loaded = registry.load(scratch_dir)
    assert set(loaded) == {"ok"}
