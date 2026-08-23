"""G4.3: the signed PDF verification report."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import report
from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body" * 4


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_rep", {"name": "Reports"})
    store().put("levels", "lv_rep", {
        "id": "lv_rep", "customer_id": "cus_rep", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_rep", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _decided(key: str, reference: str) -> str:
    r = client.post("/v1/sessions", json={"level": "lv_rep", "reference": reference}, headers=auth(key))
    sid = r.json()["id"]
    client.post(f"/v1/sessions/{sid}/documents", files={"front": ("f.jpg", JPEG, "image/jpeg")}, headers=auth(key))
    client.post(f"/v1/sessions/{sid}/liveness", files=[("frames", ("s.jpg", JPEG, "image/jpeg"))], headers=auth(key))
    return sid


def test_report_is_a_pdf_carrying_the_record(key):
    sid = _decided(key, "rep-approve-1")
    r = client.get(f"/v1/sessions/{sid}/report", headers=auth(key))
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert f"veritas-report-{sid}.pdf" in r.headers["content-disposition"]
    pdf = r.content
    assert pdf.startswith(b"%PDF")
    # Page streams are uncompressed, so the record itself is greppable: the
    # sections the audit needs are really on the page, not just in our head.
    for expected in (b"Verification report", b"DECISION", b"CHECKS", b"TIMELINE",
                     b"AUTHENTICITY", sid.encode(), b"rep-approve-1", b"approved",
                     b"Md. Example Name", b"Ed25519", report.key_id().encode()):
        assert expected in pdf, expected


def test_signature_verifies_and_one_flipped_byte_breaks_it(key):
    sid = _decided(key, "rep-sig-1")
    pdf = client.get(f"/v1/sessions/{sid}/report", headers=auth(key)).content
    pub = client.get("/v1/report-key").json()
    assert pub["alg"] == "Ed25519" and pub["key_id"] == report.key_id()
    assert report.verify(pdf, pub["public_key"]) is True

    body, _ = report.split(pdf)
    at = body.index(b"rep-sig-1")
    tampered = body[:at] + b"rep-sig-2" + body[at + 9 :] + pdf[len(body) :]
    assert report.verify(tampered, pub["public_key"]) is False
    # And a different key never validates a genuine report.
    other = report._b64(os.urandom(32))
    assert report.verify(pdf, other) is False


def test_report_is_filed_as_evidence_and_served_by_file_id(key):
    sid = _decided(key, "rep-file-1")
    r = client.get(f"/v1/sessions/{sid}/report", headers=auth(key))
    file_id = r.headers["X-Veritas-File-Id"]
    assert client.get(f"/v1/files/{file_id}", headers=auth(key), follow_redirects=False).status_code == 302
    # The result payload lists it alongside the other evidence.
    evidence = client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).json()["evidence"]
    assert evidence["report"]["file_id"] == file_id
    # Regenerating keeps the same file id rather than growing the file table.
    again = client.get(f"/v1/sessions/{sid}/report", headers=auth(key))
    assert again.headers["X-Veritas-File-Id"] == file_id


def test_timeline_renders_both_store_timestamp_shapes():
    """The in-memory store hands back an epoch float, Postgres a datetime. The
    report has to render either; only the compose stack ever sees the second,
    which is how this one got out the first time."""
    import datetime

    assert report._when(1_755_000_000.5).endswith("Z")
    assert report._when(datetime.datetime(2026, 8, 20, 7, 43, 45)) == "2026-08-20T07:43:45Z"
    assert report._when(None).startswith("1970-01-01")


def test_report_needs_a_decision_first(key):
    r = client.post("/v1/sessions", json={"level": "lv_rep", "reference": "rep-early"}, headers=auth(key))
    sid = r.json()["id"]
    early = client.get(f"/v1/sessions/{sid}/report", headers=auth(key))
    assert early.status_code == 409 and early.json()["error"]["code"] == "result_not_ready"


def test_report_is_scoped_to_its_owner(key):
    sid = _decided(key, "rep-scope-1")
    store().put("customers", "cus_rep_other", {"name": "Other"})
    other = mint_key("cus_rep_other", live=False)
    assert client.get(f"/v1/sessions/{sid}/report", headers=auth(other)).status_code == 404
    narrow = mint_key("cus_rep", live=False, scopes=["files"])
    assert client.get(f"/v1/sessions/{sid}/report", headers=auth(narrow)).status_code == 403


def test_erased_session_still_reports_without_pii(key):
    """The tombstone is the point: an erased session must still prove that a
    verification happened, and must not resurrect the applicant's data."""
    sid = _decided(key, "rep-erase-1")
    client.delete(f"/v1/sessions/{sid}/data", headers=auth(key))
    pdf = client.get(f"/v1/sessions/{sid}/report", headers=auth(key)).content
    assert pdf.startswith(b"%PDF")
    assert b"Md. Example Name" not in pdf
    assert b"approved" in pdf


def test_cloud_refuses_to_sign_with_the_development_key(monkeypatch):
    """A missing REPORT_SIGNING_KEY in the cloud is a misconfiguration, not a
    licence to sign with a key that is published in this repo."""
    from app.config import settings

    monkeypatch.setattr(settings(), "local", False)
    monkeypatch.setattr("app.report.emulated", lambda: False)
    with pytest.raises(RuntimeError):
        report.signing_key()
