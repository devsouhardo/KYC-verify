import { expect, test } from "@playwright/test";
import { walkToCapture } from "../lib/flow";
import { API, GCS, journeyURL, logPageErrors, newSession, objectSize, result } from "../lib/session";

/**
 * The applicant's real path, in a real browser, with a real camera.
 *
 * Chromium replays e2e/fixtures/camera/*.y4m as the webcam, so this drives
 * `getUserMedia` -> `grabFrame` -> the on-device quality gate -> a V4-signed
 * PUT straight into the bucket. Nothing here is stubbed and nothing is
 * advanced through the API: `gui-walk.sh` already screenshots the states, and
 * that is exactly why it never caught a capture bug — it never captured.
 */
test.describe("journey capture", () => {
  test("photographs an ID, passes the gate, and uploads straight to the bucket", async ({ page, request }) => {
    logPageErrors(page);

    // Every PUT the browser makes, so the upload target can be asserted rather
    // than assumed. A /j/upload-local URL here means the API went back to
    // proxying bytes (see e2e/storage-signed.sh).
    const puts: string[] = [];
    page.on("request", (r) => r.method() === "PUT" && puts.push(r.url()));

    const session = await newSession(request, `e2e-capture-${Date.now()}`);
    await page.goto(journeyURL(session.token));

    await walkToCapture(page);

    // The shutter only waits on the camera being ready — it is not the quality
    // control. Enabling it means frames are arriving from the fake device.
    const shutter = page.getByRole("button", { name: /take photo/i });
    await expect(shutter).toBeVisible();
    await expect(shutter).toBeEnabled({ timeout: 30_000 });
    await shutter.click();

    // Review screen — this is where quality is enforced. "Use this photo" is
    // disabled while any warning stands, so an ENABLED button is the assertion
    // that the gate scored the frame the shutter landed on and accepted it.
    // journey-blur.spec.ts is the same screen with the verdict inverted.
    const use = page.getByRole("button", { name: /use this photo/i });
    await expect(use).toBeVisible();
    await expect(use).toBeEnabled();
    await use.click();

    // Client: the bytes went to the bucket, not through the API.
    await expect.poll(() => puts.length, { timeout: 30_000 }).toBeGreaterThan(0);
    expect(puts.some((u) => u.includes("/j/upload-local"))).toBe(false);
    expect(puts.some((u) => u.includes("X-Goog-Algorithm=GOOG4-RSA-SHA256"))).toBe(true);

    // Server: the bytes are in the bucket. Not the session status — /j/consent
    // already moved it to doc_captured before any capture, and an upload does
    // not move it again until /j/extract, so a status assertion here would
    // pass whether or not anything uploaded.
    if (GCS) {
      await expect
        .poll(() => objectSize(request, session.id, "doc-front.jpg"), { timeout: 30_000 })
        .toBeGreaterThan(0);
    } else {
      console.log("  bucket read-back skipped: set GCS_URL (compose only)");
    }
    expect((await result(request, session.id)).status).toBe("doc_captured");
  });

});

test("the API the browser talks to is the one under test", async ({ request }) => {
  // Cheap guard: a spec run against a stale tunnel silently tests nothing.
  expect((await (await request.get(`${API}/health`)).json()).ok).toBe(true);
});
