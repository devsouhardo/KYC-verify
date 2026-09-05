import assert from "node:assert/strict";
import test from "node:test";
import { documentIcon, documentLabel, documentNote, levelDocumentOptions, sidesFor } from "../src/lib/documents.ts";
import type { DocumentOption } from "../src/lib/api/types.ts";

const philid: DocumentOption = { id: "ph_philid", name: "Philippine National ID (PhilSys)", country: "PH", class: "national_id", sides: ["front", "back"] };
const passport: DocumentOption = { id: "passport", name: "Passport", country: "XX", class: "passport", sides: ["front"] };

test("a described document is labelled by its registry name, not its id", () => {
  assert.equal(documentLabel([philid], "ph_philid"), "Philippine National ID (PhilSys)");
});

test("an id the server never described still gets a legible label, never a raw slug", () => {
  assert.equal(documentLabel([philid], "zz_new_card"), "Zz New Card");
  assert.equal(documentLabel(undefined, "zz_new_card"), "Zz New Card");
});

test("sides come from the registry: a passport is one photo, unknown is both", () => {
  assert.deepEqual(sidesFor(passport), ["doc-front"]);
  assert.deepEqual(sidesFor(philid), ["doc-front", "doc-back"]);
  assert.deepEqual(sidesFor(undefined), ["doc-front", "doc-back"]);
});

test("note and icon derive from sides and class, with no per-document table", () => {
  assert.equal(documentNote(philid), "We'll need the front and back.");
  assert.equal(documentNote(passport), "Just the photo page.");
  assert.equal(documentNote({ ...philid, sides: ["front"] }), "Just the front.");
  assert.equal(documentIcon("passport"), "compass");
  assert.equal(documentIcon("drivers_license"), "doc");
  assert.equal(documentIcon("national_id"), "id");
});

test("the level editor keeps a saved id the catalogue no longer carries", () => {
  const rows = levelDocumentOptions([philid, passport], ["passport", "old_card"]);
  assert.deepEqual(rows.map((r) => r.id), ["ph_philid", "passport", "old_card"]);
  assert.equal(rows[0].label, "Philippine National ID (PhilSys) (PH)");
  assert.equal(rows[2].label, "old_card");
});
