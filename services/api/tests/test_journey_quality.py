"""The pre-OCR retake gate: /j/extract rejects an unreadable capture before
spending an extraction call, naming what the applicant must redo.

Hermetic — no face container. The scores come from the real face-service
grader (services/face/app/doc_quality.grade) applied to measurements recorded
off the labelled fixtures in e2e/fixtures/docs, so the gate is exercised with
the numbers the container would actually produce."""

import importlib.util
import os
from pathlib import Path

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.routers import journey

client = TestClient(app)

_spec = importlib.util.spec_from_file_location(
    "face_doc_quality", Path(__file__).resolve().parents[3] / "services" / "face" / "app" / "doc_quality.py"
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
grade = _mod.grade

# doc_quality.measure() output (lap variance, saturated ratio, edge bleed) for
# bd_dl_back_clean_02.png and bd_nid_smart_front_{blur,glare,crop}_00.png.
FIXTURES = {
    "clean": (9829.9, 0.122, 0.0),  # scores 0.912 — a real capture, not a perfect one
    "blur": (13.4, 0.009, 16.8),
    "glare": (5537.6, 0.157, 0.0),
    "crop": (3126.4, 0.096, 55.0),
}


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_q", {"name": "Quality"})
    store().put("levels", "lv_q", {
        "id": "lv_q", "customer_id": "cus_q",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_q", live=True)  # live session: the gate only runs on real captures


def _capture(key: str, reference: str) -> str:
    """New session up to the point /j/extract is callable; returns its token."""
    r = client.post("/v1/sessions", json={"level": "lv_q", "reference": reference}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201, r.text
    token = r.json()["url"].rsplit("/s/", 1)[1]
    assert client.post("/j/consent", json={"token": token}).json()["status"] == "doc_captured"
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    return token


def _with_fixture(monkeypatch, tier: str) -> None:
    monkeypatch.setattr(journey, "_doc_quality", lambda _sid: grade(*FIXTURES[tier]))


@pytest.mark.parametrize("tier", ["blur", "glare", "crop"])
def test_unreadable_capture_is_sent_back_for_retake(key, monkeypatch, tier):
    _with_fixture(monkeypatch, tier)
    token = _capture(key, f"q-{tier}")
    body = client.post("/j/extract", json={"token": token}).json()

    assert body["reason"] == "quality_rejected"
    assert body["quality_reason"] == tier  # the specific retake instruction
    assert body["status"] == "doc_captured"  # back to the capture screen
    assert "quality_score" not in body and "fields" not in body  # applicants never see scores


def test_sharp_capture_proceeds_to_extraction(key, monkeypatch):
    _with_fixture(monkeypatch, "clean")
    token = _capture(key, "q-clean")
    body = client.post("/j/extract", json={"token": token}).json()

    assert body["status"] == "face_pending"
    assert body["fields"]["full_name"]["value"]


def test_gate_is_level_config_driven_not_hardcoded(key, monkeypatch):
    """Same sharp capture, stricter level: rejected. Proves quality_min is read
    from level config (golden rule: thresholds never live in code)."""
    _with_fixture(monkeypatch, "clean")
    level = store().get("levels", "lv_q")
    store().put("levels", "lv_q", {**level, "thresholds": {"quality_min": 0.95}})
    try:
        body = client.post("/j/extract", json={"token": _capture(key, "q-strict")}).json()
    finally:
        store().put("levels", "lv_q", level)
    assert body["reason"] == "quality_rejected"

    body = client.post("/j/extract", json={"token": _capture(key, "q-lenient")}).json()
    assert body["status"] == "face_pending"


def test_sandbox_reference_fixture_rejects_without_a_face_call(key):
    """Test-key sessions short-circuit by reference (API doc sandbox fixtures),
    so the retake screen is walkable with no models and no cloud."""
    body = client.post("/j/extract", json={"token": _capture(mint_key("cus_q", live=False), "blurdoc-1")}).json()
    assert (body["reason"], body["quality_reason"]) == ("quality_rejected", "blur")
