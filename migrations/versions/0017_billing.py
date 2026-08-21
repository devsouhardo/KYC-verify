"""G7.1 — tenants.plan and tenants.stripe_customer_id.

The plan is a column rather than a row in a plans table: three values that a
DDL check can hold, read on nearly every session create, and joined to nothing.
The table earns its place the day a plan carries per-tenant negotiated terms.

stripe_customer_id is nullable and unique — nullable because a tenant that
never reaches a billing action never gets a Stripe record, unique because two
tenants pointing at one Stripe customer bills one of them for the other's
usage, and that is the kind of mistake nobody notices from the inside.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan TEXT NOT NULL DEFAULT 'starter'")
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_customer_id TEXT")
    # Named so the drop below can find it, and added separately from the column
    # so a re-run of a partially applied migration does not trip over it.
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE tenants ADD CONSTRAINT tenants_plan_check
                CHECK (plan IN ('starter','growth','enterprise'));
        EXCEPTION WHEN duplicate_object THEN NULL; END $$
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS tenants_stripe_customer_id_key ON tenants (stripe_customer_id)")


def downgrade() -> None:
    # The check and the unique index belong to the columns, so dropping the
    # columns takes them. Dropping the index on its own would fail anyway on a
    # database bootstrapped off 0001_init.sql, where it backs a UNIQUE
    # constraint rather than standing alone.
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS stripe_customer_id")
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS plan")
