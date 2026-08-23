# G0.8 cutover runbook — Firestore → Cloud SQL

Production flip with a documented abort lever (issue #25). **No step below
runs against production without Siam's explicit go recorded on #25.**

The lever: `sql_store = true` in `infra/terraform/envs/dev.tfvars` sets three
env vars (`VERITAS_SQL_INSTANCE/DB/USER`) on the `veritas-api` Cloud Run
service; the API then routes its Store through the Cloud SQL IAM connector.
Rollback is the same lever back. Firestore is never written to, altered, or
deleted by any step here — it keeps serving as the instant rollback target
for **14 days** after the flip, then G0.10 decommissions it.

## 0 · Preconditions (all already true, re-verify on the day)

- `veritas-pg` RUNNABLE: `gcloud sql instances describe veritas-pg --format='value(state)'`
- Live API healthy: `curl -s https://veritas-serverless.web.app/api/health` → `{"ok":true,"local":false}`
- `dev` == `main` or only the cutover PR between them; CI green.
- Operator has `gcloud` ADC on the project and the Cloud SQL Auth Proxy
  (`cloud-sql-proxy`) installed.

## 1 · Prepare the database (idempotent, safe before the freeze)

Terminal A — proxy (stays open through step 3):

```bash
cloud-sql-proxy veritas-serverless:asia-southeast1:veritas-pg --port 5499
```

Terminal B — set a break-glass password for `postgres` (operator-only; the
API never uses it), then schema + grants:

```bash
gcloud sql users set-password postgres --instance veritas-pg --prompt-for-password
export PGW='<that password>'
export VERITAS_SQL_DSN="postgresql://postgres:${PGW}@localhost:5499/veritas"

# database 'veritas' exists via terraform; apply schema
# (historical: the deploy pipeline's `migrate` step now runs this on every push
# to main, as this same `postgres` role, so the grants below keep applying to
# tables later migrations create. The password lives in Secret Manager as
# `postgres-password`; rotating it is `gcloud sql users set-password postgres`
# followed by a new version there, in that order.)
.venv/bin/alembic -c migrations/alembic.ini upgrade head

# grant the API's IAM user (tables are owned by postgres; without these the
# flip 403s on the first query)
PGPASSWORD="$PGW" psql -h localhost -p 5499 -U postgres -d veritas <<'SQL'
GRANT USAGE ON SCHEMA public TO "sa-veritas-api@veritas-serverless.iam";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "sa-veritas-api@veritas-serverless.iam";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "sa-veritas-api@veritas-serverless.iam";
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "sa-veritas-api@veritas-serverless.iam";
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO "sa-veritas-api@veritas-serverless.iam";
SQL
```

## 2 · Pre-freeze bulk backfill (live traffic OK — script is idempotent)

```bash
GCP_PROJECT=veritas-serverless VERITAS_SQL_DSN="postgresql://postgres:${PGW}@localhost:5499/veritas" \
  .venv/bin/python scripts/migrate-firestore-pg.py --dry-run   # read-only plan first
GCP_PROJECT=veritas-serverless VERITAS_SQL_DSN="postgresql://postgres:${PGW}@localhost:5499/veritas" \
  .venv/bin/python scripts/migrate-firestore-pg.py             # bulk copy + count/spot-check proof
```

Gate: last JSON line has `"ok": true` — counts match per collection, ≥20
random docs verified field-by-field, zero errors. Anything else: stop, fix,
re-run (re-runs are compare-then-upsert; nothing double-writes).

## 3 · Freeze + delta + flip

Freeze window target: **≤ 15 minutes**. "Freeze" is procedural at current
volume: no dashboard actions, no new sessions minted, announced to the team.
In-flight applicant sessions finish on Firestore and are swept into SQL by
the delta run below (or by a repeat after the flip — the script stays valid).

```bash
# 3a — delta: near-instant, only docs changed since step 2
GCP_PROJECT=veritas-serverless VERITAS_SQL_DSN="postgresql://postgres:${PGW}@localhost:5499/veritas" \
  .venv/bin/python scripts/migrate-firestore-pg.py            # expect written ≈ 0, "ok": true

# 3b — flip: sql_store=true in envs/dev.tfvars, PR dev → main, merge.
#      Cloud Build deploys: tests → images → terraform apply (adds the three
#      env vars, new revision) → e2e smoke against the live API.
```

## 4 · Post-flip verification

- Cloud Build run green **including its e2e smoke step against live** — that
  is the issue's "smoke e2e against live" gate; paste the run URL + tail on #25.
- `gcloud run services logs read veritas-api --limit 50 | grep 'store backend'`
  → `veritas store backend: SQLStore`.
- Row movement: `psql … -c "SELECT count(*) FROM sessions"` grows with a live
  test-key journey.

## 5 · Rollback (abort lever, any time in the 14-day window)

Fast lever (seconds, use first when applicants are impacted):

```bash
gcloud run services update veritas-api --region asia-southeast1 \
  --remove-env-vars VERITAS_SQL_INSTANCE,VERITAS_SQL_DB,VERITAS_SQL_USER
```

Canonical lever (keeps terraform truthful — do this even after the fast one):
revert `sql_store` to `false` in tfvars, merge dev → main, let the deploy
re-align. The API falls back to `FirestoreStore` — Firestore was never
touched, so no data restore is needed. Sessions created *while on SQL* stay
in SQL only; if any matter, re-freeze and re-flip after fixing forward
(there is deliberately no SQL→Firestore reverse path — 14 days of dual
retention is the budget for deciding).

Rollback rehearsal (non-prod) is recorded in PR #25's evidence: the compose
stack flipped from SQLStore back to FirestoreStore by removing the env, API
healthy, journey passing.

## 6 · After

- Note flip date on #25; **Firestore decommission (G0.10) no earlier than
  flip + 14 days**; dashboard listeners (G0.9) proceed independently.
- Unset the break-glass `postgres` password if policy prefers:
  `gcloud sql users set-password postgres --instance veritas-pg --prompt-for-password`.
