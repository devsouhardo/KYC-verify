# veritas-serverless

Veritas KYC rebuilt on a fully serverless Google Cloud stack: scale-to-zero GCP services, Google OCR for text extraction, and the InsightFace pipeline for ID-portrait vs live-camera match with liveness.

## Dev quickstart

```bash
python3 -m venv .venv && ./.venv/bin/pip install fastapi httpx pydantic pytest uvicorn
cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q   # hermetic, no cloud creds
VERITAS_LOCAL=1 ../../.venv/bin/uvicorn app.main:app --reload                   # local API on :8000
```

`VERITAS_LOCAL=1` swaps Firestore/GCS/Tasks/face-service for in-memory fakes and
stub scores; the full journey (session → consent → uploads → extract → confirm →
face → decision → webhook outbox) runs end to end locally, seeded with test key
`vk_test_localdevlocaldevlocal000`.

## GUI

`frontend/` is a build-free static GUI wired to the real API contract: the
applicant journey (`index.html`, mobile-first: consent, capture with EXIF/HEIC
normalization, extraction confirm, selfie burst + active challenge, results)
and the ops dashboard (`dashboard.html`: review queue, session detail,
approve/decline, usage). Served by Firebase Hosting in the cloud; locally:

```bash
cd frontend && python3 -m http.server 8088   # then open
# http://localhost:8088/index.html?api=http://localhost:8000&token=<from create-session>
# http://localhost:8088/dashboard.html?api=http://localhost:8000&cust=cus_local
```

This is the test-grade GUI; the polished Wise-look product frontend replaces
these files without touching the backend contract.

## Deploy

```bash
gcloud auth login && gcloud auth application-default login
PROJECT=veritas-dev ./scripts/deploy.sh          # bootstrap + build + terraform + smoke
PROJECT=veritas-prod ENV=prod ./scripts/deploy.sh
```

CI (`cloudbuild.yaml`) runs the same pipeline on push once the Cloud Build
trigger is connected to the repo. Runtime is Cloud Run only — no Kubernetes,
no VMs (see the architecture spec's scalability section).

Note on PAD weights: the passive-liveness adapter (MiniFASNet ONNX) activates
when `PASSIVE_PAD_MODEL_PATH` points at baked weights; until then detection
confidence stands in and borderline scores route through the randomized active
challenge. AdaFace likewise activates via `FACE_EMBEDDER=adaface` +
`ADAFACE_ONNX_PATH` once licensed weights ship in the image.

## How it works — the GIF tour

Four animated diagrams; together they cover the whole codebase. Specs live
beside them (`docs/diagrams/*.json`) — edit a spec and re-render to update.

### 1 · System on GCP
![architecture](docs/diagrams/architecture.gif)

Everything scale-to-zero, no Kubernetes. Browsers hit **Firebase Hosting**
(`frontend/`), which rewrites `/api/**` to **veritas-api** on Cloud Run
(`services/api`: `/v1` customer API, `/j` journey, `/d` dashboard, decisions,
webhooks). It calls **veritas-face** (`services/face`) over OIDC for
rectify/portrait/match. State in **Firestore**, images in **Cloud Storage**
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
compose with Firestore/GCS emulators + the real face container). The e2e gate
(`e2e/run.sh`) guards `dev` (auto-deployed to veritas-dev), and merging to
`main` stages the exact build in veritas-prod at **0% traffic**, re-runs e2e
against the stage URL, then shifts traffic 10→50→100 with health gates.

## Cost per verification — 1 person, 1 ID card

Priced from the code paths as written (2 doc pages, one 8-frame selfie burst),
rates verified against Google's pricing pages Aug 2026. Every figure maps to a
line of code, not an estimate of one.

| Component | Code path | Rate | Cost |
|---|---|---|---|
| Tier 1 · Document AI OCR (always) | `extraction_docai._docai_text` × 2 pages | $1.50 / 1k pages | $0.0030 |
| Tier 2 · Gemini Flash (only on gate fail) | `_tier2_gemini`, ~1.3k tokens in / 120 out | $1.50 / $7.50 per M tokens | ~$0.003 |
| Tier 3 · ID processor (only on disagreement) | `_tier3`, once per doc | $0.10 / doc | $0.10 |
| Face compute (rectify + portrait + 8 frames) | `services/face`, ~4.5 s on 4 vCPU | $0.000024 / vCPU-s | ~$0.0005 |
| API compute (~25 requests) | `services/api` | free tier → $0.40 / M req | ~$0.0002 |
| Firestore (~60 writes, ~100 reads) | `app/db.py` | $0.09 / $0.03 per 100k | ~$0.0001 |
| Storage (~15 MB, 30-day lifecycle) | uploads + evidence buckets | $0.020 / GB-mo | ~$0.0004 |
| Webhook (Cloud Tasks) | `app/webhooks.py` | $0.40 / M ops | ~$0 |

### Best / typical / worst — as bounded by the code

| Scenario | What happens in code | Total |
|---|---|---|
| **Best** — MRZ passes tier 1, clean liveness | ladder stops at the first gate (`extraction.gate`), no challenge | **~$0.004** |
| **Typical blend** — 80% tier 1, 18% tier 2, 2% tier 3 | expected value of the ladder + infra | **~$0.007** |
| **Worst, NID** — 3 failed attempts (`max_attempts_per_stage`) | 3 × (tier 1 + tier 2); no ID processor exists for NID, then → review | **~$0.02** |
| **Worst, passport/licence** — 3 attempts, all three tiers each time | 3 × (tier 1 + tier 2 + $0.10 tier 3) + challenge re-burst | **~$0.32** |

The worst case is a hard ceiling, not a tail risk: attempt caps in
`config.py` bound it, so no applicant — cooperative or adversarial — can spend
more. Sandbox (test-key) verifications cost $0: the code never calls a real
provider for them. At $0.50-1.00 pricing per verification that is a 93-99%
gross margin; the tier rates are live on the dashboard (`usage/` counters),
so cost health is a metric, not a mystery.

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
- Repo layout, Firestore data model, GCS object layout, API surface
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
| Database | Firestore (live listeners drive the dashboard) |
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
4. Firestore + Identity Platform migration
5. Async + Hosting + DNS cutover, decommission VPS
6. Hardening: alerts, load test, runbooks
