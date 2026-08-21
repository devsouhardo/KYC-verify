"""Small, dependency-free notification templates.

Templates are files rather than inline strings so copy changes remain easy to
review. Only explicitly supplied placeholders are accepted and every value is
HTML-escaped for the HTML variant.
"""

import html
import re
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).with_name("templates")
_PLACEHOLDER = re.compile(r"{{\s*([a-z_]+)\s*}}")


@dataclass(frozen=True)
class Message:
    subject: str
    text: str
    html: str


def _render(name: str, values: dict[str, str], *, escape: bool) -> str:
    template = (_ROOT / name).read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise ValueError(f"missing notification template value: {key}")
        value = str(values[key])
        return html.escape(value, quote=True) if escape else value

    rendered = _PLACEHOLDER.sub(replace, template).strip()
    if _PLACEHOLDER.search(rendered):
        raise ValueError(f"unresolved placeholder in notification template: {name}")
    return rendered


def applicant_result(*, customer_name: str, outcome: str, reference: str) -> Message:
    label = "approved" if outcome == "approved" else "not approved"
    values = {
        "customer_name": customer_name or "the organization that requested your check",
        "outcome": label,
        "reference": reference or "Not provided",
    }
    return Message(
        subject=f"Your identity check is {label}",
        text=_render("applicant_result.txt", values, escape=False),
        html=_render("applicant_result.html", values, escape=True),
    )


def review_alert(*, customer_name: str, session_id: str, reference: str) -> Message:
    values = {
        "customer_name": customer_name or "Your team",
        "session_id": session_id,
        "reference": reference or "Not provided",
    }
    return Message(
        subject="A verification needs review",
        text=_render("review_alert.txt", values, escape=False),
        html=_render("review_alert.html", values, escape=True),
    )


def credential_link(*, url: str) -> Message:
    """The holder's retrieval link (G6.6). It names what the link can do, and
    for how long, because a magic link is a bearer token and the person holding
    it should be told so in the same breath they are handed it."""
    from app.vc.wallet import LINK_TTL_S

    values = {"url": url, "days": str(LINK_TTL_S // 86400)}
    return Message(
        subject="Your identity check is saved",
        text=_render("credential_link.txt", values, escape=False),
        html=_render("credential_link.html", values, escape=True),
    )
