"""G6.3 — a credential comes out of an approved verification when, and only
when, its level asked for one, carrying exactly the fields that level named."""

import jwt
import pytest

from app import state
from app.db import store
from app.vc import issue, keys

LEVEL = "lv_credentials"
PLAIN_LEVEL = "lv_plain"


def _level(level_id: str, **extra) -> dict:
    doc = {
        "id": level_id, "customer_id": "cus_local", "name": level_id,
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True, **extra,
    }
    store().put("levels", level_id, doc)
    return doc


def _session(sid: str, level: dict, **extra) -> dict:
    doc = {
        "id": sid, "customer_id": "cus_local", "live": False, "level": level["id"],
        "reference": "ref", "redirect_url": "", "locale": "en",
        "status": state.APPROVED, "erased": False, "attempts": {},
        "created_at": "2026-08-21T10:00:00.000001Z", "expires_at_epoch": 4102444800.0,
        "level_snapshot": level,
        "extraction": {"path": "stub", "checks": {}, "fields": {
            "full_name": {"value": "Md. Example Name", "confidence": 0.98, "edited": False},
            "date_of_birth": {"value": "1990-01-31", "confidence": 0.99, "edited": False},
            "id_number": {"value": "1234567890", "confidence": 0.97, "edited": False},
        }},
        "face": {"match": 0.72, "liveness": 0.95},
        **extra,
    }
    store().put("sessions", sid, doc)
    return doc


@pytest.fixture()
def issuing_level():
    return _level(LEVEL, issue_credential=True)


def test_an_approved_session_on_an_issuing_level_gets_a_credential(issuing_level):
    doc = _session("vs_issue_1", issuing_level, face_embed=[0.1, 0.2])
    record = issue.on_approved(doc)

    assert record is not None
    stored = store().get("credentials", record["vc_id"])
    assert stored["session_id"] == "vs_issue_1"
    assert stored["customer_id"] == "cus_local"
    assert stored["live"] is False
    assert stored["revoked"] is False
    # A stored face template is on file, so the credential can back a later
    # match: trust level 3, not 2.
    assert stored["trust_level"] == 3
    assert store().get("sessions", "vs_issue_1")["credential_issued"] == record["vc_id"]
    assert record["subject_id"].startswith("sub_")


def test_two_credentials_for_the_same_person_share_no_subject(issuing_level):
    """G6.T8, the decision made concrete. Linking a returning applicant to an
    earlier subject would let a tenant observe that two of their applicants are
    one person, which they must never be able to do — so the id is fresh every
    time and links to nothing."""
    first = issue.on_approved(_session("vs_subject_1", issuing_level))
    second = issue.on_approved(_session("vs_subject_2", issuing_level))
    assert first["subject_id"] != second["subject_id"]
    # Same person, same name and date of birth, in both credentials.
    assert first["claims"] == second["claims"]


def test_a_level_that_does_not_issue_produces_nothing():
    doc = _session("vs_plain_1", _level(PLAIN_LEVEL))
    assert issue.on_approved(doc) is None
    assert store().get("sessions", "vs_plain_1").get("credential_issued") is None
    assert not [
        e for e in store().events("vs_plain_1") if e.get("type", "").startswith("credential")
    ]


def test_the_issued_event_lands_in_the_outbox(issuing_level):
    store().put("webhookConfig", "cus_local_test", {
        "url": "https://example.com/hook", "events": [], "secret": "shh",
    })
    doc = _session("vs_issue_2", issuing_level)
    record = issue.on_approved(doc)

    # The in-memory store is shared across the module, so scope to this session.
    events = [
        e for e in store().list_by_customer("events", "cus_local")
        if e["type"] == "credential.issued" and e["data"]["session_id"] == "vs_issue_2"
    ]
    assert len(events) == 1
    payload = events[0]["data"]
    assert payload["vc_id"] == record["vc_id"]
    assert payload["session_id"] == "vs_issue_2"
    assert payload["trust_level"] == 2
    # No PII on the wire: the claims go to the holder, not the tenant's endpoint.
    assert "full_name" not in str(payload) and "1990-01-31" not in str(payload)
    assert store().get("outbox", events[0]["id"]) is not None


