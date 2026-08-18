#!/usr/bin/env bash
# One-command day-one bootstrap. Idempotent — rerunning is always safe.
#
#   ./scripts/setup.sh
#
# After this: scripts/dev-local.sh up · scripts/check.sh · scripts/demo-session.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> python venv + api deps (services/api/requirements.txt, the real list)"
[ -d .venv ] || python3 -m venv .venv
./.venv/bin/pip -q install -r services/api/requirements.txt

echo "==> frontend deps"
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)

if command -v playwright >/dev/null; then
  echo "==> playwright CLI found (e2e gui-walk enabled)"
else
  echo "==> playwright CLI not found — e2e/run.sh auto-skips the browser walk."
  echo "    Optional: npm i -g playwright && playwright install chromium"
fi

echo
echo "setup done. Next:"
echo "  scripts/dev-local.sh up      # full local stack in ~2s"
echo "  scripts/check.sh             # the CI gate, locally"
echo "  scripts/demo-session.sh      # a ready-to-open journey URL"
