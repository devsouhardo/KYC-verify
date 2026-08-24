import { expect, test } from "@playwright/test";
import { API, logPageErrors, newSession } from "../lib/session";
import path from "node:path";

/**
 * The Web SDK as a customer embeds it. `gui-walk.sh` screenshots this harness
 * and asks a human to read the event log; this asserts it instead — the events
 * are the contract three native SDKs are held to (sdks/README-contract.md).
 */
test("the embed emits the lifecycle events its contract promises", async ({ page, request }) => {
  logPageErrors(page);
  const session = await newSession(request, `e2e-embed-${Date.now()}`);
  const harness = `file://${path.resolve(__dirname, "../embed-harness.html")}`;
  await page.goto(`${harness}?gui=${encodeURIComponent(process.env.GUI_URL ?? "http://localhost:8088")}` +
    `&api=${encodeURIComponent(API)}&token=${session.token}`);

  // The harness renders its own event log; read that rather than reaching into
  // the SDK, because the log is what a customer actually wires up.
  await expect(page.getByText(/EVENT\s+ready/i)).toBeVisible({ timeout: 30_000 });
  const log = await page.locator("body").innerText();
  expect(log).toMatch(/EVENT\s+ready/i);
  expect(log).not.toMatch(/EVENT\s+error/i);
});
