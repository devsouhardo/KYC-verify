# Contributing — humans and AI agents

This repo is worked by a small team plus AI coding agents (Claude Opus/Sonnet
and similar) that are handed a single GitHub issue each. Every issue in the
G0–G12 program is written to be self-contained; this file is the standing
protocol around them.

## Read order, always

1. `CLAUDE.md` — golden rules, branch rules, dev commands. Non-negotiable.
2. `DEVIATIONS.md` — technology decisions already made, with reasons. Do not
   relitigate them (Python stays, Cloud Run stays, model choices are settled).
3. Your assigned issue, fully — including its Boundaries and Verify sections.

## Picking work

- Work **only issues assigned to you**, and only from **your group** (the
  `group:GN` label / milestone). One issue at a time.
- Respect **Blocked by** in the issue body: if the blocking PRs are not merged
  into `dev`, do not start — comment that you're waiting instead.
- Never start a `blocked`-labeled issue without checking its blockers first.

## Environment

```bash
scripts/dev-local.sh up        # in-memory stack: API :8000, GUI :8088 (~2s)
scripts/dev-local.sh up full   # compose: emulators + real face container
cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q
cd frontend && npm test && npm run check:bundle   # tests + typecheck + bundle budget
```

Seeded local identity: key `vk_test_localdevlocaldevlocal000`, customer
`cus_local`, level `lv_local`.

### iOS/macOS SDK verification

The iOS SDK route runs on the maintainer's macOS development machine, where
Xcode and the iOS Simulator are installed; it is not run in CI. From the repo
root, run the SwiftPM unit tests with:

```bash
cd sdks/ios && swift test
```

For XCTest on a simulator, first choose an available or booted device from
`xcrun simctl list devices`, then run (replacing `<device>` with its name):

```bash
cd sdks/ios
xcodebuild test -scheme VeritasSDK -destination 'platform=iOS Simulator,name=<device>'
```

When `sdks/ios/README.md` is created in the SDK work, it should point back to
this section for the maintainer-machine verification route.

`./sdks/scripts/ios-e2e.sh --device` additionally needs, once:

- **`xcodegen`** (`brew install xcodegen`) — the SPM package's test target runs
  "tool-hosted," which Xcode refuses on a physical device outright. `--device`
  builds `sdks/ios/DeviceHost/` instead: an xcodegen-generated app host whose
  test target points at the same `Tests/VeritasSDKTests/VeritasSDKTests.swift`
  and depends on the `VeritasSDK` package locally, so both routes run identical
  test code. `project.yml` is the checked-in source; the `.xcodeproj` is
  regenerated on every run and gitignored.
- **A Development Team signed into Xcode** (Xcode → Settings → Accounts → add
  an Apple ID) — a free Personal Team is enough for local device testing. The
  team ID lives in `DeviceHost/project.yml`'s `DEVELOPMENT_TEAM`.
- **Developer Mode enabled on the iPhone** (Settings → Privacy & Security →
  Developer Mode → on → restart → confirm), and, the first run only, the
  Developer App certificate trusted on-device (Settings → General → VPN &
  Device Management → the certificate → Trust).

### Android SDK verification

CI (`android` job in `.github/workflows/sdks.yml`) builds the library and runs
the JVM unit suite and lint (`./gradlew build`) on every push. The instrumented
suite needs a running emulator and stays a local/manual gate, run on the
maintainer's macOS development machine — `sdks/scripts/android-e2e.sh` wraps it
(in-process fake by default, `API_URL`/`GCS_URL` to drive a real stack,
`--testlab` for Firebase Test Lab), or by hand:

```bash
cd sdks/android
./gradlew connectedDebugAndroidTest
```

That machine needs, once:

- The Android SDK's `emulator` and `platform-tools`, plus `cmdline-tools`
  (`sdkmanager`/`avdmanager`) — installable standalone from
  `https://dl.google.com/android/repository/commandlinetools-mac-*_latest.zip`
  into `$ANDROID_HOME/cmdline-tools/latest` if Android Studio didn't already
  provision them.
