"""G2.4: services/face's per-signal tamper scores get fused (app.tamper.fuse)
into one tamper_probability, stored on the session at /j/extract, and gated
by decide() as a hard document_integrity decline — thresholds.tamper_max,
default 0.8, level-config driven like every other decision gate."""

import os

os.environ["VERITAS_LOCAL"] = "1"

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import classify as classify_mod
from app.auth import mint_key
from app.db import store
from app.decisions import decide
from app.main import app
from app.routers import journey
from app.tamper import fuse

client = TestClient(app)


def test_fuse_noisy_or_combine():
    assert fuse({}) == 0.0
    assert fuse({"splicing": 1.0}) == 1.0
    assert fuse({"exif_software": 1.0}) == 0.5  # a lone weak signal stays under the hard-reject floor
    # Two moderate signals compound above either alone -- genuine aggregation.
    assert fuse({"copy_move": 0.6, "double_compression": 0.6}) > 0.6


def test_decide_hard_declines_above_tamper_max():
    outcome, reasons = decide({"fields": {}, "checks": {}}, {"liveness": 0.97, "match": 0.9}, {}, 0, {"probability": 0.85})
    assert (outcome, reasons) == ("declined", ["document_integrity"])


def test_decide_ignores_tamper_below_threshold():
    outcome, _ = decide({"fields": {}, "checks": {}}, {"liveness": 0.97, "match": 0.9}, {}, 0, {"probability": 0.3})
    assert outcome == "approved"


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_t", {"name": "Tamper"})
    store().put("levels", "lv_t", {
        "id": "lv_t", "customer_id": "cus_t",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_t", live=False)


def _live_session(reference: str) -> tuple[str, str]:
    r = client.post("/v1/sessions", json={"level": "lv_t", "reference": reference}, headers={"Authorization": f"Bearer {mint_key('cus_t', live=False)}"})
    sid, url = r.json()["id"], r.json()["url"]
    store().update_session(sid, lambda d: {**d, "live": True})
    token = url.rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")
    return sid, token


def _approve_face(token: str) -> dict:
    first = client.post("/j/face", json={"token": token}).json()
    if first.get("status") != "challenge":
        return first  # returning-applicant fast pass: decided on the first call
    return client.post("/j/face", json={"token": token, "frame_count": 20}).json()


def test_extract_stores_fused_tamper_probability(key, monkeypatch):
    monkeypatch.setattr(journey, "_tamper_signals", lambda _sid: {"probability": 0.42, "signals": {"copy_move": 0.42}, "regions": []})
    sid, token = _live_session("t-store")
    client.post("/j/extract", json={"token": token})
    assert store().get("sessions", sid)["tamper"]["probability"] == 0.42


def test_high_tamper_probability_hard_declines(key, monkeypatch):
    monkeypatch.setattr(journey, "_tamper_signals", lambda _sid: {
        "probability": 0.95, "signals": {"splicing": 0.95},
        "regions": [{"kind": "splicing", "bbox": [1, 1, 2, 2], "score": 0.95}],
    })
    sid, token = _live_session("t-decline")
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert _approve_face(token)["status"] == "declined"

    result = client.get(f"/v1/sessions/{sid}/result", headers={"Authorization": f"Bearer {mint_key('cus_t', live=True)}"}).json()
    assert result["decision"]["reasons"] == ["document_integrity"]
    assert result["tamper"]["probability"] == 0.95
    assert result["tamper"]["regions"]


def test_tamper_max_is_level_config_driven_not_hardcoded(key, monkeypatch):
    """Same fused score, stricter vs. lenient level threshold -> opposite
    outcomes: proves tamper_max is read from level config, not hardcoded.

    A level that raises tamper_max stops the *hard reject*, not the suspicion:
    since G3.5 the risk aggregator still flags a 0.85 tamper score and the
    decision table routes it to a human. Raising the reject bar must not mean
    silently approving a document that looks forged."""
    monkeypatch.setattr(journey, "_tamper_signals", lambda _sid: {"probability": 0.85, "signals": {}, "regions": []})
    # Pin classification confident so the unrelated classify_min gate can't
    # also force review -- isolates the assertion to tamper_max alone.
    monkeypatch.setattr(classify_mod, "classify", lambda _img: {"confidence": 0.99, "doc_type": "bd_nid_smart"})
    level = store().get("levels", "lv_t")
    store().put("levels", "lv_t", {**level, "thresholds": {"tamper_max": 0.99}})
    try:
        sid, token = _live_session("t-lenient")
        client.post("/j/extract", json={"token": token})
        client.post("/j/confirm", json={"token": token})
        assert _approve_face(token)["status"] == "review"
        assert store().get("sessions", sid)["decision"]["reasons"] == ["elevated_risk"]
    finally:
        store().put("levels", "lv_t", level)

    _, token = _live_session("t-strict")
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    assert _approve_face(token)["status"] == "declined"


def test_sandbox_tamper_reference_hard_declines_without_a_face_service_call(key):
    """Test-key sessions short-circuit by reference (API doc sandbox fixtures):
    the hard-reject gate is reachable with no model calls and no real forged
    document (API doc: sandbox fixtures)."""
    r = client.post("/v1/sessions", json={"level": "lv_t", "reference": "user-tamper-1"}, headers={"Authorization": f"Bearer {mint_key('cus_t', live=False)}"})
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    body = client.post("/j/face", json={"token": token}).json()
    assert body["status"] == "declined"


_RESULT_COPY = (Path(__file__).resolve().parents[3] / "frontend" / "src" / "routes" / "journey" / "Result.tsx").read_text().lower()


def test_declined_copy_has_no_internal_vocabulary():
    """Applicants never see reason codes or scores (golden rule): the journey's
    declined screen must never name document_integrity/tamper/probability."""
    for banned in ("document_integrity", "tamper", "probability"):
        assert banned not in _RESULT_COPY
