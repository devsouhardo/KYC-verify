# Work log

Append-only journal of finished work bulks, so anyone (human or agent) can catch up fast.
Newest at the BOTTOM. Append an entry whenever a bulk of work wraps (ideally right before
the commit that ships it). Keep entries SHORT: header line + What + Refs, nothing else.

**Entry grammar** (strict, one header line per entry):
```
## YYYY-MM-DD · Short title · #tag1 #tag2
What: 1-2 lines, outcome first.
Refs: [doc](path) (new|updated), repo PR/commit links.
```

**Tags** (reuse before inventing): add your own as loops emerge, e.g.
#analysis #product #content #infra #skill #research #ops #revenue #growth

**Retrieval recipes** (macOS; entry headers always start `## 20`):
```bash
# index of all entries (one line each)
grep '^## 20' LOG.md
# last 5 entries, full
tail -r LOG.md | awk '{print} /^## 20/{c++; if(c==5) exit}' | tail -r
# all entries about a topic
awk '/^## 20/{p=/#product/} p' LOG.md
# entries from a month
awk '/^## 20/{p=/^## 2026-06/} p' LOG.md
```

---

## 2026-08-21 · epic-cycle loop created · #ops
What: Stood up the loop that drives project-board epics end to end (read issue → PR into dev →
merge in order → close), with the G6 retro filed as its first two docs: the stacked-PR merge
rule and the three manual gates still open before `dev → main`. First run opened on G7 (#102).
Refs: .claude/domains/epic-cycle/README.md (new), .claude/docs/stacked-pr-merge-protocol.md (new),
.claude/docs/dev-to-main-manual-gates.md (new), .claude/ARCHITECTURE.md (new), CLAUDE.md (updated).

## 2026-08-21 · G7 billing: plans, metering and gates land on dev · #ops #revenue
What: Three of G7's four children merged into `dev` in order — tenants now carry a plan and a Stripe
customer, a nightly cron reports metered usage, and plan defaults drive the volume cap and feature
flags. G7.4's billing page is mocked and waiting on a pick.
Refs: PRs #208, #209, #210; issues #61, #62, #63 closed; mocks pp.tuiber.com/9eq915st8bln;
.claude/docs/dev-to-main-manual-gates.md (updated, gate 4).

## 2026-08-21 · G7 closed: billing end to end on dev · #ops #revenue
What: All four G7 children merged into `dev` in blocked-by order, epic #102 closed. Tenants carry a
plan and a Stripe customer, a nightly cron meters usage against separate prices, the plan sets the
cap and feature flags, and the dashboard shows it with one link out to Stripe. Two hand steps stand
before `main`: Stripe secret versions, and putting live tenants on the right plan before the 500
starter cap binds them.
Refs: PR #212; issues #64 and #102 closed; mocks + shipped screenshots pp.tuiber.com/9eq915st8bln;
.claude/docs/dev-to-main-manual-gates.md.

## 2026-08-21 · The deploy gate stops poisoning itself, twice · #ops #revenue
What: #149 verified closed on the container path — four e2e gate runs on one accumulating compose
stack all PASS, and a fresh sandbox journey on 46 sessions sharing 25 stub ID numbers still scores
0.0. Verifying it turned up the same failure one counter along: sandbox sessions counted toward the
monthly cap and the Stripe metered totals, so the gate spent eight of a tenant's 500 per deploy and
their test traffic reached the invoice. Fixed live-only; a fast pass counted twice is filed, not
guessed at.
Refs: PR #216; issue #149 closed, #215 filed; .claude/docs/dev-to-main-manual-gates.md (updated,
gates 1 and 4).

## 2026-08-21 · A fast pass bills once · #ops #revenue
What: The two metered session counters were overlapping — every fast pass bumped
`sessions_created` *and* `fast_pass_sessions`, while the nightly job maps each to its own Stripe
price, so a fast pass would have invoiced as a full verification plus a fast pass. Made them
disjoint at the single place they are written: a session bumps one or the other. The cap now reads
their sum, which is what the dashboard's usage bar already showed, so the "left" figure and the
number that actually 429s finally agree. Nothing was billed — `stripe_api_key` is unset everywhere
— so this lands before the first live subscription rather than after a wrong invoice. The spec had
it right all along (`docs/credentials.html`: metered "rather than folded into the general count");
the code had drifted from it.
Refs: issue #215; stacked on PR #216; .claude/docs/dev-to-main-manual-gates.md (gate 4 query now
sums both counters).

