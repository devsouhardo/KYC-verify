import { expect, test } from "@playwright/test";
import { API, entryURL, logPageErrors, newSession, TEST_KEY } from "../lib/session";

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
});
