// Journey i18n (G11.4). English is the source of truth: en.json holds every
// key, `Key` is derived from it, and every other pack is typed against it at
// its loader, so a pack missing a key is a compile error rather than an
// English word on a Bangla screen.
//
// en ships in the entry chunk (first paint needs it); the other packs are
// their own chunks and load only when a session or the header switcher asks
// for them — six packs in the entry cost more than the applicant bundle
// budget allows (frontend/tests/build). The locale comes from the session
// bootstrap (session.locale, set by the customer when the link is minted) and
// can be overridden from the header for this tab. Unknown or regional codes
// ("es-MX", "pt") resolve to their base pack or to en — never to a raw key.

import { useSyncExternalStore } from "react";
import en from "./i18n/en.json" with { type: "json" };

export type Key = keyof typeof en;
type Pack = Record<Key, string>;

/** Is this string a catalogue key? For callers building keys from data. */
export function isKey(k: string): k is Key {
  return k in en;
}

/** Each language named in itself — the one string that must not be translated. */
export const LOCALE_NAMES = {
  en: "English",
  bn: "বাংলা",
  ar: "العربية",
  es: "Español",
  fr: "Français",
  id: "Bahasa Indonesia",
  vi: "Tiếng Việt",
} as const;
export type Locale = keyof typeof LOCALE_NAMES;

// Typed loaders: `{ default: Pack }` is what makes a pack with a missing key
// fail `tsc`, the same guarantee a static `satisfies` gave when they were all
// in the entry.
const LOADERS: Record<Exclude<Locale, "en">, () => Promise<{ default: Pack }>> = {
  bn: () => import("./i18n/bn.json", { with: { type: "json" } }),
  ar: () => import("./i18n/ar.json", { with: { type: "json" } }),
  es: () => import("./i18n/es.json", { with: { type: "json" } }),
  fr: () => import("./i18n/fr.json", { with: { type: "json" } }),
  id: () => import("./i18n/id.json", { with: { type: "json" } }),
  vi: () => import("./i18n/vi.json", { with: { type: "json" } }),
};

const RTL: ReadonlySet<Locale> = new Set<Locale>(["ar"]);
// Two keys, because they answer different questions: what the applicant chose
// in the header (wins for the tab), and what the session said (so a mid-flow
// refresh, which lands straight on a route and never re-runs the bootstrap,
// still renders in the session's language). Both survive only as long as
// the tab: a fresh tab is a fresh session.
const PICK_KEY = "veritas.locale.pick";
const SESSION_KEY = "veritas.locale.session";

function stored(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null; // storage blocked: the pick lasts until the next screen
  }
}

function remember(key: string, value: string): void {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    /* see stored() */
  }
}

const loaded: Partial<Record<Locale, Pack>> = { en };
let current: Locale = "en";
const listeners = new Set<() => void>();

/** "es-MX" → es, "EN" → en, "pt" → en (no pack), undefined → en. */
export function resolveLocale(code: string | null | undefined): Locale {
  const base = (code ?? "").toLowerCase().split(/[-_]/)[0];
  return base in LOCALE_NAMES ? (base as Locale) : "en";
}

export function locale(): Locale {
  return current;
}

export function isRtl(code: Locale = current): boolean {
  return RTL.has(code);
}

/** The pack for a locale, fetched once. */
export async function loadPack(code: Locale): Promise<Pack> {
  return (loaded[code] ??= code === "en" ? en : (await LOADERS[code]()).default);
}

/** Switch the journey's language. Resolves once the words are on screen; a
    pack that fails to load leaves the current locale in place rather than
    rendering keys. */
export async function setLocale(code: string | null | undefined): Promise<void> {
  const next = resolveLocale(code);
  try {
    await loadPack(next);
  } catch {
    return;
  }
  current = next;
  if (typeof document !== "undefined") {
    document.documentElement.lang = current;
    document.documentElement.dir = isRtl(current) ? "rtl" : "ltr";
  }
  listeners.forEach((fn) => fn());
}

/** The applicant's own pick from the header, kept for this tab so the
    bootstrap's locale does not undo it on the next screen. */
export function chooseLocale(code: Locale): Promise<void> {
  remember(PICK_KEY, code);
  return setLocale(code);
}

/** What the journey should render in: the applicant's pick if they made one,
    else what the session says — remembered here, so main.tsx can restore it
    on a refresh that never reaches the bootstrap. Called with no argument at
    boot: pick, then the remembered session locale, then en. */
export function localeForSession(sessionLocale?: string): string {
  if (sessionLocale) remember(SESSION_KEY, sessionLocale);
  return stored(PICK_KEY) ?? sessionLocale ?? stored(SESSION_KEY) ?? "en";
}

/** Look a key up in the active pack; `{name}` placeholders are filled from
    vars. The active pack is always loaded (setLocale switches only after the
    load), so the en fallback guards nothing but a hand-edited JSON. */
export function t(key: Key, vars?: Record<string, string | number>): string {
  const raw: string = loaded[current]?.[key] ?? en[key];
  return vars ? raw.replace(/\{(\w+)\}/g, (m, name) => (name in vars ? String(vars[name]) : m)) : raw;
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Re-renders the caller when the locale changes; returns `t`. */
export function useT() {
  useSyncExternalStore(subscribe, locale, locale);
  return t;
}
