import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const theme = (over) => ({ logo_url: null, primary_color: null, accent_color: null, white_label: false, ...over });

test("themeVars maps a tenant's colors to CSS custom properties, unset means clear", async () => {
  const vite = await createServer({ configFile: false, server: { middlewareMode: true } });
  try {
    const { themeVars } = await vite.ssrLoadModule("/src/lib/theme.ts");

    assert.deepEqual(themeVars(undefined), { "--primary": null, "--forest": null });
    assert.deepEqual(themeVars(theme()), { "--primary": null, "--forest": null });
    assert.deepEqual(
      themeVars(theme({ primary_color: "#ff0000", accent_color: "#00ff00" })),
      { "--primary": "#ff0000", "--forest": "#00ff00" },
    );
  } finally {
    await vite.close();
  }
});

test("showSecuredFooter: the trust line stays unless the plan is white-label", async () => {
  const vite = await createServer({ configFile: false, server: { middlewareMode: true } });
  try {
    const { showSecuredFooter } = await vite.ssrLoadModule("/src/lib/theme.ts");

    assert.equal(showSecuredFooter(undefined), true, "no theme at all (pre-bootstrap) still shows it");
    assert.equal(showSecuredFooter(theme()), true, "starter/growth without the flag shows it");
    assert.equal(showSecuredFooter(theme({ white_label: true })), false, "white-label hides it");
  } finally {
    await vite.close();
  }
});
