"""G6.T8 — the subjects table goes, the subject id stays.

`subjects` was designed to be "the person a credential is about, stable across
the sessions and tenants that verify them". It was never that: `issue_for_session`
mints a fresh id per credential, so the table held one row per credential
carrying an id the credential already has, and nothing in the codebase ever
read it.

The decision recorded in docs/credentials.html is to keep it that way rather
than to build the linkage the comment promised. Linking a returning applicant
to an earlier subject would decide whether two tenants can tell they verified
the same person, and the constraint that makes that decision hard — a tenant
must never be able to observe that two of *their own* applicants are one
person — is incompatible with a single stable `sub` in the token. So the
identifier stays per credential, and the table that implied otherwise goes.

`subject_id` itself is untouched: it is the `sub` of every token already
signed, it rides in the `credential.issued` webhook payload, and it is what the
fast-pass anchor and the wallet's passkey label read.

The foreign key goes first — dropping the table under it would fail. IF EXISTS
throughout makes this a no-op on a fresh DB bootstrapped off 0001_init.sql,
which no longer creates the table."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE verifiable_credentials DROP CONSTRAINT IF EXISTS verifiable_credentials_subject_id_fkey")
    # Nothing queries credentials by subject: with one subject per credential
    # the index answers a question that has one row in it, which the primary
    # key already answers.
    op.execute("DROP INDEX IF EXISTS credentials_by_subject")
    op.execute("DROP TABLE IF EXISTS subjects")


def downgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
          id         TEXT PRIMARY KEY,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    # Backfill from the credentials that name them, or the foreign key below
    # would have nothing to point at.
    op.execute("INSERT INTO subjects (id) SELECT DISTINCT subject_id FROM verifiable_credentials ON CONFLICT DO NOTHING")
    op.execute("CREATE INDEX IF NOT EXISTS credentials_by_subject ON verifiable_credentials (subject_id, issued_at DESC)")
    op.execute("""
        ALTER TABLE verifiable_credentials
          ADD CONSTRAINT verifiable_credentials_subject_id_fkey
          FOREIGN KEY (subject_id) REFERENCES subjects(id)
    """)
