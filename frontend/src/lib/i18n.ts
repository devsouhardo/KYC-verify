// i18n scaffold. Strings are English literals for now, but routed through t()
// so a locale catalog can be added without touching components. RTL-ready:
// set document.dir from the active locale.

import { useCallback } from "react";

const en: Record<string, string> = {
  "app.name": "Veritas",
};

export function t(key: string, fallback?: string): string {
  return en[key] ?? fallback ?? key;
}

export function useT() {
  return useCallback(t, []);
}

export function setLocale(locale: string) {
  document.documentElement.lang = locale;
  document.documentElement.dir = ["ar", "he", "fa", "ur"].includes(locale) ? "rtl" : "ltr";
}
