// The rights ladder and role scope — the UI half of O3. The edge
// (m4/m6 policies.json) makes the real decisions; this module keeps the
// SHELL honest about what it offers: a capability the current role does
// not carry is ABSENT from the surface, never greyed (DESIGN #4).
//
// The ladder (DESIGN §6.9): Full (white) > Configure (red) > Control
// (yellow) > View (blue) > Service (grey). The shipped roles sit on it
// (Q1 PROPOSED defaults):
//
//   Viewer   -> View      the read-only shell — what arrives, renders
//   Operator -> Control   + alarm ack/resolve (O4's only writes)
//   Engineer -> Configure + sim lane (O6) + future service surfaces
//   Full     -> Full      the first user signup creates (Mike's
//                         2027-01-02 ruling) — the whole ladder
//
// Inclusion reading (flagged for Mike): a higher rung carries the rungs
// below it — Engineer can do what Operator can. Full and Service are
// reserved rungs: nobody holds them without Mike's sign-off. FULL IS
// NOW HELD: Mike's 2027-01-02 sign-off (the first-user signup ruling)
// binds the first user to the Full rung — the roster's level is "full"
// exactly as the edge records it. Service stays reserved.
//
// No DOM, no fetching, no plant knowledge — wiring only, like the rest
// of the registry. The role is UI state; it never authorizes anything.

export const ROLES = ["viewer", "operator", "engineer", "full"] as const;
export type Role = (typeof ROLES)[number];

/** Inclusion chain: each rung carries the rungs to its left. */
export const RUNGS = ["view", "control", "configure", "full"] as const;
export type Rung = (typeof RUNGS)[number];

/** DESIGN §6.9 lists a fifth rung — Service (grey). It is NOT in the
 * inclusion chain: no shipped role sits on it, and its position relative
 * to the others is a reference-product detail we have not adopted.
 * Reserved, named here so the omission is a decision, not an oversight. */
export const RESERVED_RUNGS = ["service"] as const;

/** DESIGN §6.9 pill colors — chrome vocabulary, never data. */
export const RUNG_TONE: Record<Rung, "white" | "red" | "yellow" | "blue"> = {
  view: "blue",
  control: "yellow",
  configure: "red",
  full: "white",
};

/** The shipped roles on the ladder. Full joins when signup creates the
 * first user (Mike's 2027-01-02 ruling) — the reserved rung, spent on
 * that ONE name, and only while the roster is empty. */
export const ROLE_RUNG: Record<Role, Rung> = {
  viewer: "view",
  operator: "control",
  engineer: "configure",
  full: "full",
};

/** Capabilities gated on the ladder. Reads are the View rung's own
 * business — they are the shell, not a capability. */
export const CAPABILITY_RUNG = {
  "alarm:ack": "control",
  "alarm:resolve": "control",
  // O5: approving an ADVISORY recommendation is a decision — the Control
  // rung's business, same as ack/resolve. The edge decides FOR REAL
  // (write:alarms on the narrow path); this keeps the offered surface
  // honest (DESIGN #4: absent, never greyed — the button renders disabled
  // with its reason, because a vanished Approve is how people miss rows).
  "rec:approve": "control",
  "sim:run": "configure",
  // O7: placing/configuring devices and managing users is the Engineer's
  // job — the spec's own words ("the Engineer makes it placed and
  // configured"), the same rung as sim:run. The edge decides FOR REAL
  // (write:devices / write:users, both held by ops in policies.json);
  // this keeps the offered surface honest (absent, never greyed).
  "device:write": "configure",
  "user:write": "configure",
  // O7 #11: naming a room or a floor item is configure work — the same
  // rung as the writes above (Mike's ruling: display names are overrides
  // the engineer sets, the surface resolves). The edge decides FOR REAL
  // (write:names, held by ops in policies.json); this keeps the offered
  // surface honest (absent, never greyed).
  "name:write": "configure",
} as const;
export type Capability = keyof typeof CAPABILITY_RUNG;

/** True when the role's rung carries the capability's rung. */
export function can(role: Role, cap: Capability): boolean {
  return (
    RUNGS.indexOf(ROLE_RUNG[role]) >= RUNGS.indexOf(CAPABILITY_RUNG[cap])
  );
}

/** Map a wire-level label onto the ladder (m8 T3). The roster's levels
 * vocabulary ("viewer"/"operator"/"engineer" in users.json, plus "full"
 * — the level signup records for the first user) IS the ROLES list —
 * the session's level is the role scope, so there is no second mapping
 * table to keep in sync. An unknown or malformed label FAILS CLOSED to
 * viewer (same spirit as the default above): a roster that grows a
 * fifth level degrades the offered surface until it is mapped here — it
 * never crashes the screen and never guesses a rung upward. Trimming
 * mirrors the edge's own strip (the roster stores levels as given —
 * session.py strips before comparing); case-folding is extra leniency on
 * top, so a capitalized roster label still lands on its rung. Anything
 * unmapped fails closed either way. */
export function roleFromLevel(level: string): Role {
  const normalized = level.trim().toLowerCase();
  return ROLES.find((role) => role === normalized) ?? "viewer";
}

// --- the current role ----------------------------------------------------
// Module state, like the replay store: the role survives shell re-renders
// (the switcher re-renders, it never reloads). The default is the least
// privilege — fail-closed, same spirit as policies.json's default deny.

let current: Role = "viewer";

export function currentRole(): Role {
  return current;
}

export function setRole(role: Role): void {
  if (role === current) {
    return;
  }
  current = role;
  // Snapshot: a listener may unsubscribe while being notified.
  for (const fn of [...listeners]) {
    fn();
  }
}

type Listener = () => void;
const listeners = new Set<Listener>();

/** Subscribe to role changes — the shell re-renders on this. Returns the
 * unsubscribe. */
export function onRoleChange(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** Test-only: restore the fail-closed default (no notification — tests
 * own their listeners). */
export function resetRole(): void {
  current = "viewer";
}