"""migrations/0001_init.sql must stay in lockstep with the live code: every
status in state.py, every collection the Store touches, and every field of the
session doc built in v1.py create_session_for needs a home in the DDL.
Hermetic — parses the SQL text, no database."""

import re
from pathlib import Path

from app import state

SQL = (Path(__file__).parents[3] / "migrations" / "0001_init.sql").read_text()

# collection -> table (session subcollection events -> session_events, etc.)
COLLECTION_TABLES = {
    "customers": "tenants",
    "apiKeys": "api_keys",
    "levels": "levels",
    "sessions": "sessions",
    "sessions/{id}/events": "session_events",
    "tokens": "tokens",
    "webhookConfig": "webhook_configs",
    "events": "events",
    "files": "files",
    "usage": "usage",
    "idempotency": "idempotency",
    "rateLimits": "rate_windows",
    "audit": "audit",
    "outbox": "outbox",
    "riskLabels": "risk_labels",
    "watchlistEntries": "watchlist_entries",
    "jurisdictionRules": "jurisdiction_rules",
    "levelRevisions": "level_revisions",
    "subjects": "subjects",
    "credentials": "verifiable_credentials",
}

# session doc field -> column (expires_at_epoch becomes TIMESTAMPTZ expires_at;
# extraction.fields is normalized into the extracted_fields table).
SESSION_COLUMNS = {
    "id": "id", "customer_id": "customer_id", "live": "live", "level": "level",
    "reference": "reference", "redirect_url": "redirect_url", "locale": "locale",
    "status": "status", "erased": "erased", "attempts": "attempts",
    "created_at": "created_at", "expires_at_epoch": "expires_at",
}


def _table_body(name: str) -> str:
    m = re.search(rf"CREATE TABLE {name} \((.*?)\n\);", SQL, re.DOTALL)
    assert m, f"no CREATE TABLE {name}"
    return m.group(1)


def test_every_collection_has_a_table():
    for collection, table in COLLECTION_TABLES.items():
        assert re.search(rf"CREATE TABLE {table} \(", SQL), f"{collection} -> {table} missing"


def test_every_simple_collection_is_mapped_and_has_a_table():
    """A collection added to _SIMPLE without DDL works in memory and 500s on
    Postgres — the exact failure mode the whole local/cloud parity rests on."""
    from app.db import _SIMPLE

    for collection, (table, _, _) in _SIMPLE.items():
        assert COLLECTION_TABLES.get(collection) == table, f"{collection} not mapped above"
        assert re.search(rf"CREATE TABLE {table} \(", SQL), f"{collection} -> {table} missing"


def test_status_enum_matches_state_machine():
    enum = re.search(r"CREATE TYPE session_status AS ENUM \((.*?)\);", SQL, re.DOTALL).group(1)
    in_sql = set(re.findall(r"'(\w+)'", enum))
    in_code = state.TERMINAL | set(state.ALLOWED) | {s for tos in state.ALLOWED.values() for s in tos}
    assert in_sql == in_code


def test_create_session_fields_have_columns():
    body = _table_body("sessions")
    for field, column in SESSION_COLUMNS.items():
        assert re.search(rf"^\s+{column}\s", body, re.MULTILINE), f"{field} -> {column} missing"


def test_journey_attached_fields_have_columns():
    """The fields journey.py attaches mid-flow round-trip through
    _SESSION_OPTIONAL; one without a column is silently dropped on Postgres
    while passing every in-memory test."""
    from app.db import _SESSION_OPTIONAL

    body = _table_body("sessions")
    for column in _SESSION_OPTIONAL:
        assert re.search(rf"^\s+{column}\s", body, re.MULTILINE), f"sessions.{column} missing"


def test_extracted_field_values_are_envelope_ready():
    body = _table_body("extracted_fields")
    assert "value" in body and "BYTEA" in body and "key_version" in body


def test_watchlist_table_carries_its_retrieval_index():
    """A column or index added in a versions/ migration but forgotten in
    0001_init.sql leaves a freshly bootstrapped database quietly different from
    a migrated one — and here the difference is a sequential scan per check."""
    body = _table_body("watchlist_entries")
    for column in ("list", "entry_id", "names", "dob", "meta", "tokens", "load_version", "loaded_at"):
        assert re.search(rf"^\s+{column}\s", body, re.MULTILINE), f"watchlist_entries.{column} missing"
    assert "USING GIN (tokens)" in SQL, "the tokens overlap index is not in the DDL"
