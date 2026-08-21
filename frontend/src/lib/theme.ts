// Tenant white-label theme (G10.3): the applicant journey re-skins itself
// from GET /j/session's `theme` block — a plain document-level CSS variable
// override, so every screen picks it up without per-component plumbing (the
// design tokens already read var(--primary)/var(--forest) everywhere).

import type { SessionTheme } from "./api/types";

/** Pure so it's unit-testable without a DOM: which CSS custom properties a
    theme implies. Unset colors map to null, meaning "remove the override and
    fall back to the stylesheet default" rather than "set to nothing". */
export function themeVars(theme: SessionTheme | null | undefined): Record<"--primary" | "--forest", string | null> {
  return {
    "--primary": theme?.primary_color ?? null,
    "--forest": theme?.accent_color ?? null,
  };
}

/** Applies (or clears) the tenant's brand colors on the document root. Safe
    to call with no theme — every property is cleared back to the stylesheet
    default, which is what an unthemed (or downgraded) tenant should show. */
export function applyTheme(theme: SessionTheme | null | undefined): void {
  if (typeof document === "undefined") return; // non-browser test harnesses
  const root = document.documentElement.style;
  for (const [prop, value] of Object.entries(themeVars(theme))) {
    if (value) root.setProperty(prop, value);
    else root.removeProperty(prop);
  }
}

/** "Secured by Veritas" shows on every applicant-facing screen unless the
    tenant's plan carries white-label — the one rule every screen with the
    footer has to apply the same way (G10.3 boundary). */
export function showSecuredFooter(theme: SessionTheme | null | undefined): boolean {
  return !theme?.white_label;
}
