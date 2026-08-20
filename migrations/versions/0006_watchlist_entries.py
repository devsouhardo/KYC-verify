"""G5.1 — watchlist_entries: the OFAC/UN/EU consolidated lists, reloaded daily
by /internal/cron/watchlist-refresh. IF NOT EXISTS makes this a no-op on a
fresh DB bootstrapped off 0001_init.sql, which already carries the table."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS watchlist_entries (
          id           TEXT PRIMARY KEY,
          list         TEXT NOT NULL,
          entry_id     TEXT NOT NULL,
          names        TEXT[] NOT NULL DEFAULT '{}',
          dob          TEXT NOT NULL DEFAULT '',
          meta         JSONB NOT NULL DEFAULT '{}',
          load_version TEXT NOT NULL,
          loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS watchlist_entries_by_list ON watchlist_entries (list, loaded_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS watchlist_entries")
