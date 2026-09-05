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

# The face tests importorskip cv2/numpy/Pillow; without them the vision suite
# (tamper, doc-quality, rectify) silently skips itself and only ~15 tests run.
# Versions come from the face requirements so they can't drift; the model
# runtimes (insightface, onnxruntime) stay in the face image — no test imports them.
echo "==> face vision test deps"
./.venv/bin/pip -q install -r <(grep -E '^(numpy|opencv-python-headless|Pillow)' services/face/requirements.txt)

# Record what these deps were installed from. scripts/check.sh compares against
# this so a venv that predates a new dependency gets refreshed instead of
# failing the gate with an ImportError.
sha256sum services/api/requirements.txt services/face/requirements.txt | sha256sum | cut -d' ' -f1 > .venv/.deps-stamp

# The API-contract leg named schemathesis and nothing installed it, so
# e2e/api-contract.sh exited 1 on every machine — a gate that exists only in a
# doc. Test-only, so it lives in e2e/requirements.txt, not the API image's.
echo "==> e2e test deps (schemathesis)"
./.venv/bin/pip -q install -r e2e/requirements.txt

echo "==> frontend deps"
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)

if command -v playwright >/dev/null; then
  echo "==> playwright CLI found (e2e gui-walk enabled)"
else
  echo "==> playwright CLI not found — e2e/run.sh reports the browser walk as SKIPPED."
  echo "    Optional: npm i -g playwright && playwright install chromium"
fi

echo
echo "setup done. Next:"
echo "  scripts/dev-local.sh up      # full local stack in ~2s"
echo "  scripts/check.sh             # the CI gate, locally"
echo "  scripts/demo-session.sh      # a ready-to-open journey URL"
