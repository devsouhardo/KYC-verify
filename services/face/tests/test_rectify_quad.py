"""Document-quad detector + rectified-aware quality scoring. Runs wherever
the vision deps exist (the face image, or a local venv with opencv+Pillow) —
CI installs only the API requirements and skips."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).parent.parent))

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
PIL_Image = pytest.importorskip("PIL.Image")

from app.doc_quality import score_doc_quality  # noqa: E402
from app.main import _detect_document_quad, _warp  # noqa: E402

CAPTURED = ROOT / "e2e/fixtures/realistic/docs/bd_nid_smart/bd_nid_smart_front_captured_00.jpg"


def _load(path):
    return np.asarray(PIL_Image.open(path).convert("RGB"))


def test_detector_finds_the_card_in_a_phone_capture():
    image = _load(CAPTURED)
    quad = _detect_document_quad(image)
    assert quad is not None
    card = _warp(image, quad)
    assert card is not None
    # the warp is card-shaped, not the whole tabletop frame
    assert 1.1 <= card.shape[1] / card.shape[0] <= 2.5


def test_detector_prefers_none_over_a_confident_wrong_quad():
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 60, (600, 800, 3), dtype=np.uint8)  # dark clutter
    assert _detect_document_quad(noise) is None


def test_rectified_grading_skips_the_crop_proxy():
    out = score_doc_quality(_load(CAPTURED), rectified=True)
    assert out["crop_score"] == 1.0
    assert "crop" not in out["warnings"]


def test_measure_is_resolution_normalized():
    """A sharp capture must not grade 'blurry' just because the phone shot
    is high-resolution (Laplacian variance shrinks as pixels multiply)."""
    image = _load(CAPTURED)
    big = cv2.resize(image, (image.shape[1] * 4, image.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
    assert score_doc_quality(big, rectified=True)["quality_score"] >= 0.55
