import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { journeyURL, logPageErrors, newLevel, newSession } from "../lib/session";

/**
 * G11.4: every journey locale pack, on the screens an applicant meets first.
 *
 * The session is minted with a `locale` the way an integrator would, the
 * browser opens the link, and each screen's heading is asserted against that
 * locale's pack — read from the same JSON the app ships, so a pack that lost
 * a key or a screen that kept an English literal both fail here. Arabic is
 * also asserted mirrored: the document is RTL and the back control sits on
 * the right, which is the layout half of the acceptance, not just the words.
 * One screenshot per locale per screen lands in artifacts/i18n/ for the PR.
 */
const PACKS_DIR = path.resolve(__dirname, "../../frontend/src/lib/i18n");
const pack = (code: string): Record<string, string> => JSON.parse(readFileSync(path.join(PACKS_DIR, `${code}.json`), "utf8"));
const en = pack("en");
const LOCALES = ["bn", "ar", "es", "fr", "id", "vi"];

for (const code of LOCALES) {
  test(`${code}: welcome, consent and capture read in ${code}, never in English`, async ({ page, request }) => {
    logPageErrors(page);
    const words = pack(code);
    // A one-document level: the picker is not one of the two screens the
    // acceptance names, and the shared store may hold multi-document levels
    // from the picker spec, which would make this walk depend on run order.
    const level = await newLevel(request, `e2e-i18n-${code}-${Date.now()}`, ["bd_nid_smart"]);
    const session = await newSession(request, `e2e-i18n-${code}-${Date.now()}`, { locale: code, level });
    await page.goto(journeyURL(session.token));

    // Welcome: the bootstrap set the locale before the first screen rendered.
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(words["welcome.title"]);
    await expect(page.locator("html")).toHaveAttribute("lang", code);
    await expect(page.locator("html")).toHaveAttribute("dir", code === "ar" ? "rtl" : "ltr");
    await page.getByRole("button", { name: words["common.start"], exact: true }).click();

    // Consent — the screen the acceptance names first.
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(words["consent.title"]);
    await expect(page.getByText(en["consent.title"], { exact: true })).toHaveCount(0);
    await expect(page.getByText(en["consent.agree"], { exact: true })).toHaveCount(0);
    if (code === "ar") {
      // Mirrored: the back control is the first thing in the bar, so under RTL
      // it sits on the right half of a Pixel 7's 412px viewport.
      const back = await page.getByRole("button", { name: words["common.goBack"] }).boundingBox();
      expect(back, "back button rendered").not.toBeNull();
      expect(back!.x).toBeGreaterThan(412 / 2);
      expect(await page.evaluate(() => getComputedStyle(document.documentElement).direction)).toBe("rtl");
    }
    await page.screenshot({ path: `artifacts/i18n/${code}-consent.png`, fullPage: true, animations: "disabled" });

    await page.getByRole("checkbox").first().check();
    await page.getByRole("button", { name: words["consent.agree"], exact: true }).click();

    // Camera permission (granted at the context level). The one-document
    // level skips the picker; if one shows anyway, tap the first card — the
    // radio input itself is visually hidden, the label is what a person taps.
    const allow = page.getByRole("button", { name: words["permission.allow"], exact: true });
    if (await allow.isVisible().catch(() => false)) await allow.click();
    const card = page.locator("label").filter({ has: page.getByRole("radio") }).first();
    if (await card.isVisible().catch(() => false)) {
      await card.click();
      await page.getByRole("button", { name: words["common.continue"], exact: true }).click();
    }

    // Capture — the second screen the acceptance names. The shutter enabling
    // means the fake camera is streaming, so the guidance line is the live one.
    const shutter = page.getByRole("button", { name: words["capture.takePhoto"], exact: true });
    await expect(shutter).toBeVisible();
    await expect(shutter).toBeEnabled({ timeout: 30_000 });
    await expect(page.getByText(en["capture.takePhoto"], { exact: true })).toHaveCount(0);
    await page.screenshot({ path: `artifacts/i18n/${code}-capture.png`, fullPage: true, animations: "disabled" });
  });
}

test("the header switcher changes the words in place and outlives the bootstrap", async ({ page, request }) => {
  logPageErrors(page);
  const session = await newSession(request, `e2e-i18n-switch-${Date.now()}`, { locale: "en" });
  await page.goto(journeyURL(session.token));
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(en["welcome.title"]);
  await page.getByRole("combobox", { name: en["common.language"] }).selectOption("fr");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(pack("fr")["welcome.title"]);
  // A reload re-runs the bootstrap, whose locale is en; the applicant's pick wins.
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(pack("fr")["welcome.title"]);
  await expect(page.locator("html")).toHaveAttribute("lang", "fr");
});
