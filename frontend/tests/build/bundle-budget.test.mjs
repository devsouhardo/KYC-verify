import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import test from "node:test";

// Baseline on dev when the guard was added: 384 kB. G11.4 put the English
// catalogue (frontend/src/lib/i18n/en.json, ~270 strings that used to be JSX
// literals) plus the switcher and the per-pack loaders in the entry: 413 kB.
// The other six packs are lazy chunks and never count here. The 27 kB margin
// leaves room for small journey changes while catching accidental eager
// dependencies.
const APPLICANT_BUNDLE_LIMIT_BYTES = 440_000;

/** Every script the applicant's first paint actually costs: the entry chunk
    plus every sibling index.html preloads.
 
    Measuring the entry alone was foolable, and not hypothetically — lazy-loading
    one route made Vite hoist the shared modules into a common chunk, which the
    entry then preloads. The entry shrank by 117 kB, the applicant downloaded
    exactly as many bytes as before, and the guard reported a pass. What is worth
    bounding is first-load weight, so that is what this counts. */
function firstLoadChunks(html) {
  const entry = html.match(/<script[^>]+src="(?:\.\/|\/)assets\/(index-[^"]+\.js)"/)?.[1];
  assert.ok(entry, "could not identify the applicant entry chunk in dist/index.html");
  const preloaded = [...html.matchAll(/rel="modulepreload"[^>]+href="(?:\.\/|\/)assets\/([^"]+\.js)"/g)].map((m) => m[1]);
  return [...new Set([entry, ...preloaded])];
}

test("applicant first load stays within its bundle budget", () => {
  const html = readFileSync(new URL("../../dist/index.html", import.meta.url), "utf8");
  const chunks = firstLoadChunks(html);
  const sizes = chunks.map((name) => [name, statSync(new URL(`../../dist/assets/${name}`, import.meta.url)).size]);
  const total = sizes.reduce((sum, [, bytes]) => sum + bytes, 0);
  assert.ok(
    total <= APPLICANT_BUNDLE_LIMIT_BYTES,
    `applicant first load is ${total} bytes across ${chunks.length} chunk(s); limit is ${APPLICANT_BUNDLE_LIMIT_BYTES}\n` +
      sizes.map(([name, bytes]) => `  ${name} ${bytes}`).join("\n"),
  );
  console.log(
    `bundle guard: applicant first load is ${total}/${APPLICANT_BUNDLE_LIMIT_BYTES} bytes ` +
      `across ${chunks.length} chunk(s)`,
  );
});
