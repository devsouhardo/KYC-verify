"""Sanctions/PEP screening against an OpenSanctions-compatible match API
(yente). Disabled — a clean no-op — until SCREENING_URL is set, so the wiring
ships now and enabling it later is pure config. Fail-open by design: an outage
logs and skips rather than blocking applicants; a hit only ever demotes an
approval to review, never approves."""

import logging

import httpx

from app.config import settings

log = logging.getLogger("veritas.screening")

SCORE_MIN = 0.75  # ponytail: yente match score cutoff; tune against real hits


def screen(full_name: str | None, dob: str | None) -> list[str]:
    """-> ["sanctions_hit"] on a confident match, [] otherwise (or disabled)."""
    url = settings().screening_url
    if not url or not full_name:
        return []
    props: dict = {"name": [full_name]}
    if dob:
        props["birthDate"] = [dob]
    headers = {"Authorization": f"ApiKey {settings().screening_api_key}"} if settings().screening_api_key else {}
    try:
        r = httpx.post(
            f"{url.rstrip('/')}/match/default",
            json={"queries": {"q": {"schema": "Person", "properties": props}}},
            headers=headers,
            timeout=10,
        )
        r.raise_for_status()
        results = r.json().get("responses", {}).get("q", {}).get("results", [])
        return ["sanctions_hit"] if any(x.get("score", 0) >= SCORE_MIN for x in results) else []
    except Exception as exc:
        log.warning("screening skipped: %s", exc)
        return []
