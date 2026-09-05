"""G10.3 fix — tenants.theme.

The white-label theme (primary_color, accent_color, logo_ext) was written onto
the customer doc by PATCH /d/settings and the logo upload, but the doc↔row
mapping in app/db.py had no column for it, so SQLStore dropped it on every
write: the PATCH echoed the colours back and the next read had none. A JSONB
blob mirrors the freeform `metadata` column — the theme is a small open dict
the dashboard owns, not something any query filters on.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS theme JSONB NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS theme")
