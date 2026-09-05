# Security scanning (G12.1)

Three scanners, two cadences. Every PR and `dev` push runs the `security` job
in `.github/workflows/ci.yml`; `.github/workflows/security-weekly.yml` runs
the slow, stateful pieces on Monday mornings (and on demand).

| Scanner | What | Where | Fails on |
|---|---|---|---|
| pip-audit | `services/api`, `services/face` pins against the PyPA advisory DB | CI, every PR | any known vulnerability (the advisory DB carries no reliable severity, so "critical only" is not expressible here — suppress with a reason instead) |
| npm audit | `frontend`, `e2e`, `sdks/react-native` lockfiles, runtime deps only | CI, every PR | critical |
| trivy fs | every lockfile and pinned requirements file in the tree, plus secrets (`services/api/requirements.txt` uses ranges, which trivy skips — pip-audit resolves and audits it) | CI, every PR | CRITICAL with a fix available |
| trivy image | `services/api` image, built in the job | CI, every PR | CRITICAL with a fix available |
| trivy image | `services/face` image (insightface build + baked models, minutes) | weekly | CRITICAL with a fix available |
| ZAP baseline | passive scan of a booted quick-mode API (`VERITAS_LOCAL=1`, seeded) | weekly | High-risk alerts — and files/updates a `security` issue with the report |
| trivy config | Terraform policy | `infra/check.sh`, the `infra` CI job | HIGH, CRITICAL — see `.trivyignore.yaml` |

`check-controls.py` (same job) keeps `docs/soc2-readiness.html` honest: every
control row has a status and an owner, or CI fails naming the row.

## Triage

A real finding gets an issue in the group it belongs to (`services/api` →
G12 backend lane, a frontend dep → frontend lane) with the scanner output
pasted, and the fix lands as a normal PR. The weekly ZAP run files its own
issue (`security` label, one open at a time — it updates the existing one).

## Suppressions

Every suppression lives in this directory with a reason and an expiry, so an
ignore cannot outlive the thing it excused:

- `pip-audit.ignore` — one advisory id per line (`GHSA-…` or `PYSEC-…`), a
  `#` comment naming why and until when. Read by the CI job.
- `.trivyignore.yaml` (repo root) — trivy's own format, `expired_at` required.
- `trivy-secret.yaml` (repo root) — trivy secret-scanner allow-rules, each
  with a `description` naming why the match is not a secret and a `path`
  regex narrow enough to cover only that file.
- `zap-rules.tsv` — ZAP baseline rule overrides (`<id>\tIGNORE\t<reason>`).

An empty file is the expected state. A suppression without a reason, or one
past its date, is a finding.
