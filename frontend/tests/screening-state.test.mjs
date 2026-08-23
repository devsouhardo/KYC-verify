import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

/** The three states a screening panel can be in, plus the one that renders
    nothing. "Required and not checked" reading as "no matches" is the failure
    worth a test: it would tell a reviewer a session was clean when nothing was
    ever searched. */
const record = (over) => ({
  required: true,
  checked: true,
  provider: "watchlist",
  lists: [{ list: "un", version: "n2-9ab2", loaded_at: "2026-08-20T04:11:00Z" }],
  hits: [],
  flags: [],
  ...over,
});

test("a screening record maps to the state a reviewer is shown", async () => {
  const vite = await createServer({ configFile: false, server: { middlewareMode: true } });
  try {
    const { screeningState } = await vite.ssrLoadModule("/src/lib/screening.ts");

    assert.equal(screeningState(record({ required: false })), null, "a level that never asked must render nothing");

    assert.deepEqual(screeningState(record({ checked: false, provider: "", lists: [] })), {
      kind: "gap",
      label: "Not screened",
    });

    assert.deepEqual(screeningState(record()), { kind: "clear", label: "No matches" });

    assert.deepEqual(screeningState(record({ hits: [{ score: 0.94 }] })), {
      kind: "hit",
      label: "1 possible match",
    });
    assert.deepEqual(screeningState(record({ hits: [{ score: 0.94 }, { score: 0.83 }] })), {
      kind: "hit",
      label: "2 possible matches",
    });
  } finally {
    await vite.close();
  }
});
