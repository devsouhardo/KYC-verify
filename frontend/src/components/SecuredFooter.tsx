import { Icon } from "./Icon";
import { journey } from "../lib/journey";
import { showSecuredFooter } from "../lib/theme";

/** "Secured by Veritas" trust line, shown on every applicant-facing screen
    unless the tenant's plan includes white-label (G10.3) — the one footer
    rule every screen that carries it has to apply the same way. */
export function SecuredFooter() {
  if (!showSecuredFooter(journey.bootstrap?.theme)) return null;
  return (
    <p className="journey__secured">
      <Icon name="lock" size={12} />
      Secured by Veritas
    </p>
  );
}
