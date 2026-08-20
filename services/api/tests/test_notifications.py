"""Issue #76: queued result and review notifications."""

import json
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

os.environ["VERITAS_LOCAL"] = "1"

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.notify import delivery
from app.notify.templates import applicant_result

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_notify", {"name": "Acme & Co", "retentionDays": 90})
    store().put("levels", "lv_notify", {
        "id": "lv_notify", "customer_id": "cus_notify", "name": "default",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_notify", live=False)


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _settings(**changes) -> None:
    response = client.patch("/d/settings", json=changes, headers={"X-Dev-Customer": "cus_notify"})
    assert response.status_code == 200, response.text


def _journey(
    key: str, reference: str, *, email: str = "applicant@example.com", phone: str = ""
) -> tuple[str, dict]:
    response = client.post("/v1/sessions", json={
        "level": "lv_notify", "reference": reference,
        "applicant_email": email, "applicant_phone": phone,
    }, headers=_auth(key))
    assert response.status_code == 201, response.text
    sid = response.json()["id"]
    token = response.json()["url"].rsplit("/s/", 1)[1]
    assert client.post("/j/consent", json={"token": token}).status_code == 200
    assert client.post("/j/extract", json={"token": token}).json()["status"] == "face_pending"
    assert client.post("/j/confirm", json={"token": token}).status_code == 200
    return sid, client.post("/j/face", json={"token": token}).json()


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


def test_approved_result_uses_cloud_tasks_sendgrid_path(key, monkeypatch):
    """An enabled tenant queues the provider request; it is not sent inline."""
    _settings(notifications_enabled=True)
    created = []

    monkeypatch.setattr(delivery, "settings", _cloud_settings)
    _mock_cloud_tasks(monkeypatch, created)
    sid, result = _journey(key, "notify-approved")

    assert result["status"] == "approved"
    assert store().get("sessions", sid)["status"] == "approved"
    assert len(created) == 1
    request = created[0]
    assert request["parent"].endswith("/veritas-notifications")
    http_request = request["task"]["http_request"]
    assert http_request["url"] == delivery.SENDGRID_URL
    payload = json.loads(http_request["body"])
    assert payload["personalizations"][0]["to"][0]["email"] == "applicant@example.com"
    assert "approved" in payload["subject"]


def test_tenant_toggle_off_queues_nothing(key, monkeypatch):
    _settings(notifications_enabled=False)
    created = []

    monkeypatch.setattr(delivery, "settings", _cloud_settings)
    _mock_cloud_tasks(monkeypatch, created)
    _, result = _journey(key, "notify-disabled")
    assert result["status"] == "approved"
    assert created == []


def test_review_queue_alert_goes_to_tenant(key, monkeypatch):
    _settings(notifications_enabled=True, review_alert_email="reviewers@example.com")
    created = []

    monkeypatch.setattr(delivery, "settings", _cloud_settings)
    _mock_cloud_tasks(monkeypatch, created)
    sid, result = _journey(key, "notify-review")
    assert result["status"] == "review"
    payload = json.loads(created[0]["task"]["http_request"]["body"])
    assert payload["personalizations"][0]["to"][0]["email"] == "reviewers@example.com"
    assert payload["subject"] == "A verification needs review"

    resolved = client.post(
        f"/d/sessions/{sid}/decision",
        json={"outcome": "approved", "note": "reviewed"},
        headers={"X-Dev-Customer": "cus_notify"},
    )
    assert resolved.json()["status"] == "approved"
    result_payload = json.loads(created[1]["task"]["http_request"]["body"])
    assert result_payload["personalizations"][0]["to"][0]["email"] == "applicant@example.com"


def test_sendgrid_500_cannot_fail_decision(key, monkeypatch):
    """A provider failure is swallowed even if a mock surfaces it at enqueue."""
    _settings(notifications_enabled=True)
    response = httpx.Response(500, request=httpx.Request("POST", delivery.SENDGRID_URL))

    def sendgrid_500(*_args, **_kwargs):
        raise httpx.HTTPStatusError("mock SendGrid 500", request=response.request, response=response)

    monkeypatch.setattr("app.notify.service.queue_email", sendgrid_500)
    sid, result = _journey(key, "notify-provider-500")
    assert result["status"] == "approved"
    assert store().get("sessions", sid)["status"] == "approved"


def test_applicant_template_snapshot_has_no_placeholders():
    rendered = applicant_result(customer_name="Acme & Co", outcome="approved", reference="user-42").html
    snapshot = Path(__file__).with_name("snapshots").joinpath("applicant_result_approved.html").read_text().strip()
    assert rendered == snapshot
    assert "{{" not in rendered and "}}" not in rendered


def test_notification_settings_validate_and_twilio_defaults_off(key):
    headers = {"X-Dev-Customer": "cus_notify"}
    assert client.patch("/d/settings", json={"notifications_enabled": "yes"}, headers=headers).status_code == 400
    assert client.patch("/d/settings", json={"review_alert_email": "not-an-email"}, headers=headers).status_code == 400
    response = client.patch("/d/settings", json={"sms_notifications_enabled": True}, headers=headers)
    assert response.status_code == 200
    assert response.json()["sms_notifications_enabled"] is True
    # A tenant may opt in ahead of time, but the environment flag remains the
    # cost-control authority and defaults off.
    from app.config import Settings

    assert Settings().twilio_enabled is False


def test_twilio_requires_environment_and_tenant_opt_in(key, monkeypatch):
    _settings(notifications_enabled=True, sms_notifications_enabled=True)
    created = []
    monkeypatch.setattr(delivery, "settings", lambda: _cloud_settings(
        twilio_enabled=True,
        twilio_account_sid="AC123",
        twilio_auth_token="secret-token",
        twilio_from_number="+15551234567",
    ))
    _mock_cloud_tasks(monkeypatch, created)

    _, result = _journey(key, "notify-sms", phone="+8801700000000")
    assert result["status"] == "approved"
    assert len(created) == 2
    assert created[0]["task"]["http_request"]["url"] == delivery.SENDGRID_URL
    assert "/Accounts/AC123/Messages.json" in created[1]["task"]["http_request"]["url"]
