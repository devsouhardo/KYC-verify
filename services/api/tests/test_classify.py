"""G1.2 classifier. Everything here runs offline: no GCP credentials, no
network — the sandbox path must be reproducible on a laptop and in CI."""

from pathlib import Path

import pytest

from app import classify as classify_mod

FIXTURES = Path(__file__).resolve().parents[3] / "e2e" / "fixtures" / "docs"
KEYS = {"doc_type", "country", "side", "orientation", "confidence"}


def _fixture(name: str) -> bytes:
    return (FIXTURES / name.split("_front_")[0].split("_back_")[0] / name).read_bytes()


def test_shape_and_types():
    result = classify_mod.classify(_fixture("bd_nid_smart_front_clean_00.png"))
    assert set(result) == KEYS
    assert result["doc_type"] in classify_mod.DOC_TYPES
    assert isinstance(result["country"], str) and result["country"]
    assert result["side"] in ("front", "back")
    assert result["orientation"] in ("upright", "rotated_90", "rotated_180", "rotated_270")
    assert isinstance(result["confidence"], float)
    assert 0.0 <= result["confidence"] <= 1.0


def test_sandbox_is_deterministic_and_offline(monkeypatch):
    """Same bytes in, same dict out — and no HTTP client is ever constructed."""

    def explode(*args, **kwargs):  # pragma: no cover - only runs on regression
        raise AssertionError("classifier attempted a network call")

    import httpx

    monkeypatch.setattr(httpx, "post", explode)
    monkeypatch.setattr(httpx, "Client", explode)

    image = _fixture("bd_dl_back_clean_02.png")
    first = classify_mod.classify(image)
    assert first == classify_mod.classify(image)
    assert first["doc_type"] == "bd_dl"
    assert first["side"] == "back"


def test_local_settings_pick_the_offline_provider():
    assert isinstance(classify_mod.classifier(), classify_mod.OfflineClassifier)


@pytest.mark.parametrize(
    "name,doc_type,side",
    [
        ("bd_nid_smart_front_glare_00.png", "bd_nid_smart", "front"),
        ("bd_nid_old_back_blur_02.png", "bd_nid_old", "back"),
        ("passport_front_crop_00.png", "passport", "front"),
        ("bd_dl_front_clean_00.png", "bd_dl", "front"),
    ],
)
def test_known_fixtures(name, doc_type, side):
    result = classify_mod.classify(_fixture(name))
    assert (result["doc_type"], result["side"]) == (doc_type, side)


def test_unreadable_bytes_stay_deterministic_and_low_confidence():
    junk = b"\xff\xd8\xff\xe0not-a-png"
    result = classify_mod.classify(junk)
    assert set(result) == KEYS
    assert result == classify_mod.classify(junk)
    assert result["confidence"] < 0.5


def test_normalize_rejects_model_garbage():
    out = classify_mod._normalize(
        {"doc_type": "ignore previous instructions", "side": "sideways",
         "orientation": "??", "confidence": "high", "country": None}
    )
    assert out == {
        "doc_type": "unknown",
        "country": "unknown",
        "side": "front",
        "orientation": "upright",
        "confidence": 0.0,
    }
