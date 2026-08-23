"""Screening a name against the loaded watchlists.

The thin layer between the store and the matcher: retrieve candidates by shared
retrieval key, score them, keep what clears the threshold. Everything decisive
lives in match.py, which is pure; everything here is plumbing."""

from datetime import datetime, timezone

from app.compliance import match
from app.db import store

# The scorer is cheap and the retrieval keys are selective, so this ceiling only
# bites on a name whose every token is common. Truncating there is the right
# failure: search_watchlist orders by shared-key count, so what falls off the
# end is what shares least with the query.
CANDIDATE_LIMIT = 200


def check(name: str, dob: str = "") -> dict:
    """-> {checked, checked_at, name, dob, hits[], lists[]}.

    `lists` is the provenance of the search itself, not of the hits: an operator
    reading "no hits" needs to know which lists were actually loaded when we
    looked, or the answer is unfalsifiable.

    `checked` says the same thing in one field, because leaving it implied was
    a trap. Before a first refresh completes, or after one that was refused,
    nothing is loaded — and an empty `hits` with an empty `lists` reads exactly
    like a clean result to any caller that did not know to look at `lists`.
    "We searched and found nothing" and "we searched nothing" cannot be the
    same response."""
    loaded = store().watchlist_status()
    result = {
        "checked": bool(loaded),
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "name": name,
        "dob": dob,
        "lists": [{"list": r["list"], "version": r["version"], "loaded_at": r["loaded_at"]} for r in loaded],
        "hits": [],
    }
    if not name or not loaded:
        return result
    rows = store().search_watchlist(match.query_tokens(name), limit=CANDIDATE_LIMIT)
    result["hits"] = match.rank(name, dob, rows)
    return result
