import { test } from "node:test";
import assert from "node:assert/strict";
import { VeritasSDK } from "./index";

test("init holds token", () => {
  const sdk = new VeritasSDK("tok_test");
  assert.equal(sdk.token, "tok_test");
});
