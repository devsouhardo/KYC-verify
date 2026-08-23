"""G9.2: leave-and-return async flow. Resume is already server-side (covered by
GET /j/session in test_journey.py); this covers the addition — the hosted
link's own opt-in for a decision email — and the notification it enqueues."""

import json
import os
import sys
import types
from types import SimpleNamespace

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.notify import delivery

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_leave_return", {"name": "Leave & Return Co", "retentionDays": 90})
    store().put("levels", "lv_leave_return", {
        "id": "lv_leave_return", "customer_id": "cus_leave_return",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_leave_return", live=False)


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _new_session(key: str, reference: str, **body) -> tuple[str, str]:
    r = client.post("/v1/sessions", json={"level": "lv_leave_return", "reference": reference, **body}, headers=_auth(key))
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]


def test_bootstrap_starts_without_notify_opt_in(key):
    _, token = _new_session(key, "leave-return-1")
    assert client.get(f"/j/session?token={token}").json()["notify_opt_in"] is False


def test_consent_email_opt_in_sets_notify_flag(key):
    sid, token = _new_session(key, "leave-return-2")
    r = client.post("/j/consent", json={"token": token, "email": "applicant@example.com"})
    assert r.status_code == 200, r.text
    assert r.json()["notify_opt_in"] is True

    assert store().get("sessions", sid)["metadata"]["notifications"]["email"] == "applicant@example.com"
    # Close-tab -> reopen: a fresh bootstrap call sees the opt-in too, not just
    # the consent response.
    assert client.get(f"/j/session?token={token}").json()["notify_opt_in"] is True


def test_consent_rejects_malformed_email(key):
    sid, token = _new_session(key, "leave-return-3")
    r = client.post("/j/consent", json={"token": token, "email": "not-an-email"})
    assert r.status_code == 422
    # Validation failure means the whole call never ran — still unconsented.
    assert store().get("sessions", sid)["status"] == "created"


def test_consent_without_email_does_not_clobber_tenant_supplied_one(key):
    sid, token = _new_session(key, "leave-return-4", applicant_email="tenant-known@example.com")
    r = client.post("/j/consent", json={"token": token})
    assert r.status_code == 200
    assert r.json()["notify_opt_in"] is True
    assert store().get("sessions", sid)["metadata"]["notifications"]["email"] == "tenant-known@example.com"


def _mock_cloud_tasks(monkeypatch, created):
    module = types.ModuleType("google.cloud.tasks_v2")
    module.HttpMethod = SimpleNamespace(POST="POST")

    class FakeTasks:
        def create_task(self, **request):
            created.append(request)
            return {"name": "tasks/notification"}

    module.CloudTasksClient = FakeTasks
    import google.cloud

    monkeypatch.setitem(sys.modules, "google.cloud.tasks_v2", module)
    monkeypatch.setattr(google.cloud, "tasks_v2", module, raising=False)


def _cloud_settings(**changes):
    values = dict(
        local=False,
        notification_queue="projects/veritas/locations/asia-southeast1/queues/veritas-notifications",
        sendgrid_api_key="test-sendgrid-key",
        notification_from_email="notify@example.com",
        twilio_enabled=False,
        twilio_account_sid="",
        twilio_auth_token="",
        twilio_from_number="",
    )
    values.update(changes)
    return SimpleNamespace(**values)


def test_decision_on_opted_in_session_enqueues_notification(key, monkeypatch):
    """The whole point: a session that only ever opted in at /j/consent — no
    applicant_email at session creation — still gets its result emailed."""
    response = client.patch("/d/settings", json={"notifications_enabled": True}, headers={"X-Dev-Customer": "cus_leave_return"})
    assert response.status_code == 200, response.text

    created = []
    monkeypatch.setattr(delivery, "settings", _cloud_settings)
    _mock_cloud_tasks(monkeypatch, created)

    sid, token = _new_session(key, "leave-return-5")
    client.post("/j/consent", json={"token": token, "email": "opted-in@example.com"})
    assert client.post("/j/extract", json={"token": token}).json()["status"] == "face_pending"
    client.post("/j/confirm", json={"token": token})
    result = client.post("/j/face", json={"token": token}).json()

    assert result["status"] == "approved"
    assert len(created) == 1
    payload = json.loads(created[0]["task"]["http_request"]["body"])
    assert payload["personalizations"][0]["to"][0]["email"] == "opted-in@example.com"
