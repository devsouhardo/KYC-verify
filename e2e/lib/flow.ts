import { expect, type Page } from "@playwright/test";

/** Walk the applicant from the opened link to the document capture screen.
    Shared because every capture spec needs the same five screens in front of
    it, and a copy per spec is five places to fix when the copy changes. */
export async function walkToCapture(page: Page) {
  // Welcome
  await page.getByRole("button", { name: /^start$/i }).click();

  // Consent — the button is disabled until the agreement is ticked, and that
  // gate is part of the contract, so assert it rather than stepping over it.
  const agree = page.getByRole("button", { name: /agree.*continue/i });
  await expect(agree).toBeVisible();
  await expect(agree).toBeDisabled();
  await page.getByRole("checkbox").first().check();
  await expect(agree).toBeEnabled();
  await agree.click();

  // Camera permission — granted at the context level, so the screen's own
  // getUserMedia call succeeds and it routes on to the document picker.
  const allow = page.getByRole("button", { name: /turn on|allow|continue/i }).first();
  if (await allow.isVisible().catch(() => false)) await allow.click();

  // Document picker
  const radio = page.getByRole("radio").first();
  if (await radio.isVisible().catch(() => false)) {
    await radio.check();
    await page.getByRole("button", { name: /^continue$/i }).click();
  }
}
