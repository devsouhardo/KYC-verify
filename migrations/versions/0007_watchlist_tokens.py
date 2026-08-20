"""G5.2 — watchlist_entries.tokens: the literal name tokens plus their phonetic
keys in one GIN-indexed array, so candidate retrieval survives transliteration
(Arabic "mhmd" and passport "Muhammad" share no literal token). IF NOT EXISTS
makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE watchlist_entries ADD COLUMN IF NOT EXISTS tokens TEXT[] NOT NULL DEFAULT '{}'")
    op.execute("CREATE INDEX IF NOT EXISTS watchlist_entries_tokens ON watchlist_entries USING GIN (tokens)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS watchlist_entries_tokens")
    op.execute("ALTER TABLE watchlist_entries DROP COLUMN IF EXISTS tokens")
