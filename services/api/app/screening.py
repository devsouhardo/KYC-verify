"""Sanctions/PEP screening — the provider seam.

Two implementations sit behind one call. The default is our own: the free
OFAC/UN/EU lists ingested by G5.1, matched by G5.2, no third party involved.
Setting SCREENING_URL switches to an OpenSanctions-compatible match API (yente)
instead — DEVIATIONS.md records that a commercial feed is a drop-in behind this
same interface the day a customer's risk appetite pays for one.

Fail-open by design: an outage logs and returns "not checked" rather than
blocking applicants, and a hit only ever demotes an approval to review, never
approves and never declines."""

import logging

import httpx

from app.config import settings

log = logging.getLogger("veritas.screening")

STEP = "screening"        # the level-config step that turns this on
FLAG = "watchlist_hit"
SCORE_MIN = 0.75  # ponytail: yente match score cutoff; tune against real hits


def required_by(session: dict) -> bool:
    """Did this session's level ask for a screening?

    Read from the level snapshot taken at creation (G10.8), so the answer is
    the one that applied to this session rather than whatever the level says
    today. A filed screening record counts too: the pipeline only ever files
    one when the step was on, so it answers for sessions created before
    snapshots existed — and it is what survives an erasure that has to keep
    proving a screening happened.

    Paired with `checked`, this is what separates "we were not obliged to
    screen" from "we were, and did not" — two facts a regulator reads very
    differently and that one false flag cannot tell apart."""
    return STEP in (session.get("level_snapshot") or {}).get("steps", []) or bool(session.get("screening"))


def screen(full_name: str | None, dob: str | None) -> dict:
    """-> {checked, provider, hits[], lists[], flags[]}.

    Structured rather than a bare reason list because the outcome is filed on
    the session and exported to regulators (G5.5): "we screened and found
    nothing" and "we never screened" are different facts, and a reviewer acting
    on a hit needs the matched name and its list, not a flag."""
    blank = {"checked": False, "provider": "", "hits": [], "lists": [], "flags": []}
    if not full_name:
        return blank
    try:
        outcome = _yente(full_name, dob) if settings().screening_url else _watchlist(full_name, dob)
    except Exception as exc:
        log.warning("screening skipped: %s", exc)
        return blank
    outcome["flags"] = [FLAG] if outcome["hits"] else []
    return outcome


def _watchlist(full_name: str, dob: str | None) -> dict:
    from app.compliance.screen import check

    # check() already reports whether anything was loaded to search: no lists
    # is "not checked", not "clean" — a table that never ingested would
    # otherwise clear every applicant silently.
    return {"provider": "watchlist", **check(full_name, dob or "")}


def _yente(full_name: str, dob: str | None) -> dict:
    url = settings().screening_url
    props: dict = {"name": [full_name]}
    if dob:
        props["birthDate"] = [dob]
    headers = {"Authorization": f"ApiKey {settings().screening_api_key}"} if settings().screening_api_key else {}
    r = httpx.post(
        f"{url.rstrip('/')}/match/default",
        json={"queries": {"q": {"schema": "Person", "properties": props}}},
        headers=headers,
        timeout=10,
    )
    r.raise_for_status()
    results = r.json().get("responses", {}).get("q", {}).get("results", [])
    return {
        "checked": True,
        "provider": "yente",
        "lists": [{"list": "opensanctions", "version": "", "loaded_at": ""}],
        "hits": [
            {
                "list": "opensanctions", "entry_id": x.get("id", ""), "score": round(x.get("score", 0), 4),
                "name": x.get("caption", ""), "aliases": [], "dob": "", "type": x.get("schema", ""),
                "programs": x.get("datasets", []),
            }
            for x in results if x.get("score", 0) >= SCORE_MIN
        ],
    }
