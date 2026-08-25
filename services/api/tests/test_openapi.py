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
    # ...and every /v1 path the app actually serves is in it. Derived from
    # app.openapi() rather than app.routes: include_router does not flatten into
    # app.routes on FastAPI 0.141, so a route-based check sees only
    # /v1/openapi.json and passes with a whole router missing — which is how the
    # six /v1/credentials operations stayed unpublished. include_in_schema=False
    # routes are absent from both sides, so this stays quiet about them.
    served = {p for p in app.openapi()["paths"] if p.startswith("/v1")}
    assert served <= set(paths), f"mounted but unpublished: {sorted(served - set(paths))}"
    # Request schema present so clients can be generated, not just path names.
    body = paths["/v1/sessions"]["post"]["requestBody"]["content"]["application/json"]
    assert "$ref" in body["schema"] or "properties" in body["schema"]
