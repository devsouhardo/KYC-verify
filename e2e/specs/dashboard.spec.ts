import { expect, test } from "@playwright/test";
import { advance, API, DEV_CUSTOMER, entryURL, logPageErrors, newLevel, newSession, result, TEST_KEY } from "../lib/session";

/**
 * The ops dashboard, which had no e2e coverage at all.
 *
 * Runs against QUICK mode (`scripts/dev-local.sh up`, or `bash cbx.sh quick`),
 * because `_dashboard_auth` only trusts the X-Dev-Customer header when
 * VERITAS_LOCAL=1 — compose and the cloud both demand a real Firebase ID
 * token. That header is the documented hermetic door for exactly this ("so the
 * /d access matrix is testable hermetically"), not a bypass invented here.
 */
test.describe("ops dashboard", () => {
  test("shows the operator a session the customer just created", async ({ page, request }) => {
    logPageErrors(page);
    const reference = `e2e-dash-${Date.now()}`;
    const session = await newSession(request, reference);

    await page.goto(entryURL());
    await page.getByRole("link", { name: /sign in to dashboard/i }).click();

    // Landing on Overview means the Gate accepted the dev customer.
    await expect(page.getByRole("heading", { name: /overview/i })).toBeVisible();

    // The operator finds the session by the reference the integrator sent —
    // the only handle they have.
    await page.getByRole("link", { name: "Sessions", exact: true }).click();
    await expect(page.getByText(reference)).toBeVisible({ timeout: 20_000 });

    // Server agrees this row is this customer's, so the screen is not showing
    // another tenant's session.
    const row = await (
      await request.get(`${API}/v1/sessions/${session.id}`, { headers: { Authorization: `Bearer ${TEST_KEY}` } })
    ).json();
    expect(row.id).toBe(session.id);
    expect(row.reference).toBe(reference);
  });

  test("without a customer the gate holds", async ({ page, request }) => {
    logPageErrors(page);
    const reference = `e2e-dash-denied-${Date.now()}`;
    await newSession(request, reference);

    // No `cust`, and nothing left in storage from another spec.
    await page.goto(entryURL({ customer: "" }));
    await page.evaluate(() => localStorage.clear());
    await page.goto(entryURL({ customer: "" }));
    await page.getByRole("link", { name: /sign in to dashboard/i }).click();

    // First prove we actually got to the gated route. Without this the test
    // could not fail: "the reference is absent" and "something says sign in"
    // are both true of the LANDING page we just clicked away from, so a click
    // that navigated nowhere passed exactly like a gate that held.
    await expect(page).toHaveURL(/\/dashboard/);

    // The session exists and belongs to cus_local. An unauthenticated operator
    // must not see it — asserting the absence of the reference is the whole
    // point, because "the page looked like a login" is not the same as "the
    // data did not leak".
    await expect(page.getByText(reference)).toHaveCount(0);
    // ...and we are not inside the signed-in shell at all: that shell is what
    // carries the Sessions nav the first test clicks.
    await expect(page.getByRole("link", { name: "Sessions", exact: true })).toHaveCount(0);
    await expect(page.getByText(/sign in|sign-in/i).first()).toBeVisible();
  });

  test("a reviewer resolves a review, and the server records who decided", async ({ page, request }) => {
    logPageErrors(page);
    // The reviewer's own words, asserted back off the server: a decision that
    // records no note is a decision an auditor cannot read.
    const NOTE = "e2e: ID checked by hand";
    // "review" in the reference is the documented sandbox fixture (docs/api.html:
    // "Lands in review; resolve it from the sandbox dashboard"). It is the only
    // way to reach the Approve/Decline card, which SessionDetail.tsx renders
    // solely for `status === "review"` — lv_local auto-approves, so a plain
    // newSession lands terminal and the card never exists.
    const reference = `e2e-dash-review-${Date.now()}`;
    const session = await newSession(request, reference);
    await advance(request, session.token, ["consent", "extract", "confirm", "face"]);
    // Assert the fixture before the UI: if this ever stops producing a review
    // the spec must say so here, not fail on a button it can't explain.
    expect((await result(request, session.id)).status).toBe("review");

    await page.goto(entryURL());
    await page.getByRole("link", { name: /sign in to dashboard/i }).click();
    await page.getByRole("link", { name: "Sessions", exact: true }).click();
    // The operator's real route in: find the case by reference, open the row.
    await page.getByRole("row").filter({ hasText: reference }).click({ timeout: 20_000 });

    await page.getByPlaceholder("What did you check?").fill(NOTE);
    await page.getByRole("button", { name: /^approve$/i }).click();

    // UI: the card is gone (nothing left to resolve) and the page now shows
    // the human's decision, note and all.
    await expect(page.getByRole("button", { name: /^approve$/i })).toHaveCount(0);
    await expect(page.getByText(`Reviewer note: ${NOTE}`)).toBeVisible();

    // Server: the decision landed as a REVIEWER decision. `status` alone would
    // pass on an auto-approval, so decided_by is the field that makes this test
    // able to fail — a no-op button or a wrong path in client.ts leaves the
    // session in review, and the auto path would read "auto".
    const decided = await (
      await request.get(`${API}/v1/sessions/${session.id}/result`, {
        headers: { Authorization: `Bearer ${TEST_KEY}` },
      })
    ).json();
    expect(decided.status).toBe("approved");
    expect(decided.decision.decided_by).toBe("reviewer");
    expect(decided.decision.reviewer_note).toBe(NOTE);
  });

  test("a reviewer assigns a case from the roster, and the queue shows who", async ({ page, request }) => {
    logPageErrors(page);
    // Seed a teammate through the admin door (X-Dev-Customer alone is admin).
    const email = `amara-${Date.now()}@e2e.example`;
    const invite = await request.post(`${API}/d/team/invite`, {
      headers: { "X-Dev-Customer": DEV_CUSTOMER },
      data: { email, role: "reviewer" },
    });
    expect(invite.status()).toBe(201);
    const { uid } = await invite.json();

    // "review" in the reference is the sandbox fixture that lands the case in the queue.
    const reference = `e2e-dash-assign-review-${Date.now()}`;
    const session = await newSession(request, reference);
    await advance(request, session.token, ["consent", "extract", "confirm", "face"]);
    expect((await result(request, session.id)).status).toBe("review");

    // As a REVIEWER: the role that could assign but not see the roster before
    // G10.8 — an admin passing here would prove nothing.
    await page.goto(entryURL({ role: "reviewer" }));
    await page.getByRole("link", { name: /sign in to dashboard/i }).click();
    await page.getByRole("link", { name: "Sessions", exact: true }).click();
    await page.getByRole("row").filter({ hasText: reference }).click({ timeout: 20_000 });

    const picker = page.getByRole("combobox", { name: /assigned to/i });
    await expect(picker).toBeVisible();
    await picker.selectOption({ label: email });

    // Server: the assignment is the uid the roster gave, not the email shown.
    const reviewerHeaders = { "X-Dev-Customer": DEV_CUSTOMER, "X-Dev-Role": "reviewer" };
    await expect
      .poll(async () => (await (await request.get(`${API}/d/sessions/${session.id}`, { headers: reviewerHeaders })).json()).assigned_to)
      .toBe(uid);

    // The queue resolves the same uid to the same name the picker showed.
    await page.getByRole("link", { name: "Review", exact: true }).click();
    await expect(page.getByRole("row").filter({ hasText: reference })).toContainText(email, { timeout: 20_000 });

    // Unassigned clears to null (not ""), through the same picker.
    await page.getByRole("row").filter({ hasText: reference }).click();
    await page.getByRole("combobox", { name: /assigned to/i }).selectOption({ label: "Unassigned" });
    await expect
      .poll(async () => (await (await request.get(`${API}/d/sessions/${session.id}`, { headers: reviewerHeaders })).json()).assigned_to)
      .toBeNull();
  });

  test("the level editor offers every registry document, not a compiled-in four", async ({ page, request }) => {
    logPageErrors(page);
    const name = `e2e-level-${Date.now()}`;
    // et_fayda: a document nobody hand-labelled in the frontend. If the editor
    // shows it checked by its registry name, the list is the registry's.
    await newLevel(request, name, ["et_fayda", "passport"]);
    const catalogue = (await (await request.get(`${API}/d/documents`, { headers: { "X-Dev-Customer": DEV_CUSTOMER } })).json()).data;
    expect(catalogue.length).toBeGreaterThan(4);

    await page.goto(entryURL());
    await page.getByRole("link", { name: /sign in to dashboard/i }).click();
    await page.getByRole("link", { name: "Levels", exact: true }).click();
    await page.getByRole("row").filter({ hasText: name }).click({ timeout: 20_000 });

    const fieldset = page.getByRole("group", { name: /documents accepted/i });
    await expect(fieldset.getByRole("checkbox")).toHaveCount(catalogue.length);
    const fayda = catalogue.find((d: { id: string }) => d.id === "et_fayda");
    await expect(fieldset.getByRole("checkbox", { name: new RegExp(fayda.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) })).toBeChecked();
    await expect(fieldset.getByRole("checkbox", { name: /passport/i })).toBeChecked();
    expect(await fieldset.getByRole("checkbox", { checked: true }).count()).toBe(2);
    await page.screenshot({ path: "artifacts/g11-level-editor-registry.png", fullPage: true });
  });
});
