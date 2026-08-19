#!/usr/bin/env python3
"""Regenerate the synthetic eval fixture images (e2e/fixtures/docs/).

Deterministic: same manifest in, byte-stable layout out (no randomness).
Every card is unmistakably fake — SYNTHETIC banners, fictional values — and
every doc type carries the marker text the app's wrong-document gate keys on
(services/api/app/extraction.py DOC_MARKERS):

  bd_nid_smart / bd_nid_old  ->  "BANGLADESH NATIONAL ID"      ("national id")
  bd_dl                      ->  "DRIVING LICENCE" + "BRTA"
  passport                   ->  "PASSPORT" + an MRZ line with "<<"

Quality tiers degrade the finished card: blur = gaussian, glare = white hot
band, crop = the card shifted so an edge is cut off. Run from anywhere:

  python e2e/fixtures/generate_docs.py   # rewrites all images in the manifest
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent / "docs"
W, H = 400, 260

STYLE = {
    "bd_nid_smart": {"band": (10, 106, 94), "bg": (232, 244, 242), "title": "BANGLADESH NATIONAL ID", "tag": "SMART NID"},
    "bd_nid_old": {"band": (150, 82, 34), "bg": (247, 240, 227), "title": "BANGLADESH NATIONAL ID", "tag": "NID"},
    "passport": {"band": (78, 60, 112), "bg": (240, 237, 246), "title": "PASSPORT", "tag": "P"},
    "bd_dl": {"band": (16, 96, 148), "bg": (232, 240, 250), "title": "BANGLADESH DRIVING LICENCE", "tag": "BRTA"},
}

FONT_CANDIDATES = [
    "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
]


def _font(size: int):
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _portrait(draw: ImageDraw.ImageDraw, x: int, y: int, band: tuple) -> None:
    draw.rectangle([x, y, x + 86, y + 110], fill=(240, 236, 228), outline=(160, 160, 160))
    draw.ellipse([x + 28, y + 14, x + 58, y + 44], fill=(224, 172, 140))  # face
    draw.arc([x + 28, y + 10, x + 58, y + 30], 180, 360, fill=(90, 60, 40), width=6)  # hair
    # shoulders in the doc's accent so each type's colour signature stays pure
    draw.polygon([(x + 16, y + 108), (x + 43, y + 52), (x + 70, y + 108)], fill=band)


def _card(doc_type: str, side: str, serial: str) -> Image.Image:
    s = STYLE[doc_type]
    img = Image.new("RGB", (W, H), (240, 242, 244))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, W - 8, H - 8], radius=10, fill=s["bg"], outline=s["band"], width=2)
    d.rectangle([12, 14, W - 12, 40], fill=s["band"])
    d.text((22, 20), s["title"], font=_font(13), fill=(255, 255, 255))
    d.text((W - 60, 20), side.upper(), font=_font(11), fill=(255, 255, 255))
    d.rectangle([12, 44, W - 12, 62], fill=s["band"])
    d.text((22, 48), "SYNTHETIC EVAL SAMPLE ▪ NOT A REAL DOCUMENT", font=_font(10), fill=(255, 255, 255))
    small, label = _font(10), _font(11)

    if side == "front":
        _portrait(d, 24, 76, s["band"])
        fields = [("NAME", "TEST APPLICANT"), ("ID NO.", serial), ("DOB", "01 JAN 1990"), ("STATUS", "FICTIONAL")]
        y = 78
        for name, value in fields[: 3 if doc_type == "passport" else 4]:
            d.text((185, y), name, font=small, fill=s["band"])
            d.text((185, y + 12), value, font=label, fill=(40, 40, 40))
            y += 34
        if doc_type == "passport":
            # MRZ zone: the "<<" filler is itself a doc marker (extraction.py)
            d.text((22, 206), f"P<SYNTHETIC<<TEST<APPLICANT<{serial.replace('-', '<')}<<<", font=_font(12), fill=(40, 40, 40))
            d.text((22, 226), "SYNTHETIC<MRZ<ZONE<<NOT<A<REAL<DOCUMENT<<<<", font=_font(12), fill=(40, 40, 40))
        else:
            d.rectangle([288, 190, W - 24, 226], outline=(120, 120, 120))
            d.text((296, 194), "SYNTHETIC", font=small, fill=(60, 60, 60))
            d.text((296, 208), "NO DATA", font=small, fill=(60, 60, 60))
            if doc_type == "bd_dl":
                d.text((185, 230), "ISSUED BY BRTA ▪ SYNTHETIC", font=small, fill=s["band"])
    else:
        d.text((22, 72), f"REVERSE SIDE ▪ {s['tag']} ▪ SYNTHETIC SECURITY GRAPHICS", font=small, fill=s["band"])
        # deterministic QR-ish block keyed off the serial
        seed = sum(ord(c) * (i + 1) for i, c in enumerate(serial))
        # checkerboard-dominant so the side detector's 2-D alternation survives blur
        for row in range(6):
            for col in range(8):
                if (row + col) % 2 == 0 and (seed >> ((row * 8 + col) % 29)) & 3 != 0:
                    d.rectangle([30 + col * 16, 96 + row * 16, 44 + col * 16, 110 + row * 16], fill=(15, 15, 15))
        y = 96
        for i in range(1, 6):
            d.text((150, y), f"FIELD{i:02d}  SYNTHETIC VALUE", font=small, fill=(60, 60, 60))
            y += 18
        d.rectangle([24, 228, W - 24, 246], outline=s["band"])
        d.text((36, 231), "NO REAL APPLICANT INFORMATION ▪ EVAL FIXTURE", font=small, fill=(40, 40, 40))
    return img


def _apply_tier(img: Image.Image, tier: str, index: int) -> Image.Image:
    if tier == "blur":
        return img.filter(ImageFilter.GaussianBlur(1.8 + (index % 2) * 0.6))
    if tier == "glare":
        glare = Image.new("L", (W, H), 0)
        gd = ImageDraw.Draw(glare)
        x = 60 + (index % 4) * 70
        gd.ellipse([x, -40, x + 220, H - 60], fill=170)
        glare = glare.filter(ImageFilter.GaussianBlur(28))
        return Image.composite(Image.new("RGB", (W, H), (255, 255, 255)), img, glare)
    if tier == "crop":
        dx, dy = 30 + (index % 3) * 18, 16 + (index % 2) * 14
        shifted = Image.new("RGB", (W, H), (240, 242, 244))
        shifted.paste(img.resize((W + 60, H + 40)), (-dx, -dy))
        return shifted
    return img


def main() -> int:
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for entry in manifest:
        stem = Path(entry["file"]).stem
        serial = f"BD-SYNTH-{sum(ord(c) * (i + 1) for i, c in enumerate(stem)) % 10000:04d}"
        index = int(stem.rsplit("_", 1)[-1])
        img = _card(entry["doc_type"], entry["side"], serial)
        img = _apply_tier(img, entry["quality_tier"], index)
        out = ROOT / entry["file"]
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
    print(f"regenerated {len(manifest)} images under {ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
