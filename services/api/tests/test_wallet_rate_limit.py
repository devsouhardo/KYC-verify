"""G6.T2 — the holder doors have a ceiling.

`/w/*` and `/j/credential/*` are unauthenticated and public, so there is no API
key to count against and nothing stopping a caller hammering them. The limiter
that has always covered `/v1` now covers these too, keyed on the client address.

Every test drains its own caller's bucket rather than racing the refill clock:
tokens come back at ten a second of wall time, so a flood in a loaded test
process can outlast its own exhaustion and pass by accident. Draining asserts
the thing that matters anyway — that these paths consult the bucket at all.
"""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import middleware  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)

DOORS = [
    ("/w/challenge", {"vc_id": "vc_nope"}),
    ("/w/open", {"vc_id": "vc_nope"}),
    ("/j/credential/challenge", {"token": "nope"}),
]


def _drain(ip: str) -> None:
    """Spend this caller's whole allowance."""
    bucket = middleware._buckets.setdefault(f"w:{ip}", middleware._Bucket())
    bucket.tokens = 0.0


def _post(path: str, body: dict, ip: str):
    return client.post(path, json=body, headers={"x-forwarded-for": ip})


@pytest.mark.parametrize("path,body", DOORS)
def test_a_holder_door_stops_answering_once_its_caller_is_out(path, body):
    _drain("203.0.113.7")
    r = _post(path, body, "203.0.113.7")
    assert r.status_code == 429, f"{path} answered with no allowance left"
    assert r.json()["error"]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) >= 1
    assert r.headers["RateLimit-Remaining"] == "0"


def test_a_real_flood_runs_the_allowance_down():
    """The drain above is a shortcut; this is the thing it stands in for."""
    ip = "203.0.113.8"
    before = middleware._buckets.get(f"w:{ip}")
    assert before is None
    for _ in range(int(middleware.RATE_BURST) // 2):
        _post("/w/challenge", {"vc_id": "vc_nope"}, ip)
    assert middleware._buckets[f"w:{ip}"].tokens < middleware.RATE_BURST


def test_the_ceiling_is_per_caller_not_global():
    """One flood must not lock every other holder out of their wallet."""
    _drain("203.0.113.9")
    assert _post("/w/challenge", {"vc_id": "vc_nope"}, "203.0.113.9").status_code == 429
    assert _post("/w/challenge", {"vc_id": "vc_nope"}, "203.0.113.10").status_code != 429


def test_the_ceiling_survives_the_hosting_prefix():
    """Firebase Hosting forwards `/api/w/...`, and this middleware runs outside
    the strip that removes the prefix — matching the raw path left every
    hosting-routed request unlimited, which through the rewrite is all of them."""
    _drain("203.0.113.11")
    assert _post("/api/w/challenge", {"vc_id": "vc_nope"}, "203.0.113.11").status_code == 429


def test_a_drained_wallet_caller_has_not_touched_a_customers_budget():
    """Separate namespaces: the holder doors are keyed on an address, the
    customer API on a key, and neither should be able to starve the other."""
    _drain("203.0.113.12")
    assert _post("/w/challenge", {"vc_id": "vc_nope"}, "203.0.113.12").status_code == 429
    r = client.get("/v1/sessions", headers={
        "Authorization": "Bearer vk_test_whatever000000000000", "x-forwarded-for": "203.0.113.12",
    })
    assert r.status_code == 401  # rejected on the key, not on the ceiling
