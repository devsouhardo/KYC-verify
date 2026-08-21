"""G6.6 — verifiable_credentials.holder: how the person a credential is about
gets it back.

One column rather than a wallets table, because the relationship is one to one
and always will be: a credential has at most one holder, and that holder is the
subject it was issued to. A join table would be a second place for the same
fact to live.

It holds the WebAuthn credential id and DER public key their passkey was bound
with, the signature counter that closes the assertion replay window, and the
sha256 of the emailed fallback link — hashed, like an API key, because a
database copy must not be enough to open somebody's wallet.

Erasure clears it along with the claims: a binding that ties a device to a
person outlives its purpose once the person's data is gone.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE verifiable_credentials ADD COLUMN IF NOT EXISTS holder JSONB NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE verifiable_credentials DROP COLUMN IF EXISTS holder")
