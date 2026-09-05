import { expect, test } from "@playwright/test";
import { walkToCapture } from "../lib/flow";
import { GCS, journeyURL, logPageErrors, newSession, objectSize, result } from "../lib/session";

/**
 * The adversarial half of the capture gate, and the reason the happy-path spec
 * is worth anything: the same walk, photographing an unambiguously defocused
 * card. The frame must be refused.
 *
 * Note where the gate actually is on web. The shutter is enabled whenever the
 * camera is ready (`disabled={!cameraReady}`) — it is not a quality control.
 * Quality is enforced one screen later: the review screen scores the still and
 * disables "Use this photo" while any warning stands. So this asserts there,
 * not on the shutter.
 *
 * Its own project because the camera feed is a browser launch argument — a
 * different camera means a different browser, not a different context.
 */
test("a defocused frame is refused on review, and never uploaded", async ({ page, request }) => {
  logPageErrors(page);
  const puts: string[] = [];
  page.on("request", (r) => r.method() === "PUT" && puts.push(r.url()));

  const session = await newSession(request, `e2e-blur-${Date.now()}`);
  await page.goto(journeyURL(session.token));
  await walkToCapture(page);

  const shutter = page.getByRole("button", { name: /take photo/i });
  await expect(shutter).toBeEnabled({ timeout: 30_000 });
  await shutter.click();

  // The still is scored again here, on the frame the shutter actually landed
  // on. If this button is enabled, capture_blur_min is decoration.
  const use = page.getByRole("button", { name: /use this photo/i });
  await expect(use).toBeVisible();
  await expect(use, "an out-of-focus still must not be accepted").toBeDisabled();

  // And the applicant is told why, rather than left with a dead button.
  await expect(page.getByRole("alert").or(page.getByRole("status"))).toBeVisible();

  expect(puts, "a refused frame must not reach the bucket").toHaveLength(0);
  if (GCS) expect(await objectSize(request, session.id, "doc-front.jpg")).toBe(0);
  // Still where /j/consent left it: a refusal advances nothing.
  expect((await result(request, session.id)).status).toBe("doc_captured");
});
