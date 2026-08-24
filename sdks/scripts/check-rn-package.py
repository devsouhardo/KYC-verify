#!/usr/bin/env python3
"""Publish gate for @veritas/react-native (G8.6).

`npm pack` silently DROPS symlinks instead of following them, so a `files`
entry that contains one (the example host's `Sources/VeritasSDK` view onto
`sdks/ios`) publishes a podspec pointing at sources the tarball never carried.
This asserts the tarball is what a consumer needs and nothing else:

  * the built bridge (`main`/`types`) is in it,
  * the repo-local example host is not,
  * no packed path is a symlink.
"""

import json
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "react-native"


def main() -> int:
    manifest = json.loads((PKG / "package.json").read_text())
    out = subprocess.run(
        ["npm", "pack", "--dry-run", "--json"],
        cwd=PKG,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    packed = {f["path"] for f in json.loads(out)[0]["files"]}

    errors: list[str] = []
    for entry in (manifest["main"], manifest["types"]):
        if entry not in packed:
            errors.append(f"{entry} missing from the tarball — run `npm run build` first")

    example = sorted(p for p in packed if p.startswith("example/"))
    if example:
        errors.append(
            "the repo-local example host is in the tarball "
            f"({len(example)} files, e.g. {example[0]}) — drop \"example\" from `files`"
        )

    for name in manifest["files"]:
        root = PKG / name
        if not root.exists():
            continue
        for path in [root, *root.rglob("*")] if root.is_dir() else [root]:
            if path.is_symlink():
                errors.append(
                    f"{path.relative_to(PKG)} is a symlink inside a published path — "
                    "npm pack drops it and the consumer gets a dangling reference"
                )

    for err in errors:
        print(f"rn package gate: {err}", file=sys.stderr)
    if errors:
        return 1
    print(f"rn package gate: {len(packed)} files, no example host, no symlinks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
