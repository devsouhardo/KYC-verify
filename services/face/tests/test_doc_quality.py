"""doc_quality.grade is pure python (no cv2/numpy), so the scoring rules test
anywhere — CI installs only the API requirements. The fixture pass over
e2e/fixtures/docs runs wherever the vision deps exist (the face image, or a
local venv with opencv+Pillow)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.doc_quality import grade  # noqa: E402

# Measured by doc_quality.measure() on e2e/fixtures/docs/bd_nid_smart/*.png.
CLEAN = (5810.7, 0.074, 0.0)
BLUR = (13.4, 0.009, 16.8)
GLARE = (5537.6, 0.157, 0.0)
CROP = (3126.4, 0.096, 55.0)
QUALITY_MIN = 0.55  # journey default (level thresholds.quality_min)


def test_clean_capture_passes_the_gate():
    assert grade(*CLEAN)["quality_score"] >= QUALITY_MIN


@pytest.mark.parametrize("measurement,reason", [(BLUR, "blur"), (GLARE, "glare"), (CROP, "crop")])
def test_bad_capture_is_rejected_with_its_reason(measurement, reason):
    out = grade(*measurement)
    assert out["quality_score"] < QUALITY_MIN
    assert out["reason"] == reason
    assert reason in out["warnings"]


def test_one_bad_axis_cannot_average_its_way_past_the_gate():
    # Sharp and well framed, but bleached by flash.
    assert grade(9000.0, 0.30, 0.0)["quality_score"] < QUALITY_MIN


def test_fixture_tiers_score_as_labelled():
    """The real end-to-end pass: every labelled fixture, measured and graded."""
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    from app.doc_quality import measure

    docs = ROOT / "e2e" / "fixtures" / "docs"
    manifest = json.loads((docs / "manifest.json").read_text())
    assert manifest, "fixture manifest is empty"
    for entry in manifest:
        img = np.asarray(Image.open(docs / entry["file"]).convert("RGB"))
        out = grade(*measure(img))
        tier = entry["quality_tier"]
        if tier == "clean":
            assert out["quality_score"] >= QUALITY_MIN, entry["file"]
        else:
            assert out["quality_score"] < QUALITY_MIN, entry["file"]
            assert out["reason"] == tier, (entry["file"], out)
    assert cv2  # imported for measure()
