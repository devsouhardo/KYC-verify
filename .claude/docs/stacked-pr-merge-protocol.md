---
kind: doc
domain: [epic-cycle]
status: adopted
type: learning
links: []
---

# Merging a stack of PRs into dev

A group's issues are blocked-by-ordered, so their PRs form a stack: each branch is cut from
the one below it, and every PR above the bottom targets its parent branch, not `dev`.
Merging that stack has exactly one safe order, and one option that must stay off.

## The rule

**Merge bottom-up, one at a time, and never pass `--delete-branch` while anything is still
stacked on top.** After each merge, retarget the next PR to `dev` and let GitHub recompute
its diff before merging it.

```sh
# for each PR, lowest first:
gh pr merge <n> --squash                 # no --delete-branch
gh pr edit <n+1> --base dev              # next one now sits directly on dev
gh pr merge <n+1> --squash
# ...only once the whole stack is in dev:
git push origin --delete <each branch>
```

## Why — what went wrong on G6 (2026-08-21)

All eight G6 PRs (#199–#206) were merged in one loop with `--delete-branch`. Deleting a base
branch auto-closes every PR targeting it, so the merges raced the deletions:

- **#200, #202, #204, #206** — closed *unmerged* when their base disappeared.
- **#201, #203, #205** — merged, but into the intermediate branch they targeted, not `dev`.

Repair was: restore the deleted base branches, reopen the four closed PRs, retarget all of
them to `dev`, merge one at a time. Every commit landed and `dev` holds all eight in order —
but #201/#203/#205 permanently read "merged into `<branch>`" in their history. Nothing was
lost; the audit trail is just wrong about where the work landed, and that cannot be fixed
after the fact.

## Tell that it went wrong

`gh pr list --state merged --json number,baseRefName` — every entry's `baseRefName` should be
`dev`. Anything else means the stack collapsed mid-merge.

## Timeline
2026-08-21 | G6 merge — stack broke on `--delete-branch`, repaired by hand; rule adopted.
