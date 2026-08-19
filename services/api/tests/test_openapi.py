"""The public /v1/openapi.json: customer API only, no auth, internal surfaces excluded."""

import os

os.environ["VERITAS_LOCAL"] = "1"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_public_openapi_covers_v1_only():
    spec = client.get("/v1/openapi.json").json()
    paths = spec["paths"]
    assert "/v1/sessions" in paths
    assert all(p.startswith("/v1") for p in paths)
    # Request schema present so clients can be generated, not just path names.
    body = paths["/v1/sessions"]["post"]["requestBody"]["content"]["application/json"]
    assert "$ref" in body["schema"] or "properties" in body["schema"]
