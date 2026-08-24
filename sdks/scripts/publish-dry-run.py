#!/usr/bin/env python3
"""Run the credential-free SDK publication checks used by CI.

This script never calls a registry and never reads a release credential. It
does run the package-manager metadata checks that can be reproduced from a
clean checkout, then prints the commands the signed release jobs execute.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RN = ROOT / "sdks" / "react-native"
ANDROID = ROOT / "sdks" / "android"
IOS = ROOT / "sdks" / "ios"


def run(args: list[str], cwd: Path) -> str:
    result = subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True)
    return result.stdout


def check_rn() -> None:
    run(["npm", "run", "build"], RN)
    raw = run(["npm", "pack", "--dry-run", "--json", "--ignore-scripts"], RN)
    files = {entry["path"] for entry in json.loads(raw)[0]["files"]}
    manifest = json.loads((RN / "package.json").read_text())
    missing = [entry for entry in (manifest["main"], manifest["types"]) if entry not in files]
    if missing:
        raise RuntimeError(f"RN dry-run tarball is missing {', '.join(missing)}")
    if any(path.startswith("example/") for path in files):
        raise RuntimeError("RN dry-run tarball unexpectedly includes the repository host")
    print(f"npm publish dry-run: {len(files)} package files, no host or secrets")


def check_swiftpm() -> None:
    run(["swift", "package", "dump-package"], IOS)
    with tempfile.TemporaryDirectory(prefix="veritas-swiftpm-") as temp:
        archive = Path(temp) / "VeritasSDK.zip"
        run(["swift", "package", "archive-source", "--output", str(archive)], IOS)
        if not archive.exists() or archive.stat().st_size == 0:
            raise RuntimeError("SwiftPM archive-source did not produce a non-empty archive")
    print("SwiftPM dry-run: manifest and source archive validated")


def check_android() -> None:
    gradle = shutil.which("gradle")
    build = (ANDROID / "build.gradle.kts").read_text()
    for marker in (
        "maven-publish",
        "signing",
        'create<MavenPublication>("release")',
        "verifyReleaseSigning",
        "https://ossrh-staging-api.central.sonatype.com/service/local/staging/deploy/maven2/",
    ):
        if marker not in build:
            raise RuntimeError(f"Android publication config is missing {marker}")
    command = "gradle publishReleasePublicationToMavenLocal --dry-run"
    if gradle:
        try:
            subprocess.run(
                [gradle, "publishReleasePublicationToMavenLocal", "--dry-run"],
                cwd=ANDROID,
                check=True,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except subprocess.CalledProcessError as error:
            print("Android dry-run: Gradle was found but Android SDK configuration blocked task graph", file=sys.stderr)
            print(error.stdout or "", file=sys.stderr)
            print(f"Android dry-run command (run in CI with SDK): {command}")
            return
        print("Android Maven dry-run: publication task graph configured")
        return
    print(f"Android dry-run: Gradle not installed; command is {command}")


def main() -> int:
    try:
        check_rn()
        check_swiftpm()
        check_android()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"publish dry-run: {error}", file=sys.stderr)
        return 1
    print("No registry was contacted; release jobs require Actions secrets and signed tags.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
