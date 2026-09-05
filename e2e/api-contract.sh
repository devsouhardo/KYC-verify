#!/usr/bin/env bash
# Property-based check of the customer API against its own published schema.
#
# smoke.sh and api-only.sh drive the journeys we thought to write down.
# Schemathesis generates the ones we didn't: it reads /v1/openapi.json — the
# same document integrators build against — and produces valid and deliberately
# invalid inputs for every operation, then asserts the responses match what the
# schema promises. Nothing here is a case anyone chose, which is the point.
#
#   API_URL=http://localhost:8000 TEST_KEY=vk_test_... ./e2e/api-contract.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"

# Prefer the repo venv: scripts/setup.sh installs it there from
# e2e/requirements.txt, so this runs without a global install.
SCHEMATHESIS="$(cd .. && pwd)/.venv/bin/schemathesis"
[ -x "$SCHEMATHESIS" ] || SCHEMATHESIS="$(command -v schemathesis || true)"
[ -n "$SCHEMATHESIS" ] && [ -x "$SCHEMATHESIS" ] \
  || { echo "schemathesis not installed — run ./scripts/setup.sh"; exit 1; }

# Read-only operations only. The generated bodies are nonsense by design, and
# pointing them at POST /v1/sessions would fill the store with junk sessions
# and bill metered counters on a live environment.
# ponytail: -E filters by operation path; widen it once there is a scratch
# customer whose junk can be dropped.
# --rate-limit sits under the per-key limiter (RATE_SUSTAINED = 10/s in
# app/middleware.py): a 429 in this report is then the product's answer, not
# the generator outrunning it.
"$SCHEMATHESIS" run "$API_URL/v1/openapi.json" \
  --url "$API_URL" \
  --header "Authorization: Bearer $TEST_KEY" \
  --include-method GET \
  --checks all \
  --rate-limit "${SCHEMATHESIS_RATE:-8/s}" \
  --max-examples "${SCHEMATHESIS_EXAMPLES:-25}" \
  --report junit --report-junit-path artifacts/api-contract.xml \
  "$@"

echo "api-contract OK: $API_URL/v1/openapi.json satisfied by $API_URL"
