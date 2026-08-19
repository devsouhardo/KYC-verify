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

- One GCP project (**veritas-serverless**) serves the live environment today.
  The veritas-dev / veritas-prod split (`cloudbuild.prod.yaml`,
  `scripts/promote.sh`) is the future shape, not wired yet.
- `dev` — all work lands here (direct or feature branches → PR into dev).
  GitHub Actions (`.github/workflows/ci.yml`) runs tests + typecheck on every
  PR and every dev push — free minutes, native PR checks. No deploy.
- `main` — deploys automatically. Only PRs `dev → main`, never direct pushes;
  the Actions `tests` check is required. Cloud Build trigger `deploy-main`
  (`cloudbuild.yaml`): tests → build both images → terraform apply → firebase
  hosting → e2e smoke against the live API. Deploys stay on Cloud Build
  because they belong inside GCP (registry pushes, terraform via ADC).
  Builds never push back to GitHub, so a build cannot retrigger itself.
- Conventional commits (`feat(api):`, `fix(face):`, `infra:`, `docs:`).
- Manual fallback: `PROJECT=veritas-serverless ./scripts/deploy.sh` +
  `firebase deploy --only hosting`.

## Golden rules

- Local-first: `scripts/dev-local.sh up` (quick = in-memory; `up full` = compose
  with Postgres + GCS emulator + real face container — same code, no model swaps).
- Verify before ship: follow `.claude/skills/verify/SKILL.md` (tests → dev-local
  → `e2e/run.sh` → screenshot proof in PR).
- State in Cloud SQL Postgres, files in GCS, queues in Cloud Tasks — nothing assumes
  local disk or a long-lived process; every step idempotent.
- Session status changes only via `state.transition` (CAS). Extraction escalates
  only through the gate ladder. Applicants never see scores or system vocabulary.
- Secrets only in Secret Manager; wiring in Terraform-set env; thresholds in
  level config (primary store). Nothing configurable baked into images.
- Cloud Run only — no Kubernetes, no VMs (spec: scalability).
