// The import-graph gate: "shell imports zero domain packages — a
// violation fails the build."
//
// The structural guarantee this asserts: NOTHING in web/src imports
// anything from node_modules. Zero runtime dependencies is not a style
// preference here — it is what makes "the shell imports zero domain
// packages" true by construction. When a future gate legitimately adds a
// package (O2's orders package is in-src, not npm), it must be added to
// the explicit allow list below — the friction is the point.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, dirname, relative } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..", "src");

// Explicit, reviewed exceptions. Empty today. Anything added here should
// be infrastructure, never domain logic.
const ALLOWED_EXTERNAL: string[] = [];

function tsFilesUnder(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      out.push(...tsFilesUnder(full));
    } else if (entry.endsWith(".ts")) {
      out.push(full);
    }
  }
  return out;
}

function specifiersIn(file: string): string[] {
  const src = readFileSync(file, "utf8");
  const found: string[] = [];
  // import "x" / import ... from "x" / export ... from "x"
  const re = /(?:\bimport|\bexport)\s+(?:[\s\S]*?\s+from\s+)?["']([^"']+)["']/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(src)) !== null) {
    found.push(m[1]!);
  }
  // Side-effect imports: import "./styles.css"
  const sideEffect = /\bimport\s+["']([^"']+)["']/g;
  while ((m = sideEffect.exec(src)) !== null) {
    found.push(m[1]!);
  }
  return found;
}

test("no file in src imports a bare (node_modules) specifier", () => {
  const violations: string[] = [];
  for (const file of tsFilesUnder(SRC)) {
    for (const spec of specifiersIn(file)) {
      if (spec.startsWith(".") || spec.startsWith("/")) continue;
      if (ALLOWED_EXTERNAL.includes(spec)) continue;
      violations.push(`${relative(SRC, file)} -> "${spec}"`);
    }
  }
  assert.deepEqual(
    violations,
    [],
    `shell imports something outside src (zero domain packages rule):\n` +
      violations.join("\n") +
      `\nIf this is intentional infrastructure, add it to ALLOWED_EXTERNAL ` +
      `after review.`,
  );
});

test("every relative import resolves inside src (no escaping the boundary)", () => {
  const violations: string[] = [];
  for (const file of tsFilesUnder(SRC)) {
    for (const spec of specifiersIn(file)) {
      if (!spec.startsWith(".")) continue;
      const resolved = join(dirname(file), spec);
      const rel = relative(SRC, resolved);
      if (rel.startsWith("..") || rel === "") {
        violations.push(`${relative(SRC, file)} -> "${spec}" escapes src`);
      }
    }
  }
  assert.deepEqual(violations, []);
});

test("the shell modules import only from the approved infrastructure set", () => {
  // Approved set today: api client, i18n, format, nav, kpi readers,
  // perception readers, popup, styles. Domain packages (orders, floor,
  // …) join this list ONLY via an explicit, reviewed edit — never
  // silently. perception.ts joined via that review on the O1 health-route
  // scope change: it is a /v1/ response reader (kpi.ts's category), not
  // domain logic.
  const allowedInfra = new Set([
    "./api/client.ts",
    "../api/client.ts",
    "./i18n/index.ts",
    "../i18n/index.ts",
    "../../i18n/index.ts",
    "./format.ts",
    "../format.ts",
    "./nav.ts",
    "../nav.ts",
    "./kpi.ts",
    "../kpi.ts",
    "./perception.ts",
    "../perception.ts",
    "./popup.ts",
    "./shell.ts",
    "./styles.css",
    "../styles.css",
  ]);
  const violations: string[] = [];
  for (const file of tsFilesUnder(join(SRC, "shell"))) {
    for (const spec of specifiersIn(file)) {
      if (!allowedInfra.has(spec)) {
        violations.push(`${relative(SRC, file)} -> "${spec}"`);
      }
    }
  }
  assert.deepEqual(violations, []);
});