import assert from "node:assert/strict";
import test from "node:test";
import { scoreImageQuality } from "../src/lib/image-quality.ts";

test("clean capture passes the client pre-check", () => {
  assert.deepEqual(scoreImageQuality(2600, 0.001).warnings, []);
});

test("blur is rejected before upload", () => {
  assert.deepEqual(scoreImageQuality(70, 0).warnings, ["blur"]);
});

test("glare is rejected before upload", () => {
  assert.deepEqual(scoreImageQuality(2600, 0.14).warnings, ["glare"]);
});

test("the bootstrap blur policy retunes an identical frame", () => {
  const frame = { blurVariance: 500, glareRatio: 0 };
  const defaultBootstrap = { blur_min: 180, glare_max: 0.08 };
  const strictBootstrap = { blur_min: 900, glare_max: 0.08 };

  assert.deepEqual(scoreImageQuality(frame.blurVariance, frame.glareRatio, defaultBootstrap).warnings, []);
  assert.deepEqual(scoreImageQuality(frame.blurVariance, frame.glareRatio, strictBootstrap).warnings, ["blur"]);
});

test("a bootstrap without quality uses the fallback policy", () => {
  assert.deepEqual(scoreImageQuality(260, 0.01, undefined).warnings, []);
  assert.deepEqual(scoreImageQuality(70, 0, undefined).warnings, ["blur"]);
});
