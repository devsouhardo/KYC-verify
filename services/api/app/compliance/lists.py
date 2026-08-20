"""Parsers for the three free official consolidated sanctions lists.

DEVIATIONS.md settles the sourcing: free official OFAC/UN/EU lists with
in-house matching first, a commercial feed behind the same interface when a
customer's risk appetite pays for it. Each parser turns one download into
normalized entries; the cron in routers/internal.py loads them.

Every tag and attribute is matched on its local name. The three schemas carry
different namespaces and revise them without warning, and a namespace bump that
silently yields zero entries would leave a stale table looking healthy."""

import hashlib
import io
import re
from collections.abc import Iterator
from xml.etree import ElementTree as ET

from app.compliance.names import NORMALIZER_VERSION, normalize

# Official download endpoints. Public and unauthenticated — the EU's fixed
# token identifies the anonymous channel, not us, so it is config not a secret.
OFAC_URL = "https://sanctionslistservice.ofac.treas.gov/api/download/sdn.xml"
UN_URL = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"
EU_URL = "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw"

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def version_of(raw: bytes) -> str:
    """Load version for a download: content hash plus the normalizer revision.

    Hashing the payload works across all three formats and makes an unchanged
    download a no-op. Folding in NORMALIZER_VERSION means changing the name
    rules also changes the version, so the next refresh rewrites rows that were
    normalized under the old ones instead of leaving them unmatchable."""
    return f"{NORMALIZER_VERSION}-{hashlib.sha256(raw).hexdigest()[:16]}"


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _kids(el: ET.Element, name: str) -> list[ET.Element]:
    """Direct children by local name — never descendants, so an entry's own
    fields are not confused with those of its nested aliases."""
    return [c for c in el if _tag(c) == name]


def _text(el: ET.Element | None, name: str) -> str:
    for c in _kids(el, name) if el is not None else []:
        if c.text and c.text.strip():
            return c.text.strip()
    return ""


# A doctypedecl legally appears only in the prolog, reachable from byte zero
# through nothing but whitespace, processing instructions and comments. Walking
# that grammar rather than matching a pattern for it: the obvious regex,
# rb"\A(?:\s|<\?.*?\?>|<!--.*?-->)*<!DOCTYPE", nests a quantified alternation
# inside a quantifier, and on input that ends without a DOCTYPE the engine tries
# every way to partition it — 202 bytes of comments took 1.9 s to reject, at
# roughly 16x per four more. A scanner is linear, and it is also easier to check
# against the spec.
def _scan_past_prolog(head: bytes) -> bool:
    """Whether a DOCTYPE declaration opens this document."""
    i, n = 0, len(head)
    while i < n:
        if head[i:i + 1].isspace():
            i += 1
        elif head.startswith(b"<?", i):
            end = head.find(b"?>", i + 2)
            if end < 0:
                return False           # truncated prolog: nothing to declare a DTD
            i = end + 2
        elif head.startswith(b"<!--", i):
            end = head.find(b"-->", i + 4)
            if end < 0:
                return False
            i = end + 3
        else:
            # Whatever comes next ends the prolog: either it is the declaration
            # or it is the root element, and only one of those matters here.
            return head[i:i + 9].upper() == b"<!DOCTYPE"
    return False

