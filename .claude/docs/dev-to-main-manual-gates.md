---
kind: doc
domain: [epic-cycle]
status: adopted
type: decision
links: []
---

# Manual gates before dev reaches main

`main` deploys itself (`cloudbuild.yaml`: tests → images → terraform apply → hosting → e2e).
Three things the pipeline cannot do for itself are open right now, all from G6. Every one of
them is a hand step **before** the `dev → main` PR merges — after it merges the apply has
already run.

## 1. `credential-signing-key` needs a version before the apply that wires it

`infra/terraform/main.tf:623` creates the secret; the Cloud Run service wires it as a
`secret_key_ref`. **Cloud Run will not start a revision whose secret has no versions**, so the
apply that first wires it fails the deploy unless a version exists first.

```sh
for s in report-signing-key credential-signing-key; do
  gcloud secrets describe "$s" >/dev/null 2>&1 || gcloud secrets create "$s" --replication-policy=automatic
  python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))" \
    | gcloud secrets versions add "$s" --data-file=-
done
```

Same block is in `scripts/deploy.sh` step 3.

**G7.1 added two more of exactly this shape**: `main.tf:306` and `:315` wire
`stripe-api-key` and `stripe-webhook-secret` into the same Cloud Run service. Cloud Run
resolves every `secret_key_ref` at revision start, whether or not the app reads it, so both
need a version before the apply **even in an environment that does no billing** — an empty
version is enough there (the client then refuses to call and the webhook door answers 503).

```sh
for s in stripe-api-key stripe-webhook-secret; do
  gcloud secrets describe "$s" >/dev/null 2>&1 || gcloud secrets create "$s" --replication-policy=automatic
  printf '' | gcloud secrets versions add "$s" --data-file=-
done
```

`scripts/deploy.sh` step 4 carries the same block with the real values.

## 2. `vc_published_keys` must publish the report key's public half first

Every credential issued before G6.T6 was signed by the **report** key. After the split, live
credentials still resolve only if that key's public half is published — otherwise every
credential already in a holder's wallet stops verifying the moment the new revision serves.

Publish the report key alongside the new credential key in `vc_published_keys`
(`services/api/app/config.py`, read by `services/api/app/vc/keys.py`) **before** the cutover
apply, and only retire it once no pre-split credential is still alive. Cutover order is in
`docs/credentials.html`'s runbook.

## 3. One MQL query is unverified

`infra/terraform/monitoring.tf:251` — `credential_divergence`. Its condition is
`{ filter vc_event == 'issued'; filter vc_event == 'approved' } | sub | condition val() > 5`.

`terraform validate` accepts a semantically wrong Monitoring query, and neither the `infra`
CI job (fmt + validate + trivy, offline) nor cloudbuild's `terraform plan` executes an MQL
query — planning an alert policy does not run it. So nothing has ever executed this one. **Paste it into Metrics Explorer once,
after the first apply that has produced both `issued` and `approved` points**, and confirm it
returns a series rather than an error or an empty join. The sibling policies use
`condition_threshold` and are not at risk; this is the only MQL policy.

## 4. Every live tenant needs a plan before G7.3 deploys

`tenants.plan` defaults to `starter`, and since G7.3 a tenant with no explicit
`monthly_cap` gets its plan's ceiling — 500 verifications a month. Every tenant that
existed before G7.1 is `starter` by default, so **any of them doing more than 500 a
month starts getting `429 usage_cap_exceeded` the moment the revision serves.**

Before the `dev → main` PR merges, set each live tenant to the plan it actually pays
for, or give it an explicit `monthly_cap` override (which beats the plan in both
directions):

Since PR #216 `sessions_created` counts **live traffic only**, so the query below measures
what a tenant actually sells and the e2e gate's own sandbox journeys no longer eat anyone's
allowance. On a store that predates #216 the numbers still include historical sandbox runs;
treat a tenant just over the line as worth checking rather than as certain to break.

It sums **both** session counters, because #215 made them disjoint — a fast pass bumps
`fast_pass_sessions` instead of `sessions_created`, not as well as — and the cap the API
enforces is against the sum. Reading one metric would miss a fast-pass-heavy tenant
entirely. Rows written before #215 double-count their fast passes, which errs high: a
tenant this query flags is worth checking either way.

```sql
-- what would break, at current volumes
SELECT t.id, t.name, t.plan, t.monthly_cap, coalesce(sum(u.n), 0) AS sessions_this_month
FROM tenants t
LEFT JOIN usage u ON u.customer_id = t.id AND u.month = to_char(now(), 'YYYYMM')
                 AND u.metric IN ('sessions_created', 'fast_pass_sessions')
WHERE t.monthly_cap IS NULL
GROUP BY t.id, t.name, t.plan, t.monthly_cap
HAVING coalesce(sum(u.n), 0) > 400;

UPDATE tenants SET plan = 'growth' WHERE id = '...';
```

Also new in G7.2, and not a gate but worth knowing on the first billing month: the
nightly usage report only reaches tenants whose Stripe subscription carries prices
with the `veritas_verification` / `veritas_fast_pass` lookup keys, and those prices
must aggregate by `last_during_period`. The job's reconciliation pass warns in the
logs if they don't.

## Timeline
2026-08-21 | G6 merged to dev — all three gates open, none blocking dev itself.
2026-08-21 | G7.3 added the fourth: plan ceilings now apply to every tenant.
2026-08-21 | Gate 1 gains G7.1's two Stripe secrets — same "no version, no revision" rule, and
  they were only ever written down in `scripts/deploy.sh`. Gate 4's query now reads a live-only
  counter (PR #216).
