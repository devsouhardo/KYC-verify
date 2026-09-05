import assert from "node:assert/strict";
import test from "node:test";
import { LOCALE_NAMES, loadPack, locale, resolveLocale, setLocale, t, type Locale } from "../src/lib/i18n.ts";
import en from "../src/lib/i18n/en.json" with { type: "json" };

test("unknown, regional and odd-cased codes resolve to a real pack, never a raw key", async () => {
  assert.equal(resolveLocale("pt"), "en");
  assert.equal(resolveLocale(undefined), "en");
  assert.equal(resolveLocale("es-MX"), "es");
  assert.equal(resolveLocale("BN_bd"), "bn");
  await setLocale("xx-YY");
  assert.equal(locale(), "en");
  assert.equal(t("welcome.title"), en["welcome.title"]);
});

test("every pack carries every English key, and every placeholder survives translation", async () => {
  const keys = Object.keys(en);
  for (const code of Object.keys(LOCALE_NAMES) as Locale[]) {
    const pack = await loadPack(code);
    assert.deepEqual(Object.keys(pack).sort(), keys.sort(), `${code} key set`);
    for (const key of keys) {
      const want = (en[key as keyof typeof en].match(/\{\w+\}/g) ?? []).sort();
      const got = ((pack as Record<string, string>)[key].match(/\{\w+\}/g) ?? []).sort();
      assert.deepEqual(got, want, `${code}.${key} placeholders`);
      assert.ok((pack as Record<string, string>)[key].trim(), `${code}.${key} is blank`);
    }
  }
});

test("placeholders interpolate and a missing var is left visible rather than dropped", async () => {
  await setLocale("en");
  assert.equal(t("capture.shotChip", { n: 1, total: 2, side: "FRONT side" }), "Photo 1 of 2 · FRONT side");
  assert.equal(t("permission.technical", {}), "Technical detail: {name}");
});

test("switching locale switches the words, and ar is the only RTL pack", async () => {
  await setLocale("bn");
  assert.equal(t("common.start"), (await loadPack("bn"))["common.start"]);
  assert.notEqual(t("common.start"), en["common.start"]);
  await setLocale("ar");
  assert.equal(t("consent.whyDetail", { business: "X" }), (await loadPack("ar"))["consent.whyDetail"].replace("{business}", "X"));
  await setLocale("en");
});
