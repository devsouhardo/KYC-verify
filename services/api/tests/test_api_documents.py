"""G4.1: POST /v1/sessions/{id}/documents — the API-only door into the same
pipeline the hosted journey runs."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.config import settings
from app.db import store
from app.main import app
from app.storage import objects

client = TestClient(app)

JPEG = b"\xff\xd8\xff\xe0" + b"fake jpeg body" * 8


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_doc", {"name": "Direct"})
    store().put("levels", "lv_doc", {
        "id": "lv_doc", "customer_id": "cus_doc", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_doc", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _session(key: str, reference: str) -> tuple[str, str]:
    r = client.post("/v1/sessions", json={"level": "lv_doc", "reference": reference}, headers=auth(key))
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]


def _upload(key: str, sid: str, front: bytes = JPEG, back: bytes | None = JPEG):
    files = {"front": ("front.jpg", front, "image/jpeg")}
    if back is not None:
        files["back"] = ("back.jpg", back, "image/jpeg")
    return client.post(f"/v1/sessions/{sid}/documents", files=files, headers=auth(key))


def test_multipart_upload_runs_the_pipeline_to_a_decision(key):
    """The whole point: an integrator that never shows our UI still reaches the
    same milestones — doc_captured -> face_pending -> approved."""
    sid, token = _session(key, "api-approve-1")
    r = _upload(key, sid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "face_pending"
    assert r.json()["document"]["fields"]["id_number"]["value"]
    # Bytes landed where the journey's signed PUT would have put them.
    assert store().get("sessions", sid)["status"] == "face_pending"
    for path in (f"{sid}/doc-front.jpg", f"{sid}/doc-back.jpg"):
        assert objects().exists(settings().uploads_bucket, path)

    client.post("/j/confirm", json={"token": token})
    assert client.post("/j/face", json={"token": token}).json()["status"] == "approved"
    result = client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).json()
    assert result["status"] == "approved"
    assert result["decision"]["outcome"] == "approved"


def test_front_only_upload_is_enough(key):
    sid, _ = _session(key, "api-front-only")
    r = _upload(key, sid, back=None)
    assert r.status_code == 200 and r.json()["status"] == "face_pending"


def test_wrong_magic_bytes_rejected_before_any_pipeline_spend(key):
    sid, _ = _session(key, "api-badbytes")
    r = _upload(key, sid, front=b"GIF89a not a jpeg")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    # Nothing stored, nothing advanced: the session is untouched.
    assert store().get("sessions", sid)["status"] == "created"
    assert not objects().exists(settings().uploads_bucket, f"{sid}/doc-front.jpg")
    # A bad back side is caught too, and does not half-write the front.
    r = _upload(key, sid, back=b"GIF89a not a jpeg")
    assert r.status_code == 400
    assert not objects().exists(settings().uploads_bucket, f"{sid}/doc-front.jpg")


def test_oversized_document_is_413(key, monkeypatch):
    monkeypatch.setattr(settings(), "upload_max_bytes", 1024)
    sid, _ = _session(key, "api-toobig")
    r = _upload(key, sid, front=b"\xff\xd8\xff\xe0" + b"x" * 2048)
    assert r.status_code == 413
    assert store().get("sessions", sid)["status"] == "created"


def test_retake_after_a_failed_extraction(key):
    """The sandbox blur fixture fails extraction; the response carries the same
    retake guidance the journey shows, and the session takes a second upload."""
    sid, _ = _session(key, "api-blurdoc-1")
    r = _upload(key, sid).json()
    assert r["status"] == "doc_captured"
    assert r["reason"] == "quality_rejected" and r["quality_reason"] == "blur"
    assert r["attempts_left"] == 2
    assert _upload(key, sid).status_code == 200  # retake accepted from doc_captured


def test_upload_rejected_once_the_session_is_decided(key):
    sid, token = _session(key, "api-closed")
    _upload(key, sid)
    client.post("/j/confirm", json={"token": token})
    client.post("/j/face", json={"token": token})
    r = _upload(key, sid)
    assert r.status_code == 409 and r.json()["error"]["code"] == "bad_state"


def test_upload_needs_the_sessions_scope_and_the_right_tenant(key):
    sid, _ = _session(key, "api-scope")
    narrow = mint_key("cus_doc", live=False, scopes=["files"])
    assert _upload(narrow, sid).status_code == 403
    store().put("customers", "cus_doc_other", {"name": "Other"})
    other = mint_key("cus_doc_other", live=False)
    assert _upload(other, sid).status_code == 404
    # Live key, sandbox session: wrong environment.
    assert _upload(mint_key("cus_doc", live=True), sid).status_code == 403


def test_expired_session_cannot_be_uploaded_to(key):
    sid, _ = _session(key, "api-expired")
    store().update_session(sid, lambda d: {**d, "expires_at_epoch": 0})
    r = _upload(key, sid)
    assert r.status_code == 409
    assert store().get("sessions", sid)["status"] == "expired"


def test_idempotent_replay_returns_the_first_response(key):
    sid, _ = _session(key, "api-idem")
    h = {**auth(key), "Idempotency-Key": "doc-upload-1"}
    files = {"front": ("front.jpg", JPEG, "image/jpeg")}
    first = client.post(f"/v1/sessions/{sid}/documents", files=files, headers=h)
    second = client.post(f"/v1/sessions/{sid}/documents", files=files, headers=h)
    assert first.status_code == 200, first.text
    # Replayed rather than re-run: a second real run would 409 on bad_state.
    # The multipart boundary changes per attempt and must not count as a
    # different body — the file bytes still do.
    assert second.status_code == 200 and second.json() == first.json()
    other = client.post(f"/v1/sessions/{sid}/documents", files={"front": ("front.jpg", JPEG + b"x", "image/jpeg")}, headers=h)
    assert other.status_code == 409 and other.json()["error"]["code"] == "idempotency_conflict"
