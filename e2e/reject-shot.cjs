#!/usr/bin/env node
// Screenshot proof that the client capture pre-check rejects a bad frame: picks
// a deliberately blurry photo through the capture screen's file-upload path and
// shoots the retake note (G8.11 / #230). Fails if the note never appears, so the
// artifact can never be a screenshot of nothing.
//
// usage: reject-shot.cjs GUI_URL API_URL TOKEN IMAGE OUTPUT
//   IMAGE: any blur-tier fixture, e.g.
//   e2e/fixtures/docs/bd_nid_smart/bd_nid_smart_front_blur_00.png
let chromium;
let launchOptions = { headless: true };
try {
  ({ chromium } = require("playwright"));
} catch {
  // Same fallback as throttled-shot.cjs: a globally installed CLI exposes
  // playwright-core and the system Chrome channel.
  ({ chromium } = require("playwright-core"));
  launchOptions = { ...launchOptions, channel: "chrome" };
}

const [gui, api, token, image, output] = process.argv.slice(2);
if (!gui || !api || !token || !image || !output) {
  throw new Error("usage: reject-shot.cjs GUI_URL API_URL TOKEN IMAGE OUTPUT");
}

(async () => {
  const browser = await chromium.launch(launchOptions);
  try {
    // Journey viewport, tall enough to hold the note and the action row.
    const context = await browser.newContext({ viewport: { width: 390, height: 963 } });
    const page = await context.newPage();
    await page.goto(`${gui}/index.html?api=${api}&token=${token}`, { waitUntil: "load" });
    // The upload input is the documented alternative to the camera; a headless
    // browser has no camera, which is exactly the path we want here.
    const input = page.locator('input[type="file"]');
    await input.waitFor({ state: "attached", timeout: 20000 });
    await input.setInputFiles(image);
    const note = page.getByText(/blurry|glare|too dark|retake/i).first();
    await note.waitFor({ timeout: 20000 });
    await page.waitForTimeout(500); // let the crop preview settle before the shot
    console.log(`reject-shot: "${(await note.innerText()).trim()}"`);
    await page.screenshot({ path: output });
  } finally {
    await browser.close();
  }
})();
