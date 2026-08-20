"""G10.8 — sessions.level_snapshot: level config as of session creation, so
editing a level mid-flight cannot change the rules an in-flight session is
decided against. IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped
off 0001_init.sql, which already carries the column."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS level_snapshot JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS level_snapshot")
