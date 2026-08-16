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
  3. Mint the first key + customer + level:
       GCP_PROJECT=$PROJECT python scripts/mint-key.py "First Customer"
  4. Smoke: API_URL=$API_URL TEST_KEY=<vk_test_...> ./e2e/run.sh
NEXT
