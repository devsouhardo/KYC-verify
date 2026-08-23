"""Audit-ready verification report (G4.3): one PDF per session, signed with the
platform issuer key so a third party can prove we produced it and that nobody
edited it afterwards.

The signature scheme is deliberately plain. The PDF is generated whole, signed
as bytes with Ed25519, and the signature is appended after `%%EOF` as a comment
line — readers scan back from the end for `startxref` and ignore trailing
bytes, so the file stays an ordinary PDF that any viewer opens. Verifying is
"split on the marker, check the prefix", which `scripts/verify-report.py` does
in thirty lines and anyone can reimplement. This is *not* PAdES: no reader will
show a green tick, and the report says so on its last page rather than implying
otherwise. PAdES is a fair upgrade the day an archive demands it.

The key is REPORT_SIGNING_KEY (Secret Manager, wired to env by Terraform), a
base64url raw 32-byte Ed25519 seed, and it signs reports and nothing else. The
credential layer had reused it and now holds its own (app/vc/keys.py, G6.T6):
an archived report has to stay checkable against the key that signed it, while
a compromised credential key has to stop working immediately, and one key
cannot be recovered both ways. Local and compose fall back to a well-known dev
seed — the same shape as API_KEY_PEPPER's dev default — and the cloud refuses
to sign without a real one.
"""

import base64
import hashlib
import io
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.config import settings
from app.storage import emulated, objects

SIG_MARKER = b"%%VERITAS-SIG-V1 "
# 32 bytes, no security value: local and compose sign with this so the report
# path is exercisable without a cloud secret. Never reachable in the cloud.
DEV_SEED = b"veritas-dev-report-signing-seed!!"[:32]

PAGE_W, PAGE_H = 595, 842  # A4 points
MARGIN = 48


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def signing_key() -> Ed25519PrivateKey:
    configured = settings().report_signing_key
    if configured:
        return Ed25519PrivateKey.from_private_bytes(_unb64(configured))
    if settings().local or emulated():
        return Ed25519PrivateKey.from_private_bytes(DEV_SEED)
    raise RuntimeError("REPORT_SIGNING_KEY is not configured; refusing to sign with a development key")


def public_key_b64() -> str:
    pub = signing_key().public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw,
    )
    return _b64(pub)


def key_id() -> str:
    """Short, stable name for the signing key so a report says which key to
    check it against, and a rotation is visible in the file itself."""
    return "vk1_" + hashlib.sha256(_unb64(public_key_b64())).hexdigest()[:16]


def sign(pdf: bytes) -> bytes:
    return pdf + b"\n" + SIG_MARKER + _b64(signing_key().sign(pdf)).encode() + b"\n"


def split(signed: bytes) -> tuple[bytes, bytes]:
    """-> (the bytes that were signed, the signature). Raises on an unsigned file."""
    at = signed.rfind(SIG_MARKER)
    if at < 0:
        raise ValueError("no veritas signature in this file")
    body = signed[: at - 1] if signed[at - 1 : at] == b"\n" else signed[:at]
    return body, _unb64(signed[at + len(SIG_MARKER) :].strip().decode())


def verify(signed: bytes, public_key: str) -> bool:
    from cryptography.exceptions import InvalidSignature

    try:
        body, sig = split(signed)
        Ed25519PublicKey.from_public_bytes(_unb64(public_key)).verify(sig, body)
        return True
    except (InvalidSignature, ValueError):
        return False


class _Sheet:
    """Cursor over pages: write a line, get a page break when the page ends.
    Enough layout for a one-column record, and nothing more."""

    def __init__(self) -> None:
        from reportlab.pdfgen import canvas

        self.buf = io.BytesIO()
        # Uncompressed page streams: the text of an audit record should be
        # greppable in the file itself, and the images (already JPEG) are what
        # the size is made of anyway.
        self.c = canvas.Canvas(self.buf, pagesize=(PAGE_W, PAGE_H), pageCompression=0)
        self.y = PAGE_H - MARGIN

    def space(self, dy: int = 8) -> None:
        self.y -= dy

    def _room(self, need: int) -> None:
        if self.y - need < MARGIN:
            self.c.showPage()
            self.y = PAGE_H - MARGIN

    def line(self, text: str, size: int = 9, bold: bool = False, indent: int = 0) -> None:
        self._room(size + 4)
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.drawString(MARGIN + indent, self.y, _latin1(text))
        self.y -= size + 4

    def heading(self, text: str) -> None:
        self.space(10)
        self._room(26)
        self.line(text.upper(), size=8, bold=True)
        self.c.setStrokeColorRGB(0.75, 0.75, 0.75)
        self.c.line(MARGIN, self.y + 4, PAGE_W - MARGIN, self.y + 4)
        self.space(4)

    def row(self, label: str, value: str) -> None:
        self._room(14)
        self.c.setFont("Helvetica", 9)
        self.c.setFillColorRGB(0.4, 0.4, 0.4)
        self.c.drawString(MARGIN, self.y, _latin1(label))
        self.c.setFillColorRGB(0, 0, 0)
        self.c.drawString(MARGIN + 150, self.y, _latin1(value))
        self.y -= 14

    def image(self, caption: str, data: bytes, width: int = 200) -> None:
        from reportlab.lib.utils import ImageReader

        try:
            img = ImageReader(io.BytesIO(data))
            iw, ih = img.getSize()
            height = int(width * ih / max(iw, 1))
        except Exception:
            # Evidence that cannot be decoded (erased, or a placeholder from a
            # sandbox run) must not cost the whole report.
            self.line(f"{caption}: not available", size=8)
            return
        self._room(height + 16)
        self.c.drawImage(img, MARGIN, self.y - height, width=width, height=height)
        self.y -= height + 4
        self.line(caption, size=8)

    def done(self) -> bytes:
        self.c.save()
        return self.buf.getvalue()


