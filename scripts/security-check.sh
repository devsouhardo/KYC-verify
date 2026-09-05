#!/usr/bin/env bash
# CI's `security` job (G12.1), locally or on the box. Same commands, same
# pins, same suppression files — security/README.md is the map. Trivy runs
# from its image so nothing is installed here; the ZAP baseline and the face
# image are the weekly workflow's and are not repeated (minutes).
set -euo pipefail
cd "$(dirname "$0")/.."
TRIVY=aquasec/trivy:0.74.0

echo "==> readiness table"
python3 security/check-controls.py

echo "==> pip-audit (api + face pins)"
[ -x .venv/bin/pip-audit ] || ./.venv/bin/pip -q install pip-audit==2.9.0
args=()
while read -r id; do args+=(--ignore-vuln "$id"); done < <(sed -e 's/#.*//' -e '/^\s*$/d' security/pip-audit.ignore)
./.venv/bin/pip-audit --strict --progress-spinner off "${args[@]}" \
  -r services/api/requirements.txt -r services/face/requirements.txt

echo "==> npm audit (runtime deps, critical)"
for d in frontend e2e sdks/react-native; do
  echo "    $d"; (cd "$d" && npm audit --audit-level=critical --omit=dev >/dev/null)
done

echo "==> trivy fs (lockfiles, requirements, secrets)"
docker run --rm -v "$PWD:/repo" -w /repo "$TRIVY" fs --scanners vuln,secret --severity CRITICAL \
  --ignore-unfixed --exit-code 1 --skip-dirs node_modules,.venv --quiet .

echo "==> trivy image (api)"
# Scanned from a saved tarball, not the docker socket: the trivy container's
# uid has no rights on the box's socket, and a tar needs none.
docker build -q -t veritas-api:scan services/api >/dev/null
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
docker save veritas-api:scan -o "$tmp/api.tar" && chmod 644 "$tmp/api.tar"
docker run --rm -v "$tmp:/scan:ro" -v "$PWD/trivy-secret.yaml:/trivy-secret.yaml:ro" -w / "$TRIVY" \
  image --input /scan/api.tar --severity CRITICAL --ignore-unfixed --exit-code 1 --quiet --secret-config /trivy-secret.yaml

echo "security check: PASS"
