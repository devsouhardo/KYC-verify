# veritas-serverless

Serverless KYC on GCP. The 10-doc spec suite in `docs/` (live at
pp.tuiber.com/veritas…) is the source of truth; update it in the same PR when
reality diverges.

## Map

| Where | What |
|---|---|
| `services/api/` | FastAPI: `/v1` customer API, `/j` journey, `/d` dashboard, `/internal/cron`; decisions, webhooks, extraction ladder |
| `services/face/` | InsightFace container: rectify, portrait, liveness+match; models baked in image |
| `frontend/` | Vite + React GUI (journey + ops dashboard); serve `dist/`, never `src/` |
| `sdks/` | Native capture SDKs — `ios/`, `android/`, `react-native/` — against one event contract (`README-contract.md`) |
| `infra/terraform/` | All GCP resources; `envs/{dev,prod}.tfvars` |
| `e2e/` | The gate: `run.sh` (API smoke + no-browser door + signed upload + GUI walk); `specs/` = Playwright (capture with a real camera, Web SDK, dashboard) |
| `infra/check.sh` | terraform fmt/validate + trivy policy scan + alert-runbook check, offline |
| `security/` | Scanner suppressions (reason + expiry) and the readiness-table check; `scripts/security-check.sh` = CI's `security` job locally |
| `e2e/load/` | k6 soak of the sandbox journey against the latency budget (`bash cbx.sh load`, manual `Load test` workflow) |
| `scripts/` | `dev-local.sh`, `deploy.sh` (bootstrap), `promote.sh` (prod), `mint-key.py`, `set-dashboard-claims.py` |
| `.claude/skills/` | `dev-local`, `verify` — read before running/shipping; `new-loop` — spin up a domain |

## Branch rules

- One GCP project (**veritas-serverless**) serves the live environment today.
  The veritas-dev / veritas-prod split (`cloudbuild.prod.yaml`,
  `scripts/promote.sh`) is the future shape, not wired yet.
- `dev` — all work lands here (direct or feature branches → PR into dev).
  GitHub Actions (`.github/workflows/ci.yml`) runs tests + typecheck on every
  PR and every dev push — free minutes, native PR checks. No deploy.
- `main` — deploys automatically. Only PRs `dev → main`, never direct pushes.
  **No check is enforced, and none can be**: branch protection and rulesets are
  not available on this repo's plan (`gh api …/branches/main/protection` → 403
  "Upgrade to GitHub Pro"). Every Actions job is advisory — the gates that
  actually stand between a bad change and production are the ones inside
  `cloudbuild.yaml`, which is why the deploy path carries its own tests.
  Cloud Build trigger `deploy-main`
  (`cloudbuild.yaml`): tests → build both images → terraform apply → firebase
  hosting → e2e smoke against the live API. Deploys stay on Cloud Build
  because they belong inside GCP (registry pushes, terraform via ADC).
  Builds never push back to GitHub, so a build cannot retrigger itself.
- Conventional commits (`feat(api):`, `fix(face):`, `infra:`, `docs:`).
- Manual fallback: `PROJECT=veritas-serverless ./scripts/deploy.sh` +
  `firebase deploy --only hosting`.

## Crabbox — heavy work goes to the shared box

Anything docker-heavy — the compose/full stack build, full `scripts/check.sh`,
`e2e/run.sh` — runs on the shared Hetzner box via `bash cbx.sh …`, never on the
laptop. Quick in-memory dev and single-file test loops stay local.

`cbx.sh` is this repo's wrapper; it shells out to the `crabbox` CLI itself,
which isn't part of the repo and has to be on `PATH` separately:
`brew install openclaw/tap/crabbox` (crabbox.sh). Verify with `crabbox doctor`.