# Punctuation that is not Latin-1 but has an obvious ASCII stand-in. Without
# this an em dash in our own copy would trip the placeholder below and delete
# the whole line.
_ASCII_SUBS = str.maketrans({"—": "-", "–": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "…": "..."})


def _latin1(text: str) -> str:
    """Helvetica is Latin-1. Bangla and other non-Latin scripts would render as
    mojibake, so they are named rather than mangled: full_name carries the
    romanized value and is what an auditor reads.
    ponytail: bake a Noto TTF into the image the day a report must show them."""
    text = text.translate(_ASCII_SUBS)
    try:
        text.encode("latin-1")
        return text
    except UnicodeEncodeError:
        return "(non-Latin script omitted)"


def _when(at) -> str:
    """Event timestamps come out of the store in two shapes: an epoch float from
    the in-memory store, a datetime from Postgres. The report has to render
    either, and the compose stack is the only place the second one shows up."""
    if hasattr(at, "strftime"):
        return at.strftime("%Y-%m-%dT%H:%M:%SZ")
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at or 0))


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.3f}"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v) if v else "none"
    return str(v)


def build(doc: dict, events: list[dict]) -> bytes:
    """The unsigned PDF for one session: what was decided, on what evidence,
    when, and by which checks."""
    s = _Sheet()
    generated = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    s.line("Verification report", size=18, bold=True)
    s.line(f"Veritas KYC  ·  generated {generated}  ·  key {key_id()}", size=8)

    s.heading("Session")
    s.row("Session id", doc["id"])
    s.row("Your reference", doc.get("reference") or "-")
    s.row("Level", doc.get("level", "-"))
    s.row("Environment", "live" if doc.get("live", True) else "test (sandbox)")
    s.row("Created", doc.get("created_at", "-"))
    s.row("Status", doc.get("status", "-"))

    decision = doc.get("decision") or {}
    s.heading("Decision")
    s.row("Outcome", decision.get("outcome", "-"))
    s.row("Decided by", decision.get("decided_by", "-"))
    s.row("Decided at", decision.get("decided_at", "-"))
    s.row("Reasons", _fmt(decision.get("reasons") or []))
    if decision.get("reviewer_note"):
        s.row("Reviewer note", decision["reviewer_note"])

    extraction = doc.get("extraction") or {}
    s.heading("Document")
    s.row("Type", doc.get("doc_type", "-"))
    s.row("Extraction path", extraction.get("path", "-"))
    for name, field in (extraction.get("fields") or {}).items():
        edited = " (edited by applicant)" if field.get("edited") else ""
        s.row(name, f"{_fmt(field.get('value'))}   conf {_fmt(field.get('confidence'))}{edited}")
    if not extraction:
        s.line("No document data on this session (erased, or never captured).", size=8)

    s.heading("Checks")
    for name, verdict in (extraction.get("checks") or {}).items():
        s.row(name, _fmt(verdict))
    face = doc.get("face") or {}
    if face:
        s.row("face match", _fmt(face.get("match")))
        s.row("face liveness", f"{_fmt(face.get('liveness'))}  ({face.get('liveness_mode', '-')})")
    tamper = doc.get("tamper") or {}
    s.row("document tamper", _fmt(tamper.get("probability", 0.0)))
    risk = doc.get("risk_features") or {}
    s.row("risk score", _fmt(risk.get("risk_score")))
    s.row("risk flags", _fmt(risk.get("risk_flags") or []))
    s.row("fraud category", _fmt(risk.get("fraud_category")))

    evidence = doc.get("evidence_paths") or {}
    if evidence:
        s.heading("Evidence")
        for name, rec in evidence.items():
            s.row(name, f"file {rec['file_id']}")
        # Thumbnails: the rectified front when there is one, the raw upload
        # otherwise, plus the first selfie frame.
        thumbs = (("document", evidence.get("doc_front") or evidence.get("doc_front_raw")), ("selfie", evidence.get("selfie")))
        for caption, rec in thumbs:
            if not rec:
                continue
            try:
                s.image(caption, objects().read(rec["bucket"], rec["path"]))
            except Exception:
                s.line(f"{caption}: not available", size=8)

    if events:
        s.heading("Timeline")
        for e in events:
            detail = " ".join(f"{k}={_fmt(v)}" for k, v in e.items() if k not in ("at", "type") and v is not None)
            s.row(_when(e.get("at")), f"{e.get('type', '-')}  {detail}".strip())

    s.heading("Authenticity")
    s.line("This report is signed with the Veritas platform key. The signature is the", size=9)
    s.line("last line of this file, after the PDF trailer: a base64 Ed25519 signature", size=9)
    s.line("over every byte before it. Editing any byte of the report breaks it.", size=9)
    s.space(6)
    s.row("Algorithm", "Ed25519")
    s.row("Key id", key_id())
    s.row("Public key", public_key_b64())
    s.row("Published at", f"GET {settings().verify_base_url}/api/v1/report-key")
    s.space(6)
    s.line("Verify:  python scripts/verify-report.py report.pdf --key <public key above>", size=9)
    s.line("It is not a PAdES signature, so no PDF reader will show a badge for it.", size=8)
    s.line("The check is that script, or thirty lines of any Ed25519 library.", size=8)
    return s.done()


def render(doc: dict, events: list[dict]) -> bytes:
    return sign(build(doc, events))