- A system image and AVD: `sdkmanager "system-images;android-<api>;google_apis;arm64-v8a"`,
  then `avdmanager create avd -n veritas_test -k "system-images;android-<api>;google_apis;arm64-v8a" -d pixel_7`.
- **JDK 21 or older for the daemon** (`brew install openjdk@21`) — AGP does not
  run `connectedDebugAndroidTest` on newer JDKs, even though `./gradlew build`
  (JVM-only) works fine on whatever `java` is on `PATH`. `gradle-daemon-jvm.properties`
  pins `toolchainVersion=21` and Gradle's daemon JVM auto-discovery finds it via
  `/usr/libexec/java_home` — but Homebrew's `openjdk@21` is keg-only, so it's
  invisible there until linked once: `sudo ln -sfn
  /opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk
  /Library/Java/JavaVirtualMachines/openjdk-21.jdk`. No `-Dorg.gradle.java.home`
  needed once that symlink exists.

Gradle itself is *not* on that list any more: `sdks/android/gradlew` is
committed, so the wrapper fetches the pinned 8.9 (AGP 8.7's floor) and CI, this
machine and the crabbox box all build with the same one. Use `./gradlew`
everywhere; a system `gradle` is no longer needed or wanted.

Boot the AVD headless before running the instrumented suite:

```bash
emulator -avd veritas_test -no-window -no-audio -no-boot-anim &
adb wait-for-device
```

Against `up full` (`GCS_URL=http://10.0.2.2:4588`), the API's signed URLs must
also resolve from the emulator: `docker-compose.yml`'s `STORAGE_PUBLIC_HOST`
defaults to `http://localhost:4588` for the browser/Playwright e2e (which runs
on the host), so override it for Android — `STORAGE_PUBLIC_HOST=http://10.0.2.2:4588
scripts/dev-local.sh up full` — or the bucket read-back leg fails with a
`ConnectException` to `localhost:4588` from inside the emulator.

## The loop (no drift, no early exit)

1. **Read** every file your issue names before writing code.
2. **Plan** briefly (PR description or issue comment), then implement **only
   the issue's scope**. No refactors, no drive-by fixes, no new dependencies
   unless the issue names them — propose extras in a comment instead.
3. **Verify**: run every checkbox in the issue's "Verify — task-specific"
   section AND the generic Definition of done. Loop implement → verify → fix
   until everything actually passes on your machine. "Should work" is not done.
4. **Evidence**: paste real command outputs and screenshots into the PR body.
   A claim without its output doesn't count.
5. **Finish**: PR into `dev` (never `main`), conventional-commit title
   (`feat(api): …`, `fix(frontend): …`, `infra:`, `docs:`), `Closes #N`, stop.
   You do not merge your own PR.

## Staleness rule (context rot)

Issue briefs were written against a snapshot of `dev` (each issue's footer
names the commit). The repo has moved since. **The repo always wins**: if a
file/line pointer is stale, find the current location, adapt, and note the
drift in your PR — a stale pointer is never a blocker and never a reason to
recreate deleted code.

## Conflict avoidance

- Groups own disjoint paths (each issue's Boundaries section lists yours).
  Never edit another group's paths; needed interface changes get proposed in a
  comment, not made.
- Shared hotspots (`services/api/app/routers/journey.py`, `routers/v1.py`,
  `app/db.py`): check open PRs before touching; if one is in flight, agree an
  order in comments and rebase early.

## Hard lines

- Never push `main`, never run production mutations (deploys, cutovers, data
  migrations) without Siam's explicit go recorded on the issue.
- Never fake a Verify pass — no mocking away a real dependency to make a check
  green, no skipping a failing check "temporarily".
- Secrets only via Secret Manager/Terraform env — never in code, tests, or
  fixtures. `grep` your diff for keys before pushing.
- No AI attribution in commits, PRs, or code (no "Generated with…",
  no Co-Authored-By bots).
- Blocked (missing access, contradictory instructions, broken precondition)?
  Comment exactly what's missing on the issue and stop. Guessing around a
  blocker is how wrong code ships.
