// The lane mailbox (O6) — the surface's answer to "which lane is the
// fold rendering?". One writer (the header's lane pill, the simulator
// page's scenario toggles), many honest readers (the floor's poll, the
// alarms' scan, the P1 plan curve).
//
// Why a mailbox and not URL state: the shell has no router. The lane is
// a fact about ATTENTION — it changes on a click, not on a poll — the
// same discipline as scope.ts. The GATEWAY owns the wire truth
// (?lane=sim on the same /v1/ endpoints, read:sim at the edge); this
// module owns the UI truth between clicks. Neither pretends to be the
// other: the edge still decides FOR REAL (403/503 render by name), this
// mailbox only keeps the offered surface honest about what it asks for.
//
// No invalid state is reachable: a scenario exists only on the sim lane
// (the edge refuses scenario-without-lane=sim), so selectScenario()
// sets both in one gesture and setLane("physical") clears the scenario.

export type Lane = "physical" | "sim";

export type LaneListener = () => void;

let lane: Lane = "physical";
let scenario: string | null = null;
const listeners = new Set<LaneListener>();

export function getLane(): Lane {
  return lane;
}

export function getScenario(): string | null {
  return scenario;
}

/** True while the surface renders the sim lane (the header pill's state,
 * the alarms' named gap, the floor's poll branch — one source, no
 * duplicated "am I in sim?" logic scattered across packages). */
export function isSim(): boolean {
  return lane === "sim";
}

/** The header pill toggles. Going physical clears the scenario: a
 * scenario is a sim-lane fact, and carrying it across lanes would be
 * the exact invalid state the edge refuses. */
export function setLane(next: Lane): void {
  if (next === lane) {
    // Already on the lane; only a stray scenario needs clearing.
    if (next === "physical" && scenario !== null) {
      scenario = null;
      notify();
    }
    return;
  }
  lane = next;
  if (next === "physical") {
    scenario = null;
  }
  notify();
}

/** Pick a scenario: one gesture = "render the sim lane through this
 * scenario". Switches to the sim lane (the edge would refuse a
 * scenario-without-lane fold), and re-selecting the active scenario is a
 * no-op — the toggling-OFF path is clearScenario(), never a second click
 * here. Note the invariant this leans on: lane=physical ∧ scenario≠null
 * is unreachable (setLane clears it, this sets both), so the no-op test
 * is exactly "already on sim, already this scenario". */
export function selectScenario(slug: string): void {
  if (lane === "sim" && scenario === slug) return; // nothing changed
  lane = "sim";
  scenario = slug;
  notify();
}

/** Drop back to the baseline sim run (the toggle's OFF path). Stays on
 * the sim lane — the baseline IS a sim lane, just not a scenario one. */
export function clearScenario(): void {
  if (scenario === null) return;
  scenario = null;
  notify();
}

/** Subscribe to lane OR scenario changes — both facts re-thread every
 * fold. Snapshot: a listener may unsubscribe while being notified.
 * Returns the unsubscribe. */
export function onLaneChange(fn: LaneListener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function notify(): void {
  for (const fn of [...listeners]) {
    fn();
  }
}

/** Test-only: restore the fail-closed default (no notification — tests
 * own their listeners, same discipline as roles.ts). */
export function resetLane(): void {
  lane = "physical";
  scenario = null;
}