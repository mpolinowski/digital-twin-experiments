// The scope mailbox (O5) — the surface's answer to "which object is the
// operator looking at?". One writer (the floor's pick seam, and the AI
// panel's own subject dropdown), many honest readers (the AI panel).
//
// Why this lives here and not in the replay store: the replay store is
// the log's projection — events, clock, badge — and changes on poll.
// Scope is a fact about ATTENTION: it changes on a click, not on a
// poll. One mailbox per fact, the replay store's discipline, at the
// chrome level (next to doorways.ts): this module knows no domain — the
// id it carries is data (PIN-001), never a name, and packages import it
// the way they import the registry.

export type ScopeListener = (entityId: string | null) => void;

let scope: string | null = null;
const listeners = new Set<ScopeListener>();

export function getScope(): string | null {
  return scope;
}

export function setScope(entityId: string | null): void {
  if (scope === entityId) return; // a no-op click notifies nobody
  scope = entityId;
  for (const fn of listeners) fn(entityId);
}

export function onScopeChange(fn: ScopeListener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Test-only: reset so suites don't leak into each other. Production
 * code never calls this. */
export function clearScope(): void {
  scope = null;
}