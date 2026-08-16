import type { ReactNode } from "react";
import { Logo } from "./Logo";
import { ProgressSpine, type JourneyStep } from "./ProgressSpine";

interface JourneyShellProps {
  steps?: JourneyStep[];
  current?: number;
  onBack?: () => void;
  /** Sticky footer content, usually the primary CTA. */
  footer?: ReactNode;
  children: ReactNode;
}

/** Mobile-first single-column journey frame: top bar + optional spine + sticky footer. */
export function JourneyShell({ steps, current = 0, onBack, footer, children }: JourneyShellProps) {
  return (
    <div className="journey">
      <header className="journey__bar">
        {onBack ? (
          <button className="journey__back" onClick={onBack} aria-label="Go back">
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <path
                d="M12.5 4L7 10l5.5 6"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        ) : (
          <span className="journey__back-spacer" aria-hidden="true" />
        )}
        <Logo compact />
        {/* ponytail: language switch parked until real per-locale catalogs exist —
            a live control that translates nothing is worse than none. Spacer keeps
            the logo centred. Re-add a button wired to /language when i18n lands. */}
        <span className="journey__back-spacer" aria-hidden="true" />
      </header>

      {steps && steps.length > 0 ? (
        <div className="journey__spine">
          <ProgressSpine steps={steps} current={current} />
        </div>
      ) : null}

      <main className="journey__main">{children}</main>

      <footer className="journey__footer">
        {footer}
        <p className="journey__secured">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true" focusable="false">
            <rect x="5" y="11" width="14" height="9" rx="2" fill="currentColor" />
            <path d="M8 11V8a4 4 0 0 1 8 0v3" stroke="currentColor" strokeWidth="2" fill="none" />
          </svg>
          Secured by Veritas
        </p>
      </footer>
    </div>
  );
}
