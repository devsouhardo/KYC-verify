# veritas-serverless

Serverless rebuild of Veritas KYC on GCP. The spec in `docs/index.html` is the single source of truth for architecture, data model, API surface, build phases, and cost model. Read it before structural decisions; update it in the same PR when reality diverges.

## Layout (target)

- `services/api/` FastAPI: sessions, journey (`/j`), dashboard (`/d`), developer API (`/v1`), decision engine
- `services/face/` InsightFace `buffalo_l` (portrait crop, ArcFace match, passive liveness); models baked into the image
- `frontend/` Vite + React SPA, Wise look carried over from veritas-ocr
- `infra/terraform/` all GCP resources; `envs/dev.tfvars` and `envs/prod.tfvars`
- `cloudbuild.yaml` CI: test, build, deploy dev, gated prod promote

## Conventions

- Build in the phase order from the spec (0-6); a phase's exit criteria pass before the next starts.
- Code is ported from the `veritas-ocr` repo (sibling directory), not rewritten. Port, adapt for serverless, delete what GCP replaces.
- Nothing assumes local disk or a long-lived process: state in Firestore, files in GCS, queues in Cloud Tasks.
- Two environments, `veritas-dev` and `veritas-prod` GCP projects. Never target prod by hand; prod deploys go through the Cloud Build promote step.
- Extraction: Document AI Enterprise OCR first, escalate to Identity processors only on the confidence gate (no MRZ, checksum fail, or mean confidence < `ocrConfMin`). Record `extraction.path` on every session.
- Face matching is ours (InsightFace on Cloud Run), not a Google API. CPU by default; GPU only if the journey-latency alert proves it.
- Secrets only in Secret Manager. No `.env` in prod images.
- Conventional commits: `feat(api): ...`, `fix(face): ...`, `infra: ...`, `docs: ...`.
