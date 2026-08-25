#!/usr/bin/env python3
"""Guards the one thing the three SDKs and the Web SDK must never drift on:
the event surface a customer's analytics code binds to.

Three halves, all required:
  1. the docs agree — sdks/README-contract.md's event table matches the Web SDK
     table in docs/integration.html (event name + payload fields);
  2. the code agrees — each SDK's own event type declares exactly those events
     with exactly those payload fields, and the shipped Web SDK code
     (frontend/src/lib/journey.ts + frontend/public/veritas.js) declares the
     same event names;
  3. the React Native bridge's two magic strings — the native module name and
     the event channel — are spelled identically in all four files that carry
     them.

The reference every source is compared against is docs/integration.html; the
Web SDK's own code is a checked source like the other four, not the reference.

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


def web_code() -> set[str]:
    """The shipped Web SDK, names only: neither file declares payload fields.
    journey.ts's `emit` union is the full event set; veritas.js dispatches only
    the two it maps to callbacks, so its strings must be a subset of that set.

    Without this the only "Web SDK" the gate ever read was the HTML table —
    renaming `completed` in both journey.ts and veritas.js left every check
    green while a customer's onComplete stopped firing.
    """
    union = re.search(r"emit\(type: ([^,]+),", (ROOT / "frontend/src/lib/journey.ts").read_text())
    names = set(re.findall(r'"(\w+)"', union.group(1))) if union else set()
    dispatch = set(re.findall(r'type === "(\w+)"', (ROOT / "frontend/public/veritas.js").read_text()))
    # A stray name in veritas.js is no longer a subset, so unioning it in makes
    # the comparison below fail on a rename in either file.
    return names if dispatch <= names else names | dispatch


# The React Native bridge's two magic strings. Every package test injects a fake
# native module, so nothing in `npm test` ever resolves NativeModules.VeritasNative
# or subscribes to the real channel — rename one of these six literals and the
# bridge is dead on device with every gate green.
RN = "sdks/react-native"
RN_KOTLIN = f"{RN}/android/src/main/java/com/veritas/reactnative/VeritasReactModule.kt"
RN_MODULE_NAME = {
    # `NativeModules?.` — the real lookup optional-chains, so a plain `\.` here
    # would only ever match the doc comment above it and never the live path.
    f"{RN}/src/index.ts": r"NativeModules\??\.(\w+)",
    RN_KOTLIN: r'getName\(\): String = "(\w+)"',
    f"{RN}/ios/VeritasReactNativeModule.swift": r"@objc\((\w+)\)",
    f"{RN}/ios/VeritasReactNativeModule.m": r"RCT_EXTERN_MODULE\((\w+),",
}
RN_EVENT_CHANNEL = {
    f"{RN}/src/index.ts": r'NATIVE_EVENT = "(\w+)"',
    RN_KOTLIN: r'EVENT_NAME = "(\w+)"',
    f"{RN}/ios/VeritasReactNativeModule.swift":
        r'(?:supportedEvents\(\) -> \[String\]! \{ \["|sendEvent\(withName: ")(\w+)"',
}


def rn_bridge(kind: str, patterns: dict[str, str]) -> bool:
    """One literal, spelled the same everywhere — or a named failure."""
    ok = True
    values: set[str] = set()
    for path, pattern in patterns.items():
        hits = re.findall(pattern, (ROOT / path).read_text())
        if not hits:
            print(f"FAIL {kind}: no match in {path} — the file was restructured, "
                  "so this check went blind rather than red")
            ok = False
        values.update(hits)
    if len(values) > 1:
        print(f"FAIL {kind}: spelled {len(values)} ways across the bridge: {sorted(values)}")
        ok = False
    return ok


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

    code = web_code()
    if code != set(web):
        failed = True
        print("FAIL frontend Web SDK code has drifted from docs/integration.html:")
        print(f"    only in code: {sorted(code - set(web))}  only in docs: {sorted(set(web) - code)}")

    if not rn_bridge("RN native module name", RN_MODULE_NAME):
        failed = True
    if not rn_bridge("RN event channel", RN_EVENT_CHANNEL):
        failed = True

    if failed:
        return 1
    print(f"Event contract matches across the Web SDK (docs + code) and {len(SOURCES)} "
          f"sources ({len(web)} events): {', '.join(sorted(web))}")
    print("RN bridge: one native module name and one event channel across all four files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
