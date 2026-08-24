# AGENTS.md

Rules for any agent working in this repo. They are not negotiable, and they
apply to Codex, ChatGPT, and every other model as much as to Claude.

Repo detail — layout, branch rules, the local stack, the verify loop — lives in
[CLAUDE.md](CLAUDE.md). Read it before you touch anything. This file is only
about who is allowed to do what.

## Claude orchestrates

**Claude Code starts every task and stays the orchestrator.** Not a
co-pilot, not one voice among several — it holds the plan, the branch, and the
decision about what is done.

Delegating to Codex or ChatGPT is fine and often right: hand out a scoped
piece, take the diff back, integrate it yourself. What is not fine is letting a
delegate drive — pick the approach, own the branch, decide the work is
finished, or push.

## Codex and ChatGPT do not verify

They may write code. They may not sign off on it, their own or anyone's. A
model reviewing its own output grades the story it told itself, and a model
reviewing another's has no way to run the thing.

The same applies to tests: a delegate's tests are input to review, never
evidence. Read them; do not trust them.

## Opus verifies, before `dev` or `main`

**No delegated work reaches `dev` or `main` until Opus has verified it.** Not
read it — verified it:

- the full diff, line by line, not the summary that came with it;
- the legs of [`.claude/skills/verify/SKILL.md`](.claude/skills/verify/SKILL.md)
  that the diff touches, actually run, with their output;
- the tests, judged as tests — see below.

If it was not run, it is not verified. "Looks correct" is not a verification.

## Tests must be able to fail

Reject any test that cannot. The usual shapes:

- asserts a function was called rather than what it did;
- mocks the thing under test, so it exercises the mock;
- asserts whatever the code currently returns, so it can never disagree with it;
- a "regression test" for a feature that was deleted;
- a smoke test that duplicates one that already exists.

Every test must name a real failure it would catch. A gate that cannot go red
is worse than no gate, because it is believed.

## Attribution

Do not add model or vendor attribution anywhere — commits, PRs, issues, code,
comments, docs. No `Co-Authored-By`, no "generated with".
