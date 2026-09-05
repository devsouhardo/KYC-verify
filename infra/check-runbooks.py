#!/usr/bin/env python3
"""Every alert policy names a runbook, and every runbook exists (G12.3).

Reads infra/terraform/monitoring.tf: each google_monitoring_alert_policy must
carry a documentation block whose content links https://pp.tuiber.com/veritas…#rb-<name>,
where <name> is the prefix of its display_name ("face-errors: …"), and that
anchor must exist as an id in the docs page the URL maps to (veritas →
docs/index.html, veritas-<page> → docs/<page>.html). Exit 1 on the first gap,
listing all of them — an alert nobody can act on is noise with a pager attached.

Run by infra/check.sh; no network, no credentials."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TF = ROOT / "infra" / "terraform" / "monitoring.tf"
URL = re.compile(r"https://pp\.tuiber\.com/(veritas(?:-[a-z-]+)?)#([A-Za-z0-9_-]+)")


def docs_file(slug: str) -> Path:
    return ROOT / "docs" / ("index.html" if slug == "veritas" else slug.removeprefix("veritas-") + ".html")


def main() -> int:
    text = TF.read_text()
    blocks = re.split(r'(?m)^resource "google_monitoring_alert_policy" "', text)[1:]
    problems: list[str] = []
    seen: list[str] = []
    for block in blocks:
        name = block.split('"', 1)[0]
        display = re.search(r'display_name\s*=\s*"([^":]+):', block)
        if not display:
            problems.append(f"{name}: display_name must read \"<runbook-name>: <what>\"")
            continue
        expected = "rb-" + display.group(1).strip()
        doc = re.search(r"documentation \{(.*?)\n  \}", block, re.S)
        link = URL.search(doc.group(1).replace("${local.runbook}", "https://pp.tuiber.com/veritas#rb-")) if doc else None
        if not link:
            problems.append(f"{name}: no documentation block linking a runbook")
            continue
        slug, anchor = link.groups()
        if anchor != expected:
            problems.append(f"{name}: runbook anchor #{anchor} does not match display_name prefix (#{expected})")
        page = docs_file(slug)
        if not page.exists() or f'id="{anchor}"' not in page.read_text():
            problems.append(f"{name}: {page.relative_to(ROOT)} has no id=\"{anchor}\"")
        seen.append(anchor)
    for p in problems:
        print("FAIL:", p)
    if problems:
        return 1
    print(f"runbooks: {len(seen)} alert policies, every one links an existing runbook")
    return 0


if __name__ == "__main__":
    sys.exit(main())
