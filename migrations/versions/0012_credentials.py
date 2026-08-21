"""G6.1 — subjects + verifiable_credentials: the issuer-side registry behind
the W3C VC layer (source doc p12-13).

A subject is the person a credential is about, stable across the sessions and
tenants that verify them — a credential is issued *to a subject*, so a holder
presenting one later is recognisable without us re-reading their documents.

trust_level says what evidence stands behind the credential and is the only
number a relying party has to read:

  1  doc-only            a document was verified; no live human was proven
  2  doc + liveness      the same, plus a liveness pass by a present person
  3  doc + liveness + biometric binding — a face template is on file for this
     subject, so a fresh selfie can be matched against it later

The levels are a ladder (3 implies 2 implies 1); the semantics live with the
derivation in services/api/app/vc/__init__.py and in docs/credentials.html.

revoked is the fast local answer and status_list_index is the public one: a
verifier that never talks to us reads the bit at that index out of the
published Bitstring Status List instead (G6.4). Both exist because they answer
to different callers, and the index is unique per issuer for exactly that
reason — two credentials sharing a bit means revoking one revokes both.

Erasure: claims and payload_jwt are the only columns carrying the holder's own
data, so clearing the two leaves a shell — ids, trust level, status list index
— that still answers "is this credential revoked" after the personal data is
gone. Nothing here is wired into erase_session yet; that is G6.4's revoke path.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql,
which already carries both tables."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
          id         TEXT PRIMARY KEY,
          created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS verifiable_credentials (
          vc_id             TEXT PRIMARY KEY,
          subject_id        TEXT NOT NULL REFERENCES subjects(id),
          customer_id       TEXT NOT NULL REFERENCES tenants(id),
          session_id        TEXT,
          live              BOOLEAN NOT NULL DEFAULT TRUE,
          issuer_did        TEXT NOT NULL,
          payload_jwt       TEXT NOT NULL DEFAULT '',
          claims            JSONB NOT NULL DEFAULT '{}',
          trust_level       SMALLINT NOT NULL CHECK (trust_level BETWEEN 1 AND 3),
          issued_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
          expires_at        TIMESTAMPTZ NOT NULL,
          revoked           BOOLEAN NOT NULL DEFAULT FALSE,
          revoked_at        TIMESTAMPTZ,
          status_list_index INTEGER NOT NULL UNIQUE
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS credentials_by_customer ON verifiable_credentials (customer_id, live, issued_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS credentials_by_subject ON verifiable_credentials (subject_id, issued_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS credentials_by_session ON verifiable_credentials (session_id) WHERE session_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS verifiable_credentials")
    op.execute("DROP TABLE IF EXISTS subjects")
