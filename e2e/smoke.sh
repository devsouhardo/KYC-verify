#!/usr/bin/env bash
# E2E smoke against a deployed environment (the phase gate everywhere).
# Usage: API_URL=https://... TEST_KEY=vk_test_... ./scripts/e2e-smoke.sh
# Uses the sandbox fixtures: an approve journey and a decline journey, driven
# through the real /v1 and /j endpoints, asserting the terminal results.
set -euo pipefail
: "${API_URL:?}" "${TEST_KEY:?}"

api() { curl -sf -H "Authorization: Bearer $TEST_KEY" "$@"; }

run_journey() { # $1 = reference, echoes "<status> <risk_score>"
  local out sid token
  out=$(api -X POST "$API_URL/v1/sessions" -H 'Content-Type: application/json' \
    -d "{\"level\":\"$LEVEL\",\"reference\":\"$1\"}")
  sid=$(jq -r .id <<<"$out"); token=$(jq -r .url <<<"$out" | sed 's|.*/s/||')
  curl -sf -X POST "$API_URL/j/consent" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/extract" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/confirm" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/face" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  # `// empty` so a missing risk block prints nothing and trips the check below,
  # rather than the string "null" quietly passing a -n test.
  api "$API_URL/v1/sessions/$sid/result" | jq -r '"\(.status) \(.risk.risk_score // empty)"'
}

# The score a customer triages on has to reach them, not just exist in our DB:
# assert it on the result payload AND on the webhook event for that session.
check_risk() { # $1 = "status score", $2 = expected status, $3 = reference
  local status score
  read -r status score <<<"$1"
  [ "$status" = "$2" ] || { echo "FAIL: $3 -> $status (wanted $2)"; exit 1; }
  [ -n "$score" ] || { echo "FAIL: $3 result carries no risk.risk_score"; exit 1; }
  api "$API_URL/v1/events?limit=100" \
    | jq -e --arg r "$3" '.data[] | select(.data.reference == $r) | select(.data.risk_score != null) | .data.risk_flags' >/dev/null \
    || { echo "FAIL: $3 webhook event carries no risk_score/risk_flags"; exit 1; }
}

LEVEL=$(api "$API_URL/v1/levels" | jq -r '.data[0].id')
[ "$LEVEL" != null ] || LEVEL=$(api -X POST "$API_URL/v1/levels" -H 'Content-Type: application/json' \
  -d '{"name":"smoke","documents":["bd_nid_smart"]}' | jq -r .id)

ref="smoke-approve-$RANDOM"; check_risk "$(run_journey "$ref")" approved "$ref"
ref="smoke-decline-$RANDOM"; check_risk "$(run_journey "$ref")" declined "$ref"
api -X POST "$API_URL/v1/webhook/test" >/dev/null

echo "e2e smoke OK: approve + decline journeys + webhook test against $API_URL"
