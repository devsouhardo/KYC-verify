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

echo "==> terraform apply"
(
  cd infra/terraform
  terraform init -backend-config="bucket=$PROJECT-tfstate" -input=false
  terraform apply -auto-approve -input=false \
    -var-file="envs/$ENV.tfvars" -var "project=$PROJECT" -var "image_tag=$TAG"
)

API_URL=$(cd infra/terraform && terraform output -raw api_url)
echo "==> deployed: $API_URL"
curl -sf "$API_URL/health" && echo

cat <<NEXT

Done. Remaining manual steps (once):
  1. Firebase (GUI + rules), from the repo root — firebase.json lives there so
     frontend/ stays inside the config's directory (the CLI rejects ../ paths):
       firebase deploy --project $PROJECT --only hosting,firestore
     (serves frontend/ + rewrites /api/** to Cloud Run; open /index.html?token=<tok>)
     One-time first: add the project at console.firebase.google.com.
  2. Identity processors (passport/DL) need type enablement in the console once,
     then re-apply with -var enable_identity_processors=true.
  3. Signing keys, before the first apply that wires them — Cloud Run will not
     start a revision whose secret points at a secret with no versions:
       for s in report-signing-key credential-signing-key; do
         gcloud secrets describe "\$s" >/dev/null 2>&1 || gcloud secrets create "\$s" --replication-policy=automatic
         python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))" \\
           | gcloud secrets versions add "\$s" --data-file=-
       done
     Two different keys on purpose (G6.T6): reports and credentials do not
     recover the same way from a compromise. If credentials were already issued
     under the report key, follow the cutover in docs/credentials.html first.
  4. Stripe secrets (G7.1), same rule — the revision will not start without a
     version, even in an environment that does no billing:
       gcloud secrets versions add stripe-api-key --data-file=-        # restricted key
       gcloud secrets versions add stripe-webhook-secret --data-file=-  # whsec_... from the
       # endpoint you point at \$API_URL/billing/stripe/webhook
     No billing here? Add an empty version to each; the client then refuses to
     call and the webhook door answers 503.
  5. Mint the first key + customer + level:
       GCP_PROJECT=$PROJECT python scripts/mint-key.py "First Customer"
  6. Smoke: API_URL=$API_URL TEST_KEY=<vk_test_...> ./e2e/run.sh
NEXT
