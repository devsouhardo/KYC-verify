#!/usr/bin/env bash
# Promote a build to prod the tagged-revision way (zero-cost staging):
#   1. deploy images to veritas-prod as revision tag "stage" with 0% traffic
#   2. e2e against the private stage URL — the exact build, the real prod env
#   3. shift traffic 10 -> 50 -> 100 with health checks between
# Usage: PROJECT=veritas-prod TAG=<image-sha> TEST_KEY=vk_test_... ./scripts/promote.sh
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

echo "==> e2e against the stage revision: $STAGE_URL"
API_URL="$STAGE_URL" TEST_KEY="$TEST_KEY" ./e2e/run.sh

echo "==> traffic shift"
for pct in 10 50 100; do
  gcloud run services update-traffic veritas-api --region="$REGION" --to-latest="$pct" --quiet
  gcloud run services update-traffic veritas-face --region="$REGION" --to-latest="$pct" --quiet
  sleep 90
  URL=$(gcloud run services describe veritas-api --region="$REGION" --format='value(status.url)')
  curl -sf "$URL/health" >/dev/null || { echo "!! health failed at $pct% — rolling back"; \
    gcloud run services update-traffic veritas-api --region="$REGION" --to-latest=0 --quiet; exit 1; }
  echo "   $pct% healthy"
done
echo "promoted $TAG to 100%. Rollback anytime: gcloud run services update-traffic veritas-api --region=$REGION --to-revisions=<prev>=100"
