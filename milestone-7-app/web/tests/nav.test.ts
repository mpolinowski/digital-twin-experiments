// Nav is built from DATA, never from hardcoded plant structure. These
// fixtures are synthetic on purpose — the assertions prove the builder
// follows whatever hierarchy arrives, including one with different names,
// levels, and depth than the real plant.

import { test } from "node:test";
import assert from "node:assert/strict";

import { buildNav } from "../src/nav.ts";
import type { HierarchyResponse } from "../src/api/client.ts";

function hierarchy(overrides: Partial<HierarchyResponse>): HierarchyResponse {
  return {
    levels: null,
    root_level: null,
    nodes: null,
    placements: null,
    boundary_steps: null,
    step_center_map: null,
    flow_kinds: [],
    hierarchy_version: null,
    registry_version: null,
    ...overrides,
  };
}

test("parents come before children and depths follow the tree", () => {
  const nav = buildNav(
    hierarchy({
      levels: ["enterprise", "site", "area"],
      root_level: "enterprise",
      nodes: [
        { id: "A", level: "area", name: "Area A", parent: "S1" },
        { id: "S1", level: "site", name: "Site One", parent: "E1" },
        { id: "E1", level: "enterprise", name: "Ent", parent: null },
      ],
    }),
  );
  assert.deepEqual(
    nav.nodes.map((n) => n.id),
    ["E1", "S1", "A"],
  );
  assert.deepEqual(
    nav.nodes.map((n) => n.depth),
    [0, 1, 2],
  );
});

test("names and levels come from the data, not the code", () => {
  const nav = buildNav(
    hierarchy({
      levels: ["site"],
      root_level: "site",
      nodes: [
        { id: "X9", level: "site", name: " Totally different place ", parent: null },
      ],
    }),
  );
  assert.equal(nav.nodes[0]!.name, " Totally different place ");
  assert.equal(nav.nodes[0]!.level, "site");
});

test("a node whose parent is absent from the payload becomes a root", () => {
  const nav = buildNav(
    hierarchy({
      levels: ["site"],
      root_level: "site",
      nodes: [{ id: "ORPHAN", level: "site", name: "Orphan", parent: "GONE" }],
    }),
  );
  assert.equal(nav.nodes.length, 1);
  assert.equal(nav.nodes[0]!.depth, 0);
});

test("nodes:null yields an empty model, not a crash", () => {
  const nav = buildNav(hierarchy({ nodes: null, root_level: "site" }));
  assert.deepEqual(nav.nodes, []);
  assert.equal(nav.rootLevel, "site");
});

test("a missing name falls back to the id (visible, never blank)", () => {
  const nav = buildNav(
    hierarchy({
      levels: ["site"],
      root_level: "site",
      nodes: [{ id: "NONAMED", level: "site", parent: null }],
    }),
  );
  assert.equal(nav.nodes[0]!.name, "NONAMED");
});

test("siblings are emitted deterministically", () => {
  const nav = buildNav(
    hierarchy({
      levels: ["site", "area"],
      root_level: "site",
      nodes: [
        { id: "B2", level: "area", name: "b", parent: "S" },
        { id: "A1", level: "area", name: "a", parent: "S" },
        { id: "S", level: "site", name: "s", parent: null },
      ],
    }),
  );
  assert.deepEqual(
    nav.nodes.map((n) => n.id),
    ["S", "A1", "B2"],
  );
});