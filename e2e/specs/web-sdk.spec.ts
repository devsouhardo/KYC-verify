import { expect, test } from "@playwright/test";
import { advance, API, logPageErrors, newSession } from "../lib/session";
import path from "node:path";

/**
 * The Web SDK as a customer embeds it. `gui-walk.sh` screenshots this harness
 * and asks a human to read the event log; this asserts it instead — the events
 * are the contract three native SDKs are held to (sdks/README-contract.md).
 */
test("the embed emits the lifecycle events its contract promises", async ({ page, request }) => {
  logPageErrors(page);
  const session = await newSession(request, `e2e-embed-${Date.now()}`);

  // Terminal BEFORE the frame is mounted. A fresh session lands the framed
  // journey on Welcome, where `ready` is the only event that can ever fire —
  // which is why `completed`, the event behind onComplete (veritas.js:43) and
  // the one callback every integrator actually wires, was asserted by nothing
  // here. Same calls gui-walk.sh makes; a vk_test_ key takes the sandbox
  // branch and a reference carrying no decline/review/challenge marker
  // approves deterministically (docs/api.html, "Sandbox fixtures").
  await advance(request, session.token, ["consent", "extract", "confirm", "face"]);

  const harness = `file://${path.resolve(__dirname, "../embed-harness.html")}`;
  await page.goto(`${harness}?gui=${encodeURIComponent(process.env.GUI_URL ?? "http://localhost:8088")}` +
    `&api=${encodeURIComponent(API)}&token=${session.token}`);

  // The harness renders its own event log; read that rather than reaching into
  // the SDK, because the log is what a customer actually wires up.
  await expect(page.getByText(/EVENT\s+completed\s+approved/i)).toBeVisible({ timeout: 30_000 });
  const log = await page.locator("body").innerText();
  // Order, not two presence checks: `ready` still fires first (ResolveSession
  // emits it after bootstrap whatever the status), and onComplete arriving
  // before the journey resolved would satisfy both checks separately and still
  // be a broken contract. The status rides on the payload — `completed` with
  // no status is what an integrator's `({ status }) =>` destructure breaks on.
  expect(log).toMatch(/EVENT\s+ready\b[\s\S]*EVENT\s+completed\s+approved/i);
  expect(log).not.toMatch(/EVENT\s+error/i);
});