def test_the_token_carries_exactly_the_configured_claims():
    level = _level("lv_narrow", issue_credential=True, credential_claims=["full_name"])
    record = issue.on_approved(_session("vs_narrow", level))

    payload = keys.verify(record["payload_jwt"], typ=issue.TYP)
    subject = payload["credentialSubject"]
    # id is the subject URI, not a claim about them.
    assert set(subject) == {"id", "full_name"}
    assert subject["full_name"] == "Md. Example Name"
    # The session holds a date of birth and a document number. Neither reaches
    # the token, because the level did not ask for them.
    assert "1990-01-31" not in record["payload_jwt"]
    assert "1234567890" not in record["payload_jwt"]


def test_the_default_subset_is_used_when_a_level_names_none(issuing_level):
    record = issue.on_approved(_session("vs_default", issuing_level))
    subject = keys.verify(record["payload_jwt"], typ=issue.TYP)["credentialSubject"]
    assert set(subject) == {"id", *issue.DEFAULT_CLAIMS}


def test_the_credential_is_a_vc_2_0_jwt(issuing_level):
    record = issue.on_approved(_session("vs_shape", issuing_level))
    header = jwt.get_unverified_header(record["payload_jwt"])
    assert header["typ"] == "vc+jwt" and header["alg"] == "EdDSA"

    payload = keys.verify(record["payload_jwt"], typ=issue.TYP)
    assert payload["@context"] == ["https://www.w3.org/ns/credentials/v2"]
    assert payload["type"] == ["VerifiableCredential", "IdentityCredential"]
    assert payload["issuer"] == keys.issuer_did() == payload["iss"]
    assert payload["credentialSubject"]["id"] == payload["sub"] == issue.subject_uri(record["subject_id"])
    assert payload["jti"] == record["vc_id"]
    # The registered claims mirror the credential's own dates, so a plain JWT
    # library checks expiry without understanding VCs.
    assert payload["validUntil"] == record["expires_at"]
    assert payload["exp"] - payload["nbf"] == issue.DEFAULT_LIFETIME_DAYS * 86400


def test_issuance_happens_once_per_session(issuing_level):
    doc = _session("vs_once", issuing_level)
    first = issue.on_approved(doc)
    again = issue.on_approved(store().get("sessions", "vs_once"))
    assert again is None
    assert store().get("sessions", "vs_once")["credential_issued"] == first["vc_id"]


def test_nothing_is_issued_when_there_is_nothing_to_say(issuing_level):
    """An erased or extraction-less session has no claims. A credential
    asserting nothing about anybody is not worth a signature."""
    doc = _session("vs_empty", issuing_level)
    store().put("sessions", "vs_empty", {**doc, "extraction": {"path": "stub", "checks": {}, "fields": {}}})
    assert issue.on_approved(store().get("sessions", "vs_empty")) is None


def test_a_failed_issuance_leaves_a_trail_and_not_an_exception(issuing_level, monkeypatch):
    """An approved verification must survive a signing outage. The event is
    what makes the miss findable — and retriable through the manual issue
    endpoint — rather than silent."""
    def boom(*a, **k):
        raise RuntimeError("no signing key")

    monkeypatch.setattr(issue, "sign", boom)
    doc = _session("vs_fail", issuing_level)
    assert issue.on_approved(doc) is None
    assert [e for e in store().events("vs_fail") if e.get("type") == "credential_failed"]
    assert store().get("sessions", "vs_fail").get("credential_issued") is None


def test_status_list_bits_are_never_handed_out_twice(issuing_level):
    records = [issue.on_approved(_session(f"vs_bit_{i}", issuing_level)) for i in range(5)]
    indexes = [r["status_list_index"] for r in records]
    assert len(set(indexes)) == len(indexes)


def test_the_gate_is_read_from_the_frozen_snapshot(issuing_level):
    """Turning issuance on must not retroactively mint credentials for
    verifications already in flight — the snapshot is what a session is judged
    by (G10.8), and issuance is part of that judgement."""
    stale = {**issuing_level, "issue_credential": False}
    doc = _session("vs_snapshot", issuing_level, level_snapshot=stale)
    assert issue.on_approved(doc) is None


# ---- Both approval doors, driven through the real flow ----
# The tests above call the hook directly. These two prove it is actually wired
# into the paths an approval arrives by, which is the part a refactor breaks.

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import mint_key  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


