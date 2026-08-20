"""G10.6 — level_revisions: one append-only row per level config change,
snapshotting the prior config before it is overwritten so the dashboard flow
builder can roll back. IF NOT EXISTS makes this a no-op on a fresh DB
bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS level_revisions (
          id          TEXT PRIMARY KEY,
          customer_id TEXT NOT NULL REFERENCES tenants(id),
          level_id    TEXT NOT NULL REFERENCES levels(id),
          snapshot    JSONB NOT NULL,
          created_by  TEXT NOT NULL DEFAULT '',
          created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS level_revisions_by_level ON level_revisions (level_id, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS level_revisions")
