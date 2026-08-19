#!/usr/bin/env python3
"""Fails if sdks/README-contract.md's event table drifts from the Web SDK
event table in docs/integration.html (event name + payload must match
exactly; "fires when" prose may reasonably differ per platform)."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _web_sdk_events() -> dict[str, str]:
    html = (ROOT / "docs/integration.html").read_text()
    section = html.split("Web SDK (embedded)", 1)[1]
    table = section[: section.index("</table>")]
    rows = re.findall(
        r"<tr><td><code>(\w+)</code></td><td>.*?</td><td>(<code>.*?</code>)</td></tr>",
        table,
    )
    return {name: _norm(payload) for name, payload in rows}


def _contract_events() -> dict[str, str]:
    md = (ROOT / "sdks/README-contract.md").read_text()
    section = md.split("## Events", 1)[1]
    rows = re.findall(r"^\|\s*`(\w+)`\s*\|.*\|\s*(`.*?`)\s*\|$", section, re.MULTILINE)
    return {name: _norm(payload) for name, payload in rows}


def _norm(s: str) -> str:
    return re.sub(r"<[^>]+>|`", "", s).strip()


def main() -> int:
    web, contract = _web_sdk_events(), _contract_events()
    if web != contract:
        print("Event contract drift between docs/integration.html and sdks/README-contract.md:")
        for name in sorted(set(web) | set(contract)):
            if web.get(name) != contract.get(name):
                print(f"  {name}: web={web.get(name)!r} contract={contract.get(name)!r}")
        return 1
    print(f"Event contract matches ({len(web)} events): {', '.join(sorted(web))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
