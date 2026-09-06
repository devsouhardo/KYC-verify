#!/usr/bin/env python3
"""Regenerate the synthetic eval fixture images (e2e/fixtures/docs/).

Deterministic: same manifest in, byte-stable layout out (no randomness).
Every card is unmistakably fake — SYNTHETIC banners, fictional values — and
every doc type carries the marker text the app's wrong-document gate keys on
(services/api/app/extraction.py DOC_MARKERS):

  bd_nid_smart / bd_nid_old  ->  "BANGLADESH NATIONAL ID"      ("national id")
  bd_dl                      ->  "DRIVING LICENCE" + "BRTA"
  passport                   ->  "PASSPORT" + an MRZ line with "<<"
  ph_philid / id_ktp / ...   ->  the entry's own Latin marker (STYLE below)

Marker text is Latin-only on purpose: the fonts these images are drawn with
carry no Bangla, Devanagari or Arabic glyphs, so each entry's non-Latin marker
is represented by its Latin counterpart from the same registry entry.

Each card's accent band is the colour the classifier keys on, and the
classifier reads it from `classify_hints.accent` in the registry — so the band
here and the reference there must stay the same colour. `test_classify.py`
measures the fixtures back and fails if the two drift apart.

Quality tiers degrade the finished card: blur = gaussian, glare = white hot
band, crop = the card shifted so an edge is cut off. Run from anywhere:

  python e2e/fixtures/generate_docs.py   # rewrites all images in the manifest
  python e2e/fixtures/generate_docs.py --wave2 e2e/fixtures/docs-wave2   # G11.6 twins (eval only)
"""

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent / "docs"
W, H = 400, 260

# app.doc_quality counts pixels at or above this luminance as blown-out glare.
GLARE_LUMA = 245


def _luma(rgb: tuple) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


# Basis of the plane chromaticities live in, matching app.classify: a card's
# identity to the offline classifier is the angle of its accent around neutral
# grey, so a new document is placed by choosing an unused angle.
_E1 = (2**-0.5, -(2**-0.5), 0.0)
_E2 = (6**-0.5, 6**-0.5, -2 * 6**-0.5)


def _hue_of(rgb: tuple) -> float:
    """The angle app.classify measures for this colour (same basis, same maths)."""
    total = sum(rgb)
    residual = [c / total - 1 / 3 for c in rgb]
    x = sum(a * b for a, b in zip(residual, _E1))
    y = sum(a * b for a, b in zip(residual, _E2))
    return math.degrees(math.atan2(y, x)) % 360.0


def colours(hue: float, hue2: float | None = None) -> dict:
    """(band, bg[, band2]) for a card whose accent sits at `hue` degrees.

    `hue2` (G11.6) is a second ink colour, painted on the card's sub-band so
    the classifier's second hue peak has something to find: two documents may
    then share a primary hue and still be told apart. Derived here for the same
    reason the first colour is — a hand-picked pair drifts silently.

    Derived rather than hand-picked, because both of the ways a hand-picked
    pair goes wrong are silent: a band too close to a neighbour's angle only
    shows up as an eval regression, and a background bright enough to read as
    blown-out glare only shows up as a capture-quality failure in another
    service. The background is a pale wash of the same hue, held well under
    GLARE_LUMA so the clean tier stays clean."""
    def band_for(angle: float) -> tuple:
        t = math.radians(angle)
        chroma = [1 / 3 + 0.16 * (math.cos(t) * _E1[i] + math.sin(t) * _E2[i]) for i in range(3)]
        return tuple(max(8, min(200, round(c * 300))) for c in chroma)

    band = band_for(hue)
    bg = tuple(round(c + (238 - c) * 0.94) for c in band)
    out = {"band": band, "bg": bg}
    if hue2 is not None:
        out["band2"] = band_for(hue2)
    return out


