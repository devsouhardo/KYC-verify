#!/usr/bin/env bash
# The ci-dev gate, locally. Run before every push — if this passes, CI passes.
set -euo pipefail
cd "$(dirname "$0")/.."
# A venv that predates a dependency being added passes a bare "does .venv exist"
# check and then fails the tests with an ImportError -- which is how every
# dependency-adding PR breaks this gate on an already-warm machine. Compare
# against what was last installed, and let setup.sh (idempotent) do the work.
# CI is unaffected either way: it installs from the requirements on every run.
_want_deps() { sha256sum services/api/requirements.txt services/face/requirements.txt | sha256sum | cut -d' ' -f1; }
if [ ! -d .venv ] || [ "$(cat .venv/.deps-stamp 2>/dev/null)" != "$(_want_deps)" ]; then
  echo "==> dependencies changed since this venv was built — syncing"
  ./scripts/setup.sh
fi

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
