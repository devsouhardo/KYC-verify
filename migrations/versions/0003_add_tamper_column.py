"""G2.4 — session.tamper: fused tamper_probability, per-signal scores, and
region boxes. IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off
0001_init.sql, which already carries the column."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS tamper JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS tamper")
