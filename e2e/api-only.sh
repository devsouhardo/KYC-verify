#!/usr/bin/env bash
# API-only integration path (G4.1): no hosted journey, no browser — the
# customer POSTs the document sides and the session walks the same milestones.
# Usage: API_URL=http://localhost:8000 TEST_KEY=vk_test_... ./e2e/api-only.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"

api() { curl -s -H "Authorization: Bearer $TEST_KEY" "$@"; }
fail() { echo "FAIL: $*"; exit 1; }

# A real JPEG, drawn once and checked in as base64 so this script needs no
# image tooling on the runner.
FRONT=$(mktemp /tmp/veritas-front-XXXX.jpg)
base64 -d fixtures/specimen.jpg.b64 > "$FRONT"
trap 'rm -f "$FRONT"' EXIT

LEVEL=$(api "$API_URL/v1/levels" | jq -r '.data[0].id')
[ "$LEVEL" != null ] || LEVEL=$(api -X POST "$API_URL/v1/levels" -H 'Content-Type: application/json' \
  -d '{"name":"api-only","documents":["bd_nid_smart"]}' | jq -r .id)

new_session() { api -X POST "$API_URL/v1/sessions" -H 'Content-Type: application/json' -d "{\"level\":\"$LEVEL\",\"reference\":\"$1\"}"; }

# 1. Upload front+back -> the document leg runs and the session reaches face_pending.
ref="api-only-$RANDOM"
out=$(new_session "$ref"); sid=$(jq -r .id <<<"$out"); token=$(jq -r .url <<<"$out" | sed 's|.*/s/||')
up=$(api -X POST "$API_URL/v1/sessions/$sid/documents" -F "front=@$FRONT" -F "back=@$FRONT")
echo "upload -> $(jq -c '{status, fields: (.document.fields | keys)}' <<<"$up")"
[ "$(jq -r .status <<<"$up")" = face_pending ] || fail "upload did not reach face_pending: $up"
[ "$(jq -r .document.fields.id_number.value <<<"$up")" != null ] || fail "no extracted fields in the upload response"

# 2. Same milestones as the journey: finish the face step and read the result.
curl -s -X POST "$API_URL/j/confirm" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
curl -s -X POST "$API_URL/j/face" -H 'Content-Type: application/json' -d "{\"token\":\"$token\"}" >/dev/null
status=$(api "$API_URL/v1/sessions/$sid/result" | jq -r .status)
[ "$status" = approved ] || fail "API-only session ended $status, wanted approved"

# 3. Not-a-JPEG is rejected before any pipeline spend.
out=$(new_session "api-badbytes-$RANDOM"); bad_sid=$(jq -r .id <<<"$out")
BAD=$(mktemp /tmp/veritas-bad-XXXX.gif); printf 'GIF89a not a jpeg' > "$BAD"
code=$(api -o /tmp/veritas-bad-resp.json -w '%{http_code}' -X POST "$API_URL/v1/sessions/$bad_sid/documents" -F "front=@$BAD")
rm -f "$BAD"
[ "$code" = 400 ] || fail "non-JPEG upload returned $code, wanted 400"
echo "non-JPEG -> $code $(jq -c .error.code /tmp/veritas-bad-resp.json)"
[ "$(api "$API_URL/v1/sessions/$bad_sid" | jq -r .status)" = created ] || fail "rejected upload still moved the session"

# 4. Oversized body is refused by the guard, not by the pipeline. Pushing 17 MB
# is only worth it locally — against a deployed API it would cost a slow
# upload on every deploy, and the unit suite already pins the per-side cap.
if [[ "$API_URL" == *localhost* || "$API_URL" == *127.0.0.1* ]]; then
  BIG=$(mktemp /tmp/veritas-big-XXXX.jpg); { printf '\xff\xd8\xff\xe0'; head -c 17000000 /dev/zero; } > "$BIG"
  code=$(api -o /tmp/veritas-big-resp.json -w '%{http_code}' -X POST "$API_URL/v1/sessions/$bad_sid/documents" -F "front=@$BIG")
  rm -f "$BIG"
  [ "$code" = 413 ] || fail "oversized upload returned $code, wanted 413"
  echo "oversized -> $code $(jq -c .error.code /tmp/veritas-big-resp.json)"
fi

echo "api-only OK: upload -> extraction -> decision, plus the two rejection paths, against $API_URL"
