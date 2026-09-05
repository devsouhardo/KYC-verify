import type { ReactNode } from "react";
import { chooseLocale, LOCALE_NAMES, locale, useT, type Locale } from "../lib/i18n";
import { ProgressSpine, type JourneyStep } from "./ProgressSpine";
import { SecuredFooter } from "./SecuredFooter";
import { TenantLogo } from "./TenantLogo";

/** The three-dot spine every capture screen shows, in the active locale. */
export function useJourneySteps(): JourneyStep[] {
  const t = useT();
  return [
    { id: "document", label: t("steps.document") },
    { id: "selfie", label: t("steps.selfie") },
    { id: "result", label: t("steps.result") },
  ];
}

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
  const t = useT();
  return (
    <div className="journey">
      <header className="journey__bar">
        {onBack ? (
          <button className="journey__back" onClick={onBack} aria-label={t("common.goBack")}>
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
        <TenantLogo compact />
        {/* Native select: every language named in itself, so a reader who cannot
            read the current one can still find their own (docs/ux-flow.html). */}
        <select
          className="journey__lang"
          aria-label={t("common.language")}
          value={locale()}
          onChange={(e) => void chooseLocale(e.target.value as Locale)}
        >
          {(Object.keys(LOCALE_NAMES) as Locale[]).map((code) => (
            <option key={code} value={code}>
              {LOCALE_NAMES[code]}
            </option>
          ))}
        </select>
      </header>

      {steps && steps.length > 0 ? (
        <div className="journey__spine">
          <ProgressSpine steps={steps} current={current} />
        </div>
      ) : null}

      <main className="journey__main">{children}</main>

      <footer className="journey__footer">
        {footer}
        <SecuredFooter />
      </footer>
    </div>
  );
}