```sh
bash cbx.sh up demo        # sync + full stack on the box (API :8000, GUI :8088)
bash cbx.sh gate demo      # EVERY surface the box can gate, in one run (boots `up` + `quick`)
bash cbx.sh test demo      # scripts/check.sh there (api+face pytest, frontend tests+bundle)
bash cbx.sh sql demo       # alembic up/down/up + the SQLStore integration tests
bash cbx.sh security demo  # CI's security job: pip-audit, npm audit, trivy fs + api image, readiness table
bash cbx.sh load demo      # k6 soak: RATE req/s (100) × DURATION (10m) against the quick API
bash cbx.sh face demo      # services/face: the container's own gate (needs `up`)
bash cbx.sh android demo   # sdks/android: gradlew build + assembleDebugAndroidTest
bash cbx.sh apk demo       # sdks/android: the Firebase Test Lab artifact
bash cbx.sh ios demo       # sdks/ios: swift build+test on Linux, in Docker; live /j vs `up`
bash cbx.sh rn demo        # sdks/react-native: TS build+test+typecheck, pack, contract, Kotlin bridge
bash cbx.sh contract demo  # the shared event contract across all four SDKs
bash cbx.sh tf demo        # infra/check.sh: terraform fmt/validate + trivy (required)
bash cbx.sh e2e demo       # e2e/run.sh there, every leg required (run `up` first)
bash cbx.sh api-contract demo     # schemathesis over /v1/openapi.json (429s under fuzz; see verify)
bash cbx.sh spec demo journey     # browser e2e (also journey-blur, journey-selfie, web-sdk, dashboard)
bash cbx.sh quick demo     # quick stack on :8001/:8089, beside compose (dashboard specs)
bash cbx.sh tunnel demo &  # box localhost → your browser   · also: logs | pw | down
bash cbx.sh get demo <remote-path> <local-path>   # pull screenshots/artifacts
```

- Shared box (Siam + Sou-hardo), fixed ports (8000/8088/8100/4588/5433 compose,
  8001/8089 quick, 5434 the throwaway Postgres `sql` uses): one veritas stack at
  a time — `ssh crabbox 'docker ps'` shows who's on. Everything that *can* run
  there does; the two that cannot are hardware: Android **instrumented** tests
  (no `/dev/kvm`) and anything needing **Xcode** (no macOS). `cbx.sh ios` still
  runs the Linux half in a `swift` container, and `cbx.sh gate` ends by naming
  the four things it did not run — those two holes plus `apk` (no extra
  coverage) and `api-contract` (red for a pre-existing reason) — rather than
  passing over them.
- Commit before `up`: a tree matching HEAD syncs in ~1 s, dirty ≈ 15–20 s.
- Clean up when done: `bash cbx.sh down demo` stops this repo's containers, the
  GUI and the quick stack `gate` boots (synced files persist for fast re-sync;
  full wipe printed by `down`).
- The box serves tuiber.com prod: crabbox user has no sudo, never bind public
  ports, reach services via `tunnel` only.
- Box identity + key live in each user's crabbox config (`crabbox config path`
  — `~/Library/Application Support/crabbox/config.yaml` on macOS for the CLI
  version this repo installs via `brew install openclaw/tap/crabbox`; static
  host 46.62.232.186, user crabbox, `workRoot` camelCased), never in the repo.
  `crabbox doctor` confirms it's actually being read.

## Mobile SDKs — who builds what, and where

Hardware decides this, not taste.

**Android → crabbox.** `bash cbx.sh android <name>` compiles the library,
assembles both AARs, runs the JVM unit tests and lints — ~2 min cold, ~15 s
warm. The box carries the Android SDK at `~/Android/Sdk` (build-tools 35/36,
platform-tools, NDK) and Gradle comes from the checked-in wrapper, so there is
nothing to install and CI builds with the same 8.9.

What does **not** run there: the capture e2e, `./sdks/scripts/android-e2e.sh`.
The box is a Hetzner VM with no `/dev/kvm` and no `system-images` — no AVD
boots, and the emulator refuses x86 images without hardware acceleration. That
gate needs an emulator or a plugged-in phone, which today means Nasif's Mac
(AVD setup in [CONTRIBUTING.md](CONTRIBUTING.md)). It defaults to an in-process
fake `/j/…` and takes `API_URL`/`GCS_URL` to run against a real stack.
`--testlab` hands the same self-instrumenting APK to Firebase Test Lab (real
devices, same GCP project, billed) if it ever has to gate CI. The G8.7 offline
queue has its own device script alongside it,
`sdks/scripts/offline-queue-device-test.sh`.

**iOS → local, on Nasif's Mac.** [@nasifsafwan](https://github.com/nasifsafwan)
owns everything Apple. `./sdks/scripts/ios-e2e.sh` is his gate: `swift test`
plus an iOS Simulator build/test, `--device` for a real iPhone. He has the only
Mac and the only iPhone, so an iOS change is not verified until it has run
there — paste the output into the PR the way `verify` asks for screenshots.
Setup for that machine is in [CONTRIBUTING.md](CONTRIBUTING.md).

The `ios` CI job builds on `ubuntu-latest` and stays green now that capture has
landed (G8.4/G8.5) only because every Apple framework is behind
`#if canImport(…)`. Read that for what it is: **Linux compiles the capture code
out**, so `AVFoundation`, `UIKit` and `BackgroundTasks` paths are compiled
nowhere but a Mac. CI proves the package still builds; it does not prove the
SDK does. `--device` is the only gate that touches a camera at all — the
Simulator has none.

