# veritas-serverless

Veritas KYC rebuilt on a fully serverless Google Cloud stack: scale-to-zero GCP services, Google OCR for text extraction, and the InsightFace pipeline for ID-portrait vs live-camera match with liveness.

> **Roadmap program:** the VerifyFlow parity program is tracked as repo issues
> grouped by milestone G0–G12 (one group = one owner, disjoint file paths — see
> each issue's Boundaries section), collected on the
> [program board](https://github.com/ledgercross-team/veritas-serverless/projects)
> (private; team members have access). Working protocol for humans and AI
> agents: [CONTRIBUTING.md](CONTRIBUTING.md). Deliberate divergences from the
> VerifyFlow technical document — models, Go, Supabase, and the rest — are
> recorded with reasons in [DEVIATIONS.md](DEVIATIONS.md).

## Dev quickstart — one command

```bash
scripts/dev-local.sh up          # ~2s: in-memory API :8000 + built GUI :8088, stub face
scripts/dev-local.sh up full     # compose: Postgres + GCS emulator + the real face container
```

Quick mode swaps Postgres/GCS/Tasks/face-service for in-memory fakes and stub
scores; the full journey (session → consent → uploads → extract → confirm →
face → decision → webhook outbox) runs end to end locally, seeded with test key
`vk_test_localdevlocaldevlocal000`. Unit tests are hermetic and sub-second:

```bash
cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q
```

The GUI (`frontend/`, Vite + React) serves the applicant journey and the ops
dashboard from one app; dev-local builds and serves it. URLs are printed by
`up`. The e2e gate before shipping:

```bash
API_URL=http://localhost:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 \
  GUI_URL=http://localhost:8088 GCS_URL=http://localhost:4588 \
  FACE_URL=http://localhost:8100 E2E_REQUIRE_ALL=1 ./e2e/run.sh
```

`GCS_URL` and `FACE_URL` are what make the bucket read-back and the face
container's own gate run; `E2E_REQUIRE_ALL=1` turns a leg that cannot run into
a failure instead of a footnote. Against a deployed environment, drop all three.

## Ship — merge to main, everything else is automatic

```
PR / dev push   → GitHub Actions (.github/workflows/ci.yml): tests + typecheck,
                  ~2 min cached, native PR checks, free minutes
merge dev→main  → Cloud Build trigger deploy-main (cloudbuild.yaml):
                  tests → build api+face images → terraform apply →
                  firebase hosting → e2e smoke against the live API, ~20 min
```

Split on purpose: test CI lives on GitHub (PR checks, caching, free), deploys
live on Cloud Build (registry pushes and terraform belong inside GCP).

One GCP project (`veritas-serverless`) is the live environment. Nobody runs
deploy commands by hand; the fallback (`PROJECT=veritas-serverless
./scripts/deploy.sh` + `firebase deploy --only hosting`) exists for when CI
itself is broken. Loop-safe: builds never write back to GitHub, so a build
cannot retrigger itself. The e2e smoke key lives in Secret Manager
(`e2e-test-key`); builds run as the user-managed `sa-cicd` service account.

The fast loop: code → `dev-local` (seconds) → pytest/tsc (seconds) → push to
`dev` (CI safety net) → PR → merge (hands-off deploy).

Model notes: MiniFASNet PAD weights are baked into the face image at build
time (pinned + checksummed in `services/face/Dockerfile`); a model-less image
warns at startup and reports `pad: detector_confidence` in every score.
AdaFace activates via `FACE_EMBEDDER=adaface` + `ADAFACE_ONNX_PATH` once
licensed weights ship in the image — that is the planned unlock for
old/grainy NID portraits, which ArcFace matches poorly.

## How it works — the GIF tour

Four animated diagrams; together they cover the whole codebase. Specs live
beside them (`docs/diagrams/*.json`) — edit a spec and re-render to update.

### 1 · System on GCP
![architecture](docs/diagrams/architecture.gif)

Everything scale-to-zero, no Kubernetes. Browsers hit **Firebase Hosting**
(`frontend/`), which rewrites `/api/**` to **veritas-api** on Cloud Run
(`services/api`: `/v1` customer API, `/j` journey, `/d` dashboard, decisions,
webhooks). It calls **veritas-face** (`services/face`) over OIDC for
rectify/portrait/match. State in **Cloud SQL Postgres**, images in **Cloud Storage**
via signed URLs (the browser uploads direct — the API never proxies bytes),
OCR in **Document AI + Gemini**, webhooks delivered by **Cloud Tasks**.

### 2 · Extraction ladder
![extraction](docs/diagrams/extraction.gif)

Cheapest tier first with hard gates: Document AI OCR + deterministic MRZ
checksums (`app/mrz.py`) handles most docs at $0.003; Gemini (schema-locked,
injection-guarded) takes the hard ones; the $0.10 identity processor is the
final arbiter. Wrong documents fail fast before any spend. Test keys never
touch real providers.

### 3 · Face match + liveness
![face](docs/diagrams/face.gif)

The portrait is cropped from the **perspective-rectified** document (browser
corner quad, or server-side corner detection), embedded once and cached. The
selfie burst is PAD-scored first — only liveness-passing frames may supply the
match score; borderline scores get one randomized active challenge. Decisions
use age-aware bands (`app/decisions.py`) so 10-year-old NID portraits go to
review, never silent decline.

### 4 · Dev → Prod
![pipeline](docs/diagrams/pipeline.gif)

`scripts/dev-local.sh` runs the same code locally (in-memory quick mode, or
compose with Postgres + a GCS emulator + the real face container). Pushing `dev`
runs tests-only CI; merging `dev → main` auto-deploys the single live
environment end to end and gates it with an e2e smoke. (The diagram still
shows the future dev/prod split with staged traffic — `cloudbuild.prod.yaml`
and `scripts/promote.sh` are written for it, not wired yet.)

## Cost per verification — 1 person, 1 ID card

Priced from the code paths as written (2 doc pages at 2560px, an 8-frame
hold-still burst + the mandatory 12-frame turn challenge = 20 scored frames,
PAD + ghost cross-check included), rates verified against Google's pricing
pages Aug 2026. Every figure maps to a line of code, not an estimate of one.

| Component | Code path | Rate | Cost |
|---|---|---|---|
| Tier 1 · Document AI OCR (always) | `extraction_docai._docai_text` × 2 pages | $1.50 / 1k pages | $0.0030 |
| Tier 2 · Gemini Flash (only on gate fail) | `_tier2_gemini`, ~2k tokens in (2560px tiles) / 120 out | $1.50 / $7.50 per M tokens | ~$0.004 |
| Tier 3 · ID processor (only on disagreement) | `_tier3`, once per doc | $0.10 / doc | $0.10 |
| Face compute (rectify + portrait + ghost + 20 frames, threaded) | `services/face`, ~10 s on 4 vCPU | $0.000024 / vCPU-s | ~$0.0010 |
| API compute (~30 requests) | `services/api` | free tier → $0.40 / M req | ~$0.0002 |
| Cloud SQL Postgres (db-f1-micro) | `app/db.py` | ~$9/mo flat | ~$0 marginal |
| Storage (~25 MB at 2560px, 30-day lifecycle) | uploads + evidence buckets | $0.020 / GB-mo | ~$0.0006 |
| Webhook (Cloud Tasks) | `app/webhooks.py` | $0.40 / M ops | ~$0 |

### Best / typical / worst — as bounded by the code

| Scenario | What happens in code | Total |
|---|---|---|
| **Best, returning applicant** — same NID as a prior approval | fast pass: 8 frames scored passively, no challenge burst, tier 1 only | **~$0.004** |
| **Best, new face** — MRZ passes tier 1, clean turn challenge | ladder stops at the first gate; one challenge burst | **~$0.005** |
| **Typical blend** — 80% tier 1, 18% tier 2, 2% tier 3 | expected value of the ladder + face + infra | **~$0.009** |
| **Worst, NID** — 3 extract attempts + 3 challenge retries | 3 × (tier 1 + tier 2) + 44 scored frames; no ID processor for NID → review | **~$0.03** |
| **Worst, passport/licence** — 3 attempts, all three tiers each time | 3 × (tier 1 + tier 2 + $0.10 tier 3) + challenge re-bursts | **~$0.33** |

The worst case is a hard ceiling, not a tail risk: attempt caps in
`config.py` bound it, so no applicant — cooperative or adversarial — can spend
more. Sandbox (test-key) verifications cost $0: the code never calls a real
provider for them. At $0.50-1.00 pricing per verification that is a 93-99%
gross margin; the tier rates are live on the dashboard (`usage/` counters),
so cost health is a metric, not a mystery.

### Gross total — everything included

The per-verification numbers above are marginal. The platform itself is
scale-to-zero, so the standing bill is close to nothing:

| Fixed monthly item | Why | Cost / month |
|---|---|---|
| Cloud Run idle (api + face) | `min_instance_count = 0` — no traffic, no bill | $0 |
| Artifact Registry (~4 GB of images, old tags pruned) | api + face images per deploy | ~$0.40 |
| Secret Manager (pepper, e2e key, CI connection) | 6 secret versions × $0.06 | ~$0.36 |
| Hosting + Logging | inside free tiers at this scale | ~$0 |
| Cloud Scheduler (retention + sandbox purge crons) | 2 jobs | ~$0.20 |
| CI builds (deploy ≈ 22 min, ci-dev ≈ 3 min, default e2 pool) | $0.003 / build-min after free tier | ~$0.07 per merge, ~$0.01 per dev push |

**Gross ≈ $1/month standing + CI minutes + $0.009 × verifications (typical).**
Worked examples: 100 verifications + 20 merges/mo ≈ **$3.30 gross**; 1,000
verifications ≈ **$11**; 10,000 ≈ **$95**. The only costs that scale are the
per-verification rows above, and each of those is bounded by the attempt caps.

## Docs

Nine-doc suite in `docs/`, published at pp.tuiber.com:

| Doc | File | URL |
|---|---|---|
| 1 · PRD | `docs/prd.html` | pp.tuiber.com/veritas-prd |
| 2 · Architecture spec | `docs/index.html` | pp.tuiber.com/veritas |
| 3 · Architecture essentials | `docs/essentials.html` | pp.tuiber.com/veritas-essentials |
| 4 · UX flow (applicant journey) | `docs/ux-flow.html` | pp.tuiber.com/veritas-ux |
| 5 · API reference | `docs/api.html` | pp.tuiber.com/veritas-api |
| 6 · Webhooks | `docs/webhooks.html` | pp.tuiber.com/veritas-webhooks |
| 7 · Integration guide | `docs/integration.html` | pp.tuiber.com/veritas-integration |
| 8 · Runtime pipeline | `docs/pipeline.html` | pp.tuiber.com/veritas-pipeline |
| 9 · Data protection | `docs/privacy.html` | pp.tuiber.com/veritas-privacy |

## Spec

**`docs/index.html`** is the architecture source of truth. It covers:

- GCP service map and architecture diagram
- End-to-end KYC dataflow (text extraction, portrait extraction, liveness + face match)
- Repo layout, SQL data model, GCS object layout, API surface
- Cloud Run configuration, Document AI setup and the confidence-gated fallback
- CI/CD, environments, phased build plan with exit criteria
- Cost model (per verification, per AI service, per customer), security, monitoring, open decisions

## Stack summary

| Piece | Service |
|---|---|
| Backend API | Cloud Run `veritas-api` (FastAPI) |
| Face match + liveness | Cloud Run `veritas-face` (InsightFace `buffalo_l`, CPU first, L4 GPU optional) |
| OCR | Document AI: Enterprise OCR primary, Identity processors as confidence-gated fallback |
| Files | Cloud Storage (`veritas-uploads`, `veritas-evidence`), V4 signed URLs |
| Database | Cloud SQL Postgres (the dashboard polls the /d API) |
| Frontend | Firebase Hosting + CDN, `/api/**` rewrite to Cloud Run |
| Auth | Identity Platform (dashboard/dev); token links for applicants |
| Async | Cloud Tasks (webhooks), Cloud Scheduler (cron) |
| Infra | Terraform in `infra/terraform`, Cloud Build CI/CD, Artifact Registry |

## Build order

Phases 0-6, each with hard exit criteria (see the spec's build plan):

0. Foundations: projects, Terraform bootstrap, CI skeleton
1. Lift the existing containers onto Cloud Run (still on Supabase + R2)
2. Storage to GCS
3. Google OCR behind `OCR_PROVIDER` flag, shadow parity, then flip
4. Data-store + Identity Platform migration
5. Async + Hosting + DNS cutover, decommission VPS
6. Hardening: alerts, load test, runbooks
