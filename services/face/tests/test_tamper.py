"""Per-signal check for app.tamper: every signal must score its tampered
fixture strictly higher than the genuine sibling. exif_software and
missing_camera_metadata build tiny synthetic JPEGs in-test (no camera image
in the repo carries real EXIF); double_compression and ela_hotspot are
checked against the shared e2e/fixtures/tamper set and a synthetic splice
pair respectively, since the manifest's splice/clone_stamp/screenshot
classes never differ in compression history (single JPEG pass for both
genuine and tampered) — only the recompression class does. copy_move and
splicing are also checked against synthetic fixtures: the manifest's own
clone_stamp/splice classes paste patches over largely flat/periodic ID-card
background art (see tamper.py's module comment), which the region detectors
deliberately don't chase — synthetic fixtures with real texture exercise the
detectors' actual regime instead."""

import io
import json
import sys
from pathlib import Path

import pytest

# Repo convention (see test_doc_quality.py): CI installs only the API
# requirements — vision-dependent tests run where the deps exist (the face
# image, or a local venv with numpy+opencv+Pillow).
np = pytest.importorskip("numpy", reason="vision deps live in the face image")
pytest.importorskip("cv2", reason="vision deps live in the face image")
PIL_Image = pytest.importorskip("PIL.Image", reason="vision deps live in the face image")
import cv2  # noqa: E402
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.tamper import detect_tamper_regions, score_tamper  # noqa: E402

TAMPER_DIR = ROOT / "e2e" / "fixtures" / "tamper"
FLAG_THRESHOLD = 0.5


def _iou(a, b):
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax0 + aw, bx0 + bw), min(ay0 + ah, by0 + bh)
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union else 0.0


def _save(image: Image.Image, quality: int, exif: Image.Exif | None = None) -> bytes:
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif is not None else {}
    image.save(buf, format="JPEG", quality=quality, **kwargs)
    return buf.getvalue()


def _plain_image() -> Image.Image:
    return Image.new("RGB", (64, 64), (120, 140, 160))


def test_exif_software_tag_scores_higher_than_no_tag():
    genuine = _save(_plain_image(), 90)

    edited_exif = Image.Exif()
    edited_exif[305] = "Adobe Photoshop 25.0"  # Software tag
    tampered = _save(_plain_image(), 90, exif=edited_exif)

    assert score_tamper(tampered)["exif_software"] > score_tamper(genuine)["exif_software"]


def test_missing_camera_metadata_scores_higher_than_camera_tags_present():
    """Only meaningful when the caller opts in with expect_camera=True — the
    default is False because this journey's own capture path never carries
    camera EXIF to begin with (see tamper.py's module docstring)."""
    camera_exif = Image.Exif()
    camera_exif[271] = "Canon"  # Make
    camera_exif[272] = "EOS 90D"  # Model
    genuine = _save(_plain_image(), 90, exif=camera_exif)
    tampered = _save(_plain_image(), 90)  # no EXIF at all

    assert (
        score_tamper(tampered, expect_camera=True)["missing_camera_metadata"]
        > score_tamper(genuine, expect_camera=True)["missing_camera_metadata"]
    )


def test_missing_camera_metadata_is_zero_when_camera_not_expected():
    tampered = _save(_plain_image(), 90)
    assert score_tamper(tampered, expect_camera=False)["missing_camera_metadata"] == 0.0


def test_missing_camera_metadata_defaults_off():
    """The default must stay False: this journey's canvas-recaptured uploads
    never carry camera EXIF, so opting in by default would flag every
    honest applicant (the defect this default guards against)."""
    no_exif_at_all = _save(_plain_image(), 90)
    assert score_tamper(no_exif_at_all)["missing_camera_metadata"] == 0.0


@pytest.mark.parametrize("index", range(10))
def test_double_compression_scores_recompressed_fixture_higher(index):
    tampered = (TAMPER_DIR / f"recompression/tampered_recompression_{index:02d}.jpg").read_bytes()
    genuine = (TAMPER_DIR / f"recompression/genuine_recompression_{index:02d}.jpg").read_bytes()

    assert score_tamper(tampered)["double_compression"] > score_tamper(genuine)["double_compression"]


