"""sessions.signals — device hints collected at /j/consent (G3.1).

IF NOT EXISTS because 0001_init.sql already carries the column for a fresh
database; this revision exists so an already-migrated one gets it too.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS signals JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS signals")
