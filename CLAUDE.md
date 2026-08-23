# veritas-serverless

Serverless KYC on GCP. The 10-doc spec suite in `docs/` (live at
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
| `.claude/skills/` | `dev-local`, `verify` — read before running/shipping; `new-loop` — spin up a domain |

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

## Crabbox — heavy work goes to the shared box

Anything docker-heavy — the compose/full stack build, full `scripts/check.sh`,
`e2e/run.sh` — runs on the shared Hetzner box via `bash cbx.sh …`, never on the
laptop. Quick in-memory dev and single-file test loops stay local.

```sh
bash cbx.sh up demo        # sync + full stack on the box (API :8000, GUI :8088)
bash cbx.sh test demo      # scripts/check.sh there
bash cbx.sh e2e demo       # e2e/run.sh there (run `up` first)
bash cbx.sh tunnel demo &  # box localhost → your browser   · also: logs | down
bash cbx.sh get demo <remote-path> <local-path>   # pull screenshots/artifacts
```

- Shared box (Siam + Sou-hardo), fixed ports (8000/8088/8100/8300/5433): one
  veritas stack at a time — `ssh crabbox 'docker ps'` shows who's on.
- Commit before `up`: a tree matching HEAD syncs in ~1 s, dirty ≈ 15–20 s.
- Clean up when done: `bash cbx.sh down demo` stops this repo's containers +
  GUI (synced files persist for fast re-sync; full wipe printed by `down`).
- The box serves tuiber.com prod: crabbox user has no sudo, never bind public
  ports, reach services via `tunnel` only.
- Box identity + key live in each user's `~/.config/crabbox/config.yaml`
  (static host 46.62.232.186, user crabbox), never in the repo.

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
