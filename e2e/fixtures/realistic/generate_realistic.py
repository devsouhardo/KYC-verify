#!/usr/bin/env python3
"""Generate the realistic synthetic fixture set (e2e/fixtures/realistic/).

Photoreal-leaning renders of the four supported doc types — real layout
proportions, Bangla text (Noto Sans Bengali via raqm), guilloche background,
ghost portrait, scannable QR/barcodes, GAN-generated portraits — plus selfie
variants for face-match pairs. Every image carries a SPECIMEN watermark and
fictional data; the portraits are of people who do not exist.

Two quality tiers per document:
  clean     — the flat render
  captured  — the render pushed through the shared phone-capture simulation
              (capture_sim.py, same camera model as the tamper set)

This set is for evals against the real models (face container, Gemini/DocAI)
— the e2e CI gate keeps using e2e/fixtures/docs, whose renders the offline
classifier and doc-quality thresholds are byte-tuned against. Nothing in CI
depends on regenerating this set.

Deterministic given the committed faces/: same seed in, same bytes out.
Requires Pillow + numpy + qrcode (dev-time only: pip install qrcode).

  .venv/bin/python e2e/fixtures/realistic/generate_realistic.py
"""

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from capture_sim import capture  # noqa: E402

CARD = (1050, 660)        # ID-1 at ~2x print resolution
PASSPORT_PAGE = (1050, 740)
SEED = 20260819

BN_FONT = "/usr/share/fonts/noto/NotoSansBengali-Regular.ttf"
BN_FONT_BOLD = "/usr/share/fonts/noto/NotoSansBengali-Bold.ttf"
EN_FONT = "/usr/share/fonts/liberation/LiberationSans-Regular.ttf"
EN_FONT_BOLD = "/usr/share/fonts/liberation/LiberationSans-Bold.ttf"
MONO_FONT = "/usr/share/fonts/liberation/LiberationMono-Bold.ttf"

# Fictional identities; identity i wears faces/face_0i.jpg.
IDENTITIES = [
    {"bn": "আরিফা খাতুন", "en": "ARIFA KHATUN", "father": "মোঃ আব্দুল করিম", "mother": "রাহেলা বেগম",
     "dob": "05 Mar 1992", "nid": "6012345678", "blood": "B+", "sex": "F"},
    {"bn": "সালমা আক্তার", "en": "SALMA AKTER", "father": "মোঃ শফিকুল ইসলাম", "mother": "মমতাজ বেগম",
     "dob": "12 Nov 1988", "nid": "7823456789", "blood": "O+", "sex": "F"},
    {"bn": "নুসরাত জাহান", "en": "NUSRAT JAHAN", "father": "মোঃ আলমগীর হোসেন", "mother": "শিরিন আক্তার",
     "dob": "23 Jul 1995", "nid": "5934567890", "blood": "A+", "sex": "F"},
    {"bn": "সুমাইয়া ইসলাম", "en": "SUMAIYA ISLAM", "father": "মোঃ নজরুল ইসলাম", "mother": "ফরিদা ইয়াসমিন",
     "dob": "17 Feb 1990", "nid": "8145678901", "blood": "AB+", "sex": "F"},
    {"bn": "মোঃ তানভীর আহমেদ", "en": "MD TANVIR AHMED", "father": "মোঃ আবুল কালাম", "mother": "নাসিমা বেগম",
     "dob": "30 Sep 1985", "nid": "4256789012", "blood": "B-", "sex": "M"},
    {"bn": "ফারহানা রহমান", "en": "FARHANA RAHMAN", "father": "মোঃ মিজানুর রহমান", "mother": "সুলতানা রাজিয়া",
     "dob": "08 Jun 1993", "nid": "9367890123", "blood": "O-", "sex": "F"},
]
ADDRESS_BN = ["বাসা/হোল্ডিং: ১২৩, গ্রাম/রাস্তা: কাল্পনিকপুর,", "ডাকঘর: পরীক্ষাপাড়া - ১২০৭,", "ঢাকা সিটি কর্পোরেশন, ঢাকা।"]

