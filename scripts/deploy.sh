#!/usr/bin/env bash
# One-command deploy: project bootstrap + images + terraform + smoke.
#
#   gcloud auth login && gcloud auth application-default login
#   PROJECT=veritas-dev ./scripts/deploy.sh            # full bootstrap + deploy
#   PROJECT=veritas-prod ENV=prod ./scripts/deploy.sh  # prod (min-instances=1)
#
# Idempotent: every step is create-if-missing; rerunning is safe.
set -euo pipefail
cd "$(dirname "$0")/.."

: "${PROJECT:?set PROJECT=<gcp-project-id>}"
ENV="${ENV:-dev}"
REGION="${REGION:-asia-southeast1}"
TAG="${TAG:-$(git rev-parse --short HEAD)}"

echo "==> project: $PROJECT env: $ENV region: $REGION tag: $TAG"
gcloud config set project "$PROJECT" --quiet

echo "==> ensure project exists + billing is linked (fails loudly if not)"
gcloud projects describe "$PROJECT" >/dev/null 2>&1 || gcloud projects create "$PROJECT"
BILLING=$(gcloud billing projects describe "$PROJECT" --format='value(billingEnabled)' 2>/dev/null || echo False)
if [ "$BILLING" != "True" ]; then
  echo "!! Billing not linked. Run: gcloud billing projects link $PROJECT --billing-account=<ID>"
  exit 1
fi

echo "==> enable APIs (Terraform manages the rest; these unblock bootstrap)"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com storage.googleapis.com firestore.googleapis.com \
  secretmanager.googleapis.com documentai.googleapis.com cloudtasks.googleapis.com \
  cloudscheduler.googleapis.com aiplatform.googleapis.com identitytoolkit.googleapis.com --quiet

echo "==> terraform state bucket"
gcloud storage buckets describe "gs://$PROJECT-tfstate" >/dev/null 2>&1 \
  || gcloud storage buckets create "gs://$PROJECT-tfstate" --location="$REGION"

echo "==> artifact registry repo (Terraform also declares it; needed before first push)"
gcloud artifacts repositories describe veritas --location="$REGION" >/dev/null 2>&1 \
  || gcloud artifacts repositories create veritas --location="$REGION" --repository-format=docker

echo "==> build + push images via Cloud Build (no local docker needed)"
gcloud builds submit services/api --tag "$REGION-docker.pkg.dev/$PROJECT/veritas/api:$TAG" --quiet
gcloud builds submit services/face --tag "$REGION-docker.pkg.dev/$PROJECT/veritas/face:$TAG" --quiet

echo "==> api key pepper secret (create shell + first version if absent)"
if ! gcloud secrets describe api-key-pepper >/dev/null 2>&1; then
  gcloud secrets create api-key-pepper --replication-policy=automatic
  head -c 32 /dev/urandom | base64 | gcloud secrets versions add api-key-pepper --data-file=-
fi

# Every other secret Cloud Run reads needs a version before the apply that
# wires it. On a first run terraform has not created the shells yet, so this
# skips them and the apply fails on the revision; run deploy.sh again and it
# fills them in. Never overwrites a value set out-of-band.
PROJECT="$PROJECT" "$(dirname "$0")/ensure-secrets.sh"

# Same shape as cloudbuild.yaml's terraform step, and for the same reason:
# `apply -auto-approve` against the live project was the first time anyone —
# human or machine — saw what the change did. CLAUDE.md names this script the
# manual fallback for the live veritas-serverless project, so it is the path
# taken when CI is already broken. -out makes the apply run exactly the plan
# that was printed instead of re-planning a moment later, and applying a saved
# plan never prompts — dropping `-auto-approve` off a bare apply instead would
# kill any headless rerun with `error asking for approval: EOF`.
echo "==> terraform plan"
(
  cd infra/terraform
  # This one runs on a laptop, not in a throwaway container, and a plan file
  # carries resource attributes that have no business sitting in the worktree
  # (it is not gitignored either). Trap, not a trailing rm: a failed apply is
  # exactly when it would be left behind.
  trap 'rm -f tfplan' EXIT
  terraform init -backend-config="bucket=$PROJECT-tfstate" -input=false
  terraform plan -input=false -out=tfplan \
    -var-file="envs/$ENV.tfvars" -var "project=$PROJECT" -var "image_tag=$TAG"
  echo "──────── the plan this deploy is about to apply ────────"
  terraform show -no-color tfplan
  terraform apply -input=false tfplan
)

API_URL=$(cd infra/terraform && terraform output -raw api_url)
echo "==> deployed: $API_URL"
curl -sf "$API_URL/health" && echo

cat <<NEXT

Done. Remaining manual steps (once):
  1. Firebase (GUI), from the repo root — firebase.json lives there so
     frontend/ stays inside the config's directory (the CLI rejects ../ paths):
       firebase deploy --project $PROJECT --only hosting
     (serves frontend/ + rewrites /api/** to Cloud Run; open /index.html?token=<tok>)
     One-time first: add the project at console.firebase.google.com.
  2. Identity processors (passport/DL) need type enablement in the console once,
     then re-apply with -var enable_identity_processors=true.
  3. Real values for the secrets scripts/ensure-secrets.sh bootstrapped. It
     generated the two signing keys (G6.T6: reports and credentials do not
     recover the same way from a compromise, so never point them at one key)
     and left the rest switched off. Replace what this environment actually
     uses — a new version wins, the bootstrap one is never reused:
       gcloud secrets versions add stripe-api-key --data-file=-        # restricted key
       gcloud secrets versions add stripe-webhook-secret --data-file=-  # whsec_... from the
       # endpoint you point at \$API_URL/billing/stripe/webhook
       gcloud secrets versions add sendgrid-api-key --data-file=-
     Leave one blank and it stays off: the Stripe client refuses to call, the
     webhook door answers 503, mail stays unsent. If credentials were already
     issued under the report key, follow the cutover in docs/credentials.html
     before touching credential-signing-key.
  4. Mint the first key + customer + level:
       GCP_PROJECT=$PROJECT python scripts/mint-key.py "First Customer"
  5. Smoke: API_URL=$API_URL TEST_KEY=<vk_test_...> ./e2e/run.sh
NEXT
