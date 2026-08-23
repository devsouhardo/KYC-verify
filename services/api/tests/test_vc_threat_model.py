"""G6.7 — the threat model has to stay true.

A security document whose code pointers have rotted is worse than none: it
reads as a current account of the system while describing one that no longer
exists. So every claim it makes about the code is checked here, and drift fails
the build rather than aging quietly.

Hermetic — parses the HTML and the source text, no database, no browser."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[3]
DOC = (ROOT / "docs" / "vc-threat-model.html").read_text()
API = ROOT / "services" / "api"

# "<code>app/vc/keys.py</code> &middot; <code>public_key_for</code>"
CITATION = re.compile(r"<code>(app/[\w/]+\.py)</code> &middot; <code>(\w+)</code>")
ROW = re.compile(r'<td class="id">(T-[A-Z]{2}-\d+)</td>(.*?)</tr>', re.DOTALL)


def test_the_document_cites_at_least_a_dozen_places_in_the_code():
    """A threat model with no pointers into the code is an essay."""
    assert len(CITATION.findall(DOC)) >= 12


def test_every_cited_symbol_exists_where_the_document_says():
    """A pointer at a symbol that has been renamed or deleted is exactly the
    rot this test exists to catch."""
    missing = []
    for path, symbol in CITATION.findall(DOC):
        source = API / path
        if not source.exists():
            missing.append(f"{path} (no such file)")
        elif not re.search(rf"\b{symbol}\b", source.read_text()):
            missing.append(f"{path} · {symbol}")
    assert not missing, "the threat model points at code that is gone: " + ", ".join(missing)


def test_every_risk_resolves_to_something():
    """The document's own promise: held with a pointer, open with an issue, or
    accepted on the record. A row that resolves to none of the three is a risk
    somebody looked at and then dropped."""
    rows = ROW.findall(DOC)
    assert len(rows) >= 25, f"only {len(rows)} risks — did the table markup change?"
    for rid, body in rows:
        verdicts = re.findall(r'<span class="sev (held|open|acc)">', body)
        assert verdicts, f"{rid} resolves to nothing"


def test_every_open_risk_names_a_filed_issue():
    """An open finding with no issue behind it is a finding nobody will act on."""
    for rid, body in ROW.findall(DOC):
        if 'class="sev open"' in body:
            assert re.search(r"/issues/\d+", body), f"{rid} is open but links no issue"


def test_every_held_risk_points_at_code_or_a_test():
    """'Mitigated' with nothing to look at is an assertion, not evidence."""
    for rid, body in ROW.findall(DOC):
        if 'class="sev held"' in body:
            assert CITATION.search(body) or "test" in body.lower(), f"{rid} claims held with nothing to check"


def test_the_summary_lists_every_open_finding():
    """The summary is what gets read. A finding that is open in the body and
    absent from the summary is one nobody prioritises.

    Nothing is open today, which is the one state this check cannot confirm by
    finding something — so it confirms the split still works instead. Asserting
    an open finding exists would make closing the last one fail the build."""
    body, marker, summary = DOC.partition("<h2>Summary</h2>")
    assert marker and summary.strip(), "the Summary section is gone — did the markup change?"
    open_issues = {n for rid, row in ROW.findall(body) if 'class="sev open"' in row
                   for n in re.findall(r"/issues/(\d+)", row)}
    listed = set(re.findall(r"/issues/(\d+)", summary))
    assert open_issues <= listed, f"open but missing from the summary: {sorted(open_issues - listed)}"


# ---- claims the document makes about behaviour, proved rather than asserted ----

def test_no_part_of_a_biometric_template_reaches_a_credential(tmp_path):
    """T-FP-5. The document says a face template never enters a token. A
    template cannot be reissued the way a password can, so this is the one
    claim on the page worth proving rather than describing."""
    import os

    os.environ["VERITAS_LOCAL"] = "1"
    from app import state
    from app.db import store
    from app.vc import issue

    level = {
        "id": "lv_tm", "customer_id": "cus_tm", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
        "issue_credential": True,
    }
    store().put("customers", "cus_tm", {"name": "TM"})
    store().put("levels", "lv_tm", level)
    embed = [0.4815162342, -0.108, 0.999999, 0.0001]
    session = {
        "id": "vs_tm", "customer_id": "cus_tm", "live": False, "level": "lv_tm",
        "reference": "tm", "redirect_url": "", "locale": "en", "status": state.APPROVED,
        "erased": False, "attempts": {}, "created_at": "2026-08-21T10:00:00.000001Z",
        "expires_at_epoch": 4102444800.0, "level_snapshot": level,
        "extraction": {"path": "stub", "checks": {}, "fields": {
            "full_name": {"value": "Md. Example Name", "confidence": 0.98, "edited": False},
            "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": False},
        }},
        "face": {"match": 0.72, "liveness": 0.95}, "face_embed": embed,
    }
    store().put("sessions", "vs_tm", session)

    record = issue.on_approved(session)
    assert record is not None
    token = record["payload_jwt"]
    assert record["trust_level"] == 3, "the template is on file, so this is a level-3 credential"
    for component in embed:
        assert str(component) not in token
        assert str(component) not in str(record["claims"])
    assert "embed" not in token.lower()