# doc_type -> identity indices (2 documents each; passports are front-only)
DOC_IDENTITIES = {"bd_nid_smart": (0, 4), "bd_nid_old": (1, 5), "bd_dl": (2, 4), "passport": (3, 0)}

GREEN = (0, 106, 78)
DARK_RED = (140, 26, 38)
INK = (35, 35, 45)


def _font(path, size):
    return ImageFont.truetype(path, size)


def _digest(*parts) -> bytes:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()


def _guilloche(img, color, seed_key, region=None):
    """Interfering sine curves — the security-print background texture."""
    x0, y0, x1, y1 = region or (0, 0, img.width, img.height)
    d = ImageDraw.Draw(img)
    dig = _digest("guilloche", seed_key)
    for c in range(7):
        amp = 8 + dig[c] % 18
        period = 60 + dig[c + 7] % 90
        phase = dig[c + 14] % 100
        yc = y0 + (y1 - y0) * (c + 1) / 8
        pts = []
        for x in range(x0, x1, 4):
            import math
            y = yc + amp * math.sin((x + phase) / period * 2 * math.pi) \
                   + amp * 0.5 * math.sin((x + phase * 2) / (period * 0.37) * 2 * math.pi)
            pts.append((x, y))
        d.line(pts, fill=color, width=1)


