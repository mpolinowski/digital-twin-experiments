// Formatting is chrome: pure functions over numbers the twin already
// computed. These tests pin the display contract (units, rounding, no
// timezone re-basing) so a later "improvement" can't silently change
// what operators read.

import { test } from "node:test";
import assert from "node:assert/strict";

import { fmtPct, fmtMinutes, fmtOee, fmtKwh, fmtEur, fmtClock } from "../src/format.ts";

test("fmtPct rounds to whole percent", () => {
  assert.equal(fmtPct(1), "100%");
  assert.equal(fmtPct(0.874), "87%");
  assert.equal(fmtPct(0), "0%");
});

test("fmtMinutes keeps sub-hour values in minutes", () => {
  assert.equal(fmtMinutes(1), "1 min");
  assert.equal(fmtMinutes(48), "48 min");
  assert.equal(fmtMinutes(59.6), "60 min"); // rounds, honest about it
});

test("fmtMinutes switches to hours at 60 and drops a zero minute part", () => {
  assert.equal(fmtMinutes(60), "1 h");
  assert.equal(fmtMinutes(90), "1 h 30 min");
  assert.equal(fmtMinutes(125), "2 h 5 min");
});

test("fmtOee keeps one decimal — OEE is quoted to the tenth", () => {
  assert.equal(fmtOee(0.856), "85.6%");
  assert.equal(fmtOee(1), "100.0%");
});

test("fmtKwh keeps one decimal — a virtual meter earns no false precision", () => {
  assert.equal(fmtKwh(97.57), "97.6 kWh");
  assert.equal(fmtKwh(22), "22.0 kWh");
  assert.equal(fmtKwh(0), "0.0 kWh");
});

test("fmtEur keeps cents — billing, not telemetry", () => {
  assert.equal(fmtEur(23.42), "23.42 €");
  assert.equal(fmtEur(5.28), "5.28 €");
  assert.equal(fmtEur(0), "0.00 €");
});

test("fmtClock shows the log's own wall clock, never re-based to the browser", () => {
  // The whole point: no Date parsing, no timezone conversion.
  assert.equal(fmtClock("2026-12-25T08:14:00"), "08:14");
  assert.equal(fmtClock("2026-12-25T23:59:59.500"), "23:59");
  // Garbage in, garbage shown — never a fabricated time.
  assert.equal(fmtClock("not-a-timestamp"), "not-a-timestamp");
});