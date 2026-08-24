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

command -v schemathesis >/dev/null || { echo "schemathesis not installed — pip install schemathesis"; exit 1; }

# Read-only operations only. The generated bodies are nonsense by design, and
# pointing them at POST /v1/sessions would fill the store with junk sessions
# and bill metered counters on a live environment.
# ponytail: -E filters by operation path; widen it once there is a scratch
# customer whose junk can be dropped.
schemathesis run "$API_URL/v1/openapi.json" \
  --url "$API_URL" \
  --header "Authorization: Bearer $TEST_KEY" \
  --include-method GET \
  --checks all \
  --max-examples "${SCHEMATHESIS_EXAMPLES:-25}" \
  --report junit --report-junit-path artifacts/api-contract.xml \
  "$@"

echo "api-contract OK: $API_URL/v1/openapi.json satisfied by $API_URL"
