"""G11.2: country coverage ships behind each registry entry's `enabled` flag.

The flag is the whole shipping mechanism for a wave — an entry lands with its
fixtures, prompt and parser while disabled, gets evaluated, and only then flips.
So the two things worth pinning down are that a disabled document is invisible
to customers, and that it is still visible to the classifier and the eval
harness (otherwise the pre-flip eval run could not happen at all).
"""

import json
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import registry
from app.auth import mint_key
from app.classify import HUES, HUES2, OfflineClassifier, _accent, _chroma, _hue, _hue_gap, _hue_peaks, _png_rgb, declared_distance
from app.db import store
from app.main import app
from tests.test_classify import FIXTURES, _fixture

client = TestClient(app)

WAVE_1_BATCH_1 = ("ph_philid", "id_ktp", "vn_cccd", "in_aadhaar", "pk_cnic")
WAVE_1_BATCH_2 = ("ng_nin", "ke_nid", "eg_nid", "mx_ine", "br_rg")
WAVE_1_BATCH_3 = ("co_cedula", "tr_kimlik", "sa_nid", "ae_eid", "my_mykad")
WAVE_1_BATCH_4 = ("th_nid", "gh_card", "tz_nid", "et_fayda")
WAVE_1 = WAVE_1_BATCH_1 + WAVE_1_BATCH_2 + WAVE_1_BATCH_3 + WAVE_1_BATCH_4


# ---------- the flag ----------

def test_wave_one_documents_are_in_the_catalogue_and_enabled():
    for doc_id in WAVE_1:
        assert doc_id in registry.enabled_ids(), f"{doc_id} shipped disabled"


def test_disabled_entry_leaves_the_customer_catalogue_but_not_the_registry(monkeypatch):
    monkeypatch.setitem(registry.REGISTRY["vn_cccd"], "enabled", False)
    assert "vn_cccd" not in registry.enabled_ids()
    assert "vn_cccd" in registry.all_ids(), "the eval harness can no longer see it"
    assert registry.get("vn_cccd") is not None


def test_unknown_ids_reports_a_disabled_document(monkeypatch):
    monkeypatch.setitem(registry.REGISTRY["pk_cnic"], "enabled", False)
    assert registry.unknown_ids(["passport", "pk_cnic"]) == ["pk_cnic"]


def _key(name: str) -> str:
    store().put("customers", f"cus_{name}", {"name": name})
    return mint_key(f"cus_{name}", live=False)


def test_level_create_refuses_a_document_whose_flag_is_off(monkeypatch):
    """Turning the flag off is what un-ships a country, so it has to bite at the
    write — not leave levels naming a document we no longer support."""
    key = _key("coverage_create")
    monkeypatch.setitem(registry.REGISTRY["in_aadhaar"], "enabled", False)

    r = client.post(
        "/v1/levels",
        json={"name": "IN", "documents": ["passport", "in_aadhaar"]},
        headers={"Authorization": f"Bearer {key}"},
    )

    assert r.status_code == 400
    assert r.json()["error"]["code"] == "unknown_document"
    assert r.json()["error"]["documents"] == ["in_aadhaar"]


def test_level_patch_refuses_a_document_whose_flag_is_off(monkeypatch):
    key = _key("coverage_patch")
    auth = {"Authorization": f"Bearer {key}"}
    lid = client.post("/v1/levels", json={"name": "PH", "documents": ["ph_philid"]}, headers=auth).json()["id"]

    monkeypatch.setitem(registry.REGISTRY["ph_philid"], "enabled", False)
    r = client.patch(f"/v1/levels/{lid}", json={"documents": ["ph_philid", "passport"]}, headers=auth)

    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_document"


