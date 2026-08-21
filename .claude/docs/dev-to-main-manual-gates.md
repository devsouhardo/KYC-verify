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

`terraform validate` accepts a semantically wrong Monitoring query, and there is no terraform
step in CI, so nothing has ever executed this one. **Paste it into Metrics Explorer once,
after the first apply that has produced both `issued` and `approved` points**, and confirm it
returns a series rather than an error or an empty join. The sibling policies use
`condition_threshold` and are not at risk; this is the only MQL policy.

## Timeline
2026-08-21 | G6 merged to dev — all three gates open, none blocking dev itself.
