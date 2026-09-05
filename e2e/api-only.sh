#!/usr/bin/env bash
# API-only integration path (G4.1-G4.4): no hosted journey, no browser — the
# customer POSTs the document sides and the selfie burst, and the session
# walks the same milestones the browser journey does.
# Usage: API_URL=http://localhost:8000 TEST_KEY=vk_test_... ./e2e/api-only.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"

api() { curl -s -H "Authorization: Bearer $TEST_KEY" "$@"; }
fail() { echo "FAIL: $*"; exit 1; }

# A real JPEG, drawn once and checked in as base64 so this script needs no
# image tooling on the runner.
FRONT=$(mktemp /tmp/veritas-front-XXXXXX.jpg)
base64 -d < fixtures/specimen.jpg.b64 > "$FRONT"
trap 'rm -f "$FRONT"' EXIT

LEVEL=$(api "$API_URL/v1/levels" | jq -r '.data[0].id')
[ "$LEVEL" != null ] || LEVEL=$(api -X POST "$API_URL/v1/levels" -H 'Content-Type: application/json' \
  -d '{"name":"api-only","documents":["bd_nid_smart"]}' | jq -r .id)

new_session() { api -X POST "$API_URL/v1/sessions" -H 'Content-Type: application/json' -d "{\"level\":\"$LEVEL\",\"reference\":\"$1\"}"; }

# 1. Upload front+back -> the document leg runs and the session reaches face_pending.
ref="api-only-$RANDOM"
out=$(new_session "$ref"); sid=$(jq -r .id <<<"$out")
up=$(api -X POST "$API_URL/v1/sessions/$sid/documents" -F "front=@$FRONT" -F "back=@$FRONT")
echo "upload -> $(jq -c '{status, fields: (.document.fields | keys)}' <<<"$up")"
[ "$(jq -r .status <<<"$up")" = face_pending ] || fail "upload did not reach face_pending: $up"
[ "$(jq -r .document.fields.id_number.value <<<"$up")" != null ] || fail "no extracted fields in the upload response"

# 2. Face step through the API door too — no browser anywhere in this journey.
live=$(api -X POST "$API_URL/v1/sessions/$sid/liveness" \
  -F "frames=@$FRONT" -F "frames=@$FRONT" -F "frames=@$FRONT")
echo "liveness -> $(jq -c '{status, outcome: .decision.outcome}' <<<"$live")"
[ "$(jq -r .decision.outcome <<<"$live")" = approved ] || fail "API-only liveness did not approve: $live"
status=$(api "$API_URL/v1/sessions/$sid/result" | jq -r .status)
[ "$status" = approved ] || fail "API-only session ended $status, wanted approved"

# 3. Passive only: the fixture the hosted journey answers with a turn prompt
# must reach a human through this door instead.
out=$(new_session "api-challenge-$RANDOM"); ch_sid=$(jq -r .id <<<"$out")
api -X POST "$API_URL/v1/sessions/$ch_sid/documents" -F "front=@$FRONT" >/dev/null
ch=$(api -X POST "$API_URL/v1/sessions/$ch_sid/liveness" -F "frames=@$FRONT")
echo "passive-only -> $(jq -c '{status, reasons: .decision.reasons}' <<<"$ch")"
[ "$(jq -r .status <<<"$ch")" = review ] || fail "borderline liveness did not route to review: $ch"
[ "$(jq -r '.prompt // "none"' <<<"$ch")" = none ] || fail "API door issued an active challenge"

# 4. Signed PDF report for the approved session, and the signature checks out.
REPORT=$(mktemp /tmp/veritas-report-XXXXXX.pdf)
fid=$(curl -s -D /tmp/veritas-report-headers -H "Authorization: Bearer $TEST_KEY" \
  "$API_URL/v1/sessions/$sid/report" -o "$REPORT" -w '' ; grep -i '^x-veritas-file-id' /tmp/veritas-report-headers | tr -d '\r' | awk '{print $2}')
