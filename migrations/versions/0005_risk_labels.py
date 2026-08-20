"""G3.6 — risk_labels: one append-only row per reviewer decision, pairing the
risk features the machine saw with the verdict a human reached. IF NOT EXISTS
makes this a no-op on a fresh DB bootstrapped off 0001_init.sql, which already
carries the table."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS risk_labels (
          id           TEXT PRIMARY KEY,
          customer_id  TEXT NOT NULL REFERENCES tenants(id),
          session_id   TEXT NOT NULL,
          live         BOOLEAN NOT NULL DEFAULT TRUE,
          at           TIMESTAMPTZ NOT NULL DEFAULT now(),
          outcome      TEXT NOT NULL,
          auto_outcome TEXT NOT NULL DEFAULT '',
          reasons      TEXT[] NOT NULL DEFAULT '{}',
          note         TEXT NOT NULL DEFAULT '',
          risk_score   DOUBLE PRECISION,
          risk_flags   TEXT[] NOT NULL DEFAULT '{}',
          features     JSONB NOT NULL DEFAULT '{}'
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS risk_labels_by_customer ON risk_labels (customer_id, at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS risk_labels")
