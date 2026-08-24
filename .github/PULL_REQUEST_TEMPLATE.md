Closes #<!-- issue number — required; closing the issue moves the board -->

## Problem

<!-- One or two sentences: what breaks or is missing, from the applicant's or operator's point of view. -->

## Solution

<!-- How this change fixes it. Minimal and clear beats exhaustive. -->

## Verify evidence

<!-- Paste the REAL outputs for every checkbox in your issue's "Verify — task-specific"
     section, plus the tail of `scripts/check.sh` (unit suite + e2e gate).
     A claim without its output doesn't count. -->

## UI proof (if frontend changed)

<!-- Screenshots are the repo convention. GitHub does NOT resolve repo-relative
     paths in a PR body, and e2e/artifacts/ is gitignored, so
     ![shot](e2e/artifacts/gui-1-consent.png) renders as a broken image. Use one of:
       * drag the PNG into the PR body in the browser (GitHub uploads it), or
       * commit the shot past the ignore rule and link the blob:
           git add -f e2e/artifacts/<name>.png
           ![shot](https://github.com/ledgercross-team/veritas-serverless/blob/dev/e2e/artifacts/<name>.png?raw=1)
     Say which command produced the shot so a reviewer can reproduce it. -->

## Boundaries

- [ ] I only touched paths my issue's Boundaries section allows
- [ ] Docs in `docs/` updated where behavior/API changed (or nothing changed)
- [ ] No new dependencies beyond what the issue names
