"""The cross-instance sustained gate: shared window counter trips at the cap
and fails open when the store errors."""

import json
import os

os.environ["VERITAS_LOCAL"] = "1"

from app import middleware
from app.middleware import RATE_SUSTAINED, RATE_WINDOW_S, _take_shared


def test_shared_window_trips_at_cap():
    cap = int(RATE_SUSTAINED * RATE_WINDOW_S)
    for i in range(cap):
        allowed, _, _ = _take_shared("vk_test_sharedkey", 99)
        assert allowed, f"blocked too early at {i}"
    allowed, remaining, reset = _take_shared("vk_test_sharedkey", 99)
    assert not allowed and remaining == 0 and 0 < reset <= RATE_WINDOW_S


def test_shared_gate_fails_open_and_says_so(monkeypatch, capsys):
    """Fail open by design — and log one structured line per event, which is
    the only thing the rate-limit-fail-open alert (monitoring.tf) can count.
    A gate that silently opens is the failure this catches."""
    class Broken:
        def rate_count(self, *a, **k):
            raise RuntimeError("firestore down")

    monkeypatch.setattr(middleware, "store", lambda: Broken())
    allowed, remaining, _ = _take_shared("vk_test_failopen", 7)
    assert allowed and remaining == 7
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line == {"event": "rate_limit_fail_open", "error": "RuntimeError"}
