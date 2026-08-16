#!/usr/bin/env bash
# E2E smoke against a deployed environment (the phase gate everywhere).
# Usage: API_URL=https://... TEST_KEY=vk_test_... ./scripts/e2e-smoke.sh
# Uses the sandbox fixtures: an approve journey and a decline journey, driven
# through the real /v1 and /j endpoints, asserting the terminal results.
set -euo pipefail
: "${API_URL:?}" "${TEST_KEY:?}"

api() { curl -sf -H "Authorization: Bearer $TEST_KEY" "$@"; }

run_journey() { # $1 = reference, echoes final status
  local out sid token
  out=$(api -X POST "$API_URL/v1/sessions" -H 'Content-Type: application/json' \
    -d "{\"level\":\"$LEVEL\",\"reference\":\"$1\"}")
  sid=$(jq -r .id <<<"$out"); token=$(jq -r .url <<<"$out" | sed 's|.*/s/||')
  curl -sf -X POST "$API_URL/j/consent" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/extract" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/confirm" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  curl -sf -X POST "$API_URL/j/face" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
  api "$API_URL/v1/sessions/$sid/result" | jq -r .status
}

LEVEL=$(api "$API_URL/v1/levels" | jq -r '.data[0].id')
[ "$LEVEL" != null ] || LEVEL=$(api -X POST "$API_URL/v1/levels" -H 'Content-Type: application/json' \
  -d '{"name":"smoke","documents":["bd_nid_smart"]}' | jq -r .id)

s1=$(run_journey "smoke-approve-$RANDOM"); [ "$s1" = approved ] || { echo "FAIL: approve path -> $s1"; exit 1; }
s2=$(run_journey "smoke-decline-$RANDOM"); [ "$s2" = declined ] || { echo "FAIL: decline path -> $s2"; exit 1; }
api -X POST "$API_URL/v1/webhook/test" >/dev/null

echo "e2e smoke OK: approve + decline journeys + webhook test against $API_URL"
