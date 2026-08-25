#!/usr/bin/env bash
# Promote a build to prod the tagged-revision way (zero-cost staging):
#   1. deploy images to veritas-prod as revision tag "stage" with 0% traffic
#   2. e2e against the private stage URL — the exact build, the real prod env
#   3. shift traffic 10 -> 50 -> 100 with health checks between
#
# Future shape, not wired yet: one project (veritas-serverless) serves the live
# environment today and nothing calls this script. That is why the traffic
# shift below sat broken — `--to-latest="$pct"` is a parse error, --to-latest
# being a boolean flag — through every run that never happened.
# Usage: PROJECT=veritas-prod TAG=<image-sha> TEST_KEY=vk_test_... \
#          VERIFY_ORIGIN=https://<prod journey origin> ./scripts/promote.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${PROJECT:?}" "${TAG:?}" "${TEST_KEY:?}"
REGION="${REGION:-asia-southeast1}"
gcloud config set project "$PROJECT" --quiet

echo "==> stage: deploy $TAG with zero traffic"
for svc in api face; do
  gcloud run deploy "veritas-$svc" --region="$REGION" --no-traffic --tag=stage \
    --image="$REGION-docker.pkg.dev/$PROJECT/veritas/$svc:$TAG" --quiet
done
STAGE_URL=$(gcloud run services describe veritas-api --region="$REGION" \
  --format=json | python3 -c "import json,sys; t=json.load(sys.stdin)['status']['traffic']; print(next(x['url'] for x in t if x.get('tag')=='stage'))")

# The deployed-environment legs, the same ones cloudbuild.yaml runs after a
# deploy — not the whole gate. run.sh defaults GUI_URL to localhost:8088, so
# calling it here asserted a PROD bucket's CORS against a laptop origin: it
# either failed for the wrong reason or passed vacuously against `*`.
# VERIFY_ORIGIN is the verify_origin Terraform sets for this project: the
# journey's real hosting origin, which is the origin the bucket must allow.
: "${VERIFY_ORIGIN:?set VERIFY_ORIGIN to the verify_origin Terraform sets for $PROJECT}"
echo "==> e2e against the stage revision: $STAGE_URL"
API_URL="$STAGE_URL" TEST_KEY="$TEST_KEY" ./e2e/smoke.sh
# No GCS_URL: a deployed bucket is private, so there is no read-back leg here.
API_URL="$STAGE_URL" TEST_KEY="$TEST_KEY" GUI_URL="$VERIFY_ORIGIN" ./e2e/storage-signed.sh
# The no-browser customer door. smoke.sh and storage-signed.sh are both sandbox
# paths; without this leg the surface customers integrate against is unchecked
# on the one gate that decides whether prod takes traffic.
API_URL="$STAGE_URL" TEST_KEY="$TEST_KEY" E2E_REQUIRE_ALL=1 ./e2e/api-only.sh

echo "==> traffic shift"
# --to-revisions=LATEST=<pct> is the percentage split; --to-latest takes no
# value ("True to assign 100 percent of traffic"), so the old form aborted the
# loop on its first iteration under `set -e` and the shift never ran.
for pct in 10 50 100; do
  gcloud run services update-traffic veritas-api --region="$REGION" --to-revisions="LATEST=$pct" --quiet
  gcloud run services update-traffic veritas-face --region="$REGION" --to-revisions="LATEST=$pct" --quiet
  sleep 90
  URL=$(gcloud run services describe veritas-api --region="$REGION" --format='value(status.url)')
  # Pulling LATEST back to 0 hands the traffic to whatever revision held it
  # before, which is the point at 10% and 50%. At 100% there is nothing left to
  # fall back to — the real rollback there is the --to-revisions=<prev>=100 the
  # closing line prints.
  curl -sf "$URL/health" >/dev/null || { echo "!! health failed at $pct% — rolling back"; \
    gcloud run services update-traffic veritas-api --region="$REGION" --to-revisions=LATEST=0 --quiet; exit 1; }
  echo "   $pct% healthy"
done
echo "promoted $TAG to 100%. Rollback anytime: gcloud run services update-traffic veritas-api --region=$REGION --to-revisions=<prev>=100"