def _splice_pair(seed: int) -> tuple[bytes, bytes]:
    """A patch pre-compressed at a much lower quality, pasted into an
    otherwise-untouched image and saved once more — the local compression-
    history mismatch an ELA hotspot is meant to catch."""
    rng = np.random.default_rng(seed)
    ramp = np.tile(np.linspace(0, 255, 220).astype(np.uint8), (150, 1))
    base = np.stack([ramp, ramp[:, ::-1], ramp // 2], axis=2).astype(np.uint8)
    base = np.clip(base.astype(int) + rng.integers(0, 40, base.shape), 0, 255).astype(np.uint8)
    base_image = Image.fromarray(base, "RGB")

    x, y = 20 + seed, 20 + seed
    box = (x, y, x + 60, y + 60)
    patch = Image.open(io.BytesIO(_save(base_image.crop(box), quality=5))).convert("RGB")
    composite = base_image.copy()
    composite.paste(patch, box[:2])

    return _save(base_image, quality=95), _save(composite, quality=95)


@pytest.mark.parametrize("seed", range(10))
def test_ela_hotspot_scores_spliced_patch_higher(seed):
    genuine, tampered = _splice_pair(seed)
    assert score_tamper(tampered)["ela_hotspot"] > score_tamper(genuine)["ela_hotspot"]


def test_score_tamper_returns_all_registered_signals_in_range():
    raw = (TAMPER_DIR / "splice/tampered_splice_00.jpg").read_bytes()
    scores = score_tamper(raw)
    assert set(scores) == {
        "exif_software", "missing_camera_metadata", "double_compression", "ela_hotspot",
        "copy_move", "splicing",
    }
    assert all(0.0 <= value <= 1.0 for value in scores.values())


def _textured_document(seed: int) -> np.ndarray:
    """A 300x200 grayscale array with real corner/edge structure (solid
    blocks over noise) — friendly to keypoint matching, unlike the mostly
    flat/periodic art on the real ID-card fixtures."""
    rng = np.random.default_rng(seed)
    base = rng.integers(60, 200, (200, 300), dtype=np.uint8)
    for _ in range(40):
        x, y = rng.integers(0, 280), rng.integers(0, 180)
        w, h = rng.integers(4, 20), rng.integers(4, 20)
        base[y:y + h, x:x + w] = int(rng.integers(0, 255))
    return base


def _jpeg_bytes(array: np.ndarray, quality: int = 90) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(array).save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def test_copy_move_detects_cloned_patch_with_iou_at_least_0_3():
    base = _textured_document(seed=3)
    patch = base[40:70, 40:100].copy()
    dst_x, dst_y = 183, 121
    ground_truth = [dst_x, dst_y, 60, 30]

    tampered = base.copy()
    tampered[dst_y:dst_y + 30, dst_x:dst_x + 60] = patch

    regions = detect_tamper_regions(_jpeg_bytes(tampered))
    hits = [r for r in regions if r["kind"] == "copy_move"]
    assert hits, "expected a copy_move region"
    assert _iou(hits[0]["bbox"], ground_truth) >= 0.3


def test_copy_move_false_positive_guard_over_genuine_set():
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    for entry in manifest:
        if entry["tampered"]:
            continue
        score = score_tamper((TAMPER_DIR / entry["file"]).read_bytes())["copy_move"]
        assert score < FLAG_THRESHOLD, f"{entry['file']} scored {score}"


def test_splicing_detects_spliced_patch_with_iou_at_least_0_3():
    rng = np.random.default_rng(11)
    yy, xx = np.mgrid[0:200, 0:300]
    base = (140 + 40 * np.sin(xx / 40.0) + 30 * np.cos(yy / 35.0)).astype(np.float64)
    for _ in range(15):
        x, y = rng.integers(20, 260), rng.integers(20, 160)
        cv2.circle(base, (int(x), int(y)), int(rng.integers(8, 25)), float(rng.integers(60, 220)), -1)
    base += rng.normal(0, 5.0, base.shape)
    base = np.clip(base, 0, 255).astype(np.uint8)

    ground_truth = [130, 60, 100, 60]
    smoothed_patch = cv2.GaussianBlur(base[60:120, 130:230], (11, 11), 4.0)
    tampered = base.copy()
    tampered[60:120, 130:230] = smoothed_patch

    regions = detect_tamper_regions(_jpeg_bytes(tampered))
    hits = [r for r in regions if r["kind"] == "splicing"]
    assert hits, "expected a splicing region"
    assert _iou(hits[0]["bbox"], ground_truth) >= 0.3


def test_splicing_false_positive_guard_over_genuine_set():
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    for entry in manifest:
        if entry["tampered"]:
            continue
        score = score_tamper((TAMPER_DIR / entry["file"]).read_bytes())["splicing"]
        assert score < FLAG_THRESHOLD, f"{entry['file']} scored {score}"


def test_manifest_still_has_a_recompression_class_with_ten_pairs():
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    entries = [e for e in manifest if e["tamper_class"] == "recompression"]
    assert sum(1 for e in entries if e["tampered"]) == 10
    assert sum(1 for e in entries if not e["tampered"]) == 10