STYLE = {
    "bd_nid_smart": {"band": (10, 106, 94), "bg": (232, 244, 242), "title": "BANGLADESH NATIONAL ID", "tag": "SMART NID"},
    "bd_nid_old": {"band": (150, 82, 34), "bg": (247, 240, 227), "title": "BANGLADESH NATIONAL ID", "tag": "NID"},
    "passport": {"band": (78, 60, 112), "bg": (240, 237, 246), "title": "PASSPORT", "tag": "P"},
    "bd_dl": {"band": (16, 96, 148), "bg": (232, 240, 250), "title": "BANGLADESH DRIVING LICENCE", "tag": "BRTA"},
    # G11.2 wave 1, batch 1. Band hues are spaced ~30 degrees apart around
    # neutral grey; that spacing, not the exact colour, is what keeps the
    # classifier's nearest-hue match unambiguous as the catalogue grows.
    "ph_philid": {"band": (135, 128, 67), "bg": (240, 239, 226), "title": "REPUBLIKA NG PILIPINAS", "tag": "PHILSYS"},
    "id_ktp": {"band": (115, 145, 71), "bg": (236, 241, 228), "title": "PROVINSI ▪ KARTU TANDA PENDUDUK", "tag": "NIK"},
    "vn_cccd": {"band": (92, 153, 85), "bg": (232, 242, 231), "title": "SOCIALIST REPUBLIC OF VIET NAM", "tag": "CCCD"},
    "in_aadhaar": {"band": (75, 149, 105), "bg": (230, 242, 235), "title": "AADHAAR", "tag": "UIDAI"},
    "pk_cnic": {"band": (125, 67, 137), "bg": (241, 230, 243), "title": "NATIONAL IDENTITY CARD", "tag": "NADRA"},
    # G11.2 wave 1, batch 2.
    "ng_nin": {**colours(70), "title": "FEDERAL REPUBLIC OF NIGERIA", "tag": "NIN"},
    "ke_nid": {**colours(99), "title": "REPUBLIC OF KENYA", "tag": "ID"},
    "eg_nid": {**colours(129), "title": "ARAB REPUBLIC OF EGYPT", "tag": "NID"},
    "mx_ine": {**colours(159), "title": "INSTITUTO NACIONAL ELECTORAL", "tag": "INE"},
    "br_rg": {**colours(188), "title": "REPUBLICA FEDERATIVA DO BRASIL", "tag": "RG"},
    # G11.2 wave 1, batch 3.
    "co_cedula": {**colours(218), "title": "REPUBLICA DE COLOMBIA", "tag": "CC"},
    "tr_kimlik": {**colours(252), "title": "TURKIYE CUMHURIYETI", "tag": "TCKK"},
    "sa_nid": {**colours(271), "title": "KINGDOM OF SAUDI ARABIA", "tag": "NID"},
    "ae_eid": {**colours(306), "title": "UNITED ARAB EMIRATES", "tag": "EID"},
    "my_mykad": {**colours(337), "title": "MALAYSIA ▪ KAD PENGENALAN", "tag": "MYKAD"},
    # G11.2 wave 1, batch 4.
    "th_nid": {**colours(352), "title": "THAI NATIONAL ID CARD", "tag": "NID"},
    "gh_card": {**colours(7), "title": "REPUBLIC OF GHANA", "tag": "GHA"},
    "tz_nid": {**colours(22), "title": "UNITED REPUBLIC OF TANZANIA", "tag": "NIDA"},
    "et_fayda": {**colours(37), "title": "FEDERAL DEMOCRATIC REP. ETHIOPIA", "tag": "FAYDA"},
}


def _twin(base: str, offset: float = 150.0) -> dict:
    """G11.3 wave 2: the circle is full at wave 1's single-accent spacing, so
    every wave-2 document is a two-accent card sharing a wave-1 primary hue
    exactly, with its second ink `offset` degrees round. Not 120° or 240°:
    the classifier matches a pair order-free, so {h, h+240} is the same pair
    as {h+240, h+360} — a collision with the G11.6 twin experiment's +120°
    (`--wave2`) — and 180° makes any two bases 180° apart collide with each
    other. 150° keeps every wave-2 pair ≥ 30° from every twin and ≥ 60° from
    every other wave-2 pair. Derived, not hand-picked, for the same reason
    `colours` is: a drift here shows up only as an eval regression."""
    hue = _hue_of(tuple(STYLE[base]["band"]))
    return colours(hue, (hue + offset) % 360)


