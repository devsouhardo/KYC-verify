"""Per-test isolation for the one piece of process-global state the suite has.

`ApiGuards` keeps its token buckets in a module-level dict, keyed on the caller.
Every request in this suite comes from the same TestClient, so without a reset
the whole run shares one bucket: tests start 429ing each other in an order that
depends on how fast the machine is. That is a property of the test process, not
of the limiter — real callers are separate keys — so the reset belongs here
rather than in a looser ceiling.
"""

import pytest

from app import middleware


@pytest.fixture(autouse=True)
def _fresh_rate_buckets():
    middleware._buckets.clear()
    yield
