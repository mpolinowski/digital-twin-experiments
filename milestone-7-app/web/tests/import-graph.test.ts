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

// Explicit, reviewed exceptions. Anything added here should be
// infrastructure, never domain logic.
//
// O2 review (DESIGN §3.3: "We keep Babylon (2D plan view proven; Blender
// mesh.npz is the 3D seam) — the floor package is a lift, not a rewrite"):
// @babylonjs/core@9.40.0 is the renderer's infrastructure — the exact
// version and deep specifiers m2's proven renderer uses. Deep .js paths,
// not the root import: the root pulls the whole engine into the entry
// chunk. These specifiers appear in exactly ONE file,
// src/packages/floor/renderer.ts — rendering infrastructure only, no
// domain logic behind it (positions arrive from position.ts, clicks
// arrive as {kind, id}).
//
// m8 T5 review (the bundle split): the eleven value specifiers below
// now arrive as DYNAMIC imports — import("@babylonjs/core/...") —
// inside renderer.ts's one awaited load, so Babylon rides a lazy
// chunk and the entry chunk stays shell-sized. The twelfth
// (Meshes/mesh.js) stays type-only (erased at build, zero bytes).
// The scanner below reads the dynamic form too, and the seam's
// one-file claim is now a TEST ("the Babylon dynamic-import seam lives
// in exactly ONE file") — the friction is still the point.
//
// O2 pick fix (12th specifier, flagged for review): Culling/ray.js is a
// side-effect registration import — the pure Scene's scene.pick() is a
// dummy that always returns "no hit" until Ray is registered. Verified
// empirically: clicks landed (63 pickable meshes, correct pointer
// tracking, active camera) yet every pick missed until this import.
const ALLOWED_EXTERNAL: string[] = [
  "@babylonjs/core/Engines/engine.js",
  "@babylonjs/core/scene.js",
  "@babylonjs/core/Cameras/arcRotateCamera.js",
  "@babylonjs/core/Lights/hemisphericLight.js",
  "@babylonjs/core/Maths/math.vector.js",
  "@babylonjs/core/Maths/math.color.js",
  "@babylonjs/core/Materials/standardMaterial.js",
  "@babylonjs/core/Materials/Textures/dynamicTexture.js",
  "@babylonjs/core/Meshes/Builders/boxBuilder.js",
  "@babylonjs/core/Meshes/Builders/groundBuilder.js",
  "@babylonjs/core/Meshes/mesh.js",
  "@babylonjs/core/Culling/ray.js",
];

// m9 T4 review: the device template registry (milestone-9-app/
// templates/) is DATA — the SAME seed JSON files the Python loader
// (template_registry.py) validates at the stack's two doors — and the
// surface imports them at BUILD time from src/device-templates.ts.
// This is the one reviewed escape from the src boundary: the registry
// is shared vocabulary, not domain logic, and the escape is PER-FILE
// AND PER-SPECIFIER (the exact strings as written in the source) — a
// new template file must be added here explicitly, the same friction
// as ALLOWED_EXTERNAL. The staleness check below keeps the list from
// rotting: an entry that no longer appears in its file is a violation.
const DATA_IMPORT_EXCEPTIONS: Record<string, string[]> = {
  "device-templates.ts": [
    "../../../milestone-9-app/templates/energy.json",
    "../../../milestone-9-app/templates/camera.json",
    "../../../milestone-9-app/templates/generic.json",
    "../../../milestone-9-app/templates/humidity.json",
    "../../../milestone-9-app/templates/pressure.json",
    "../../../milestone-9-app/templates/temperature.json",
    "../../../milestone-9-app/templates/vibration.json",
  ],
};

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
  // Dynamic imports: import("x") — the m8 T5 seam's form. Without
  // this, the Babylon specifiers would vanish from the scan the
  // moment they moved behind await import(), and the gate would
  // silently lose the very surface it exists to review.
  const dynamic = /\bimport\s*\(\s*["']([^"']+)["']\s*\)/g;
  while ((m = dynamic.exec(src)) !== null) {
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
    const relFile = relative(SRC, file);
    for (const spec of specifiersIn(file)) {
      if (!spec.startsWith(".")) continue;
      // The reviewed data imports (m9 T4): the registry's JSON files,
      // exact specifiers only — see DATA_IMPORT_EXCEPTIONS above.
      if (DATA_IMPORT_EXCEPTIONS[relFile]?.includes(spec)) continue;
      const resolved = join(dirname(file), spec);
      const rel = relative(SRC, resolved);
      if (rel.startsWith("..") || rel === "") {
        violations.push(`${relFile} -> "${spec}" escapes src`);
      }
    }
  }
  // The list cannot rot: every exception must still be a specifier the
  // file actually imports — a stale entry is a violation (the friction
  // is the point: edits to the imports are edits to the review).
  for (const [relFile, specs] of Object.entries(DATA_IMPORT_EXCEPTIONS)) {
    const file = join(SRC, relFile);
    let exists = false;
    try {
      exists = statSync(file).isFile();
    } catch {
      exists = false;
    }
    if (!exists) {
      violations.push(`DATA_IMPORT_EXCEPTIONS names ${relFile}, which is gone`);
      continue;
    }
    const present = new Set(specifiersIn(file));
    for (const spec of specs) {
      if (!present.has(spec)) {
        violations.push(
          `DATA_IMPORT_EXCEPTIONS[${relFile}] carries "${spec}", which ` +
            "the file no longer imports — remove the stale entry",
        );
      }
    }
  }
  assert.deepEqual(violations, []);
});