# Byte-order marks sit in front of the prolog and are not whitespace, so an
# anchored match stops matching the moment one is present — and a guard that
# fails open is worse than no guard, because it is trusted. Longest BOM first,
# since the UTF-32LE mark starts with the UTF-16LE one.
_BOMS = (
    (b"\x00\x00\xfe\xff", "utf-32-be"), (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xfe\xff", "utf-16-be"), (b"\xff\xfe", "utf-16-le"),
)

# A prolog is tens of bytes. Scanning a few KB of it is generous and keeps the
# decode below bounded whatever the download turns out to be.
_PROLOG_SCAN = 8192


def _declares_dtd(raw: bytes) -> bool:
    """Whether the document's prolog declares a DTD, whatever it is encoded in.

    The head is normalized to UTF-8 before matching rather than the pattern
    being taught about encodings: in UTF-16 the same declaration reads
    ``<\\x00!\\x00D\\x00…``, which no ASCII pattern will ever catch."""
    head = raw[:_PROLOG_SCAN]
    for bom, encoding in _BOMS:
        if head.startswith(bom):
            head = head[len(bom):].decode(encoding, "ignore").encode()
            break
    return _scan_past_prolog(head)


def _iter(raw: bytes, *names: str) -> Iterator[ET.Element]:
    """Stream elements with any of the given local names, freeing each one.

    OFAC's SDN list is ~18k entries and tens of MB; iterparse keeps the whole
    document off the heap in a Cloud Run container sized for request handling.
    ponytail: clearing the element is enough here — the root keeps empty husks,
    which is bytes, not megabytes.

    These bytes arrive off the public internet, which makes this a trust
    boundary. ElementTree already refuses external entities, but it expands
    internal ones happily, so a payload declaring nested entities can turn a few
    hundred bytes into gigabytes and take the container down with it. No DTD
    means no entity declarations, and none of the three real lists ships one."""
    if _declares_dtd(raw):
        raise ValueError("refusing a watchlist download that declares a DTD")
    for _, el in ET.iterparse(io.BytesIO(raw), events=("end",)):
        if _tag(el) in names:
            yield el
            el.clear()


def _date(value: str) -> str:
    """-> 'YYYY-MM-DD', or 'YYYY' when only a year is known, or ''.

    Sources are inconsistent and proud of it: '15 Oct 1982', 'circa 1955',
    '1960 to 1962', '1982-10-15'. A year alone is worth keeping — G5.2 scores a
    year-only match at reduced confidence rather than discarding the entry."""
    v = (value or "").strip()
    if not v:
        return ""
    if m := re.match(r"(\d{4})-(\d{2})-(\d{2})", v):
        return m.group(0)
    if m := re.match(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", v):
        day, mon, year = m.groups()
        if month := _MONTHS.get(mon.lower()):
            return f"{year}-{month:02d}-{int(day):02d}"
    # Ranges and "circa" degrade to the first year mentioned.
    if m := re.search(r"(1[89]\d{2}|20\d{2})", v):
        return m.group(1)
    return ""


def _entry(entry_id: str, raw_names: list[str], dobs: list[str], meta: dict) -> dict | None:
    """Assemble one row, or None when nothing about it is matchable.

    An entry with no usable name cannot ever match and would only dilute the
    freshness row count, so it is dropped at the parser rather than stored."""
    seen: dict[str, None] = {}
    for name in raw_names:
        if n := normalize(name):
            seen.setdefault(n, None)
    if not entry_id or not seen:
        return None
    dates = [d for d in (_date(x) for x in dobs) if d]
    return {
        "entry_id": entry_id,
        "names": list(seen),
        # The most specific date leads; the rest stay in meta for the matcher.
        "dob": sorted(dates, key=len, reverse=True)[0] if dates else "",
        "meta": {**meta, "primary_name": raw_names[0] if raw_names else "", "dobs": dates},
    }


def parse_ofac(raw: bytes) -> list[dict]:
    """OFAC SDN (sdnList/sdnEntry). Individuals carry firstName + lastName;
    entities and vessels put the whole name in lastName alone."""
    out = []
    for e in _iter(raw, "sdnEntry"):
        names = [" ".join(x for x in (_text(e, "firstName"), _text(e, "lastName")) if x)]
        for aka in _kids(_kids(e, "akaList")[0], "aka") if _kids(e, "akaList") else []:
            names.append(" ".join(x for x in (_text(aka, "firstName"), _text(aka, "lastName")) if x))
        dobs = [
            _text(item, "dateOfBirth")
            for lst in _kids(e, "dateOfBirthList") for item in _kids(lst, "dateOfBirthItem")
        ]
        row = _entry(_text(e, "uid"), names, dobs, {
            "type": "individual" if _text(e, "sdnType") == "Individual" else "entity",
            "aliases": [n for n in names[1:] if n],
            "programs": [
                p.text.strip()
                for lst in _kids(e, "programList") for p in _kids(lst, "program") if p.text
            ],
            "nationalities": [
                _text(n, "country")
                for lst in _kids(e, "nationalityList") for n in _kids(lst, "nationality")
            ],
        })
        if row:
            out.append(row)
    return out


def parse_un(raw: bytes) -> list[dict]:
    """UN consolidated list. INDIVIDUAL and ENTITY share a shape: the name is
    split across FIRST_NAME..FOURTH_NAME, aliases hang off *_ALIAS/ALIAS_NAME,
    and a date of birth is a DATE, a YEAR, or a FROM_YEAR/TO_YEAR range."""
    rows = (
        _un_entry(e, "individual" if _tag(e) == "INDIVIDUAL" else "entity")
        for e in _iter(raw, "INDIVIDUAL", "ENTITY")
    )
    return [r for r in rows if r]


_UN_PARTS = ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME")


def _un_entry(e: ET.Element, kind: str) -> dict | None:
    names = [" ".join(x for x in (_text(e, p) for p in _UN_PARTS) if x)]
    for alias in _kids(e, "INDIVIDUAL_ALIAS") + _kids(e, "ENTITY_ALIAS"):
        names.append(_text(alias, "ALIAS_NAME"))
    dobs = []
    for dob in _kids(e, "INDIVIDUAL_DATE_OF_BIRTH"):
        dobs.append(_text(dob, "DATE") or _text(dob, "YEAR") or _text(dob, "FROM_YEAR"))
    return _entry(_text(e, "DATAID"), names, dobs, {
        "type": kind,
        "aliases": [n for n in names[1:] if n],
        "programs": [x for x in (_text(e, "UN_LIST_TYPE"), _text(e, "REFERENCE_NUMBER")) if x],
        "nationalities": [_text(n, "VALUE") for n in _kids(e, "NATIONALITY")],
    })


def parse_eu(raw: bytes) -> list[dict]:
    """EU financial sanctions (FSF export/sanctionEntity). Unlike the other two
    this list carries its data in attributes, and every alias is a nameAlias —
    the primary name is simply the first one, not a distinct element."""
    out = []
    for e in _iter(raw, "sanctionEntity"):
        names = []
        for alias in _kids(e, "nameAlias"):
            whole = (alias.get("wholeName") or "").strip()
            names.append(whole or " ".join(
                x for x in (alias.get("firstName"), alias.get("middleName"), alias.get("lastName")) if x
            ).strip())
        dobs = [(b.get("birthdate") or b.get("year") or "").strip() for b in _kids(e, "birthdate")]
        subject = _kids(e, "subjectType")
        row = _entry(e.get("logicalId") or "", names, dobs, {
            "type": "individual" if (subject and subject[0].get("code") == "person") else "entity",
            "aliases": [n for n in names[1:] if n],
            "programs": [r.get("numberTitle") or r.get("programme") or "" for r in _kids(e, "regulation")],
            "nationalities": [c.get("countryIso2Code") or "" for c in _kids(e, "citizenship")],
        })
        if row:
            out.append(row)
    return out


# list key -> (download url, parser). The key is stored on every row and is
# what /v1/watchlists/check reports as provenance (G5.3).
SOURCES = {
    "ofac": (OFAC_URL, parse_ofac),
    "un": (UN_URL, parse_un),
    "eu": (EU_URL, parse_eu),
}
