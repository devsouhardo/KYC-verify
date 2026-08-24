#!/usr/bin/env bash
# The e2e gate: layered assertions over the REAL flows (no bypasses).
#   1. smoke.sh        — API-level: approve + decline journeys via /v1 + /j, webhook test
#   2. api-only        — the no-browser door: document upload straight to /v1
#   3. storage-signed  — object storage: v4 signed URL + CORS + direct-to-bucket PUT
#   4. gui-walk        — browser-level: GUI renders each journey state (needs
#                        playwright CLI + a GUI server; auto-skipped when absent)
# Runs against any environment: dev-local, dev project, or a prod stage revision.
#   API_URL=... TEST_KEY=... [GUI_URL=http://localhost:8088] [GCS_URL=http://localhost:4588] ./e2e/run.sh
set -euo pipefail
cd "$(dirname "$0")"
: "${API_URL:?}" "${TEST_KEY:?}"

API_URL="$API_URL" TEST_KEY="$TEST_KEY" ./smoke.sh
API_URL="$API_URL" TEST_KEY="$TEST_KEY" ./api-only.sh
API_URL="$API_URL" TEST_KEY="$TEST_KEY" GUI_URL="${GUI_URL:-http://localhost:8088}" \
  GCS_URL="${GCS_URL:-}" ./storage-signed.sh

if command -v playwright >/dev/null && [ -n "${GUI_URL:-}" ]; then
  API_URL="$API_URL" TEST_KEY="$TEST_KEY" GUI_URL="$GUI_URL" ./gui-walk.sh
else
  echo "gui-walk skipped (set GUI_URL and install playwright CLI to include it)"
fi
echo "e2e gate: PASS"
