# Work log

Append-only journal of finished work bulks, so anyone (human or agent) can catch up fast.
Newest at the BOTTOM. Append an entry whenever a bulk of work wraps (ideally right before
the commit that ships it). Keep entries SHORT: header line + What + Refs, nothing else.

**Entry grammar** (strict, one header line per entry):
```
## YYYY-MM-DD · Short title · #tag1 #tag2
What: 1-2 lines, outcome first.
Refs: [doc](path) (new|updated), repo PR/commit links.
```

**Tags** (reuse before inventing): add your own as loops emerge, e.g.
#analysis #product #content #infra #skill #research #ops #revenue #growth

**Retrieval recipes** (macOS; entry headers always start `## 20`):
```bash
# index of all entries (one line each)
grep '^## 20' LOG.md
# last 5 entries, full
tail -r LOG.md | awk '{print} /^## 20/{c++; if(c==5) exit}' | tail -r
# all entries about a topic
awk '/^## 20/{p=/#product/} p' LOG.md
# entries from a month
awk '/^## 20/{p=/^## 2026-06/} p' LOG.md
```

---

## 2026-08-21 · epic-cycle loop created · #ops
What: Stood up the loop that drives project-board epics end to end (read issue → PR into dev →
merge in order → close), with the G6 retro filed as its first two docs: the stacked-PR merge
rule and the three manual gates still open before `dev → main`. First run opened on G7 (#102).
Refs: .claude/domains/epic-cycle/README.md (new), .claude/docs/stacked-pr-merge-protocol.md (new),
.claude/docs/dev-to-main-manual-gates.md (new), .claude/ARCHITECTURE.md (new), CLAUDE.md (updated).

## 2026-08-21 · G7 billing: plans, metering and gates land on dev · #ops #revenue
What: Three of G7's four children merged into `dev` in order — tenants now carry a plan and a Stripe
customer, a nightly cron reports metered usage, and plan defaults drive the volume cap and feature
flags. G7.4's billing page is mocked and waiting on a pick.
Refs: PRs #208, #209, #210; issues #61, #62, #63 closed; mocks pp.tuiber.com/9eq915st8bln;
.claude/docs/dev-to-main-manual-gates.md (updated, gate 4).

## 2026-08-21 · G7 closed: billing end to end on dev · #ops #revenue
What: All four G7 children merged into `dev` in blocked-by order, epic #102 closed. Tenants carry a
plan and a Stripe customer, a nightly cron meters usage against separate prices, the plan sets the
cap and feature flags, and the dashboard shows it with one link out to Stripe. Two hand steps stand
before `main`: Stripe secret versions, and putting live tenants on the right plan before the 500
starter cap binds them.
Refs: PR #212; issues #64 and #102 closed; mocks + shipped screenshots pp.tuiber.com/9eq915st8bln;
.claude/docs/dev-to-main-manual-gates.md.

## 2026-08-21 · The deploy gate stops poisoning itself, twice · #ops #revenue
What: #149 verified closed on the container path — four e2e gate runs on one accumulating compose
stack all PASS, and a fresh sandbox journey on 46 sessions sharing 25 stub ID numbers still scores
0.0. Verifying it turned up the same failure one counter along: sandbox sessions counted toward the
monthly cap and the Stripe metered totals, so the gate spent eight of a tenant's 500 per deploy and
their test traffic reached the invoice. Fixed live-only; a fast pass counted twice is filed, not
guessed at.
Refs: PR #216; issue #149 closed, #215 filed; .claude/docs/dev-to-main-manual-gates.md (updated,
gates 1 and 4).

## 2026-08-21 · A fast pass bills once · #ops #revenue
What: The two metered session counters were overlapping — every fast pass bumped
`sessions_created` *and* `fast_pass_sessions`, while the nightly job maps each to its own Stripe
price, so a fast pass would have invoiced as a full verification plus a fast pass. Made them
disjoint at the single place they are written: a session bumps one or the other. The cap now reads
their sum, which is what the dashboard's usage bar already showed, so the "left" figure and the
number that actually 429s finally agree. Nothing was billed — `stripe_api_key` is unset everywhere
— so this lands before the first live subscription rather than after a wrong invoice. The spec had
it right all along (`docs/credentials.html`: metered "rather than folded into the general count");
the code had drifted from it.
Refs: issue #215; stacked on PR #216; .claude/docs/dev-to-main-manual-gates.md (gate 4 query now
sums both counters).

## 2026-08-22 · Custom domains for the hosted journey · #g10 #infra
What: G10.4. Approach decided on the issue first (GCLB + Certificate Manager over Firebase
Hosting multi-site — the latter caps a project's site count and isn't Terraform-automatable per
domain). `tenants.custom_domain` is a real migrated column this time, not a bare doc key like
G10.3's `theme.*` fields turned out to be (found in passing, not fixed — `SQLStore.put` silently
drops unmapped keys). `create_session_for` resolves the session URL from it, falling back to the
shared default. The Terraform stack (`infra/terraform/hosting.tf`) is entirely gated on
`var.tenant_domains`, empty by default: nothing provisioned or billed until the first tenant needs
one. No `terraform` binary in this environment, so the Terraform is hand-reviewed against provider
docs, not `validate`d; the live staging cert/curl check needs an actual apply with a real tenant
domain, left for whoever runs it.
Refs: issue #81; PR #221.

## 2026-08-22 · G11.2 wave 1: 20 countries of document coverage · #ml #product
What: Country coverage now ships behind a per-entry `enabled` flag; twenty target markets covered by fifteen national IDs plus one generic ICAO passport entry with a country allowlist, in four stacked PRs of ~5. Adding a country is one registry JSON plus fixtures — the classifier, Gemini prompt, manifest validator and fixture generator all read the registry. Eval bar defined at 95%/95% and enforced by `run_classify_eval.py --min-accuracy`; measured 100%/100% over 368 fixtures. Three latent fixture-generator bugs found on the way: glare placed off-card, glare too weak to saturate, and the reverse-side QR block thinned off the serial so some backs read as fronts.
Refs: [#86](https://github.com/ledgercross-team/veritas-serverless/issues/86), PRs [#224](https://github.com/ledgercross-team/veritas-serverless/pull/224) [#225](https://github.com/ledgercross-team/veritas-serverless/pull/225) [#226](https://github.com/ledgercross-team/veritas-serverless/pull/226) [#227](https://github.com/ledgercross-team/veritas-serverless/pull/227), docs/index.html (updated), docs/api.html (updated).
