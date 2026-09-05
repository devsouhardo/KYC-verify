#!/usr/bin/env python3
"""The version a package declares, and whether a release tag agrees with it.

    release-version.py <android|ios|rn> --current        -> prints the version
    release-version.py <android|ios|rn> <pkg>/vX.Y.Z     -> prints X.Y.Z, exit 1 on mismatch

A tag that names a version the package does not carry must fail before
anything is signed or pushed (publish-sdks.yml runs this in every release
job and asserts the mismatch case on every PR)."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def current(pkg: str) -> str:
    if pkg == "android":
        # build.gradle.kts takes VERSION from -PVERSION and defaults to this.
        m = re.search(r'gradleProperty\("VERSION"\)\.orElse\("([^"]+)"\)', (ROOT / "sdks/android/build.gradle.kts").read_text())
    elif pkg == "ios":
        m = re.search(r"s\.version\s*=\s*'([^']+)'", (ROOT / "sdks/ios/VeritasSDK.podspec").read_text())
    elif pkg == "rn":
        return json.loads((ROOT / "sdks/react-native/package.json").read_text())["version"]
    else:
        sys.exit(f"unknown package {pkg!r}: android | ios | rn")
    if not m:
        sys.exit(f"could not read the {pkg} version")
    return m.group(1)


def main() -> int:
    pkg, arg = sys.argv[1], sys.argv[2]
    version = current(pkg)
    if arg == "--current":
        print(version)
        return 0
    m = re.fullmatch(rf"{pkg}/v(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)", arg)
    if not m:
        print(f"tag {arg!r} is not {pkg}/vX.Y.Z", file=sys.stderr)
        return 1
    if m.group(1) != version:
        print(f"tag says {m.group(1)}, {pkg} declares {version} — bump the package before tagging", file=sys.stderr)
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
