import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

// Every leg runs against an already-running stack — the suite never boots the
// app (see e2e-setup). Which stack differs by project, and that is not a
// preference: the journey needs compose for real signed uploads, the dashboard
// needs quick mode because `_dashboard_auth` only trusts X-Dev-Customer when
// VERITAS_LOCAL=1. They share ports, so they are separate runs.
const API = process.env.API_URL ?? "http://localhost:8000";
const GUI = process.env.GUI_URL ?? "http://localhost:8088";

// The fake camera. Chromium replays this file as the webcam, which is the only
// way to reach the real getUserMedia path in frontend/src/lib/camera.ts.
// Regenerate with e2e/fixtures/make-camera-feed.py.
const feed = (n: string) => path.resolve(__dirname, `fixtures/camera/${n}`);
const CAMERA = process.env.CAMERA_FEED ?? feed("bd_nid_smart-front-clean.y4m");
const BLUR_CAMERA = process.env.BLUR_FEED ?? feed("bd_nid_smart-front-defocus8.y4m");

const withCamera = (file: string) => ({
  // The full Chromium, not the default headless shell: the shell build has no
  // media capture at all, so getUserMedia throws NotSupportedError and the
  // capture screens fall through to their "camera blocked" state.
  channel: "chromium",
  launchOptions: {
    args: [
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-video-capture=${file}`,
    ],
  },
  // Not `as const`: readonly ["camera"] is not assignable to the mutable
  // string[] Playwright's `use` wants, and it made every camera project a
  // type error the moment anything typechecked this file.
  permissions: ["camera"],
});

export default defineConfig({
  testDir: "./specs",
  outputDir: "./artifacts/playwright",
  // A capture step waits on frames, a decision waits on the face container.
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false, // one stack, fixed ports, shared seeded customer
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0, // a flaky capture gate is a bug in the gate, not something to paper over
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: GUI,
    trace: "retain-on-failure",
    video: "retain-on-failure",
    screenshot: "only-on-failure",
    extraHTTPHeaders: {},
  },
  projects: [
    {
      // Needs: scripts/dev-local.sh up full  (or bash cbx.sh up <name>)
      // The applicant's real path: camera -> quality gate -> signed PUT -> decision.
      name: "journey",
      testMatch: /journey-capture\.spec\.ts/,
      use: { ...devices["Pixel 7"], ...withCamera(CAMERA), baseURL: GUI },
    },
    {
      // Same stack, a camera the quality gate has to reject.
      name: "journey-blur",
      testMatch: /journey-blur\.spec\.ts/,
      use: { ...devices["Pixel 7"], ...withCamera(BLUR_CAMERA), baseURL: GUI },
    },
    {
      // Needs: the same compose stack. The selfie burst, the server's turn
      // prompt, and the camera-less fallback. Same fake camera as `journey` on
      // purpose: what is asserted is that frames leave the browser and reach
      // the bucket, not whose face is in them — a vk_test_ session is scored
      // from sandbox fixtures and the face container never sees these frames.
      name: "journey-selfie",
      testMatch: /journey-selfie\.spec\.ts/,
      use: { ...devices["Pixel 7"], ...withCamera(CAMERA), baseURL: GUI },
    },
    {
      // Needs: the same compose stack. Every journey locale pack from the
      // opened link to the capture screen, screenshotted; ar asserted mirrored.
      // The camera is what lets the capture screen render at all.
      name: "i18n",
      testMatch: /i18n\.spec\.ts/,
      use: { ...devices["Pixel 7"], ...withCamera(CAMERA), baseURL: GUI },
    },
    {
      // Needs: the same compose stack. Screenshots the embed and its event log.
      name: "web-sdk",
      testMatch: /web-sdk\.spec\.ts/,
      use: { ...devices["Pixel 7"], baseURL: GUI },
    },
    {
      // Needs: scripts/dev-local.sh up  (quick mode — X-Dev-Customer auth).
      // Desktop viewport on purpose: >=1024px is what the dashboard is built for.
      name: "dashboard",
      testMatch: /dashboard\.spec\.ts/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, baseURL: GUI },
    },
  ],
  metadata: { api: API, gui: GUI, camera: CAMERA, blurCamera: BLUR_CAMERA },
});
