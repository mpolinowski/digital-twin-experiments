// i18n discipline: every user-facing string goes through t(); a missing key
// throws AT FIRST USE with the key named — it never renders the raw key or
// an empty box. This file is the "missing-key test fails the build" item
// of the O1 gate: point t() at a key that does not exist and the suite
// goes red (demonstrated on purpose during O1 evidence, then removed).

import { test } from "node:test";
import assert from "node:assert/strict";

import { t, allKeys, setLocale, current } from "../src/i18n/index.ts";

test("t returns the localized string for a known key", () => {
  const value = t("app.title");
  assert.equal(typeof value, "string");
  assert.ok(value.length > 0);
});

test("t throws naming the key when it is missing", () => {
  assert.throws(
    () => t("shell.this_key_does_not_exist"),
    /missing key "shell\.this_key_does_not_exist"/,
  );
});

test("t never falls back to rendering the raw key", () => {
  // The forbidden failure mode: UI showing "shell.some_key" verbatim.
  assert.throws(() => t("nope.nope"), (err: Error) => {
    assert.ok(!/^nope\.nope$/.test(err.message));
    return true;
  });
});

test("every key in the EN table is reachable through t", () => {
  for (const key of allKeys()) {
    assert.equal(typeof t(key), "string", `key ${key} did not resolve`);
  }
});

test("unknown locale is rejected at set time, not at render time", () => {
  assert.throws(() => setLocale("klingon"), /unknown locale/);
  assert.equal(current(), "en"); // unchanged after the failed set
});

test("the locale table has no non-string leaf values", () => {
  // A nested object or number in en.json would be a silent typo; allKeys
  // plus t() type-check catches it here.
  for (const key of allKeys()) {
    assert.equal(typeof t(key), "string");
  }
});