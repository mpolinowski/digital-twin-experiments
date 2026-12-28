// The pop-up primitive's anatomy is fixed at O1 so every later pop-up
// (P1–P4, findings, unit detail) is an instance of ONE pattern. These
// tests pin the anatomy; the DOM wiring itself is exercised live in the
// dev loop (O2 evidence).

import { test } from "node:test";
import assert from "node:assert/strict";

import { popupStructure, openPopup } from "../src/shell/popup.ts";

test("anatomy: header (icon + title + close), optional tabs, empty body", () => {
  const s = popupStructure({ title: "Unit detail", icon: "◧", tabs: ["Status", "Model"] });
  assert.equal(s.header.icon, "◧");
  assert.equal(s.header.title, "Unit detail");
  assert.equal(s.header.close, "×");
  assert.deepEqual(s.tabs, ["Status", "Model"]);
  assert.equal(s.body, "empty"); // the primitive never ships content
});

test("anatomy: tabs omitted or empty means NO tab row, not an empty row", () => {
  assert.equal(popupStructure({ title: "x" }).tabs, null);
  assert.equal(popupStructure({ title: "x", tabs: [] }).tabs, null);
});

test("anatomy: icon is optional", () => {
  assert.equal(popupStructure({ title: "x" }).header.icon, null);
});

test("a pop-up without a title is rejected — title-less pop-ups are noise", () => {
  assert.throws(() => popupStructure({ title: "   " }), /title is required/);
});

test("openPopup is exported for callers (DOM wiring verified in the dev loop)", () => {
  assert.equal(typeof openPopup, "function");
});