## 2026-08-22 · Custom domains for the hosted journey · #g10 #infra
What: G10.4. Approach decided on the issue first (GCLB + Certificate Manager over Firebase
Hosting multi-site — the latter caps a project's site count and isn't Terraform-automatable per
domain). `tenants.custom_domain` is a real migrated column this time, not a bare doc key like
G10.3's `theme.*` fields turned out to be (found in passing, not fixed — `SQLStore.put` silently
drops unmapped keys). `create_session_for` resolves the session URL from it, falling back to the
shared default. The Terraform stack (`infra/terraform/hosting.tf`) is entirely gated on
`var.tenant_domains`, empty by default: nothing provisioned or billed until the first tenant needs
one. No `terraform` binary in this environment, so the Terraform is hand-reviewed against provider
docs, not `validate`d; the live staging cert/curl check needs an actual apply with a real tenant
domain, left for whoever runs it.
Refs: issue #81; PR #221.

## 2026-08-22 · G11.2 wave 1: 20 countries of document coverage · #ml #product
What: Country coverage now ships behind a per-entry `enabled` flag; twenty target markets covered by fifteen national IDs plus one generic ICAO passport entry with a country allowlist, in four stacked PRs of ~5. Adding a country is one registry JSON plus fixtures — the classifier, Gemini prompt, manifest validator and fixture generator all read the registry. Eval bar defined at 95%/95% and enforced by `run_classify_eval.py --min-accuracy`; measured 100%/100% over 368 fixtures. Three latent fixture-generator bugs found on the way: glare placed off-card, glare too weak to saturate, and the reverse-side QR block thinned off the serial so some backs read as fronts.
Refs: [#86](https://github.com/ledgercross-team/veritas-serverless/issues/86), PRs [#224](https://github.com/ledgercross-team/veritas-serverless/pull/224) [#225](https://github.com/ledgercross-team/veritas-serverless/pull/225) [#226](https://github.com/ledgercross-team/veritas-serverless/pull/226) [#227](https://github.com/ledgercross-team/veritas-serverless/pull/227), docs/index.html (updated), docs/api.html (updated).

## 2026-08-23 · The first auto-deploy to main, and the four things it hit · #infra #ops
What: PR #238 (181 commits, dev → main) triggered `deploy-main` and terraform apply failed four
ways at once — all of them things `plan` cannot see, since every one was an API 400 at create time.
(1) Five secrets Cloud Run reads had shells but no versions, so the revision never started; the
versions were a manual step in `scripts/deploy.sh`'s closing notes that no automated deploy runs.
Now `scripts/ensure-secrets.sh`, called from cloudbuild before terraform and from deploy.sh:
generates the two signing keys and the pepper, writes a blank for the switched-off ones, and leaves
any secret that already has a version alone. Secret Manager refuses an empty payload, so blank is a
newline and `config._secret()` strips it back — every secret-backed setting now goes through it,
which also stops a trailing newline from reaching a base64 seed. (2) `watchlist_age` extracted a
value into a GAUGE/DOUBLE; a logs-based metric can only extract into a DELTA/DISTRIBUTION, so it is
one now and the alert reads p99 instead of max. (3) An absence window of 24h — the API ceiling is
23h30m. (4) The divergence policy's `{a;b} | sub` never got two operands because both branches
still carried the `vc_event` label; rewritten as an explicit `outer_join 0, 0`, which also keeps
the case the comment cares about most (credentials with no approvals behind them at all). All four
verified against the live APIs before committing — throwaway metric and policies created, accepted,
deleted — rather than by re-running the build.
Refs: PR #238; build e3f1d318 (FAILURE); `scripts/ensure-secrets.sh`, `infra/terraform/monitoring.tf`.

## 2026-08-23 · The deploy pipeline never migrated the database · #infra #ops
What: With the secrets and monitoring failures fixed, the deploy got as far as `smoke` and returned
500 on the first authenticated call: `KeyError: 'issue_credential'`. The live database was at
revision `0001`. All eighteen alembic revisions landed on dev in the last three days, and nothing
in `cloudbuild.yaml` ever ran them — `alembic upgrade head` existed only in docker-compose, in CI
against a throwaway Postgres, and in the G0.8 cutover runbook as an operator step. Same shape as
the secrets gap: an automated deploy with a manual prerequisite. Now a `migrate` step, run from the
API image (alembic and the Cloud SQL connector are already in it, so no proxy binary) as `postgres`
over the connector — as the table owner, deliberately, because that is what keeps the runbook's
grants applying to tables later migrations create. Its password is the runbook's break-glass one,
rotated and stored as `postgres-password`. `migrations/env.py` grew the connector path beside its
DSN path; the instance enforces connector-only access, so a plain DSN cannot reach it at all. The
step runs *before* terraform: `SQLStore` reflects the schema once per instance and caches it, so a
revision that starts against the old schema keeps 500ing until something replaces it — which is
exactly what we watched happen after migrating by hand. Live DB taken 0001 → 0018; 21 tables, all
carrying the API user's grants. Also corrected `docs/index.html`'s pipeline listing, which still
described a dev/prod promote flow that was never wired.
Refs: PRs #238 #239 #241 #243 #245; builds e3f1d318, a4692957, 1184e5fa, 47eb9d73 (all FAILURE).

## 2026-08-23 · The React Native bridge was never actually reachable on iOS · #sdks #frontend
What: G8.6 shipped the RN bridge's Swift adapter with no Objective-C registration, so
`NativeModules.VeritasNative` was undefined in any real host: the example emitted a lone
`error {"code":"unavailable"}` half a second after launch, before a single `/j/*` call. A Swift
`RCTEventEmitter` is invisible to the bridge until `RCT_EXTERN_MODULE` names it, and nothing in the
package did — the Android side worked, which is what made the gap look like an iOS environment
problem rather than a missing file. Added `ios/VeritasReactNativeModule.m`, and with it the example
host reaches the same decision on both platforms. The example also grew the native coordinator the
issue asked for (consent → both document sides → extract → confirm → selfie liveness → decision),
sequencing the existing `sdks/ios` and `sdks/android` capture classes rather than reimplementing
any of them in JS. Its `step` names now use the Web SDK's own route vocabulary — `consent`,
`capture`, `extracting`, `confirm`, `selfie`, `result` — so a customer's analytics survives the
move from the web embed to native; the bridge previously leaked API-internal names (`doc-front`,
`extract`, `face`). Evidence is a Maestro flow checked in beside the example: one YAML drives both
platforms and asserts the event log against the contract, which is repeatable in a way the
hand-driven adb/simctl walk it replaces was not.
Refs: issue #70; `sdks/react-native/example/.maestro/journey.yaml`.

## 2026-08-23 · Follow-up sweep on the issues closed into dev today · #ops
What: Audited what #70, #69, #230 and #154 actually delivered against their acceptance lines and
fixed the gaps: the RN package now has a real publish gate (CI never ran the dry-run, and `files`
shipped an example host whose Swift sources are symlinks `npm pack` silently drops), and PR
screenshot evidence renders again — G8.11's proof was a relative link into a gitignored directory,
so it was broken from the moment it was posted and is now regenerated by a checked-in script.
What could not be fixed after the fact is recorded rather than papered over: #70's run videos were
never attached and no longer exist, so the device rig (#73) and the runnable sample host (#72) carry
that gap. Registry-driven document lists are half-done — #228 has the corrected starting state and
#251 is the dashboard half nobody had filed.
Refs: PRs #250, #253; issues #249, #251, #252 (new), #228/#70/#72/#73 (updated); `e2e/reject-shot.cjs`.
## 2026-08-24 · The upload path is finally testable, and the mobile SDKs have gates · #e2e #infra #sdks
What: The applicant's real upload — browser mints a V4 signed URL, PUTs straight into the bucket,
API never sees the bytes — had never been exercised outside production. `fake-gcs-server` cannot
mint signed URLs, so `emulated()` routed the whole journey through `/j/upload-local` and every e2e
walk tested a stand-in. Swapped the emulator for `floci-gcp` (one container, real GCS REST surface,
V4 signing *and* per-bucket CORS), deleted the fallback, and made compose sign for real with an
ephemeral key against a browser-reachable host. `app/main.py` now mirrors Terraform's uploads-bucket
CORS rule onto the emulated bucket from the same variable, without which the browser dies on the
preflight with nothing in the API log to explain it. New `e2e/storage-signed.sh` asserts the whole
contract — absolute V4 URL, preflight answered, PUT accepted *and its response carrying
allow-origin*, object byte-identical, state gate still 409ing — and runs unchanged against compose
and a deployed API, so it gates before main in `ci.yml` (floci as a service container) and re-runs
against real GCS after every deploy. floci's Cloud Tasks is a control plane only, so webhooks stay
on the local outbox where delivery is assertable; that was measured, not assumed.

Alongside: the box turns out to carry an Android SDK but no `/dev/kvm`, so a Gradle wrapper went in
and `cbx.sh android` builds/tests/lints there while `sdks/scripts/android-e2e.sh` keeps the
instrumented suite on a device (`--testlab` hands the same self-instrumenting APK to Firebase Test
Lab). iOS gets `sdks/scripts/ios-e2e.sh` on Nasif's Mac — the Simulator has no camera, so once
AVFoundation capture lands `--device` is the only real gate. `check-event-contract.py` now reads the
three SDK sources instead of diffing two prose documents. `verify` is a which-legs-apply table.
Verified on the box: `check.sh` green, `e2e/run.sh` green, a real Chromium cross-origin XHR PUT
returning 200, and the new CI job shape replayed end to end.
Refs: .claude/docs/crabbox-build-targets.md; AGENTS.md (new: Claude orchestrates, Opus verifies).
## 2026-08-25 · Every service has a gate, and the gates stopped lying · #e2e #infra #sdks #harness
What: Audited all nine surfaces against five pillars (dev-local, unit/CI, e2e, a verify leg, a
crabbox target) and found the harness green in places where nothing was being tested. The proof was
one command: `docker stop veritas-serverless-face-1`, then `e2e/run.sh` — "e2e gate: PASS". Nothing
in the repo talked to the face container; `_doc_quality` and `_tamper_signals` fail open by design
so a missed check never strands an applicant, and a test-key session answers from sandbox templates,
so the whole vision surface could be dead and every leg stayed green. Same shape elsewhere: the
deploy path installed no vision deps, so 43 of 58 face tests `importorskip`ped themselves green on
the only path that reaches production — the exact PR #135 regression `ci.yml` was patched for.
`gradlew build` builds the androidTest *lint model* and never its Kotlin, so 628 lines of
instrumented tests were compiled by nothing. `frontend/tests/image-quality.test.ts` had never run
anywhere: `npm test` listed its files by hand. The four Playwright specs — the only thing that
drives `getUserMedia` → the quality gate → a signed PUT — ran only when a human typed a command.
And `CLAUDE.md` told every agent a check was required on `main` when this repo's plan cannot have
branch protection at all.

New gates, each verified able to fail: `e2e/face-service.sh` (models loaded, clean vs blur scored
differently, rectify writes, portrait embeds via the ghost cross-check, tamper signals present —
fails with the container stopped, passes with it up); `scripts/sql-gate.sh` (alembic up/down/up plus
the 22 SQLStore tests that skip themselves without a DSN, and it fails if none ran); a `browser` CI
job running all four specs on every PR without the 2.8 GB face image, because the capture specs stop
at the upload. `run.sh` now names skipped legs instead of absorbing them into PASS, and
`E2E_REQUIRE_ALL=1` makes a skip fatal where every leg is reachable. `cbx.sh` gained `sql`, `face`,
`ios` (swift on Linux in Docker — the box has no macOS but it has Docker, and that covers ~1200
lines of pure-Foundation Swift that had no gate before a push), `contract`, `api-contract`, and
`gate`, which runs every surface the box can reach and names the two it cannot instead of passing
over them. cloudbuild prints its terraform plan and applies from the plan file.

Not fixed, and now written down in `verify`'s "Known holes" rather than implied away: the RN
bridge's ~1400 lines of native Kotlin/Swift are compiled by nothing; the selfie/liveness capture
screen and every mutating dashboard screen have no browser e2e; `/v1/openapi.json` under-declares
its own error responses (schemathesis is runnable now and red for that reason).
Verified on the box: test, sql, face, e2e (all five legs), contract, tf, android, rn, ios, and all
four specs green; the face gate red with the container stopped.
Refs: PR #263 (merged, `setup-trivy` pinned to a tag that exists); .claude/docs/crabbox-build-targets.md.

## 2026-08-25 — a gate per service, and gates that can fail

The previous pass left three surfaces compiled or executed by nothing, and this one closes them on
crabbox rather than declaring them hardware. The RN bridge's Kotlin half (908 lines + 66 of
androidTest) belonged to no Gradle build at all — it is normally compiled inside a generated RN host
that is never committed — so it got a standalone `settings.gradle` and `cbx.sh rn` builds it. Both
native SDKs gained the test that speaks the **real** `/j` instead of the hand-written fake this repo
also wrote: iOS's was fenced behind `#if os(iOS)` though nothing in its body needs iOS, so unfencing
it plus `--network host` makes the box's Linux container drive consent → documents → extract →
confirm → challenge → decision against compose; Android's `LiveJourneyTest` is its twin and needed
no device for the same reasons. That one is not a test that cannot fail: it caught three real
contract mismatches before it went green.

`services/face`: passive PAD **was dead in production**. A single frame was handed to an adapter
that required two, so MiniFASNet returned `None` on every call since the model was baked in, and
`liveness` was really RetinaFace detection confidence — which a printed photo maxes out. The
response still reported `pad: minifasnet`, read off `Path.is_file()`, and `face-service.sh` asserted
that file's presence under the message "liveness would silently fall back to detector confidence".
`/liveness-match` is gated now and the assertion is a discrimination: MiniFASNet must score, and
must refuse a pasted-photo selfie with no rejected frame contributing a match.

The deploy path could not turn a build red: `migrate` and `smoke` had no `set -e`, so a step exits
with its last command's status and a failing `alembic upgrade head` or a failing `smoke.sh` deployed
green. Both fixed, `api-only.sh` added post-deploy (the customer-facing surface was never checked
after a deploy), trivy moved ahead of `terraform apply`, and `promote.sh`'s `--to-latest=$pct` —
never a valid gcloud flag, so the traffic shift has never once executed — corrected.

`cbx.sh quick` and `up` hung forever: `setsid(1)` only forks when it is already a process group
leader, so the daemon stayed a child of the script and ssh never returned. `setsid --fork` fixes it;
that hang was blocking `gate` at its second step. `gate` now boots its own prerequisites and names
four things it does not run instead of two.

Verified on the box, end to end: `bash cbx.sh gate demo` → **PASS** — venv, up, quick, contract, tf,
test, sql, face, e2e (all five legs under `E2E_REQUIRE_ALL`), rn, ios, android, and all five specs
(journey, journey-blur, journey-selfie, web-sdk, dashboard).

Still open and written down rather than implied away: the **accept** side of liveness has no gate
anywhere and cannot get one from these fixtures — every face here is GAN-generated and flat, and PAD
is right to refuse all of them. Two `/v1` bugs are reported but deliberately unchanged because each
alters what a tenant sees: `cancel_existing` crosses the sandbox/live boundary, and `/cancel` 500s
for a session in `review`. `floci-gcp` is pinned to 0.7.0 — it was `latest` in three places against
a repo that publishes a nightly.
Refs: PR #264; .claude/docs/harness-pass-resume.md.

## 2026-09-05 · Milestone sweep G0–G12, and the two /v1 5xx · #epic-cycle #harness #security
What: every open issue read; 11 landed on `dev` one PR each (G1.7, G10 theme + roster picker, G11.5/#251 registry-driven documents, G12.1/.3/.4/.5, both /v1 5xx), 2 closed as already done, 6 blocked in writing, 6 issues filed; Nasif's #265 merged and #257 repaired. Harness: contract leg ran for the first time, `/v1` declares its errors, `cbx.sh security` + `load` + gate.
Refs: [doc](.claude/docs/milestone-sweep-2026-09-05.md) (new); PRs #266–#272, #279, #280; issues #273–#278.

## 2026-09-06 · G12.4 mitigations, G11.4 journey i18n, G2.7 paste recall · #epic-cycle #security #frontend #ml
What: the four threat-model mitigations landed and closed (#276 HSTS, #273 webhook re-check, #275 revoked tokens, #274 security event log + alert), then G11.4 (#88): six locale packs, header switcher, RTL for ar, Noto fallback faces, an `i18n` browser spec in the box gate. G2.7 (#231) is a PR: paste seams judged per run, 9/40 → 15/40 at 0/60 FP. Every close came after `up`+`e2e`+`test` on merged `dev` (Siam's rule; CI billing-blocked all day).
Refs: PRs #285–#288, #290 (merged), #289 (open, awaiting merge + gate); [sweep doc](.claude/docs/milestone-sweep-2026-09-05.md) updated.

## 2026-09-06 · G2.7 closed, G11.3 wave 2 landed · #epic-cycle #ml
What: #231 merged (#289) and closed after the box gate on `dev`. Then #87 (G11.3): three non-government classes (utility bill, refugee card, tribal certificate) with registry-data validators — per-document required set, fuzzy `issuers` list into `checks.issuer` → `issuer_unrecognised` review, doc-only trust cap on the credential path — and twenty more countries in four batches, all two-accent cards 150° off a wave-1 primary. 46 entries, 40 countries, 736 specimens, eval 100%/100% on every tier. Five stacked PRs merged bottom-up; closed after the box gate on merged `dev`. Skipped as not doable here: #277 (App Attest half needs a Mac), #278 (Q4 walk, due December), #153/#222/#259/#260/#254/#255/#261 (account, billing, production or hardware), #71–#73 (device halves).
Refs: PRs #289, #291–#295; issue #87 comment carries the country list.

