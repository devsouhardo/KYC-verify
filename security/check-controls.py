#!/usr/bin/env python3
"""docs/soc2-readiness.html: every control row has a status and an owner (G12.5).

A readiness table with a blank owner is a control nobody will move. Exit 1
naming the row. Run by the security CI job; stdlib only."""

import re
import sys
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "docs" / "soc2-readiness.html"
OWNERS = {"Siam", "Sou-hardo", "Nasif"}
STATUSES = {"exists", "partial", "gap"}


def main() -> int:
    html = PAGE.read_text()
    table = html.split('<table id="controls">', 1)[1].split("</table>", 1)[0]
    rows = re.findall(r"<tr>(.*?)</tr>", table, re.S)[1:]  # skip the header
    bad = []
    for r in rows:
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td>(.*?)</td>", r, re.S)]
        control, status, owner = cells[0], cells[4], cells[5]
        if status not in STATUSES or owner not in OWNERS:
            bad.append(f"{control!r}: status={status!r} owner={owner!r}")
    for b in bad:
        print("FAIL:", b)
    if bad:
        return 1
    print(f"controls: {len(rows)} rows, every one has a status and an owner")
    return 0


if __name__ == "__main__":
    sys.exit(main())
