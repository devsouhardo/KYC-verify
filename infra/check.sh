#!/usr/bin/env bash
# The infra gate. Terraform is applied straight to the live project by
# cloudbuild.yaml's `terraform` step, so until this existed a malformed
# resource or a dropped `cors` block reached production and was caught (if at
# all) by e2e/storage-signed.sh *after* the deploy. This catches it before.
#
#   ./infra/check.sh          # fmt + validate + policy scan (scan needs trivy)
#   ./infra/check.sh --fix    # rewrite formatting instead of failing on it
#
# No credentials and no state: `init -backend=false` is offline, so this runs
# on any laptop, on the box, and in CI.
set -euo pipefail
cd "$(dirname "$0")/terraform"

command -v terraform >/dev/null || { echo "terraform not on PATH (hashicorp/terraform:1.9 is what CI uses)"; exit 1; }

if [ "${1:-}" = --fix ]; then
  terraform fmt -recursive
else
  echo "==> terraform fmt"
  terraform fmt -check -recursive || {
    echo "FAIL: formatting drift — run ./infra/check.sh --fix"; exit 1; }
fi

echo "==> terraform init (offline, no backend)"
terraform init -backend=false -input=false -no-color >/dev/null

echo "==> terraform validate"
terraform validate -no-color

echo "==> alert runbooks"
python3 ../check-runbooks.py

# Policy scan. tfsec's checks live in Trivy now (tfsec stopped getting them in
# 2025), so this is the maintained successor with the same check IDs.
if command -v trivy >/dev/null; then
  echo "==> trivy config"
  # Exit non-zero only on HIGH/CRITICAL: a GCP module trips a dozen LOW notes
  # about labels, and a gate that always fails is a gate everyone learns to skip.
  # --ignorefile: trivy only auto-loads the plain `.trivyignore`, which has no
  # expiry field. The exception lives in .trivyignore.yaml so its expired_at is
  # enforced — without the flag the file is silently ignored and the ignore
  # stops applying. Same command as cloudbuild.yaml's `policy` step.
  trivy config . --severity HIGH,CRITICAL --exit-code 1 --ignorefile .trivyignore.yaml
elif [ -n "${REQUIRE_TRIVY:-}" ]; then
  # CI and the box both have it. A silent skip there would turn the policy gate
  # into decoration exactly when it matters.
  echo "FAIL: trivy required here but not installed"; exit 1
else
  echo "trivy not installed — policy scan skipped (mise use -g trivy@latest)"
  # Two of three legs ran, so this is not a pass and must not read like one:
  # scripts/check.sh points agents at this un-gated invocation, and a laptop
  # without trivy was printing a bare PASS for a gate that never scanned.
  skipped=" — INCOMPLETE, policy scan SKIPPED (not the full gate)"
fi

echo "infra check: PASS${skipped:-}"
