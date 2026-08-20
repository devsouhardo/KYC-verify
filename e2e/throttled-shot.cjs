#!/usr/bin/env node
let chromium;
let launchOptions = { headless: true };
try {
  ({ chromium } = require("playwright"));
} catch {
  // Crabbox installs the Playwright CLI globally, which exposes playwright-core
  // and the system Chrome channel instead of the downloaded-browser package.
  ({ chromium } = require("playwright-core"));
  launchOptions = { ...launchOptions, channel: "chrome" };
}

const [url, output, waitMs = "5000"] = process.argv.slice(2);
if (!url || !output) throw new Error("usage: throttled-shot.cjs URL OUTPUT [WAIT_MS]");

(async () => {
  const browser = await chromium.launch(launchOptions);
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 760 } });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 400,
      downloadThroughput: 50 * 1024,
      uploadThroughput: 25 * 1024,
      connectionType: "cellular3g",
    });
    await page.goto(url, { waitUntil: "load" });
    await page.waitForTimeout(Number(waitMs));
    await page.screenshot({ path: output });
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