head -c 4 "$REPORT" | grep -q '%PDF' || fail "report is not a PDF"
grep -q '%%VERITAS-SIG-V1' "$REPORT" || fail "report carries no signature"
echo "report -> $(wc -c < "$REPORT") bytes, file $fid"
[ "$(api -o /dev/null -w '%{http_code}' -s "$API_URL/v1/files/$fid")" = 302 ] || fail "report file id does not resolve"
# The repo venv first: the box's system python3 has no cryptography, so this
# leg — the ONLY exercise of scripts/verify-report.py anywhere — skipped itself
# on every box run while the gate still printed PASS. The unit suite covers
# app/report's signing, not this verifier.
PYBIN="$(cd .. && pwd)/.venv/bin/python"
[ -x "$PYBIN" ] || PYBIN=python3
if "$PYBIN" -c "import cryptography" 2>/dev/null; then
  "$PYBIN" ../scripts/verify-report.py "$REPORT" --api "$API_URL" || fail "signature did not verify"
  # One flipped byte must break it, or the signature proves nothing.
  cp "$REPORT" "$REPORT.bad"; printf 'X' | dd of="$REPORT.bad" bs=1 seek=1500 conv=notrunc status=none
  if "$PYBIN" ../scripts/verify-report.py "$REPORT.bad" --api "$API_URL" >/dev/null 2>&1; then
    fail "a tampered report still verified"
  fi
  echo "tampered report -> rejected, as it must be"
  rm -f "$REPORT.bad"
elif [ -n "${E2E_REQUIRE_ALL:-}" ]; then
  fail "no cryptography module — the report-signature leg cannot run (run ./scripts/setup.sh)"
else
  echo "SKIPPED report-signature check: no cryptography module on this runner"
fi
rm -f "$REPORT"

# 5. Bulk invites: per-row results, a bad row failing alone.
batch=$(api -X POST "$API_URL/v1/sessions/batch" -H 'Content-Type: application/json' \
  -d "{\"sessions\":[{\"level\":\"$LEVEL\",\"reference\":\"batch-a\"},{\"level\":\"lv_nope\",\"reference\":\"batch-b\"},{\"level\":\"$LEVEL\",\"reference\":\"batch-c\"}]}")
echo "batch -> $(jq -c '{created, failed, codes: [.data[] | .error.code // "ok"]}' <<<"$batch")"
[ "$(jq -r .created <<<"$batch")" = 2 ] || fail "batch created count wrong: $batch"
[ "$(jq -r '.data[1].error.code' <<<"$batch")" = invalid_level ] || fail "bad row is not the one that failed: $batch"

# 6. Not-a-JPEG is rejected before any pipeline spend.
out=$(new_session "api-badbytes-$RANDOM"); bad_sid=$(jq -r .id <<<"$out")
BAD=$(mktemp /tmp/veritas-bad-XXXXXX.gif); printf 'GIF89a not a jpeg' > "$BAD"
code=$(api -o /tmp/veritas-bad-resp.json -w '%{http_code}' -X POST "$API_URL/v1/sessions/$bad_sid/documents" -F "front=@$BAD")
rm -f "$BAD"
[ "$code" = 400 ] || fail "non-JPEG upload returned $code, wanted 400"
echo "non-JPEG -> $code $(jq -c .error.code /tmp/veritas-bad-resp.json)"
[ "$(api "$API_URL/v1/sessions/$bad_sid" | jq -r .status)" = created ] || fail "rejected upload still moved the session"

# 7. Oversized body is refused by the guard, not by the pipeline. Pushing 17 MB
# is only worth it locally — against a deployed API it would cost a slow
# upload on every deploy, and the unit suite already pins the per-side cap.
if [[ "$API_URL" == *localhost* || "$API_URL" == *127.0.0.1* ]]; then
  BIG=$(mktemp /tmp/veritas-big-XXXXXX.jpg); { printf '\xff\xd8\xff\xe0'; head -c 17000000 /dev/zero; } > "$BIG"
  code=$(api -o /tmp/veritas-big-resp.json -w '%{http_code}' -X POST "$API_URL/v1/sessions/$bad_sid/documents" -F "front=@$BIG")
  rm -f "$BIG"
  [ "$code" = 413 ] || fail "oversized upload returned $code, wanted 413"
  echo "oversized -> $code $(jq -c .error.code /tmp/veritas-big-resp.json)"
fi

echo "api-only OK: upload -> extraction -> liveness -> decision -> signed report, plus batch invites, passive-only routing and the rejection paths, against $API_URL"