test("the shell modules import only from the approved infrastructure set", () => {
  // Approved set today: api client, i18n, format, kpi readers,
  // perception readers, popup, styles. Domain packages (orders, floor,
  // …) join this list ONLY via an explicit, reviewed edit — never
  // silently. perception.ts joined via that review on the O1 health-route
  // scope change: it is a /v1/ response reader (kpi.ts's category), not
  // domain logic.
  //
  // O2 review: ../doorways.ts and ../registry/registry.ts join the set —
  // both are SHELL INFRASTRUCTURE, not domains. doorways.ts is the
  // reviewed tab-row chrome list (labels + popup ids, nothing else);
  // registry.ts is the wiring surface the shell renders packages through
  // (MISSION non-negotiable #2: the shell knows no domains — it knows the
  // registry, and packages arrive through it). Neither imports a package:
  // registration happens in main.ts, outside the shell boundary.
  //
  // O3 review: ../registry/roles.ts joins the set — the rights ladder and
  // the current-role state are shell chrome (the header switcher renders
  // them), not domain logic: no DOM, no fetching, no plant knowledge.
  // Packages gate their OWN controls with can() from inside their own
  // modules; the shell itself never consults a capability directly.
  //
  // O4 review: ./bell.ts joins the set — it is the MISSION tree's own
  // shell module (the header's alert bell), not a domain: merge/class/
  // title are pure over BellState, mount is chrome. The shell merges
  // packages' bell() voices and renders; it never learns WHAT alarms.
  //
  // O6 review: ../lane.ts joins the set — the lane mailbox is shell
  // chrome by the same test as roles.ts: no DOM, no fetching, no plant
  // knowledge. It is a pure state mailbox (lane + scenario, subscribe/
  // notify); the header's pill is its most visible reader and one of its
  // writers. The packages (floor, alarms, simulator) read and write it
  // from inside their own modules — the shell never learns WHAT a
  // scenario contains, only WHICH lane the surface is on.
  //
  // O7 review: ../devices.ts joins the set — the devices lane's home,
  // and shell chrome by the same test: no DOM, no fetching, no plant
  // knowledge. It is a pure state mailbox (the ONE fetched /v1/devices
  // doc: main.ts writes, the sidebar and the devices pop-ups read), a
  // layout-probe helper, a reading formatter, and the devices fold that
  // groups placed devices by the room the BACKEND derived. The rooms
  // tree is devices.ts's category — hierarchy-shape knowledge, not domain
  // logic: the shell renders the fold, it never re-derives containment
  // (two sources of truth for one fact is how rooms drift).
  // (nav.ts left the approved set on 2026-12-30: the inert hierarchy
  // list it fed was removed from the sidebar per the UI_REVIEW roll-in.)
  //
  // m8 T3 review: ../session.ts joins the set — the session store is
  // shell chrome by the same test as roles.ts and lane.ts: no DOM, no
  // fetching, no plant knowledge. It is a pure state mailbox (the
  // signed-in identity: token + username + subject + level; api/auth.ts
  // writes it through signIn(), api/client.ts reads the token for every
  // /v1/ call, and the header's identity chip reads the username/level).
  // The transport lives OUTSIDE the boundary (src/api/auth.ts, reached
  // only from main.ts): the shell never fetches. The login VIEW lives
  // in main.ts, the same precedent as the error-state/loading-state
  // DOM already there.
  //
  // m8 T2 review: ../feed.ts joins the set — the live-feed mailbox is
  // shell chrome by the same test as lane.ts and session.ts: no DOM, no
  // fetching, no plant knowledge. It is a pure state mailbox (the feed
  // badge's whole vocabulary: starting/running/down/reconnecting/
  // unconfigured/unreachable, plus the hub's latest snapshot); the SSE
  // transport (src/api/live.ts, reached only from main.ts) is the ONE
  // writer, the header's badge the reader — the same split as auth.ts
  // and session.ts. The badge says "running" only after the hub has
  // spoken: the mailbox never fabricates a confident state (flag #8b).
  //
  // m8 T4 review (updated 2027-01-01): ../charts/throughput.ts joined
  // this set while the shell mounted the windowed chart below the KPI
  // strip. Mike moved the chart into the floor's right rail, beside the
  // temperature readout — the shell no longer imports it, and the entry
  // left with the mount. The module's own discipline is unchanged and
  // still true: it imports no package (grammar, format, i18n, and the
  // api client's TYPES), the fold's numbers arrive pre-computed from the
  // backend, and it never re-derives a count (the rejected (b) variant
  // stays rejected). Its consumer, the floor package, imports it the
  // same way it already imports charts/grammar.ts — packages have no
  // allowlist here; this gate guards src/shell only.
  const allowedInfra = new Set([
    "./api/client.ts",
    "../api/client.ts",
    "./i18n/index.ts",
    "../i18n/index.ts",
    "../../i18n/index.ts",
    "./format.ts",
    "../format.ts",
    "./devices.ts",
    "../devices.ts",
    "./kpi.ts",
    "../kpi.ts",
    "./perception.ts",
    "../perception.ts",
    "./popup.ts",
    "./bell.ts",
    "./shell.ts",
    "./styles.css",
    "../styles.css",
    "../doorways.ts",
    "../lane.ts",
    "../registry/registry.ts",
    "../registry/roles.ts",
    "../session.ts",
    "../feed.ts",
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

test("the Babylon dynamic-import seam lives in exactly ONE file", () => {
  // The O2 comment's "exactly ONE file" claim, enforced (m8 T5): every
  // dynamic import of a BARE (node_modules) specifier must sit in
  // renderer.ts — the seam is reviewed by construction, and a second
  // chunk boundary would mean a second review. In-src dynamic imports
  // (relative specifiers) are a different story — code-splitting our
  // own modules — and not this test's business.
  const SEAM = "packages/floor/renderer.ts";
  const dyn = /\bimport\s*\(\s*["']([^"']+)["']\s*\)/g;
  const offenders: string[] = [];
  for (const file of tsFilesUnder(SRC)) {
    const rel = relative(SRC, file);
    for (const m of readFileSync(file, "utf8").matchAll(dyn)) {
      const spec = m[1]!;
      if (spec.startsWith(".") || spec.startsWith("/")) continue;
      if (rel !== SEAM) offenders.push(`${rel} -> "${spec}"`);
    }
  }
  assert.deepEqual(
    offenders,
    [],
    `dynamic external imports belong to the reviewed renderer.ts seam:\n` +
      offenders.join("\n"),
  );
  // ...and the seam still EXISTS: if this fails, the split was
  // reverted or moved — revisit the O2/T5 comments and this test
  // together; don't just delete the assertion.
  const seamSrc = readFileSync(join(SRC, SEAM), "utf8");
  assert.match(seamSrc, /\bimport\s*\(\s*["']@babylonjs\//);
});