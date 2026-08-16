# veritas-serverless

Serverless KYC on GCP. The 9-doc spec suite in `docs/` (live at
pp.tuiber.com/veritas…) is the source of truth; update it in the same PR when
reality diverges.

## Map

| Where | What |
|---|---|
| `services/api/` | FastAPI: `/v1` customer API, `/j` journey, `/d` dashboard, `/internal/cron`; decisions, webhooks, extraction ladder |
| `services/face/` | InsightFace container: rectify, portrait, liveness+match; models baked in image |
| `frontend/` | Build-free static GUI (journey + ops dashboard) |
| `infra/terraform/` | All GCP resources; `envs/{dev,prod}.tfvars` |
| `e2e/` | The gate: `run.sh` = API smoke + GUI screenshot walk |
| `scripts/` | `dev-local.sh`, `deploy.sh` (bootstrap), `promote.sh` (prod), `mint-key.py`, `set-dashboard-claims.py` |
| `.claude/skills/` | `dev-local`, `verify` — read these before running/shipping |

## Branch rules

- `dev` — all work lands here (direct or feature branches → PR into dev).
  CI (`cloudbuild.yaml`, trigger on `^dev$`) deploys to **veritas-dev** and runs e2e.
- `main` — production. Only PRs `dev → main`, never direct pushes. Merge runs
  `cloudbuild.prod.yaml` / `scripts/promote.sh`: deploy to **veritas-prod** as a
  zero-traffic `stage` revision tag → e2e against the stage URL → traffic
  10→50→100 with health gates. Rollback = retarget previous revision.
- Conventional commits (`feat(api):`, `fix(face):`, `infra:`, `docs:`).
- Never touch veritas-prod by hand; everything goes through promote.

## Golden rules

- Local-first: `scripts/dev-local.sh up` (quick = in-memory; `up full` = compose
  with Firestore/GCS emulators + real face container — same code, no model swaps).
- Verify before ship: follow `.claude/skills/verify/SKILL.md` (tests → dev-local
  → `e2e/run.sh` → screenshot proof in PR).
- State in Firestore, files in GCS, queues in Cloud Tasks — nothing assumes
  local disk or a long-lived process; every step idempotent.
- Session status changes only via `state.transition` (CAS). Extraction escalates
  only through the gate ladder. Applicants never see scores or system vocabulary.
- Secrets only in Secret Manager; wiring in Terraform-set env; thresholds in
  Firestore level config. Nothing configurable baked into images.
- Cloud Run only — no Kubernetes, no VMs (spec: scalability).
