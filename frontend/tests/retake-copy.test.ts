import assert from "node:assert/strict";
import test from "node:test";
import { retakeCopy } from "../src/lib/retake-copy.ts";

test("each quality code gets its own line", () => {
  assert.match(retakeCopy({ reason: "quality_rejected", quality_reason: "blur" }), /blurry/);
  assert.match(retakeCopy({ reason: "quality_rejected", quality_reason: "glare" }), /glare/);
  assert.match(retakeCopy({ reason: "quality_rejected", quality_reason: "crop" }), /cut off/);
});

test("unknown or absent code falls back to the generic line, never the code", () => {
  const generic = retakeCopy({ reason: "unreadable" });
  assert.equal(retakeCopy({ reason: "quality_rejected" }), generic);
  assert.equal(retakeCopy({ reason: "quality_rejected", quality_reason: "dark" }), generic);
  assert.doesNotMatch(retakeCopy({ reason: "quality_rejected", quality_reason: "dark" }), /dark/);
  assert.equal(retakeCopy({ reason: "something_new" }), generic);
});

test("wrong document keeps its own line", () => {
  assert.match(retakeCopy({ reason: "wrong_document" }), /document you selected/);
});
