#!/usr/bin/env bash
# Every secret Cloud Run reads needs a *version*, not just a shell: a
# secret_key_ref pointing at a secret with no versions is a revision that never
# starts, so terraform apply fails on the service, not on the secret. Terraform
# declares the shells and deliberately never holds the values (state is not a
# secret store), which left the versions to a manual step nobody runs in an
# automated deploy — this script is that step, run by cloudbuild.yaml before
# terraform and by deploy.sh.
#
# Idempotent and non-destructive: a secret that already has any version is left
# alone, so a real key set out-of-band is never overwritten and the pepper never
# rotates under live API keys. Secrets that do not exist yet are skipped —
# terraform owns creating them, and creating one here would collide with its
# apply. On a brand-new project that means the first apply still fails on the
# revision; run the build again and this step fills in the versions.
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project)}"

# Blank is the switched-off answer for these: the Stripe client refuses to call
# and the webhook door answers 503, mail and SMS stay unsent. Deliberate off,
# not a broken revision. A newline rather than nothing because Secret Manager
# rejects an empty payload; config._secret() strips it back to "".
BLANK=(sendgrid-api-key stripe-api-key stripe-webhook-secret twilio-auth-token)
# These have to be real: signing refuses to fall back to the development seed in
# the cloud. 32 random bytes, base64url — the shape report.py and vc/keys.py read.
RANDOM_KEY=(api-key-pepper report-signing-key credential-signing-key)

add() {  # add <secret> <value-producing-command...>
  local s=$1; shift
  gcloud secrets describe "$s" --project "$PROJECT" >/dev/null 2>&1 || {
    echo "  $s: not created yet (terraform owns it) — skipped"; return; }
  if [ -n "$(gcloud secrets versions list "$s" --project "$PROJECT" --format='value(name)' --limit=1)" ]; then
    echo "  $s: has a version — left alone"; return
  fi
  "$@" | gcloud secrets versions add "$s" --project "$PROJECT" --data-file=- >/dev/null
  echo "  $s: first version added"
}

echo "==> secret versions"
for s in "${BLANK[@]}"; do add "$s" echo; done
for s in "${RANDOM_KEY[@]}"; do
  add "$s" python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='),end='')"
done