def test_every_batch_one_document_can_be_named_in_a_level():
    key = _key("coverage_levels")
    r = client.post(
        "/v1/levels",
        json={"name": "wave 1", "documents": list(WAVE_1) + ["passport"]},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert r.status_code == 201, r.text


# ---------- countries ----------

def test_passport_covers_wave_one_countries_through_one_generic_entry():
    """One ICAO TD3 parser, one entry; the country comes off the MRZ. Coverage
    is the allowlist, not twenty copies of the same document."""
    covered = registry.countries("passport")
    assert set(covered) >= {"BD", "PH", "ID", "VN", "IN", "PK", "NG", "KE", "EG", "MX", "BR",
                            "CO", "TR", "SA", "AE", "MY",
                            "TH", "GH", "TZ", "ET"}
    assert registry.get("passport")["country"] == "generic"


def test_a_per_country_document_reports_its_own_country():
    assert registry.countries("ph_philid") == ["PH"]
    assert registry.countries("id_ktp") == ["ID"]


WAVE_1_COUNTRIES = {"BD", "PH", "ID", "VN", "IN", "PK", "NG", "KE", "EG", "MX",
                    "BR", "CO", "TR", "SA", "AE", "MY", "TH", "GH", "TZ", "ET"}


def test_wave_one_covers_every_agreed_country():
    """The list agreed on the issue before any of this landed. A country is
    covered when something identifies a person there — its own national ID, or
    a passport we accept from that issuer."""
    covered = set(registry.countries("passport"))
    for doc_id in registry.enabled_ids():
        covered.update(registry.countries(doc_id))
    assert WAVE_1_COUNTRIES - covered == set()


def test_countries_of_an_unknown_document_is_empty():
    assert registry.countries("nope") == []


# ---------- loader validation of the new fields ----------

def _write(directory, filename, payload: dict):
    (directory / filename).write_text(json.dumps(payload))


def _entry(**overrides) -> dict:
    base = {
        "id": "sample", "name": "x", "country": "BD", "class": "national_id",
        "sides": ["front"], "fields": [{"name": "full_name", "type": "string"}],
    }
    base.update(overrides)
    return base


def test_loader_rejects_a_non_boolean_enabled(tmp_path):
    _write(tmp_path, "sample.json", _entry(enabled="yes"))
    with pytest.raises(registry.RegistryError, match="'enabled' must be a bool"):
        registry.load(tmp_path)


def test_loader_rejects_a_bad_country_code(tmp_path):
    _write(tmp_path, "sample.json", _entry(countries=["BD", "phl"]))
    with pytest.raises(registry.RegistryError, match="alpha-2"):
        registry.load(tmp_path)


def test_loader_rejects_an_empty_countries_list(tmp_path):
    _write(tmp_path, "sample.json", _entry(countries=[]))
    with pytest.raises(registry.RegistryError, match="'countries' must be a non-empty list"):
        registry.load(tmp_path)


def test_loader_rejects_a_malformed_accent(tmp_path):
    _write(tmp_path, "sample.json", _entry(classify_hints={"accent": [12, 300]}))
    with pytest.raises(registry.RegistryError, match="three ints 0-255"):
        registry.load(tmp_path)


def test_loader_rejects_a_grey_accent(tmp_path):
    """A grey accent has no hue, and hue is the only thing the offline
    classifier has to tell one card from another."""
    _write(tmp_path, "sample.json", _entry(classify_hints={"accent": [128, 130, 132]}))
    with pytest.raises(registry.RegistryError, match="too grey"):
        registry.load(tmp_path)


def test_loader_accepts_the_new_optional_fields(tmp_path):
    _write(tmp_path, "sample.json",
           _entry(enabled=False, countries=["BD", "PH"], classify_hints={"accent": [20, 120, 110]}))
    assert registry.load(tmp_path)["sample"]["enabled"] is False


# ---------- the classifier's room to grow ----------

def test_every_entry_declares_an_accent_the_classifier_can_use():
    for doc_id in registry.all_ids():
        assert doc_id in HUES, f"{doc_id} has no classify_hints.accent"


def test_declared_entries_stay_far_enough_apart_in_the_classifier_space():
    """The offline classifier picks the nearest entry in (primary hue, second
    hue) space — `declared_distance` — so what matters is the spacing between
    entries there, not their colours. Fixture drift measures under 1.1° per
    hue across every quality tier; 12° stays the bar. The ceiling moved
    (G11.6): two entries may now share a primary hue when one of them declares
    a second accent — that pair sits SECOND_ACCENT_PENALTY = 15° apart, and a
    pair whose second accents differ sits as far apart as those do. What still
    cannot happen is two single-accent entries within 12° of each other, which
    is the wave-1 ceiling this test guarded before and guards still. Wave 1
    measured: 13.4° minimum, unchanged."""
    ids = sorted(HUES)
    gaps = [(declared_distance(a, b), a, b) for i, a in enumerate(ids) for b in ids[i + 1:]]
    gap, a, b = min(gaps)
    assert gap >= 12.0, f"{a} and {b} are only {gap:.1f} degrees apart in classifier space"
    assert set(HUES2) == set(HUES)  # derived from the registry like HUES


def test_a_second_accent_separates_a_twin_from_its_wave_one_document(tmp_path):
    """G11.6, the whole feature in one fixture: a document with wave 1's exact
    primary hue plus a second accent classifies as itself across all four
    quality tiers, and the wave-1 original still classifies as itself — with a
    classifier that knows both. Neither the generator's colour pairing nor
    the registry entry is hand-written: e2e/fixtures/generate_docs.py derives
    them, exactly as it will for a real wave-2 document."""
    import importlib.util
    import sys
    from pathlib import Path

    gen_path = FIXTURES.parents[1] / "fixtures" / "generate_docs.py"
    spec = importlib.util.spec_from_file_location("generate_docs", gen_path)
    gen = importlib.util.module_from_spec(spec)
    sys.modules["generate_docs"] = gen
    spec.loader.exec_module(gen)
    gen.TWIN_OF = ("ph_philid",)
    n = gen.wave2_experiment(tmp_path, Path(registry.__file__).parent)
    assert n == 16
    extended = OfflineClassifier({**registry.REGISTRY, **registry.load(tmp_path / "registry")})
    for path in sorted((tmp_path / "x2_ph_philid").glob("*.png")):
        result = extended.classify(path.read_bytes())
        assert result["doc_type"] == "x2_ph_philid", (path.name, result)
    for path in sorted((FIXTURES / "ph_philid").glob("*.png")):
        assert extended.classify(path.read_bytes())["doc_type"] == "ph_philid", path.name
    # The twin never reaches the shipped registry or the production prompt.
    assert "x2_ph_philid" not in registry.REGISTRY


@pytest.mark.parametrize("doc_id", WAVE_1)
def test_fixture_accent_matches_the_registry_reference(doc_id):
    """The fixture generator's band colour and the registry's reference accent
    are two hand-maintained copies of one colour. This is the check that fails
    when they drift instead of the eval quietly losing a document."""
    name = next(p.name for p in sorted((FIXTURES / doc_id).iterdir()) if "_clean_" in p.name)
    width, height, px = _png_rgb(_fixture(name))
    measured = _hue_peaks(width, height, px)[0]
    assert _hue_gap(measured, HUES[doc_id]) < 2.0
    assert _hue_gap(_hue(_accent(width, height, px)), measured) < 2.0  # one accent: the peak is the mean


@pytest.mark.parametrize("doc_id", WAVE_1)
@pytest.mark.parametrize("tier", ("clean", "blur", "glare", "crop"))
def test_wave_one_documents_classify_across_every_quality_tier(doc_id, tier):
    from app import classify as classify_mod

    for path in sorted((FIXTURES / doc_id).iterdir()):
        if f"_{tier}_" not in path.name:
            continue
        result = classify_mod.classify(path.read_bytes())
        expected_side = "back" if "_back_" in path.name else "front"
        assert (result["doc_type"], result["side"]) == (doc_id, expected_side), path.name
        assert result["country"] == registry.get(doc_id)["country"]


def test_declared_accents_are_not_a_stale_copy_of_the_hue_table():
    """`HUES` is derived, never hand-written — a guard against someone editing
    the table instead of the registry entry it comes from."""
    for doc_id, hue in HUES.items():
        accent = tuple(registry.get(doc_id)["classify_hints"]["accent"])
        assert hue == _hue(_chroma(accent))


# ---------- sandbox ----------

@pytest.mark.parametrize("doc_id", WAVE_1)
def test_sandbox_runs_a_session_end_to_end_on_each_new_document(doc_id):
    """The sandbox fixture for a newly covered country: a test key, a level
    naming only that document, and the API-only upload door reaching a decision.
    An enabled document that cannot be verified in sandbox is not shipped."""
    key = _key(f"sandbox_{doc_id}")
    auth = {"Authorization": f"Bearer {key}"}
    lid = client.post(
        "/v1/levels",
        json={"name": doc_id, "documents": [doc_id], "steps": ["document", "face"], "auto_approve": True},
        headers=auth,
    ).json()["id"]

    sid = client.post("/v1/sessions", json={"level": lid, "reference": f"{doc_id}-approve"},
                      headers=auth).json()["id"]
    front = next(p for p in sorted((FIXTURES / doc_id).iterdir()) if "_front_clean_" in p.name)
    r = client.post(
        f"/v1/sessions/{sid}/documents",
        files={"front": ("front.jpg", b"\xff\xd8\xff\xe0" + front.read_bytes(), "image/jpeg")},
        headers=auth,
    )

    assert r.status_code == 200, r.text
    assert r.json()["status"] == "face_pending"
    assert r.json()["document"]["fields"]["id_number"]["value"]
