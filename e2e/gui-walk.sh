#!/usr/bin/env bash
# Browser-level assertion with screenshot evidence: walks a session through
# every journey state via the API and screenshots the GUI resuming at each
# screen. Output: e2e/artifacts/gui-*.png (the reviewable proof).
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}" "${GUI_URL:?}"
# Base the GUI's own fetches on this. Defaults to API_URL (dev-local, where the
# API sends CORS headers); hosted runs pass GUI_API=/api to go same-origin
# through the Firebase rewrite, since the deployed API sends no CORS headers.
GUI_API="${GUI_API:-$API_URL}"
mkdir -p artifacts

S=$(curl -sf -X POST "$API_URL/v1/sessions" -H "Authorization: Bearer $TEST_KEY" \
  -H 'Content-Type: application/json' -d '{"level":"lv_local","reference":"e2e-gui"}' \
  || curl -sf -X POST "$API_URL/v1/sessions" -H "Authorization: Bearer $TEST_KEY" \
  -H 'Content-Type: application/json' -d "{\"level\":\"$(curl -sf "$API_URL/v1/levels" -H "Authorization: Bearer $TEST_KEY" | jq -r '.data[0].id')\",\"reference\":\"e2e-gui\"}")
TOK=$(jq -r .url <<<"$S" | sed 's|.*/s/||')
G="$GUI_URL/index.html?api=$GUI_API&token=$TOK"
# The wait is load-bearing: without it the shot lands on the boot spinner and
# every screen looks identical, so the -s check below passes on nothing.
shot() { playwright screenshot --viewport-size=390,760 --wait-for-timeout="${SHOT_WAIT_MS:-5000}" "$G" "artifacts/gui-$1.png" >/dev/null 2>&1; }
j() { curl -sf -X POST "$API_URL/j/$1" -H 'Content-Type: application/json' -d "{\"token\":\"$TOK\"}" >/dev/null; }

shot 1-consent
j consent;  shot 2-capture
j extract;  shot 3-selfie
j confirm; j face; shot 4-result
# Web SDK: a stand-in customer page mounts veritas.js against the (now
# terminal) session; the shot must show the framed result AND the on-page
# event log ("EVENT ready … EVENT completed approved") — LOOK at it.
playwright screenshot --viewport-size=390,760 --wait-for-timeout="${SHOT_WAIT_MS:-5000}" \
  "file://$PWD/embed-harness.html?gui=$GUI_URL&api=$GUI_API&token=$TOK" \
  "artifacts/gui-5-embed.png" >/dev/null 2>&1
for f in 1-consent 2-capture 3-selfie 4-result 5-embed; do
  [ -s "artifacts/gui-$f.png" ] || { echo "FAIL: screenshot gui-$f missing"; exit 1; }
done
# Non-empty is not enough: a boot spinner or error screen is a valid PNG. The
# four journey shots must be pairwise distinct — each one is a different screen.
# Globbing all five and asking for >1 unique was too weak: the embed shot always
# differs, so the check passed even when every journey screen was the identical
# "link isn't valid" error (what a missing CORS header on the API looks like).
u=$(md5sum artifacts/gui-1-consent.png artifacts/gui-2-capture.png \
      artifacts/gui-3-selfie.png artifacts/gui-4-result.png | cut -d' ' -f1 | sort -u | wc -l)
[ "$u" -eq 4 ] \
  || { echo "FAIL: only $u distinct journey screens of 4 — GUI never advanced (CORS? boot error?)"; exit 1; }
echo "gui-walk OK: 5 screens captured in e2e/artifacts/"