# G11.3 wave 2: non-government classes (address or status, not identity).
STYLE.update({
    "utility_bill": {**_twin("bd_nid_smart"), "title": "ELECTRICITY UTILITY BILL ▪ ACCOUNT NUMBER", "tag": "BILL"},
    "refugee_card": {**_twin("bd_nid_old"), "title": "UNHCR REFUGEE REGISTRATION CARD", "tag": "UNHCR"},
    "tribal_certificate": {**_twin("bd_dl"), "title": "TRIBAL / INDIGENOUS COMMUNITY CERTIFICATE", "tag": "TRIBAL"},
    # G11.3 wave 2, batch 1.
    "lk_nic": {**_twin("passport"), "title": "SRI LANKA NATIONAL IDENTITY CARD", "tag": "NIC"},
    "np_nid": {**_twin("ph_philid"), "title": "NEPAL NATIONAL IDENTITY CARD", "tag": "NIN"},
    "mm_nrc": {**_twin("id_ktp"), "title": "MYANMAR NATIONAL REGISTRATION", "tag": "NRC"},
    "kh_nid": {**_twin("vn_cccd"), "title": "KINGDOM OF CAMBODIA ▪ KHMER ID", "tag": "KID"},
    "ug_nid": {**_twin("in_aadhaar"), "title": "REPUBLIC OF UGANDA ▪ NATIONAL ID", "tag": "NIRA"},
    # G11.3 wave 2, batch 2.
    "rw_nid": {**_twin("pk_cnic"), "title": "REPUBLIC OF RWANDA ▪ INDANGAMUNTU", "tag": "NIDA"},
    "za_smart_id": {**_twin("ng_nin"), "title": "REPUBLIC OF SOUTH AFRICA ▪ ID", "tag": "RSA"},
    "ma_cnie": {**_twin("ke_nid"), "title": "ROYAUME DU MAROC ▪ CNIE", "tag": "CNIE"},
    "jo_nid": {**_twin("eg_nid"), "title": "HASHEMITE KINGDOM OF JORDAN ▪ ID", "tag": "JO"},
    "iq_nid": {**_twin("mx_ine"), "title": "REPUBLIC OF IRAQ ▪ NATIONAL CARD", "tag": "IQ"},
    # G11.3 wave 2, batch 3.
    "qa_qid": {**_twin("br_rg"), "title": "STATE OF QATAR ▪ ID CARD", "tag": "QID"},
    "kw_civil_id": {**_twin("co_cedula"), "title": "STATE OF KUWAIT ▪ CIVIL ID", "tag": "PACI"},
    "om_id": {**_twin("tr_kimlik"), "title": "SULTANATE OF OMAN ▪ IDENTITY CARD", "tag": "ROP"},
    "ar_dni": {**_twin("sa_nid"), "title": "REPUBLICA ARGENTINA ▪ DNI", "tag": "DNI"},
    "pe_dni": {**_twin("ae_eid"), "title": "REPUBLICA DEL PERU ▪ DNI", "tag": "RENIEC"},
    # G11.3 wave 2, batch 4.
    "cl_cedula": {**_twin("my_mykad"), "title": "REPUBLICA DE CHILE ▪ CEDULA", "tag": "RUN"},
    "ec_cedula": {**_twin("th_nid"), "title": "REPUBLICA DEL ECUADOR ▪ CEDULA", "tag": "CI"},
    "gt_dpi": {**_twin("gh_card"), "title": "REPUBLICA DE GUATEMALA ▪ DPI", "tag": "RENAP"},
    "do_cedula": {**_twin("tz_nid"), "title": "REPUBLICA DOMINICANA ▪ CEDULA", "tag": "JCE"},
    "uz_id": {**_twin("et_fayda"), "title": "REPUBLIC OF UZBEKISTAN ▪ ID CARD", "tag": "UZ"},
})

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
    # The sub-band is where a second accent lives (G11.6): near the top, so
    # the crop tier — which cuts the bottom and right — keeps most of it.
    d.rectangle([12, 44, W - 12, 62], fill=s.get("band2", s["band"]))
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
        if doc_type == "ph_philid":
            d.text((185, 230), "PHILSYS ▪ SYNTHETIC", font=small, fill=s["band"])
        if doc_type == "id_ktp":
            d.text((185, 230), "NOMOR INDUK KEPENDUDUKAN", font=small, fill=s["band"])
        if doc_type == "in_aadhaar":
            d.text((185, 230), "AADHAAR ▪ UIDAI ▪ SYNTHETIC", font=small, fill=s["band"])
        if doc_type == "pk_cnic":
            d.text((185, 230), "NADRA ▪ SYNTHETIC", font=small, fill=s["band"])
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
        # QR-ish block: a full checkerboard, every cell painted. The side
        # detector reads 2-D alternation, and thinning the grid off the serial
        # (as this once did) left some backs sparse enough to read as fronts —
        # a coin flip per specimen, which is not what a fixture is for. The
        # serial's variation belongs in the text below, not in the one feature
        # the classifier keys on.
        for row in range(6):
            for col in range(8):
                if (row + col) % 2 == 0:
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
        # Keep the whole hot spot on the card: at W=400 an ellipse 220 wide has
        # to start at or before 180, or the highest index paints most of its
        # glare into the margin and the "glare" tier quietly stops degrading.
        x = 20 + (index % 4) * 50
        # Bright enough that the hot spot saturates over card background rather
        # than merely lightening it: the capture-quality gate counts pixels at
        # 245+, so a softer wash leaves a "glare" specimen grading as clean
        # wherever it happens to fall over darker artwork.
        gd.ellipse([x, -40, x + 220, H - 60], fill=210)
        glare = glare.filter(ImageFilter.GaussianBlur(28))
        return Image.composite(Image.new("RGB", (W, H), (255, 255, 255)), img, glare)
    if tier == "crop":
        dx, dy = 30 + (index % 3) * 18, 16 + (index % 2) * 14
        shifted = Image.new("RGB", (W, H), (240, 242, 244))
        shifted.paste(img.resize((W + 60, H + 40)), (-dx, -dy))
        return shifted
    return img


