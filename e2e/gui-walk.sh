#!/usr/bin/env bash
# Browser-level assertion with screenshot evidence: walks a session through
# every journey state via the API and screenshots the GUI resuming at each
# screen. Output: e2e/artifacts/gui-*.png (the reviewable proof).
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}" "${GUI_URL:?}"
mkdir -p artifacts

S=$(curl -sf -X POST "$API_URL/v1/sessions" -H "Authorization: Bearer $TEST_KEY" \
  -H 'Content-Type: application/json' -d '{"level":"lv_local","reference":"e2e-gui"}' \
  || curl -sf -X POST "$API_URL/v1/sessions" -H "Authorization: Bearer $TEST_KEY" \
  -H 'Content-Type: application/json' -d "{\"level\":\"$(curl -sf "$API_URL/v1/levels" -H "Authorization: Bearer $TEST_KEY" | jq -r '.data[0].id')\",\"reference\":\"e2e-gui\"}")
TOK=$(jq -r .url <<<"$S" | sed 's|.*/s/||')
G="$GUI_URL/index.html?api=$API_URL&token=$TOK"
shot() { playwright screenshot --viewport-size=390,760 "$G" "artifacts/gui-$1.png" >/dev/null 2>&1; }
j() { curl -sf -X POST "$API_URL/j/$1" -H 'Content-Type: application/json' -d "{\"token\":\"$TOK\"}" >/dev/null; }

shot 1-consent
j consent;  shot 2-capture
j extract;  shot 3-selfie
j confirm; j face; shot 4-result
for f in 1-consent 2-capture 3-selfie 4-result; do
  [ -s "artifacts/gui-$f.png" ] || { echo "FAIL: screenshot gui-$f missing"; exit 1; }
done
echo "gui-walk OK: 4 screens captured in e2e/artifacts/"
