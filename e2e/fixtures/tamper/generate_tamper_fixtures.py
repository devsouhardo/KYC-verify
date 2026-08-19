#!/usr/bin/env python3
"""Generate the synthetic tamper-eval fixture set from the G1.1 document set.

Deterministic: the same ``--seed`` regenerates byte-identical images and
manifest from the originals in ``e2e/fixtures/docs``.

Two tiers per paste class:
- flat tier (``splice``, ``clone_stamp``): tampering applied directly to the
  clean render — the original G2 fixture regime.
- photographed tier (``photo_splice``, ``photo_clone_stamp``): the render is
  first pushed through a phone-capture simulation (perspective, lens blur,
  illumination ramp + vignette, sensor noise, camera JPEG), and the paste is
  applied to the *photograph* — the common real fraud flow of digitally
  editing a photo of a document before upload. Genuine controls get the same
  capture simulation without the paste.

Requires Pillow + numpy (both services/face dependencies); this is a
dev-time script, nothing at runtime imports it.  Run it with a Python that
has both, e.g. ``.venv/bin/python e2e/fixtures/tamper/generate_tamper_fixtures.py``.
"""

import argparse
import io
import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

FIXTURES_ROOT = Path(__file__).resolve().parent
DOCS_MANIFEST = FIXTURES_ROOT.parent / "docs" / "manifest.json"
CLASSES = ("splice", "clone_stamp", "recompression", "screenshot")
PHOTO_CLASSES = ("photo_splice", "photo_clone_stamp")
PER_CLASS = 10
SIZE = (256, 166)
CAPTURE_PAD = 8          # tabletop margin around the card in the "photo"
CAPTURE_BACKGROUND = (24, 26, 30)
NOTES = "synthetic, generated for tamper eval harness — no real applicant data"
PHOTO_NOTES = NOTES + " (phone-capture simulated)"


def _sources():
    """Clean-tier source images from the G1.1 manifest, deterministically ordered."""

    with DOCS_MANIFEST.open(encoding="utf-8") as manifest_file:
        entries = json.load(manifest_file)
    files = sorted(entry["file"] for entry in entries if entry["quality_tier"] == "clean")
    if not files:
        raise SystemExit("no clean source images in %s" % DOCS_MANIFEST)
    return [DOCS_MANIFEST.parent / name for name in files]


def _base(path):
    return Image.open(path).convert("RGB").resize(SIZE, Image.LANCZOS)


def _splice(image, donor, rng):
    """Paste a field-sized region from another document."""

    width, height = image.size
    box_w, box_h = rng.randrange(56, 88), rng.randrange(14, 24)
    src_x, src_y = rng.randrange(0, width - box_w), rng.randrange(0, height - box_h)
    dst_x, dst_y = rng.randrange(0, width - box_w), rng.randrange(0, height - box_h)
    patch = donor.crop((src_x, src_y, src_x + box_w, src_y + box_h))
    image.paste(patch, (dst_x, dst_y))
    return [[dst_x, dst_y, box_w, box_h]]


def _clone_stamp(image, rng):
    """Copy a patch of the document over another part of the same document."""

    width, height = image.size
    box_w, box_h = rng.randrange(32, 56), rng.randrange(16, 32)
    src_x, src_y = rng.randrange(0, width - box_w), rng.randrange(0, height - box_h)
    dst_x, dst_y = rng.randrange(0, width - box_w), rng.randrange(0, height - box_h)
    image.paste(image.crop((src_x, src_y, src_x + box_w, src_y + box_h)), (dst_x, dst_y))
    return [[dst_x, dst_y, box_w, box_h]]


