#!/usr/bin/env bash
# The ci-dev gate, locally. Run before every push — if this passes, CI passes.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || ./scripts/setup.sh

echo "==> api tests"
(cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q)
echo "==> face tests"
(cd services/face && ../../.venv/bin/python -m pytest tests/ -q)
echo "==> frontend typecheck"
(cd frontend && npx tsc --noEmit)
echo "check: PASS"
