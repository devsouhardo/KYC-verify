import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

function storage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
}

test("client retries a transient 500 and exposes one successful result", async () => {
  globalThis.window = {
    location: { pathname: "/s/session-token", search: "?api=https://api.test", origin: "https://gui.test" },
    parent: { postMessage() {} },
  };
  globalThis.sessionStorage = storage();
  globalThis.localStorage = storage();

  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return calls === 1
      ? new Response(JSON.stringify({ error: { message: "temporary" } }), { status: 500 })
      : Response.json({ status: "created", documents: [], redirect_url: null });
  };

  const vite = await createServer({ configFile: false, server: { middlewareMode: true } });
  try {
    const { api } = await vite.ssrLoadModule("/src/lib/api/client.ts");
    const result = await api.session();
    assert.equal(calls, 2);
    assert.equal(result.status, "created");
  } finally {
    await vite.close();
    delete globalThis.fetch;
    delete globalThis.window;
    delete globalThis.sessionStorage;
    delete globalThis.localStorage;
  }
});
