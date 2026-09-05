/** A calm sweeping rule (not a spinner) + a live status label. Reduced-motion
    shows a static bar; the label always carries the state. */
import { useT } from "../lib/i18n";

export function ProcessingIndicator({ label }: { label?: string }) {
  const t = useT();
  label ??= t("selfie.checking");
  return (
    <div className="processing">
      <div className="processing__track" aria-hidden="true">
        <div className="processing__sweep" />
      </div>
      <p className="processing__label t-body" role="status" aria-live="polite">
        {label}
      </p>
    </div>
  );
}
