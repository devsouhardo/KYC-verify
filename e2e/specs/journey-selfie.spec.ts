import { expect, test } from "@playwright/test";
import { advance, journeyURL, logPageErrors, newSession, result } from "../lib/session";

// Burst shape, mirrored from frontend/src/routes/journey/Selfie.tsx. Duplicated
// on purpose: the gate has to state the number it expects, so a silent change
// to the burst length shows up here as a failure rather than as a spec that
// re-derives whatever the app now does.
const BURST_FRAMES = 6;
const CHALLENGE_FRAMES = 10;

/**
 * The selfie + liveness screen — ~380 lines of burst capture, challenge loop
 * and camera-less fallback that no browser gate had ever rendered.
 *
 * Where the honest line is: a vk_test_ key makes the session sandbox, so
 * `_face_run` takes its canned-scores branch and the face container never sees
 * these frames. No liveness verdict here is real — the fake camera replays a
 * y4m of an ID card, which would never pass a PAD challenge and is not
 * pretended to. That leg is e2e/face-service.sh's.
 *
 * What IS real is the client half of the contract, and it was ungated: the
 * burst fires off getUserMedia, every frame becomes a JPEG and a signed PUT,
 * the server's turn prompt renders, and a second, longer burst is recorded
 * under it. A burst that uploads nothing, a challenge phase that never
 * records, or a screen that strands the applicant in the prompt loop all turn
 * this red.
 *
 * `challenge` in the reference is the sandbox fixture that forces the prompt
 * (liveness 0.65 is borderline, so run_face issues one instead of deciding).
 * Without it the canned scores approve on the first burst and the challenge
 * half of this screen stays as untested as it was.
 */
test.describe("journey selfie", () => {
  test("bursts to the bucket, answers the turn prompt, and lands on the result", async ({ page, request }) => {
    logPageErrors(page);
    // Every PUT the browser makes. Nothing else uploads on this path — the
    // document leg is driven through the API below — so this counter is the
    // selfie frames and only the selfie frames.
    const puts: string[] = [];
    page.on("request", (r) => r.method() === "PUT" && puts.push(r.url()));

    const session = await newSession(request, `e2e-selfie-challenge-${Date.now()}`);
    // Document leg through the API: this spec is about the face step, and
    // journey-capture.spec.ts already gates the camera path in front of it.
    await advance(request, session.token, ["consent", "extract", "confirm"]);
    await page.goto(journeyURL(session.token));

    // face_pending routes straight here (routeForStatus), so arriving on the
    // selfie screen at all is the assertion that the resume map is right —
    // and Start only enables once the camera is delivering frames.
    const start = page.getByRole("button", { name: /^start$/i });
    await expect(start).toBeEnabled({ timeout: 30_000 });
    await start.click();

    // The hold-still burst uploads each frame as it is taken. Distinct URLs,
    // not raw count: every frame signs its own object path, while putBlob
    // replays a dropped PUT against the SAME url — so this counts frames
    // captured, and a flaky network cannot inflate it past the assertion.
    const frames = () => new Set(puts).size;
    await expect.poll(frames, { timeout: 30_000 }).toBeGreaterThanOrEqual(BURST_FRAMES);

    // The server refused to decide on a passive burst and asked for a turn.
    // The prompt is randomized per session, hence the either/or.
    await expect(
      page.getByRole("heading", { name: /turn your head to the (left|right)/i }),
    ).toBeVisible({ timeout: 30_000 });

    // The guided burst is longer, and is actually recorded: the exact total is
    // what catches a burst that quietly captured half the frames it claims.
    await expect.poll(frames, { timeout: 30_000 }).toBe(BURST_FRAMES + CHALLENGE_FRAMES);
    // Straight to the bucket, not proxied through the API — the selfie kind
    // routes through the same /j/upload-url signing as the document sides, and
    // a regression there would show up on this leg first (16 PUTs, not one).
    expect(puts.every((u) => u.includes("X-Goog-Algorithm=GOOG4-RSA-SHA256"))).toBe(true);

    // The applicant is out of the loop and told the outcome, and the server
    // agrees — a result screen over a session still sitting in face_pending is
    // exactly the lie this pair catches.
    await expect(page).toHaveURL(/\/result\?status=approved/, { timeout: 30_000 });
    await expect(page.getByRole("heading", { name: /you.re verified/i })).toBeVisible();
    expect((await result(request, session.id)).status).toBe("approved");
  });

  test("no camera: the applicant is offered an upload, not a dead screen", async ({ page, request }) => {
    logPageErrors(page);
    const puts: string[] = [];
    page.on("request", (r) => r.method() === "PUT" && puts.push(r.url()));

    // Revoke this context's camera grant: getUserMedia then rejects with
    // NotAllowedError, which is the `cam === "denied"` branch the screen's
    // whole fallback exists for and which nothing has ever rendered. The
    // adversarial half, the way journey-blur is journey-capture's.
    await page.context().clearPermissions();

    const session = await newSession(request, `e2e-selfie-nocam-${Date.now()}`);
    await advance(request, session.token, ["consent", "extract", "confirm"]);
    await page.goto(journeyURL(session.token));

    await expect(page.getByText(/reach the camera on this device/i)).toBeVisible({ timeout: 30_000 });
    // There is a way forward...
    await expect(page.getByText(/upload a photo instead/i)).toBeVisible();
    // ...and it is not the burst, which has nothing to burst from.
    await expect(page.getByRole("button", { name: /^start$/i })).toHaveCount(0);

    // Nothing uploaded and the session did not move: a camera-less applicant
    // must not be pushed to a decision on zero frames.
    expect(puts, "no camera must mean no frames").toHaveLength(0);
    expect((await result(request, session.id)).status).toBe("face_pending");
  });
});