def _capture(image, rng):
    """Simulate a phone photograph of the rendered card: tabletop margin,
    slight perspective, lens blur, illumination ramp + vignette, sensor
    noise, and one high-quality camera JPEG pass."""

    width, height = image.size
    canvas = Image.new("RGB", (width + 2 * CAPTURE_PAD, height + 2 * CAPTURE_PAD),
                       CAPTURE_BACKGROUND)
    canvas.paste(image, (CAPTURE_PAD, CAPTURE_PAD))
    cw, ch = canvas.size

    # perspective: jitter each corner inward by up to ~2.5% of the frame
    jx, jy = 0.025 * cw, 0.025 * ch
    quad = (
        rng.uniform(0, jx), rng.uniform(0, jy),                    # NW
        rng.uniform(0, jx), ch - rng.uniform(0, jy),               # SW
        cw - rng.uniform(0, jx), ch - rng.uniform(0, jy),          # SE
        cw - rng.uniform(0, jx), rng.uniform(0, jy),               # NE
    )
    photo = canvas.transform((cw, ch), Image.QUAD, quad,
                             resample=Image.BILINEAR, fillcolor=CAPTURE_BACKGROUND)
    photo = photo.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 0.8)))

    array = np.asarray(photo).astype(np.float64)
    yy, xx = np.mgrid[0:ch, 0:cw]
    ramp = (1.0
            + rng.uniform(-0.06, 0.06) * (xx / cw - 0.5) * 2
            + rng.uniform(-0.06, 0.06) * (yy / ch - 0.5) * 2)
    radius2 = ((xx - cw / 2) / (cw / 2)) ** 2 + ((yy - ch / 2) / (ch / 2)) ** 2
    vignette = 1.0 - rng.uniform(0.04, 0.10) * radius2
    array *= (ramp * vignette)[..., None]
    noise = np.random.default_rng(rng.getrandbits(32))
    array += noise.normal(0.0, rng.uniform(1.5, 3.0), array.shape)
    photo = Image.fromarray(np.clip(array, 0, 255).astype("uint8"), "RGB")

    camera_jpeg = io.BytesIO()
    photo.save(camera_jpeg, format="JPEG", quality=rng.randrange(88, 96),
               optimize=False, progressive=False)
    return Image.open(io.BytesIO(camera_jpeg.getvalue())).convert("RGB")


