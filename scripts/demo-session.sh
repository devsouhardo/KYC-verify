#!/usr/bin/env bash
# Mint a session against dev-local and print ready-to-open URLs — replaces
# the copy-paste curl dance.
#
#   scripts/demo-session.sh [reference]
#   API_URL=... GUI_URL=... TEST_KEY=... LEVEL=... scripts/demo-session.sh
set -euo pipefail
API="${API_URL:-http://localhost:8000}"
GUI="${GUI_URL:-http://localhost:8088}"
KEY="${TEST_KEY:-vk_test_localdevlocaldevlocal000}"
LEVEL="${LEVEL:-lv_local}"
REF="${1:-demo-$RANDOM}"

out=$(curl -sf -X POST "$API/v1/sessions" -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' -d "{\"level\":\"$LEVEL\",\"reference\":\"$REF\"}") \
  || { echo "API not reachable at $API — run: scripts/dev-local.sh up"; exit 1; }

sid=$(jq -r .id <<<"$out")
tok=$(jq -r .url <<<"$out" | sed 's|.*/s/||')
echo "session:   $sid  (ref: $REF)"
echo "journey:   $GUI/index.html?api=$API&token=$tok"
echo "dashboard: $GUI/index.html?api=$API&cust=cus_local   (then navigate to /dashboard)"
