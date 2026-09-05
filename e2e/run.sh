#!/usr/bin/env bash
# The e2e gate: layered assertions over the REAL flows (no bypasses).
#   1. smoke.sh        — API-level: approve + decline journeys via /v1 + /j, webhook test
#   2. api-only        — the no-browser door: document upload straight to /v1
#   3. storage-signed  — object storage: v4 signed URL + CORS + direct-to-bucket PUT
#   4. face-service    — the face container itself: models, quality gate, rectify,
#                        portrait embedding, tamper signals (needs FACE_URL)
#   5. gui-walk        — browser-level: GUI renders each journey state (needs
#                        playwright CLI + a GUI server)
# Runs against any environment: dev-local, dev project, or a prod stage revision.
#   API_URL=... TEST_KEY=... [GUI_URL=http://localhost:8088] [GCS_URL=http://localhost:4588]
#   [FACE_URL=http://localhost:8100] [E2E_REQUIRE_ALL=1] ./e2e/run.sh
#
# A skipped leg is REPORTED, never absorbed into the pass. It used to print
# "e2e gate: PASS" with the browser walk silently skipped, which is the same
# sentence whether or not a browser was ever opened. Set E2E_REQUIRE_ALL=1
# wherever every leg is supposed to be reachable (the box, `up full`) and a
# skip becomes a failure instead of a footnote.
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"

# Plain strings, not bash arrays: macOS still ships bash 3.2, where
# `${#EMPTY[@]}` under `set -u` is an unbound-variable error — and this script
# runs on Nasif's Mac.
RAN=""
SKIPPED=""
skip() { # $1 leg, $2 reason
  SKIPPED="$SKIPPED $1 ($2);"
  if [ -n "${E2E_REQUIRE_ALL:-}" ]; then
    echo "FAIL: $1 skipped — $2 (E2E_REQUIRE_ALL is set, so every leg must run)"; exit 1
  fi
  echo "SKIPPED $1 — $2"
}

API_URL="$API_URL" TEST_KEY="$TEST_KEY" ./smoke.sh;    RAN="$RAN smoke"
API_URL="$API_URL" TEST_KEY="$TEST_KEY" ./api-only.sh; RAN="$RAN api-only"
API_URL="$API_URL" TEST_KEY="$TEST_KEY" GUI_URL="${GUI_URL:-http://localhost:8088}" \
  GCS_URL="${GCS_URL:-}" ./storage-signed.sh;          RAN="$RAN storage-signed"

# The face container answers on its own port and is not reachable from a
# deployed environment (Cloud Run, IAM-gated), so this leg is compose-only.
if [ -n "${FACE_URL:-}" ] && [ -n "${GCS_URL:-}" ]; then
  FACE_URL="$FACE_URL" GCS_URL="$GCS_URL" ./face-service.sh; RAN="$RAN face-service"
else
  skip face-service "set FACE_URL and GCS_URL (compose: :8100 and :4588)"
fi

if command -v playwright >/dev/null && [ -n "${GUI_URL:-}" ]; then
  API_URL="$API_URL" TEST_KEY="$TEST_KEY" GUI_URL="$GUI_URL" ./gui-walk.sh; RAN="$RAN gui-walk"
else
  skip gui-walk "needs GUI_URL and the playwright CLI on PATH"
fi

echo "e2e gate: PASS — ran:$RAN"
[ -z "$SKIPPED" ] || echo "e2e gate: leg(s) NOT run:$SKIPPED"
