// O3 — roles are enforced at the edge, absent not hidden. The UI half:
// the rights ladder (DESIGN §6.9) and the capability gate. The edge half
// is pinned elsewhere: m4's test_c4 proves a denied response carries no
// domain fields, m6's test_r1 proves denials are logged as one JSON line.
//
// These tests pin the model, not the DOM: the re-render under a changed
// scope is exercised live in the dev loop (O3 evidence for the switcher,
// the same convention for m8 T3's identity chip), the same convention as
// the pop-up anatomy tests.

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  ROLES,
  RUNGS,
  RESERVED_RUNGS,
  ROLE_RUNG,
  RUNG_TONE,
  CAPABILITY_RUNG,
  can,
  currentRole,
  roleFromLevel,
  setRole,
  onRoleChange,
  resetRole,
  type Role,
} from "../src/registry/roles.ts";

test("the ladder is an inclusion chain: view < control < configure < full", () => {
  assert.deepEqual(RUNGS, ["view", "control", "configure", "full"]);
});

test("Service is named as reserved — outside the inclusion chain, not forgotten", () => {
  assert.deepEqual(RESERVED_RUNGS, ["service"]);
  for (const r of RESERVED_RUNGS) {
    assert.ok(!(RUNGS as readonly string[]).includes(r), r);
  }
});

test("the shipped roles sit on the ladder — Full included (Mike's signup ruling)", () => {
  assert.deepEqual(ROLE_RUNG, {
    viewer: "view",
    operator: "control",
    engineer: "configure",
    full: "full",
  });
});

test("every shipped role sits on a rung with a DESIGN §6.9 tone", () => {
  for (const role of ROLES) {
    assert.ok(RUNGS.includes(ROLE_RUNG[role]), role);
    assert.ok(RUNG_TONE[ROLE_RUNG[role]], role);
  }
});

test("every capability names a rung on the ladder", () => {
  for (const cap of Object.keys(CAPABILITY_RUNG) as (keyof typeof CAPABILITY_RUNG)[]) {
    assert.ok(RUNGS.includes(CAPABILITY_RUNG[cap]), cap);
  }
});

test("Viewer carries no write, sim, or device/user/name capability — least privilege", () => {
  assert.equal(can("viewer", "alarm:ack"), false);
  assert.equal(can("viewer", "alarm:resolve"), false);
  assert.equal(can("viewer", "sim:run"), false);
  assert.equal(can("viewer", "device:write"), false);
  assert.equal(can("viewer", "user:write"), false);
  assert.equal(can("viewer", "name:write"), false);
});

test("Operator carries the alarm write path but not the sim lane or device/user/name writes", () => {
  assert.equal(can("operator", "alarm:ack"), true);
  assert.equal(can("operator", "alarm:resolve"), true);
  assert.equal(can("operator", "sim:run"), false);
  assert.equal(can("operator", "device:write"), false);
  assert.equal(can("operator", "user:write"), false);
  assert.equal(can("operator", "name:write"), false);
});

test("Engineer carries everything shipped — the inclusion reading", () => {
  for (const cap of Object.keys(CAPABILITY_RUNG) as (keyof typeof CAPABILITY_RUNG)[]) {
    assert.equal(can("engineer", cap), true, cap);
  }
});

test("a rung carries the rungs below it — can() is monotone up the ladder", () => {
  const caps = Object.keys(CAPABILITY_RUNG) as (keyof typeof CAPABILITY_RUNG)[];
  for (const cap of caps) {
    let previous = false;
    for (const role of ROLES) {
      const now = can(role, cap);
      // ROLES is ordered viewer < operator < engineer < full by rung;
      // a granted capability never un-grants going up.
      assert.ok(now >= previous, `${role}/${cap}`);
      previous = now;
    }
  }
});

test("the default role is the least privilege — fail-closed like policies.json", () => {
  resetRole();
  assert.equal(currentRole(), "viewer");
});

test("setRole notifies subscribers once; a repeat of the same role is silent", () => {
  resetRole();
  let hits = 0;
  const off = onRoleChange(() => {
    hits += 1;
  });
  try {
    setRole("operator");
    assert.equal(hits, 1);
    assert.equal(currentRole(), "operator");
    setRole("operator"); // no-op — no notification, no re-render
    assert.equal(hits, 1);
    setRole("engineer");
    assert.equal(hits, 2);
  } finally {
    off();
    resetRole();
  }
  setRole("viewer");
  assert.equal(hits, 2); // unsubscribed: the shell's teardown is real
});

test("a listener that unsubscribes mid-notification does not break the walk", () => {
  resetRole();
  const seen: Role[] = [];
  let offSecond: () => void = () => {};
  const offFirst = onRoleChange(() => {
    seen.push(currentRole());
    offSecond(); // remove the second listener while notifying
  });
  offSecond = onRoleChange(() => {
    seen.push(currentRole());
  });
  try {
    setRole("operator");
    // The snapshot semantics: both listeners fire for THIS change even
    // though the second unsubscribed during the walk.
    assert.deepEqual(seen, ["operator", "operator"]);
    setRole("engineer");
    assert.deepEqual(seen, ["operator", "operator", "engineer"]);
  } finally {
    offFirst();
    offSecond();
    resetRole();
  }
});

// --- m8 T3: the session's level rides into the ladder -----------------------
//
// The roster's levels vocabulary IS the ROLES list, so roleFromLevel is
// the seam that maps the edge's own level label (login/me's answer) onto
// the rung model pinned above. Fail-closed is the whole contract: an
// unmapped label degrades the offered surface, it never guesses upward.

test("the roster's levels vocabulary maps onto the ladder one-to-one", () => {
  for (const role of ROLES) {
    assert.equal(roleFromLevel(role), role);
  }
});

test("level labels are trimmed (the edge's own strip) and case-folded", () => {
  assert.equal(roleFromLevel("  operator "), "operator");
  assert.equal(roleFromLevel("Engineer"), "engineer");
  assert.equal(roleFromLevel("ENGINEER"), "engineer");
});

test("an unknown or malformed level fails closed to viewer — never a guessed rung upward", () => {
  assert.equal(roleFromLevel("superuser"), "viewer");
  assert.equal(roleFromLevel(""), "viewer");
  assert.equal(roleFromLevel("   "), "viewer");
  // A level that is not a string at all (a torn answer) — the same
  // fail-closed arm; the caller's type check keeps it out of the wire.
  assert.equal(roleFromLevel(String(null)), "viewer");
});