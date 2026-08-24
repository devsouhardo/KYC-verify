#!/usr/bin/env python3
"""Guards the one thing the three SDKs and the Web SDK must never drift on:
the event surface a customer's analytics code binds to.

Two halves, both required:
  1. the docs agree — sdks/README-contract.md's event table matches the Web SDK
     table in docs/integration.html (event name + payload fields);
  2. the code agrees — each SDK's own event type declares exactly those events
     with exactly those payload fields.

Half 2 is the one that catches a rename: prose is easy to leave behind.
"Fires when" wording may reasonably differ per platform and is not compared.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# An event's identity for comparison: its name plus the set of payload field
# names. Types are deliberately out of scope — Kotlin's String, Swift's String
# and TypeScript's string are the same contract, spelled three ways.
Events = dict[str, tuple[str, ...]]


def _fields(payload: str) -> tuple[str, ...]:
    """`{ status }` / `<code>{ status }</code>` -> ('status',)."""
    return tuple(sorted(re.findall(r"\w+", re.sub(r"<[^>]+>|`", "", payload))))


def web_sdk() -> Events:
    html = (ROOT / "docs/integration.html").read_text()
    section = html.split("Web SDK (embedded)", 1)[1]
    table = section[: section.index("</table>")]
    rows = re.findall(r"<tr><td><code>(\w+)</code></td><td>.*?</td><td>(<code>.*?</code>)</td></tr>", table)
    return {name: _fields(payload) for name, payload in rows}


def contract() -> Events:
    md = (ROOT / "sdks/README-contract.md").read_text()
    section = md.split("## Events", 1)[1]
    rows = re.findall(r"^\|\s*`(\w+)`\s*\|.*\|\s*(`.*?`)\s*\|$", section, re.MULTILINE)
    return {name: _fields(payload) for name, payload in rows}


def kotlin() -> Events:
    """sealed class VeritasEvent { data class Ready(val status: String) ... }"""
    src = (ROOT / "sdks/android/src/main/kotlin/com/veritas/sdk/VeritasSDK.kt").read_text()
    body = src.split("sealed class VeritasEvent", 1)[1]
    return {
        name.lower(): tuple(sorted(re.findall(r"val (\w+):", params)))
        for name, params in re.findall(r"data class (\w+)\(([^)]*)\)", body)
    }


def swift() -> Events:
    """public enum VeritasEvent { case ready(status: String) ... }"""
    src = (ROOT / "sdks/ios/Sources/VeritasSDK/VeritasSDK.swift").read_text()
    body = src.split("enum VeritasEvent", 1)[1]
    return {
        name: tuple(sorted(re.findall(r"(\w+)\s*:", params)))
        for name, params in re.findall(r"case (\w+)\(([^)]*)\)", body)
    }


def typescript() -> Events:
    """interface EventPayloadMap { ready: { status: string } ... } — the map the
    exported VeritasEvent union is derived from, so it is where a drift lands."""
    src = (ROOT / "sdks/react-native/src/index.ts").read_text()
    body = src.split("interface EventPayloadMap", 1)[1]
    body = body[: body.index("\n}")]
    return {
        name: tuple(sorted(re.findall(r"(\w+)\s*:", fields)))
        for name, fields in re.findall(r"(\w+)\s*:\s*\{([^}]*)\}", body)
    }


SOURCES = {
    "sdks/README-contract.md": contract,
    "sdks/android/…/VeritasSDK.kt": kotlin,
    "sdks/ios/…/VeritasSDK.swift": swift,
    "sdks/react-native/src/index.ts": typescript,
}


def main() -> int:
    web = web_sdk()
    if not web:
        print("FAIL: parsed no events out of docs/integration.html — the table shape changed")
        return 1

    failed = False
    for label, parse in SOURCES.items():
        try:
            found = parse()
        except (OSError, IndexError) as e:
            print(f"FAIL {label}: could not parse the event type ({type(e).__name__})")
            failed = True
            continue
        if found == web:
            continue
        failed = True
        print(f"FAIL {label} has drifted from the Web SDK:")
        for name in sorted(set(web) | set(found)):
            if web.get(name) != found.get(name):
                print(f"    {name}: web={web.get(name)} {label}={found.get(name)}")

    if failed:
        return 1
    print(f"Event contract matches across the Web SDK and {len(SOURCES)} sources "
          f"({len(web)} events): {', '.join(sorted(web))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
