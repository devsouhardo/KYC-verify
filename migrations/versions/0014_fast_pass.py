"""G6.5 — sessions.fast_pass: what a session anchored on a presented credential
needs to remember.

One column rather than a `mode` flag beside it: the mode *is* whether this
column is set, and two columns saying the same thing is two columns that can
disagree. app/vc/fastpass.py derives the mode from it.

It holds the presented credential's id, its subject, and the id of the session
whose stored face template the fresh selfie is matched against — the biometric
binding, which lives here on the server and never inside the token. That
anchor id is deliberately never returned to the presenting tenant: they learn
whether the face matched, not whose earlier verification it matched against.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS fast_pass JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS fast_pass")