`bash cbx.sh ios <name>` runs that same Linux build and its 20 tests on the box,
in a `swift:6.1` container — so an iOS change has a gate before it is pushed,
covering `JourneyClient`, `OfflineUploadQueue` and the quality thresholds.
Two tests skip themselves there (they need ImageIO). The container runs on
`--network host` with `VERITAS_IOS_API_URL` set, so the one test that speaks
the real `/j` contract runs against compose instead of skipping — run `up`
first.

**React Native → the box (or anywhere, for the TS half).** `npm test` on the
TypeScript bridge runs on any machine. The Kotlin module under
`sdks/react-native/android/` is compiled by `cbx.sh rn` and the `android` CI
job, both driving `sdks/android`'s wrapper at it — it belongs to no generated
host app here, so nothing else ever built it. The Swift half stays Mac-only.

## Who writes the code — Claude orchestrates, Opus signs off

Other models may write code here. None of them may decide it is done. Full
rules for every agent, Claude or not, in [AGENTS.md](AGENTS.md).

- **Claude Code starts the task and stays the orchestrator.** Codex and ChatGPT
  are delegates: hand them a scoped piece, take the diff back, integrate it
  yourself. They never pick the approach, own the branch, or call it finished.
- **Sanitize what comes back.** Read the whole diff, not the summary attached
  to it. Delegated code arrives with the usual tells — a helper reinvented when
  one exists two files over, `any` or a bare `except`, a config knob for a value
  that never changes, a fix patched at one call site instead of the shared
  function every caller routes through. Fix them or send it back.
- **Codex and ChatGPT do not verify.** Not their own work, not each other's. A
  model grading its own output is grading the story it told itself.
- **Opus verifies before `dev` or `main`** — actually verifies: the full diff
  line by line, and the `verify` legs the diff touches, run, with their output.
  "Looks correct" is not a verification.
- **Reject tests that cannot fail.** Asserting a function was called, mocking
  the thing under test, pinning whatever the code currently returns, a
  regression test for a deleted feature — all of it makes the gate lie, which is
  worse than no gate. Every test names a real failure it would catch.

## Golden rules

- Local-first: `scripts/dev-local.sh up` (quick = in-memory; `up full` = compose
  with Postgres + GCS emulator + real face container — same code, no model swaps).
- GCP emulation is `floci-gcp` (compose service `gcs`, port 4588), and it is a
  **compose service, not a CI job** — one line covers `dev-local up full`, the
  box and the e2e gate at once. It serves the real GCS REST surface: V4 signed
  URLs and per-bucket CORS included, so compose runs the applicant's *actual*
  upload (browser → signed PUT → bucket) instead of an API stand-in. Its Cloud
  Tasks is a control plane only — it stores tasks and never dispatches them —
  so webhooks stay on the local outbox, where delivery can be asserted. No
  Document AI. Probed in `.claude/docs/crabbox-build-targets.md`.
- Verify before ship: follow `.claude/skills/verify/SKILL.md` (tests → dev-local
  → `e2e/run.sh` → screenshot proof in PR).
- State in Cloud SQL Postgres, files in GCS, queues in Cloud Tasks — nothing assumes
  local disk or a long-lived process; every step idempotent.
- Session status changes only via `state.transition` (CAS). Extraction escalates
  only through the gate ladder. Applicants never see scores or system vocabulary.
- Secrets only in Secret Manager; wiring in Terraform-set env; thresholds in
  level config (primary store). Nothing configurable baked into images.
- Cloud Run only — no Kubernetes, no VMs (spec: scalability).

## Knowledge base (`.claude/`, full model: `.claude/ARCHITECTURE.md`)

Agent/operator state lives under `.claude/`, not repo-root `docs/` — that root folder is the
public HTML spec suite. **Artifacts** are global, foldered by kind: `.claude/signals/`
(feedback, ideas, observations) and `.claude/docs/` (durable knowledge: analyses, decisions,
learnings). `domain:` is a frontmatter field, never a folder. **Domains** (`.claude/domains/*/`)
are agent loops whose `README` holds the loop's live state — goal, current focus, backlog, a
`## Timeline`, and links to its artifacts. Each folder's `README` is its schema.

Reuse before creating: default to a `domain:` tag on an existing loop and a `doc` or `signal`
over a new kind; spin up a new domain only via the `new-loop` skill.

`.claude/LOG.md` — global feed; append ONE entry right before the commit/PR that ships major
work. Detail belongs in each artifact's `## Timeline`.

Kinds (now): signal + doc. Domains (now): `epic-cycle` (drives the project-board epics).
