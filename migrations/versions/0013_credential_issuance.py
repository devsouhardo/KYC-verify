"""G6.3 — what issuance needs beyond the registry itself.

levels.issue_credential is the gate: no level issues a credential until someone
turns it on, because a credential is a durable statement about a person and
starting to mint them is a decision, not a default. levels.credential_claims is
the subset that goes into one, empty meaning the module default — one claim per
field, so a holder can later disclose some and withhold the rest.

sessions.credential_issued holds the vc_id rather than a flag: the question a
result page or a support ticket actually asks is "which credential came out of
this session", and the flag is that value being non-null.

vc_status_list_index hands out the bit each credential owns in the published
status list. A sequence rather than max()+1 because two approvals landing
together would otherwise race for the same bit and one would be rejected by the
unique constraint; gaps are free in a bitstring.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE levels ADD COLUMN IF NOT EXISTS issue_credential BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE levels ADD COLUMN IF NOT EXISTS credential_claims TEXT[] NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS credential_issued TEXT")
    op.execute("CREATE SEQUENCE IF NOT EXISTS vc_status_list_index AS INTEGER MINVALUE 0 START 0")


def downgrade() -> None:
    op.execute("DROP SEQUENCE IF EXISTS vc_status_list_index")
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS credential_issued")
    op.execute("ALTER TABLE levels DROP COLUMN IF EXISTS credential_claims")
    op.execute("ALTER TABLE levels DROP COLUMN IF EXISTS issue_credential")