@pytest.fixture(scope="module")
def wired():
    store().put("customers", "cus_wired", {"name": "Wired"})
    store().put("levels", "lv_wired", {
        "id": "lv_wired", "customer_id": "cus_wired",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True, "issue_credential": True,
    })
    return mint_key("cus_wired", live=False)


def _journey(key: str, reference: str, *, edits: dict | None = None) -> str:
    """Run the real journey to a decision and return the session id."""
    auth = {"Authorization": f"Bearer {key}"}
    r = client.post("/v1/sessions", json={"level": "lv_wired", "reference": reference}, headers=auth)
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": edits or {}})
    client.post("/j/face", json={"token": token})
    return sid


def test_the_automatic_approval_path_issues(wired):
    sid = _journey(wired, "auto-1")
    doc = store().get("sessions", sid)
    assert doc["status"] == state.APPROVED
    assert doc["credential_issued"], "the pipeline hook did not fire"
    assert store().get("credentials", doc["credential_issued"])["session_id"] == sid


def test_a_reviewers_approval_issues_too(wired):
    """An edited field routes to review. A credential says a person was
    verified, not that a machine decided it, so the reviewer's approval earns
    one on the same terms."""
    sid = _journey(wired, "review-1", edits={"full_name": "Md. Edited Name"})
    assert store().get("sessions", sid)["status"] == state.REVIEW
    assert store().get("sessions", sid).get("credential_issued") is None

    r = client.post(f"/d/sessions/{sid}/decision", json={"outcome": "approved"},
                    headers={"X-Dev-Customer": "cus_wired"})
    assert r.status_code == 200, r.text
    doc = store().get("sessions", sid)
    assert doc["status"] == state.APPROVED
    assert doc["credential_issued"], "the reviewer hook did not fire"
    # The edited value is the one that was verified, so it is the one that ships.
    claims = store().get("credentials", doc["credential_issued"])["claims"]
    assert claims["full_name"] == "Md. Edited Name"


def test_a_declined_session_gets_nothing(wired):
    sid = _journey(wired, "review-2", edits={"full_name": "Md. Edited Name"})
    client.post(f"/d/sessions/{sid}/decision", json={"outcome": "declined"},
                headers={"X-Dev-Customer": "cus_wired"})
    assert store().get("sessions", sid).get("credential_issued") is None

# ---- the volume signal a key compromise would show up in (G6.T4) ----

def _volume_lines(captured: str) -> list[dict]:
    import json

    return [
        json.loads(line) for line in captured.splitlines()
        if line.startswith("{") and '"vc_volume"' in line
    ]


def test_an_approval_and_its_credential_each_leave_a_volume_line(issuing_level, capsys):
    """The divergence alert is a log-based metric over these lines. A line that
    stops being emitted takes the alert down with it, silently — the alert
    still fires nothing, which reads identically to nothing being wrong."""
    doc = _session("vs_volume_1", issuing_level)
    assert issue.on_approved(doc) is not None

    events = [line["vc_event"] for line in _volume_lines(capsys.readouterr().out)]
    # Both, in that order: the approval is the denominator and is counted
    # whether or not its level issues anything.
    assert events == ["approved", "issued"]


def test_an_approval_on_a_level_that_does_not_issue_still_counts(capsys):
    """Otherwise every non-issuing tenant looks like issuance outrunning
    approvals in reverse, and the ratio the alert reads is meaningless."""
    doc = _session("vs_volume_2", _level(PLAIN_LEVEL))
    assert issue.on_approved(doc) is None

    events = [line["vc_event"] for line in _volume_lines(capsys.readouterr().out)]
    assert events == ["approved"]


def test_a_volume_line_carries_nothing_about_the_applicant(issuing_level, capsys):
    """It is a platform-level "is the key being used" signal. A claim, an id or
    a tenant in a metric label would be cardinality and a leak, not
    information."""
    import json

    doc = _session("vs_volume_3", issuing_level)
    issue.on_approved(doc)

    for line in _volume_lines(capsys.readouterr().out):
        assert set(line) == {"event", "vc_event", "live"}
        assert "Md. Example Name" not in json.dumps(line)
        assert line["live"] is False
