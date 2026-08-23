"""G3.3 — session.risk_features: the velocity and reuse counts frozen at
decision time. IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off
0001_init.sql, which already carries the column."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS risk_features JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS risk_features")
