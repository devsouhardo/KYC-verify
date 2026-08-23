"""G5.4 — jurisdiction_rules, plus tenants.compliance_jurisdictions selecting
which of them a tenant is held to. Seeded at startup from
app/compliance/jurisdictions.py only while the table is empty, so an operator
correcting a rule is never overwritten by a deploy. IF NOT EXISTS makes this a
no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS jurisdiction_rules (
          jurisdiction         TEXT PRIMARY KEY,
          name                 TEXT NOT NULL DEFAULT '',
          required_steps       TEXT[] NOT NULL DEFAULT '{}',
          required_doc_classes TEXT[] NOT NULL DEFAULT '{}',
          retention_min_days   INT NOT NULL DEFAULT 0,
          notes                TEXT NOT NULL DEFAULT ''
        )
    """)
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS compliance_jurisdictions TEXT[] NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS compliance_jurisdictions")
    op.execute("DROP TABLE IF EXISTS jurisdiction_rules")
