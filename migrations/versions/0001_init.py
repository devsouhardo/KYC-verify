"""Initial schema — executes migrations/0001_init.sql verbatim so the DDL
stays single-source (the file is also what test_sql_store.py applies and what
docs/index.html#sql-schema documents)."""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_TABLES = (
    "jurisdiction_rules, watchlist_entries, risk_labels, outbox, audit, rate_windows, idempotency, usage, files, events, "
    "webhook_configs, tokens, session_events, extracted_fields, sessions, "
    "levels, api_keys, tenants"
)


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "0001_init.sql").read_text())


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {_TABLES} CASCADE")
    op.execute("DROP TYPE IF EXISTS session_status")
