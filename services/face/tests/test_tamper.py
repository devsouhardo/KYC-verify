"""Per-signal check for app.tamper. exif_software and
missing_camera_metadata build tiny synthetic JPEGs in-test (no camera image
in the repo carries real EXIF); double_compression is checked against the
shared e2e/fixtures/tamper recompression class and ela_hotspot against a
synthetic splice pair, since the manifest's splice/clone_stamp/screenshot
classes never differ in compression history (single JPEG pass for both
genuine and tampered) — only the recompression class does. copy_move and
splicing are checked against the REAL e2e/fixtures/tamper clone_stamp/
splice (flat renders) and photo_clone_stamp/photo_splice (phone-capture
simulated) classes: the fixtures the paste detector localizes (IoU >= 0.3
against manifest ground truth) are pinned by name below, and the genuine
set guards against false positives — a hard guarantee on the flat tier and
clean photo controls, a named-list ratchet on the photo controls the
detector currently misreads (PHOTO_GENUINE_KNOWN_FLAGGED). The unpinned
tampered fixtures are known misses — flat-on-flat pastes, a clone whose
destination overwrote its own source, and pastes indistinguishable from
the card's own design elements (see tamper.py's module comment)."""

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


# Real manifest fixtures the paste detector localizes at IoU >= 0.3. The
# other tampered fixtures in these classes are documented misses (see the
# module docstring above) — extending this list is progress, shrinking it
# is a regression.
CLONE_DETECTED = (
    "clone_stamp/tampered_clone_stamp_01.jpg",
    "clone_stamp/tampered_clone_stamp_03.jpg",
    "clone_stamp/tampered_clone_stamp_04.jpg",
    "clone_stamp/tampered_clone_stamp_06.jpg",
    "clone_stamp/tampered_clone_stamp_07.jpg",
)
# subset whose surviving source region template-matches back — these must
# also carry the copy_move kind and clear the scalar flag threshold
CLONE_COPY_MOVE_KIND = (
    "clone_stamp/tampered_clone_stamp_01.jpg",
    "clone_stamp/tampered_clone_stamp_03.jpg",
    "clone_stamp/tampered_clone_stamp_06.jpg",
)
SPLICE_DETECTED = (
    "splice/tampered_splice_01.jpg",
    "splice/tampered_splice_02.jpg",
    "splice/tampered_splice_07.jpg",
    "splice/tampered_splice_08.jpg",
)
# photographed tier (capture-simulated, paste applied to the "photo"):
PHOTO_CLONE_DETECTED = (
    "photo_clone_stamp/tampered_photo_clone_stamp_04.jpg",
    "photo_clone_stamp/tampered_photo_clone_stamp_05.jpg",
    "photo_clone_stamp/tampered_photo_clone_stamp_06.jpg",
    "photo_clone_stamp/tampered_photo_clone_stamp_08.jpg",
)
PHOTO_SPLICE_DETECTED = (
    "photo_splice/tampered_photo_splice_00.jpg",
    "photo_splice/tampered_photo_splice_01.jpg",
    "photo_splice/tampered_photo_splice_05.jpg",
    "photo_splice/tampered_photo_splice_07.jpg",
    "photo_splice/tampered_photo_splice_08.jpg",
    "photo_splice/tampered_photo_splice_09.jpg",
)
# Photographed GENUINE controls the detector currently misreads: capture
# blur turns the cards' high-contrast printed edges into 2-3px ramps whose
# centers still pass the hard-step ratio test, so banner/box outlines
# assemble into paste-like rects. Separating those from true seams needs a
# multi-scale sharpness model — until then this list is a RATCHET: a photo
# genuine flagging >= 0.5 must be one of these (nothing new may join), and
# shrinking the list is progress.
PHOTO_GENUINE_KNOWN_FLAGGED = (
    "photo_splice/genuine_photo_splice_00.jpg",
    "photo_splice/genuine_photo_splice_01.jpg",
    "photo_splice/genuine_photo_splice_02.jpg",
    "photo_splice/genuine_photo_splice_04.jpg",
    "photo_splice/genuine_photo_splice_05.jpg",
    "photo_splice/genuine_photo_splice_06.jpg",
    "photo_splice/genuine_photo_splice_07.jpg",
    "photo_splice/genuine_photo_splice_09.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_00.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_02.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_03.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_06.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_08.jpg",
    "photo_clone_stamp/genuine_photo_clone_stamp_09.jpg",
)


def _ground_truth(name):
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    return next(e["regions"] for e in manifest if e["file"] == name)


@pytest.mark.parametrize(
    "name", CLONE_DETECTED + SPLICE_DETECTED + PHOTO_CLONE_DETECTED + PHOTO_SPLICE_DETECTED)
def test_paste_region_overlaps_ground_truth_on_real_fixture(name):
    regions = detect_tamper_regions((TAMPER_DIR / name).read_bytes())
    best = max((_iou(r["bbox"], gt) for r in regions for gt in _ground_truth(name)),
               default=0.0)
    assert best >= 0.3, f"{name}: best IoU {best:.2f}, regions {regions}"


@pytest.mark.parametrize("name", CLONE_COPY_MOVE_KIND)
def test_copy_move_kind_and_signal_on_real_clone_fixture(name):
    """The clones whose source region survives intact must be classified
    copy_move (their content template-matches its single second home), and
    the scalar signal must clear the flag threshold."""
    raw = (TAMPER_DIR / name).read_bytes()
    regions = [r for r in detect_tamper_regions(raw) if r["kind"] == "copy_move"]
    best = max((_iou(r["bbox"], gt) for r in regions for gt in _ground_truth(name)),
               default=0.0)
    assert best >= 0.3, f"{name}: no copy_move region on ground truth"
    assert score_tamper(raw)["copy_move"] >= FLAG_THRESHOLD


@pytest.mark.parametrize("signal", ["copy_move", "splicing"])
def test_paste_false_positive_guard_over_genuine_set(signal):
    """Hard guarantee on every genuine fixture except the documented
    photo-tier misreads (see PHOTO_GENUINE_KNOWN_FLAGGED)."""
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    for entry in manifest:
        if entry["tampered"] or entry["file"] in PHOTO_GENUINE_KNOWN_FLAGGED:
            continue
        score = score_tamper((TAMPER_DIR / entry["file"]).read_bytes())[signal]
        assert score < FLAG_THRESHOLD, f"{entry['file']} scored {score}"


def test_photo_genuine_flagged_set_never_grows():
    """Ratchet: only the documented photo-tier genuine fixtures may flag —
    a NEW genuine photo crossing the threshold is a regression, and every
    listed one that stops flagging should be removed from the list."""
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    flagged = set()
    for entry in manifest:
        if entry["tampered"] or not entry["tamper_class"].startswith("photo_"):
            continue
        scores = score_tamper((TAMPER_DIR / entry["file"]).read_bytes())
        if scores["copy_move"] >= FLAG_THRESHOLD or scores["splicing"] >= FLAG_THRESHOLD:
            flagged.add(entry["file"])
    assert flagged <= set(PHOTO_GENUINE_KNOWN_FLAGGED), (
        f"new photo-tier genuine false positives: "
        f"{sorted(flagged - set(PHOTO_GENUINE_KNOWN_FLAGGED))}")


def test_manifest_still_has_a_recompression_class_with_ten_pairs():
    manifest = json.loads((TAMPER_DIR / "manifest.json").read_text())
    entries = [e for e in manifest if e["tamper_class"] == "recompression"]
    assert sum(1 for e in entries if e["tampered"]) == 10
    assert sum(1 for e in entries if not e["tampered"]) == 10
