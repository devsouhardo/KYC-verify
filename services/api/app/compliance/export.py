"""The regulator audit export: sessions, decisions, screening and reviewer
actions over a date range, as a stream.

Nothing here builds a list of the whole range. A three-month export for a busy
tenant is hundreds of thousands of rows, and the Cloud Run container is sized
for request handling, not for holding a quarter of history in memory. Rows are
pulled one page at a time and handed straight to the serializer, so peak memory
is a page whether the range covers a day or a year.

Erased sessions are exported as redacted rows rather than skipped. A regulator
reading a range with holes in it asks why there are holes; a row that says
plainly "this existed, it was decided this way, and its personal data was
erased on request" is the answer, and the tombstone left by app/erasure.py
carries exactly the fields needed to write it."""

from collections.abc import Iterator
from datetime import datetime

from app.csvsafe import cell
from app.db import store
from app.screening import required_by

# One page in flight at a time. Big enough that a 10k export is 20 queries, not
# 10k; small enough that a page is never the thing that fills the container.
PAGE = 500

REDACTED = "REDACTED"

COLUMNS = (
    "session_id", "reference", "environment", "level", "created_at", "status", "erased",
    "outcome", "reasons", "decided_by", "decided_at", "reviewer_note",
    "screening_required", "screening_checked", "screening_provider", "screening_lists", "screening_hits",
    "doc_type", "full_name", "date_of_birth", "id_number",
    "risk_score", "risk_flags",
)


def bounds(start: str, end: str) -> tuple[str, str]:
    """-> (inclusive lower, inclusive upper) as comparable ISO strings.

    A regulator asks for "January to March", so a date covers its whole day at
    both ends — an exclusive `to` would silently drop the last day of every
    range anyone asks for.

    Raises ValueError on anything that is not a real YYYY-MM-DD date. The date
    contract lives here rather than at the caller because these strings are used
    as raw ordering cursors: an earlier version passed anything that was not ten
    characters straight through, so "not-a-date" compared as a string, matched
    nothing, and returned a header-only CSV with a 200 — a regulator export that
    is silently empty is worse than one that fails."""
    for label, value in (("from", start), ("to", end)):
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"{label} must be a date in YYYY-MM-DD form")
    return f"{start}T00:00:00.000000Z", f"{end}T23:59:59.999999Z"


def _field(fields: dict, name: str) -> str:
    value = (fields.get(name) or {}).get("value")
    return "" if value is None else str(value)


def _row(doc: dict) -> dict:
    decision = doc.get("decision") or {}
    screening = doc.get("screening") or {}
    risk = doc.get("risk_features") or {}
    fields = (doc.get("extraction") or {}).get("fields") or {}
    erased = bool(doc.get("erased"))
    return {
        "session_id": doc["id"],
        "reference": doc.get("reference", ""),
        "environment": "live" if doc.get("live", True) else "test",
        "level": doc.get("level", ""),
        "created_at": doc.get("created_at", ""),
        "status": doc.get("status", ""),
        "erased": erased,
        "outcome": decision.get("outcome") or "",
        "reasons": " ".join(decision.get("reasons") or []),
        "decided_by": decision.get("decided_by", ""),
        "decided_at": decision.get("decided_at", ""),
        "reviewer_note": decision.get("reviewer_note", ""),
        # Required and checked are two different questions, and screening_checked
        # alone answers neither: false reads the same for a level that never
        # asked for screening and for one that asked and did not get it — a
        # session that ran out of extraction attempts, or a screening the
        # provider was down for. Only the pair distinguishes them.
        "screening_required": required_by(doc),
        "screening_checked": bool(screening.get("checked")),
        "screening_provider": screening.get("provider", ""),
        "screening_lists": " ".join(entry["list"] for entry in screening.get("lists", [])),
        "screening_hits": " ".join(f"{h['list']}:{h['entry_id']}" for h in screening.get("hits", [])),
        # Spelling out the redaction rather than leaving the cell blank: blank
        # reads as "we never captured this", which is a different claim.
        **{name: (REDACTED if erased else _field(fields, name))
           for name in ("full_name", "date_of_birth", "id_number")},
        "doc_type": REDACTED if erased else doc.get("doc_type", ""),
        "risk_score": risk.get("risk_score", ""),
        "risk_flags": " ".join(risk.get("risk_flags") or []),
    }


def rows(customer_id: str, *, live: bool, start: str, end: str) -> Iterator[dict]:
    """Every session in [start, end], newest first, a page at a time.

    Paged on (created_at, id): the id half is what keeps two sessions minted in
    the same microsecond from straddling a page boundary, where the one that
    did not set the cursor would be skipped and never appear in the filing.
    Ordering is newest-first, so falling below `start` means the range is
    finished and there is nothing left to fetch."""
    cursor, cursor_id = end, None
    while True:
        page = store().list_sessions(
            customer_id, None, PAGE, live=live, before_created=cursor, before_id=cursor_id,
        )
        if not page:
            return
        for doc in page:
            if doc["created_at"] < start:
                return
            yield _row(doc)
        cursor, cursor_id = page[-1]["created_at"], page[-1]["id"]


def csv_stream(rows_iter: Iterator[dict]) -> Iterator[str]:
    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf)

    def flush() -> str:
        chunk = buf.getvalue()
        buf.seek(0)
        buf.truncate(0)
        return chunk

    writer.writerow(COLUMNS)
    yield flush()
    for row in rows_iter:
        writer.writerow([cell(row[name]) for name in COLUMNS])
        yield flush()


def json_stream(rows_iter: Iterator[dict]) -> Iterator[str]:
    """A JSON array assembled on the wire.

    json.dumps over a collected list would undo the whole point of paging, so
    the array's punctuation is emitted by hand and each row is serialized on
    its own."""
    import json

    yield '{"data":['
    first = True
    for row in rows_iter:
        yield ("" if first else ",") + json.dumps(row)
        first = False
    yield "]}"