# ---- G11.6 experiment set: fifteen two-accent twins of wave-1 documents -----
#
# Each twin keeps its wave-1 document's primary hue exactly and adds a second
# accent 120° away. That is the hardest case a second feature has to solve —
# a new document whose one colour collides with an existing one — and it is
# generated, not hand-picked, so the pairing cannot drift. The twins live
# outside services/api/app/registry (they are not products), so they never
# reach the production prompt; the eval loads them with --registry-extra.
TWIN_OF = ("ph_philid", "id_ktp", "vn_cccd", "in_aadhaar", "pk_cnic", "ng_nin", "ke_nid", "eg_nid",
           "mx_ine", "br_rg", "co_cedula", "tr_kimlik", "sa_nid", "ae_eid", "my_mykad")
TIERS = ("clean", "blur", "glare", "crop")


def wave2_experiment(out: Path, registry_dir: Path) -> int:
    """Write the twins' registry entries, manifest and images under `out`."""
    (out / "registry").mkdir(parents=True, exist_ok=True)
    manifest = []
    for base in TWIN_OF:
        entry = json.loads((registry_dir / f"{base}.json").read_text())
        hue = _hue_of(tuple(STYLE[base]["band"]))
        style = {**colours(hue, (hue + 120) % 360), "title": STYLE[base]["title"], "tag": "TWIN"}
        twin = f"x2_{base}"
        STYLE[twin] = style
        (out / "registry" / f"{twin}.json").write_text(json.dumps({
            **entry, "id": twin, "name": f"Two-accent twin of {entry['name']} (eval experiment)",
            "enabled": False,
            "classify_hints": {**(entry.get("classify_hints") or {}), "accent": list(style["band"]), "accent2": list(style["band2"])},
        }, indent=1) + "\n")
        for side in entry["sides"]:
            for tier in TIERS:
                for index in range(2):
                    manifest.append({
                        "file": f"{twin}/{twin}_{side}_{tier}_{index:02d}.png", "doc_type": twin,
                        "country": entry["country"], "side": side, "quality_tier": tier,
                        "notes": "synthetic twin for the G11.6 second-accent eval — no real applicant data",
                        "provenance": "synthetic",
                    })
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    _render(manifest, out)
    return len(manifest)


