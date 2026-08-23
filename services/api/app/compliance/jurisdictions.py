"""Jurisdiction rules: what a KYC level has to do to satisfy a regulator.

The table is the source of truth, not this file. SEED below is only the initial
content: any row missing from `jurisdiction_rules` is written once, and a row
that already exists is never written over, so an operator can correct a rule
without waiting for a release. That is the golden rule about nothing
configurable living in the image, applied to policy instead of thresholds.

Nothing here binds a tenant that has selected no jurisdictions — see
`effective`.

The figures here are a defensible starting baseline, not legal advice: five
years is the AML record-keeping period FATF Recommendation 11 sets and that its
national transpositions almost universally follow. A compliance officer is
expected to review and adjust the rows for the markets they actually operate
in — `docs/compliance.html` says so out loud."""

FATF = "FATF"

# retention_min_days: the tenant's evidence retention floor.
# required_steps:     every one of these must appear in the level's steps.
# required_doc_classes: the level must accept AT LEAST ONE of these — the
#                     regulator wants a government-issued identity document,
#                     not every document in the list.
SEED: dict[str, dict] = {
    FATF: {
        "jurisdiction": FATF,
        "name": "FATF baseline",
        "required_steps": ["document", "face"],
        "required_doc_classes": [],
        "retention_min_days": 1825,
        "notes": "FATF Recommendation 10 (CDD) and 11 (five-year record keeping). "
                 "Added on top of any jurisdiction a tenant selects.",
    },
    "BD": {
        "jurisdiction": "BD",
        "name": "Bangladesh",
        "required_steps": ["document", "face", "screening"],
        "required_doc_classes": ["bd_nid_smart", "bd_nid_old", "passport"],
        "retention_min_days": 1825,
        "notes": "BFIU AML/CFT guidelines: photo identity from a government source, "
                 "sanctions screening at onboarding, five-year retention.",
    },
    "EU": {
        "jurisdiction": "EU",
        "name": "European Union",
        "required_steps": ["document", "face", "screening"],
        "required_doc_classes": ["passport", "eu_id_card"],
        "retention_min_days": 1825,
        "notes": "AMLD customer due diligence: identity from a reliable independent "
                 "source, sanctions and PEP screening, five-year retention.",
    },
    "GB": {
        "jurisdiction": "GB",
        "name": "United Kingdom",
        "required_steps": ["document", "face", "screening"],
        "required_doc_classes": ["passport", "gb_driving_licence"],
        "retention_min_days": 1825,
        "notes": "Money Laundering Regulations 2017: identity verification, "
                 "sanctions screening, five-year retention after the relationship ends.",
    },
    "SG": {
        "jurisdiction": "SG",
        "name": "Singapore",
        "required_steps": ["document", "face", "screening"],
        "required_doc_classes": ["passport", "sg_nric"],
        "retention_min_days": 1825,
        "notes": "MAS Notice 626: identity verification from independent sources, "
                 "screening against designated persons, five-year retention.",
    },
}


_seeded = False


def _ensure_seeded() -> None:
    """Write any baseline rule the table is missing, once per process.

    Per row rather than "is the table empty", so a jurisdiction added to SEED in
    a later release still lands — while a row an operator has corrected is never
    written over. Lazy rather than at import: a cold start should not pay for
    the database before it has a request to serve."""
    global _seeded
    if _seeded:
        return
    from app.db import store

    for key, rule in SEED.items():
        if store().get("jurisdictionRules", key) is None:
            store().put("jurisdictionRules", key, rule)
    _seeded = True


def effective(selected: list[str]) -> list[str]:
    """-> the jurisdiction keys that apply. Empty selection, empty rules.

    Selecting any jurisdiction always pulls in the FATF baseline on top: once a
    tenant is in the compliance regime, "we only ticked Bangladesh" is not a
    defence for skipping the floor. Selecting none means they are not in the
    regime at all and nothing here binds them — the alternative is that
    shipping this file retroactively invalidates every level and every
    retention setting already in the system."""
    return sorted({FATF, *selected}) if selected else []


def rules_for(selected: list[str]) -> list[dict]:
    """-> the effective rule rows for a tenant, by jurisdiction key."""
    from app.db import store

    _ensure_seeded()
    rows = (store().get("jurisdictionRules", key) for key in effective(selected))
    return [row for row in rows if row]


def unknown(selected: list[str]) -> list[str]:
    """-> the requested jurisdictions with no rule row behind them.

    Checked against the table rather than SEED, so a jurisdiction an operator
    added is selectable the moment the row exists."""
    from app.db import store

    _ensure_seeded()
    return [j for j in selected if store().get("jurisdictionRules", j) is None]


def violations(level: dict, rules: list[dict]) -> list[str]:
    """-> one message per broken rule, each naming the rule it broke.

    Messages rather than codes because this reaches an integrator building a
    level: "add 'screening' to steps — Bangladesh requires it" is actionable,
    "rule_3_violated" is a support ticket."""
    steps = set(level.get("steps") or [])
    documents = set(level.get("documents") or [])
    out = []
    for rule in rules:
        where = f"{rule['name']} ({rule['jurisdiction']})"
        for step in rule["required_steps"]:
            if step not in steps:
                out.append(f"{where} requires the '{step}' step.")
        accepted = rule["required_doc_classes"]
        if accepted and not documents & set(accepted):
            out.append(f"{where} requires at least one of these document types: {', '.join(sorted(accepted))}.")
    return out


def retention_floor(rules: list[dict]) -> int:
    """-> the longest minimum retention any applicable rule demands."""
    return max((rule["retention_min_days"] for rule in rules), default=0)
