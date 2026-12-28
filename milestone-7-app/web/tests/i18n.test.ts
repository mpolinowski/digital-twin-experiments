// i18n discipline: every user-facing string goes through t(); a missing key
// throws AT FIRST USE with the key named — it never renders the raw key or
// an empty box. This file is the "missing-key test fails the build" item
// of the O1 gate: point t() at a key that does not exist and the suite
// goes red (demonstrated on purpose during O1 evidence, then removed).

import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { t, allKeys, setLocale, current } from "../src/i18n/index.ts";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..", "src");

function tsFilesUnder(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...tsFilesUnder(full));
    else if (full.endsWith(".ts")) out.push(full);
  }
  return out;
}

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

test("every static t(\"literal\") in src resolves — a typo'd key fails the build", () => {
  // The O4 lesson, made structural: a popup referenced popup.p5.groupNow
  // while the table carried popup.p5.groupNow under a different branch —
  // t() would have thrown at first CLICK, in production, not here. The
  // reverse direction (every key reachable) is the test above; THIS is
  // the other half: every literal reference must reach the table.
  //
  // Scope: static string literals only. Dynamic t(`prefix.${x}`) families
  // (role labels, alarm actions, lifecycle statuses) are pinned by the
  // packages' own tests and the live evidence run — a source scan cannot
  // resolve template holes without becoming the compiler.
  const known = new Set(allKeys());
  const pat = /\bt\("([a-zA-Z0-9_.]+)"\)/g; // word-bounded: getContext("2d") stays out
  const bad: string[] = [];
  for (const file of tsFilesUnder(SRC)) {
    const rel = relative(SRC, file);
    for (const m of readFileSync(file, "utf8").matchAll(pat)) {
      const key = m[1];
      if (!known.has(key)) bad.push(`${rel} -> "${key}"`);
    }
  }
  assert.deepEqual(bad, []);
});