def _specimen(img):
    """Diagonal translucent SPECIMEN watermark — the official way sample
    documents are marked; keeps the render unmistakably non-genuine."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f = _font(EN_FONT_BOLD, img.width // 9)
    d.text((img.width // 2, img.height // 2), "SPECIMEN", font=f, fill=(120, 120, 130, 46), anchor="mm")
    layer = layer.rotate(18, resample=Image.BILINEAR, center=(img.width // 2, img.height // 2))
    out = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    d = ImageDraw.Draw(out)
    d.text((img.width - 14, img.height - 10), "SYNTHETIC SPECIMEN — NOT A REAL DOCUMENT",
           font=_font(EN_FONT, 13), fill=(150, 150, 155), anchor="rs")
    return out


def _face(index) -> Image.Image:
    return Image.open(ROOT / "faces" / f"face_{index:02d}.jpg").convert("RGB")


def _portrait(index, w, h) -> Image.Image:
    """Formal 3:4-ish crop of the GAN headshot."""
    face = _face(index)
    fw, fh = face.size
    cw = int(fh * w / h)
    return face.crop(((fw - cw) // 2, 0, (fw + cw) // 2, fh)).resize((w, h), Image.LANCZOS)


def _ghost(index, w, h) -> Image.Image:
    g = _portrait(index, w, h).convert("L")
    g = ImageEnhance.Brightness(g).enhance(1.55)
    g = ImageEnhance.Contrast(g).enhance(0.5)
    return g.convert("RGB")


def _qr(data, size) -> Image.Image:
    import qrcode
    qr = qrcode.QRCode(border=1, box_size=4)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((size, size), Image.NEAREST)


def _barcode(d, x, y, w, h, seed_key):
    """Deterministic Code128-looking 1D barcode strip."""
    dig = _digest("barcode", seed_key) * 4
    cx = x
    i = 0
    while cx < x + w - 4:
        bar = 2 + dig[i % len(dig)] % 4
        gap = 2 + dig[(i + 1) % len(dig)] % 3
        d.rectangle([cx, y, cx + bar, y + h], fill=(20, 20, 25))
        cx += bar + gap
        i += 2


def _emblem(d, cx, cy, r):
    """Simplified national-emblem roundel (water-lily motif, abstracted)."""
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GREEN, width=3)
    d.ellipse([cx - r + 6, cy - r + 6, cx + r - 6, cy + r - 6], outline=(190, 155, 60), width=2)
    d.ellipse([cx - r // 2, cy - r // 2, cx + r // 2, cy + r // 2], fill=(178, 34, 52))
    d.ellipse([cx - r // 5, cy - r // 5, cx + r // 5, cy + r // 5], fill=(245, 245, 240))


def _signature(d, x, y, w, seed_key):
    """A cursive-looking scribble."""
    import math
    dig = _digest("sig", seed_key)
    pts = []
    for i in range(0, w, 3):
        t = i / w
        y_off = 6 * math.sin(t * math.pi * (2 + dig[0] % 3) + dig[1]) + 3 * math.sin(t * 21 + dig[2])
        pts.append((x + i, y + y_off - 10 * math.exp(-((t - 0.2 - (dig[3] % 30) / 100) ** 2) * 40)))
    d.line(pts, fill=(30, 30, 80), width=2)


def _mrz_check(field: str) -> str:
    weights = (7, 3, 1)
    total = 0
    for i, ch in enumerate(field):
        if ch.isdigit():
            v = int(ch)
        elif ch.isalpha():
            v = ord(ch) - 55
        else:
            v = 0
        total += v * weights[i % 3]
    return str(total % 10)


def dual(d, xy, text, bn_font, en_font, fill, anchor="la"):
    """Draw mixed Bangla/Latin text: Noto Sans Bengali has no ASCII
    punctuation (':', '/', ',' render as tofu), so split into script runs and
    switch fonts per run."""
    runs = []
    for ch in text:
        is_bn = "ঀ" <= ch <= "৿"
        if runs and (ch == " " or is_bn == runs[-1][1]):
            runs[-1][0] += ch
        else:
            runs.append([ch, is_bn])
    x, y = xy
    total = sum((bn_font if is_bn else en_font).getlength(s) for s, is_bn in runs)
    if anchor[0] == "m":
        x -= total / 2
    elif anchor[0] == "r":
        x -= total
    vertical = anchor[1] if len(anchor) > 1 else "a"
    for s, is_bn in runs:
        f = bn_font if is_bn else en_font
        d.text((x, y), s, font=f, fill=fill, anchor="l" + vertical)
        x += f.getlength(s)


def _field(d, x, y, label, value, label_font, value_font, label_fill=(90, 95, 105), value_fill=INK):
    dual(d, (x, y), label, _font(BN_FONT, label_font.size), label_font, label_fill)
    d.text((x, y + label_font.size + 6), value, font=value_font, fill=value_fill)


# --- renderers ---------------------------------------------------------------

def render_nid(identity_index, side, smart=True) -> Image.Image:
    ident = IDENTITIES[identity_index]
    w, h = CARD
    bg = (238, 244, 240) if smart else (246, 241, 229)
    img = Image.new("RGB", (w, h), bg)
    _guilloche(img, (208, 226, 216) if smart else (226, 214, 192), f"nid{smart}{identity_index}{side}")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, w - 3, h - 3], radius=28, outline=(180, 190, 185), width=2)

    bn_hdr = _font(BN_FONT_BOLD, 34)
    bn = _font(BN_FONT, 27)
    bn_val = _font(BN_FONT_BOLD, 31)
    en = _font(EN_FONT, 22)
    en_bold = _font(EN_FONT_BOLD, 26)
    label = _font(EN_FONT, 20)

    if side == "front":
        _emblem(d, 74, 78, 46)
        d.text((136, 28), "গণপ্রজাতন্ত্রী বাংলাদেশ সরকার", font=bn_hdr, fill=GREEN)
        d.text((136, 78), "Government of the People's Republic of Bangladesh", font=en, fill=(70, 75, 85))
        if smart:
            d.text((136, 108), "National ID Card", font=en_bold, fill=DARK_RED)
            d.text((360, 108), "জাতীয় পরিচয়পত্র", font=bn_val, fill=DARK_RED)
        else:
            dual(d, (136, 108), "জাতীয় পরিচয়পত্র  National ID Card", bn_val, _font(EN_FONT_BOLD, 28), DARK_RED)
        d.line([30, 158, w - 30, 158], fill=(170, 180, 175), width=2)

        img.paste(_portrait(identity_index, 225, 285), (42, 180))
        d.rectangle([42, 180, 267, 465], outline=(150, 155, 150), width=2)
        _signature(d, 60, 505, 180, identity_index)
        d.text((60, 520), "স্বাক্ষর", font=_font(BN_FONT, 20), fill=(90, 95, 105))
        if smart:  # contact chip
            d.rounded_rectangle([90, 560, 190, 632], radius=12, fill=(212, 175, 96), outline=(160, 125, 55), width=2)
            d.line([123, 560, 123, 632], fill=(160, 125, 55), width=2)
            d.line([157, 560, 157, 632], fill=(160, 125, 55), width=2)
            d.line([90, 596, 190, 596], fill=(160, 125, 55), width=2)

        x = 310
        dual(d, (x, 185), "নাম:", bn, en, (90, 95, 105))
        d.text((x + 85, 180), ident["bn"], font=bn_val, fill=INK)
        d.text((x, 235), "Name:", font=label, fill=(90, 95, 105))
        d.text((x + 85, 230), ident["en"], font=en_bold, fill=INK)
        dual(d, (x, 285), "পিতা:", bn, en, (90, 95, 105))
        d.text((x + 85, 282), ident["father"], font=bn, fill=INK)
        dual(d, (x, 333), "মাতা:", bn, en, (90, 95, 105))
        d.text((x + 85, 330), ident["mother"], font=bn, fill=INK)
        d.text((x, 388), "Date of Birth:", font=label, fill=(90, 95, 105))
        d.text((x + 135, 384), ident["dob"], font=en_bold, fill=DARK_RED)
        d.text((x, 435), "ID NO:", font=_font(EN_FONT_BOLD, 24), fill=(90, 95, 105))
        d.text((x + 95, 428), " ".join([ident["nid"][:3], ident["nid"][3:6], ident["nid"][6:]]),
               font=_font(EN_FONT_BOLD, 36), fill=DARK_RED)
        img.paste(_ghost(identity_index, 130, 165), (w - 175, h - 210))
    else:
        d.text((w // 2, 30), "এই কার্ডটি গণপ্রজাতন্ত্রী বাংলাদেশ সরকারের সম্পত্তি। কার্ডটি ব্যবহারকারী ব্যতীত",
               font=_font(BN_FONT, 21), fill=INK, anchor="ma")
        d.text((w // 2, 62), "অন্য কারো নিকট পাওয়া গেলে নিকটস্থ ডাকঘরে জমা দেওয়ার জন্য অনুরোধ করা হলো।",
               font=_font(BN_FONT, 21), fill=INK, anchor="ma")
        d.line([30, 105, w - 30, 105], fill=(170, 180, 175), width=2)
        dual(d, (40, 125), "ঠিকানা:", _font(BN_FONT_BOLD, 26), _font(EN_FONT_BOLD, 26), (90, 95, 105))
        for i, line in enumerate(ADDRESS_BN):
            dual(d, (150, 125 + i * 38), line, bn, en, INK)
        dual(d, (40, 262), "রক্তের গ্রুপ:", bn, en, (90, 95, 105))
        d.text((185, 258), ident["blood"], font=en_bold, fill=DARK_RED)
        dual(d, (300, 262), "জন্মস্থান: ঢাকা", bn, en, INK)
        dual(d, (40, 315), "প্রদানের তারিখ: ১৫/০১/২০২১" + ("    মূদ্রণ: ০১" if smart else ""), bn, en, INK)
        qr_data = f"VERITAS-SYNTHETIC|{'bd_nid_smart' if smart else 'bd_nid_old'}|{ident['en']}|{ident['nid']}|SPECIMEN"
        img.paste(_qr(qr_data, 190), (w - 235, 130))
        _barcode(d, 40, h - 155, w - 80, 78, f"nid{identity_index}")
        d.text((w // 2, h - 62), f"<<{ident['nid']}<<SPECIMEN<<", font=_font(MONO_FONT, 22), fill=INK, anchor="ma")
    return _specimen(img)


def render_dl(identity_index, side) -> Image.Image:
    ident = IDENTITIES[identity_index]
    w, h = CARD
    img = Image.new("RGB", (w, h), (236, 242, 250))
    _guilloche(img, (206, 220, 238), f"dl{identity_index}{side}")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, w - 3, h - 3], radius=28, outline=(160, 175, 200), width=2)
    band = (16, 74, 130)
    d.rectangle([2, 2, w - 3, 96], fill=band)
    en = _font(EN_FONT, 22)
    en_bold = _font(EN_FONT_BOLD, 26)
    label = _font(EN_FONT, 20)

    _emblem(d, 58, 48, 34)
    d.text((110, 12), "People's Republic of Bangladesh", font=en, fill=(225, 232, 245))
    d.text((110, 40), "DRIVING LICENCE", font=_font(EN_FONT_BOLD, 34), fill=(255, 255, 255))
    d.text((w - 20, 14), "Bangladesh Road Transport", font=label, fill=(200, 212, 235), anchor="ra")
    d.text((w - 20, 38), "Authority (BRTA)", font=label, fill=(200, 212, 235), anchor="ra")
    d.text((w - 20, 64), "বাংলাদেশ সড়ক পরিবহন কর্তৃপক্ষ", font=_font(BN_FONT, 20), fill=(200, 212, 235), anchor="ra")

    if side == "front":
        img.paste(_portrait(identity_index, 215, 270), (42, 130))
        d.rectangle([42, 130, 257, 400], outline=(150, 160, 180), width=2)
        _signature(d, 60, 445, 170, identity_index + 40)
        d.text((60, 462), "Signature of Holder", font=_font(EN_FONT, 17), fill=(90, 95, 105))
        serial = f"DK{ident['nid'][:7]}L"
        x = 300
        _field(d, x, 125, "Name:", ident["en"], label, en_bold)
        d.text((x, 190), "Father/Husband:", font=label, fill=(90, 95, 105))
        d.text((x, 216), ident["father"], font=_font(BN_FONT, 24), fill=INK)
        d.text((x, 255), "Date of Birth:", font=label, fill=(90, 95, 105))
        d.text((x + 140, 251), ident["dob"], font=en_bold, fill=INK)
        d.text((x, 305), "Licence No:", font=label, fill=(90, 95, 105))
        d.text((x + 120, 298), serial, font=_font(EN_FONT_BOLD, 32), fill=DARK_RED)
        _field(d, x, 360, "Category:", "LIGHT / MOTORCYCLE", label, en_bold)
        _field(d, x, 425, "Issue Date:", "15 Jan 2021", label, en)
        _field(d, x + 260, 425, "Valid Till:", "14 Jan 2031", label, en)
        img.paste(_ghost(identity_index, 120, 150), (w - 165, 330))
        img.paste(_qr(f"VERITAS-SYNTHETIC|bd_dl|{serial}|SPECIMEN", 130), (w - 172, 500))
    else:
        d.text((40, 125), "Authorised Vehicle Categories", font=en_bold, fill=INK)
        rows = [("A", "Motorcycle", "YES"), ("B", "Light Vehicle", "YES"), ("C", "Medium Vehicle", "NO"), ("D", "Heavy Vehicle", "NO")]
        y = 175
        for code, desc, ok in rows:
            d.rectangle([40, y, 620, y + 52], outline=(160, 175, 200))
            d.text((60, y + 12), code, font=en_bold, fill=band)
            d.text((130, y + 14), desc, font=en, fill=INK)
            d.text((540, y + 14), ok, font=en_bold, fill=GREEN if ok == "YES" else DARK_RED)
            y += 52
        dual(d, (40, y + 20), "ঠিকানা: " + ADDRESS_BN[0] + " ঢাকা।", _font(BN_FONT, 22), _font(EN_FONT, 22), INK)
        _barcode(d, 660, 175, 340, 200, f"dl{identity_index}")
        d.text((830, 390), "SPECIMEN", font=_font(EN_FONT, 18), fill=(120, 125, 135), anchor="ma")
        _barcode(d, 40, h - 130, w - 80, 60, f"dlb{identity_index}")
    return _specimen(img)


def render_passport(identity_index) -> Image.Image:
    ident = IDENTITIES[identity_index]
    w, h = PASSPORT_PAGE
    img = Image.new("RGB", (w, h), (241, 238, 246))
    _guilloche(img, (216, 210, 230), f"pp{identity_index}")
    d = ImageDraw.Draw(img)
    en = _font(EN_FONT, 21)
    en_bold = _font(EN_FONT_BOLD, 25)
    label = _font(EN_FONT, 16)

    _emblem(d, 60, 58, 36)
    d.text((115, 18), "গণপ্রজাতন্ত্রী বাংলাদেশ", font=_font(BN_FONT_BOLD, 27), fill=(72, 56, 108))
    d.text((115, 58), "PEOPLE'S REPUBLIC OF BANGLADESH", font=_font(EN_FONT_BOLD, 24), fill=(72, 56, 108))
    d.text((w - 30, 24), "PASSPORT", font=_font(EN_FONT_BOLD, 30), fill=(72, 56, 108), anchor="ra")
    d.text((w - 30, 62), "পাসপোর্ট", font=_font(BN_FONT, 24), fill=(72, 56, 108), anchor="ra")
    d.line([30, 104, w - 30, 104], fill=(150, 145, 175), width=2)

    img.paste(_portrait(identity_index, 235, 300), (42, 130))
    d.rectangle([42, 130, 277, 430], outline=(140, 135, 165), width=2)
    _signature(d, 70, 470, 180, identity_index + 80)
    d.text((70, 488), "Signature of Bearer", font=label, fill=(90, 95, 105))

    number = f"A0{ident['nid'][:7]}"
    x1, x2, x3 = 320, 600, 830
    _field(d, x1, 125, "Type / ধরন", "P", label, en_bold)
    _field(d, x2, 125, "Country Code", "BGD", label, en_bold)
    _field(d, x3, 125, "Passport No.", number, label, _font(EN_FONT_BOLD, 27), value_fill=DARK_RED)
    surname, given = ident["en"].split()[-1], " ".join(ident["en"].split()[:-1])
    _field(d, x1, 195, "Surname / পদবি", surname, label, en_bold)
    _field(d, x1, 262, "Given Names / প্রদত্ত নাম", given, label, en_bold)
    _field(d, x2, 262, "Nationality / জাতীয়তা", "BANGLADESHI", label, en)
    _field(d, x1, 329, "Date of Birth / জন্ম তারিখ", ident["dob"].upper(), label, en_bold)
    _field(d, x2, 329, "Sex / লিঙ্গ", ident["sex"], label, en_bold)
    _field(d, x3, 329, "Personal No.", ident["nid"], label, en)
    _field(d, x1, 396, "Place of Birth / জন্মস্থান", "DHAKA", label, en)
    _field(d, x1, 463, "Date of Issue", "15 JAN 2021", label, en)
    _field(d, x2, 463, "Date of Expiry", "14 JAN 2031", label, en)
    _field(d, x3, 463, "Issuing Authority", "DIP/DHAKA", label, en)

    # MRZ (TD3, real check digits) on the machine-readable strip
    d.rectangle([0, h - 150, w, h], fill=(250, 250, 252))
    mono = _font(MONO_FONT, 30)
    name_mrz = f"{surname}<<{given.replace(' ', '<')}"
    line1 = f"P<BGD{name_mrz}".ljust(44, "<")[:44]
    dob_mrz = (ident["dob"][-2:]
               + {"Jan": "01", "Feb": "02", "Mar": "03", "Jun": "06", "Jul": "07",
                  "Sep": "09", "Nov": "11"}[ident["dob"][3:6]]
               + ident["dob"][:2])
    num_f = number.ljust(9, "<")
    expiry, personal = "310114", "<" * 14
    line2 = (f"{num_f}{_mrz_check(num_f)}BGD{dob_mrz}{_mrz_check(dob_mrz)}"
             f"{ident['sex']}{expiry}{_mrz_check(expiry)}{personal}{_mrz_check(personal)}")
    line2 += _mrz_check(line2[0:10] + line2[13:20] + line2[21:43])
    assert len(line2) == 44, line2
    d.text((30, h - 125), line1, font=mono, fill=(20, 20, 25))
    d.text((30, h - 75), line2, font=mono, fill=(20, 20, 25))
    return _specimen(img)


def render_selfie(face_index, variant, rng) -> Image.Image:
    """Selfie-style variant of the same GAN identity for face-match pairs."""
    face = _face(face_index)
    zoom = 0.82 if variant == 0 else 0.92
    fw, fh = face.size
    cw, chh = int(fw * zoom), int(fh * zoom)
    ox = (fw - cw) // 2 + (12 if variant else -8)
    oy = (fh - chh) // 3
    img = face.crop((max(0, ox), max(0, oy), min(fw, ox + cw), min(fh, oy + chh))).resize((640, 640), Image.LANCZOS)
    img = img.rotate(rng.uniform(-3.5, 3.5), resample=Image.BILINEAR, expand=False)
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.9, 1.1))
    img = ImageEnhance.Color(img).enhance(rng.uniform(0.92, 1.08))
    if variant == 1:
        img = img.filter(ImageFilter.GaussianBlur(0.5))
    return img


# --- driver -------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    rng = random.Random(args.seed)

    entries = []

    def emit(img, rel, **meta):
        out = ROOT / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, format="JPEG", quality=90, optimize=False, progressive=False)
        entries.append({"file": rel, "provenance": "synthetic",
                        "notes": "synthetic specimen — fictional data, GAN portrait (person does not exist)",
                        **meta})

    for doc_type, identity_indices in DOC_IDENTITIES.items():
        sides = ("front",) if doc_type == "passport" else ("front", "back")
        for identity_index in identity_indices:
            for side in sides:
                if doc_type == "passport":
                    img = render_passport(identity_index)
                elif doc_type == "bd_dl":
                    img = render_dl(identity_index, side)
                else:
                    img = render_nid(identity_index, side, smart=doc_type == "bd_nid_smart")
                base = f"docs/{doc_type}/{doc_type}_{side}_%s_{identity_index:02d}.jpg"
                meta = {"kind": "document", "doc_type": doc_type, "side": side,
                        "country": "BD" if doc_type != "passport" else "generic",
                        "face_id": identity_index if side == "front" else None}
                emit(img, base % "clean", quality_tier="clean", **meta)
                emit(capture(img, rng, pad=int(img.width * 0.045)), base % "captured",
                     quality_tier="captured", **meta)

    for face_index in range(len(IDENTITIES)):
        for variant in (0, 1):
            emit(render_selfie(face_index, variant, rng),
                 f"selfies/selfie_{face_index:02d}_{variant}.jpg",
                 kind="selfie", face_id=face_index, quality_tier="clean")

    manifest = ROOT / "manifest.json"
    with manifest.open("w", encoding="utf-8") as fh:
        json.dump(entries, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"wrote {len(entries)} images + manifest to {ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
