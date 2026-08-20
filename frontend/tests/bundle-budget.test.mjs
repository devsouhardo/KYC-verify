import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import test from "node:test";

// Baseline on dev when the guard was added: 384 kB. The 26 kB margin leaves
// room for small journey changes while catching accidental eager dependencies.
const APPLICANT_BUNDLE_LIMIT_BYTES = 410_000;

test("applicant entry chunk stays within its bundle budget", () => {
  const html = readFileSync(new URL("../dist/index.html", import.meta.url), "utf8");
  const entry = html.match(/<script[^>]+src="(?:\.\/|\/)assets\/(index-[^"]+\.js)"/)?.[1];
  assert.ok(entry, "could not identify the applicant entry chunk in dist/index.html");
  const bytes = statSync(new URL(`../dist/assets/${entry}`, import.meta.url)).size;
  assert.ok(
    bytes <= APPLICANT_BUNDLE_LIMIT_BYTES,
    `applicant bundle ${entry} is ${bytes} bytes; limit is ${APPLICANT_BUNDLE_LIMIT_BYTES} bytes`,
  );
  console.log(`bundle guard: ${entry} is ${bytes}/${APPLICANT_BUNDLE_LIMIT_BYTES} bytes`);
});
