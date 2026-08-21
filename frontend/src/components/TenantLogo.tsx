import { journey } from "../lib/journey";
import { Logo } from "./Logo";

/** The journey's brand mark: the tenant's own logo when their plan carries
    white-label and they've uploaded one (G10.3), else the Veritas mark —
    which already reads var(--primary)/var(--forest), so a tenant who set
    colors but no logo still sees their palette. Journey-only: the ops
    dashboard and marketing pages keep the plain Logo, never a tenant's. */
export function TenantLogo({ compact = false }: { compact?: boolean }) {
  const logoUrl = journey.bootstrap?.theme?.logo_url;
  if (!logoUrl) return <Logo compact={compact} />;
  return (
    <span className="logo" aria-label="">
      <img className="logo__tenant" src={logoUrl} alt="" />
    </span>
  );
}
