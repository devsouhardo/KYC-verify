#!/usr/bin/env bash
# The ci-dev gate, locally. Run before every push — if this passes, CI passes.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || ./scripts/setup.sh

echo "==> api tests"
(cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q)
echo "==> face tests"
# Guard, not decoration: the vision tests skip themselves when cv2 is absent, so
# a venv missing these reports a cheerful pass over a small non-vision subset.
(cd services/face && ../../.venv/bin/python -c "import cv2, numpy, PIL" 2>/dev/null \
  || { echo "face vision deps missing — run ./scripts/setup.sh"; exit 1; })
(cd services/face && ../../.venv/bin/python -m pytest tests/ -q)
echo "==> frontend typecheck"
(cd frontend && npx tsc --noEmit)
echo "check: PASS"
