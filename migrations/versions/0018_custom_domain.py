"""G10.4 — tenants.custom_domain.

The hosted-journey session URL a tenant hands their applicants: NULL means the
shared default (VERIFY_BASE_URL); set, it's a hostname provisioned in
infra/terraform/hosting.tf (Certificate Manager cert-map entry) that the
tenant CNAMEs at. UNIQUE because two tenants pointing the same hostname would
hand one tenant's applicants the other's session links.

IF NOT EXISTS makes this a no-op on a fresh DB bootstrapped off 0001_init.sql."""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS custom_domain TEXT")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS tenants_custom_domain_key ON tenants (custom_domain)")


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS custom_domain")
