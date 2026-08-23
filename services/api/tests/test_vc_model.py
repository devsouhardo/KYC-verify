"""G6.1 — the credential registry's shape, from three angles that drift apart
independently: the DDL a fresh database is bootstrapped from, the migration an
existing one is upgraded through, and the doc<->row mapping the Store reads
them with. Hermetic — parses the SQL text, no database."""

import re
from pathlib import Path

import pytest

from app import vc
from app.db import _SIMPLE, _credential_doc, _credential_row

ROOT = Path(__file__).parents[3]
INIT = (ROOT / "migrations" / "0001_init.sql").read_text()
VERSIONS = sorted((ROOT / "migrations" / "versions").glob("[0-9]*.py"))
MIGRATION = (ROOT / "migrations" / "versions" / "0012_credentials.py").read_text()
DOCS = (ROOT / "docs" / "credentials.html").read_text()

# The agreed schema (issue G6.1, source doc p12-13) plus the tenancy columns
# every table in this repo carries. Written out rather than derived so that
# changing a column has to be a deliberate edit here too.
CREDENTIAL_COLUMNS = {
    "vc_id", "subject_id", "customer_id", "session_id", "live", "issuer_did",
    "payload_jwt", "claims", "trust_level", "issued_at", "expires_at",
    "revoked", "revoked_at", "status_list_index",
    "holder",  # G6.6
}


def _columns(sql: str, table: str) -> set[str]:
    """Column names out of a CREATE TABLE body: the first word of every line
    that isn't a table-level constraint."""
    # The migration's heredoc closes on `        )` and the DDL file on `);`,
    # so the terminator is the first line that is only a closing paren.
    body = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table} \((.*?)\n *\)", sql, re.DOTALL)
    assert body, f"no CREATE TABLE {table}"
    names = set()
    for line in body.group(1).splitlines():
        word = line.strip().split(" ")[0]
        if word and not word.startswith("--") and word.upper() not in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
            names.add(word)
    return names


@pytest.mark.parametrize("table,expected", [
    ("verifiable_credentials", CREDENTIAL_COLUMNS),
])
def test_init_sql_matches_the_agreed_schema(table, expected):
    assert _columns(INIT, table) == expected


def _migrated_columns(table: str) -> set[str]:
    """The columns an *upgraded* database ends up with: the CREATE TABLE in
    whichever migration introduces the table, plus every later ALTER, applied
    in revision order."""
    columns: set[str] = set()
    for path in VERSIONS:
        text = path.read_text()
        if re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table} \(", text):
            columns |= _columns(text, table)
        for name in re.findall(rf"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS (\w+)", text):
            columns.add(name)
        for name in re.findall(rf"ALTER TABLE {table} DROP COLUMN IF EXISTS (\w+)", text):
            columns.discard(name)
    return columns


@pytest.mark.parametrize("table", ["verifiable_credentials", "sessions", "levels"])
def test_a_migrated_database_matches_a_freshly_bootstrapped_one(table):
    """A fresh database is bootstrapped off 0001_init.sql and an existing one
    is upgraded through versions/ — a column in one and not the other makes the
    two quietly different databases running the same code, and every symptom of
    that shows up somewhere far away."""
    missing = _migrated_columns(table) - _columns(INIT, table)
    assert not missing, f"{table}: migrations add columns 0001_init.sql does not carry: {sorted(missing)}"


def test_trust_level_is_constrained_to_the_ladder():
    for sql in (INIT, MIGRATION):
        assert "trust_level       SMALLINT NOT NULL CHECK (trust_level BETWEEN 1 AND 3)" in sql


def test_status_list_index_is_unique():
    """Two credentials sharing a bit in the published status list means
    revoking either one revokes both."""
    for sql in (INIT, MIGRATION):
        assert re.search(r"status_list_index INTEGER NOT NULL UNIQUE", sql)


def test_collections_are_registered_for_the_sql_store():
    assert _SIMPLE["credentials"][0] == "verifiable_credentials"
    # And there is no subjects collection: a subject id is minted per
    # credential and links to nothing, so a table of them would hold one row
    # per credential carrying an id the credential already has (G6.T8).
    assert "subjects" not in _SIMPLE
    assert "CREATE TABLE subjects" not in INIT


def test_credential_round_trips_through_the_mapping():
    doc = {
        "vc_id": "vc_abc", "subject_id": "sub_1", "customer_id": "cus_local",
        "session_id": "vs_1", "live": False, "issuer_did": "did:web:example.com",
        "payload_jwt": "ey.ey.sig", "claims": {"full_name": "A B"}, "trust_level": vc.DOC_LIVENESS,
        "issued_at": "2026-08-21T10:00:00.000001Z", "expires_at": "2028-08-21T10:00:00.000001Z",
        "revoked": False, "status_list_index": 7,
    }
    row = _credential_row("vc_abc", doc)
    assert row["revoked_at"] is None
    assert set(row) == CREDENTIAL_COLUMNS
    # An empty holder is absent from the doc rather than present and empty —
    # the same rule revoked_at follows.
    assert _credential_doc(row) == doc

    rich = {**doc, "revoked": True, "revoked_at": "2026-09-01T00:00:00.000000Z",
            "holder": {"credential_id": "abc", "public_key": "k", "sign_count": 3}}
    assert _credential_doc(_credential_row("vc_abc", rich)) == rich


def test_the_per_credential_subject_decision_is_written_down():
    """G6.T8 was a product decision, not a defect: linkage decides whether two
    tenants can tell they verified the same person. A decision nobody can find
    gets remade by whoever touches the issuance hook next."""
    assert "A subject is minted per credential" in DOCS
    # Both halves: the choice, and the two things it costs.
    assert "per-person revocation" in DOCS


def test_trust_level_reads_the_evidence_not_the_intent():
    assert vc.trust_level({}) == vc.DOC_ONLY
    # A level that asked for a face step but decided without one is still 1.
    assert vc.trust_level({"face": {"match": 0.7, "liveness": 0.0}}) == vc.DOC_ONLY
    assert vc.trust_level({"face": {"match": 0.7, "liveness": 0.95}}) == vc.DOC_LIVENESS
    # The stored template — not the liveness score — is what makes a later
    # match possible, so it is what separates 3 from 2.
    assert vc.trust_level({"face": {"liveness": 0.95}, "face_embed": [0.1, 0.2]}) == vc.BIOMETRIC_BOUND


def test_the_unreachable_status_list_policy_is_written_down():
    """G6.T3. Our own verify path computes the bitstring in-process, so an
    unreachable published list is invisible from inside and can only be
    answered in the doc. A policy that quietly disappears leaves every outside
    verifier to pick fail-open or fail-closed on their own."""
    assert "When the list is unreachable" in DOCS
    # The stance, its bound, and what the bound costs — all three, because a
    # policy without a number is not one an integrator can implement.
    assert "twenty-four hours" in DOCS
    assert "retryable" in DOCS


def test_trust_level_semantics_are_documented():
    """The one number a relying party reads has to be written down where they
    can find it — the migration docstring and the credentials doc page."""
    for text in (MIGRATION, DOCS):
        assert "doc-only" in text
        assert "biometric binding" in text
    assert set(vc.TRUST_LEVELS) == {vc.DOC_ONLY, vc.DOC_LIVENESS, vc.BIOMETRIC_BOUND}
