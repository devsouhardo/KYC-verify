import assert from "node:assert/strict";
import test from "node:test";
import { assigneeLabel, assignOptions } from "../src/lib/assignment.ts";

const roster = [
  { uid: "u_amara", email: "amara@t.example" },
  { uid: "u_ben", email: "ben@t.example" },
];

test("a roster member is shown by email, in both the picker and the list", () => {
  assert.equal(assigneeLabel(roster, "u_ben"), "ben@t.example");
  assert.deepEqual(
    assignOptions(roster, "u_ben").map((o) => o.label),
    ["Unassigned", "amara@t.example", "ben@t.example"],
  );
});

test("an assignee removed from the roster still renders as the raw uid, never blank", () => {
  assert.equal(assigneeLabel(roster, "u_gone"), "u_gone");
  const options = assignOptions(roster, "u_gone");
  assert.deepEqual(options.at(-1), { value: "u_gone", label: "u_gone" });
  assert.equal(options.length, roster.length + 2);
});

test("unassigned is an explicit option with an empty value", () => {
  assert.equal(assigneeLabel(roster, null), "Unassigned");
  assert.deepEqual(assignOptions(roster, null)[0], { value: "", label: "Unassigned" });
  assert.equal(assignOptions(roster, null).length, roster.length + 1);
});
