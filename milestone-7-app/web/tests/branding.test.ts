// Branding invariants (Mike, 2026-12-30 — UI_REVIEW Top 1): the header
// renders a placeholder logo from a public/ asset, so customizing it is a
// file swap with no code change. These tests pin the shipped surface's
// ability to render it: the asset exists and is a real JPEG, the locale
// alt string exists, and the shell still references the asset path — so
// the logo can never silently disappear from the header.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const ROOT = join(here, "..");

test("placeholder logo asset exists and is a real JPEG", () => {
  const bytes = readFileSync(join(ROOT, "public", "company_logo.jpg"));
  assert.ok(bytes.length > 1024, "logo asset suspiciously small");
  assert.equal(bytes[0], 0xff, "not a JPEG (missing SOI marker)");
  assert.equal(bytes[1], 0xd8, "not a JPEG (missing SOI marker)");
  assert.equal(bytes[2], 0xff, "not a JPEG (missing SOI marker)");
});

test("locale carries the logo alt string", () => {
  const en = JSON.parse(
    readFileSync(join(ROOT, "src", "locales", "en.json"), "utf8"),
  );
  assert.equal(typeof en.app.logoAlt, "string");
  assert.ok(en.app.logoAlt.length > 0, "logoAlt must not be empty");
});

test("header still mounts the logo from the public asset path", () => {
  const shell = readFileSync(join(ROOT, "src", "shell", "shell.ts"), "utf8");
  assert.match(shell, /logo\.src = "\/company_logo\.jpg"/);
  assert.match(shell, /t\("app\.logoAlt"\)/);
});