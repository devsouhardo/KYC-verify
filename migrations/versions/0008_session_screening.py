"""G5.3 — sessions.screening: the watchlist screening outcome, filed whenever
screening ran rather than only on a hit, because the audit export has to show a
regulator that we looked. IF NOT EXISTS makes this a no-op on a fresh DB
bootstrapped off 0001_init.sql, which already carries the column."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS screening JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS screening")