def _render(manifest: list, root: Path) -> None:
    for entry in manifest:
        stem = Path(entry["file"]).stem
        serial = f"BD-SYNTH-{sum(ord(c) * (i + 1) for i, c in enumerate(stem)) % 10000:04d}"
        index = int(stem.rsplit("_", 1)[-1])
        img = _card(entry["doc_type"], entry["side"], serial)
        img = _apply_tier(img, entry["quality_tier"], index)
        out = root / entry["file"]
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)


def manifest_entries(doc_id: str, country: str, sides: list[str]) -> list[dict]:
    """Sixteen specimens per document, the wave-1 shape: four tiers, split
    across the sides the registry lists (two per side and tier, or four for a
    single-sided document like a passport or a bill)."""
    per_tier = 4 // len(sides)
    # The index runs on across the sides within a tier (front 00 01, back 02
    # 03), as wave 1's did: it also picks the glare position, and a back whose
    # hot spot lands on the QR block reads as a front.
    return [
        {
            "file": f"{doc_id}/{doc_id}_{side}_{tier}_{i * per_tier + index:02d}.png", "doc_type": doc_id,
            "country": country, "side": side, "quality_tier": tier,
            "notes": "synthetic, generated for eval harness — no real applicant data",
            "provenance": "synthetic",
        }
        for tier in TIERS for i, side in enumerate(sides) for index in range(per_tier)
    ]


def main() -> int:
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "--add":
        # A new registry entry's fixtures: append its sixteen manifest rows
        # (skipping any it already has) and re-render everything.
        registry_dir = ROOT.parents[2] / "services" / "api" / "app" / "registry"
        manifest = json.loads((ROOT / "manifest.json").read_text())
        have = {m["doc_type"] for m in manifest}
        for doc_id in sys.argv[2:]:
            if doc_id in have:
                continue
            entry = json.loads((registry_dir / f"{doc_id}.json").read_text())
            manifest += manifest_entries(doc_id, entry["country"], entry["sides"])
        (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        sys.argv = sys.argv[:1]
        return main()
    if len(sys.argv) > 2 and sys.argv[1] == "--wave2":
        out = Path(sys.argv[2])
        registry_dir = ROOT.parents[2] / "services" / "api" / "app" / "registry"
        n = wave2_experiment(out, registry_dir)
        print(f"generated {n} twin images + {len(TWIN_OF)} registry entries under {out}")
        return 0
    manifest = json.loads((ROOT / "manifest.json").read_text())
    styled = {entry["doc_type"] for entry in manifest} - set(STYLE)
    if styled:
        raise SystemExit(f"manifest names doc types with no STYLE entry: {sorted(styled)}")
    # A card whose background is bright enough to count as a blown-out pixel
    # fails the capture-quality gate's glare axis on its own clean tier, which
    # shows up as a baffling test failure three services away. Catch it here.
    blown = {doc: bg for doc, style in STYLE.items()
             if _luma(bg := style["bg"]) >= GLARE_LUMA}
    if blown:
        raise SystemExit(
            f"background too bright (>= {GLARE_LUMA} luma, reads as glare): {blown}"
        )
    _render(manifest, ROOT)
    print(f"regenerated {len(manifest)} images under {ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