def _screenshot(image, rng):
    """Rescale, rotate slightly and add screen-ish artefacts (moiré + bezel)."""

    small = image.resize((SIZE[0] // 2, SIZE[1] // 2), Image.BILINEAR).resize(SIZE, Image.NEAREST)
    rotated = small.rotate(rng.uniform(-1.5, 1.5), resample=Image.BILINEAR, fillcolor=(12, 12, 14))
    moire = Image.new("RGB", SIZE, (0, 0, 0))
    draw = ImageDraw.Draw(moire)
    step = rng.randrange(3, 6)
    for y in range(0, SIZE[1], step):
        draw.line([(0, y), (SIZE[0], y)], fill=(26, 26, 26))
    screen = Image.blend(rotated, Image.blend(rotated, moire, 0.35), 0.6)
    frame = ImageDraw.Draw(screen)
    frame.rectangle([0, 0, SIZE[0] - 1, SIZE[1] - 1], outline=(10, 10, 12), width=rng.randrange(3, 7))
    return screen.filter(ImageFilter.GaussianBlur(0.4))


def _save(image, path, quality):
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="JPEG", quality=quality, optimize=False, progressive=False)


def generate(out_dir, seed):
    """Write every fixture image plus manifest.json; return the manifest entries."""

    sources = _sources()
    rng = random.Random(seed)
    entries = []

    for tamper_class in CLASSES:
        for index in range(PER_CLASS):
            source = sources[(index * 3 + CLASSES.index(tamper_class)) % len(sources)]
            image = _base(source)
            regions = []
            quality = 78

            if tamper_class == "splice":
                donor = _base(sources[(index * 5 + 1) % len(sources)])
                regions = _splice(image, donor, rng)
            elif tamper_class == "clone_stamp":
                regions = _clone_stamp(image, rng)
            elif tamper_class == "recompression":
                buffer_path = out_dir / ".tmp_recompress.jpg"
                _save(image, buffer_path, 95)
                image = Image.open(buffer_path).convert("RGB")
                buffer_path.unlink()
                quality = rng.choice((45, 55, 65))
                regions = [[0, 0, SIZE[0], SIZE[1]]]
            else:
                image = _screenshot(image, rng)
                regions = [[0, 0, SIZE[0], SIZE[1]]]

            name = "%s/tampered_%s_%02d.jpg" % (tamper_class, tamper_class, index)
            _save(image, out_dir / name, quality)
            entries.append({
                "file": name,
                "tampered": True,
                "tamper_types": [tamper_class],
                "regions": regions,
                "tamper_class": tamper_class,
                "source": str(source.relative_to(DOCS_MANIFEST.parent.parent)),
                "provenance": "synthetic",
                "notes": NOTES,
            })

            control_source = sources[(index * 7 + CLASSES.index(tamper_class) + 2) % len(sources)]
            control_name = "%s/genuine_%s_%02d.jpg" % (tamper_class, tamper_class, index)
            _save(_base(control_source), out_dir / control_name, 78)
            entries.append({
                "file": control_name,
                "tampered": False,
                "tamper_types": [],
                "regions": [],
                "tamper_class": tamper_class,
                "source": str(control_source.relative_to(DOCS_MANIFEST.parent.parent)),
                "provenance": "synthetic",
                "notes": NOTES + " (genuine control)",
            })

    # photographed tier: its own RNG stream so adding it (or reseeding it)
    # never disturbs the flat-tier fixtures above — those stay byte-identical
    photo_rng = random.Random(seed + 1)
    for tamper_class in PHOTO_CLASSES:
        for index in range(PER_CLASS):
            source = sources[(index * 3 + PHOTO_CLASSES.index(tamper_class)) % len(sources)]
            photo = _capture(_base(source), photo_rng)

            if tamper_class == "photo_splice":
                donor = _capture(_base(sources[(index * 5 + 1) % len(sources)]), photo_rng)
                regions = _splice(photo, donor, photo_rng)
            else:
                regions = _clone_stamp(photo, photo_rng)

            name = "%s/tampered_%s_%02d.jpg" % (tamper_class, tamper_class, index)
            _save(photo, out_dir / name, 78)
            entries.append({
                "file": name,
                "tampered": True,
                "tamper_types": [tamper_class],
                "regions": regions,
                "tamper_class": tamper_class,
                "source": str(source.relative_to(DOCS_MANIFEST.parent.parent)),
                "provenance": "synthetic",
                "notes": PHOTO_NOTES,
            })

            control_source = sources[(index * 7 + PHOTO_CLASSES.index(tamper_class) + 2) % len(sources)]
            control_name = "%s/genuine_%s_%02d.jpg" % (tamper_class, tamper_class, index)
            _save(_capture(_base(control_source), photo_rng), out_dir / control_name, 78)
            entries.append({
                "file": control_name,
                "tampered": False,
                "tamper_types": [],
                "regions": [],
                "tamper_class": tamper_class,
                "source": str(control_source.relative_to(DOCS_MANIFEST.parent.parent)),
                "provenance": "synthetic",
                "notes": PHOTO_NOTES + " (genuine control)",
            })

    manifest_path = out_dir / "manifest.json"
    with manifest_path.open("w", encoding="utf-8") as manifest_file:
        json.dump(entries, manifest_file, indent=2, ensure_ascii=False)
        manifest_file.write("\n")
    return entries


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=FIXTURES_ROOT, help="output directory")
    parser.add_argument("--seed", type=int, default=20260819, help="RNG seed (fixed = reproducible)")
    args = parser.parse_args(argv)

    entries = generate(args.out.resolve(), args.seed)
    tampered = sum(1 for entry in entries if entry["tampered"])
    print("wrote %d images (%d tampered, %d genuine) to %s"
          % (len(entries), tampered, len(entries) - tampered, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
