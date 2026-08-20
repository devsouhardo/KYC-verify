import assert from "node:assert/strict";
import test from "node:test";
import { scoreImageQuality } from "../src/lib/image-quality";

test("clean capture passes the client pre-check", () => {
  assert.deepEqual(scoreImageQuality(2600, 0.001).warnings, []);
});

test("blur is rejected before upload", () => {
  assert.deepEqual(scoreImageQuality(70, 0).warnings, ["blur"]);
});

test("glare is rejected before upload", () => {
  assert.deepEqual(scoreImageQuality(2600, 0.14).warnings, ["glare"]);
});
