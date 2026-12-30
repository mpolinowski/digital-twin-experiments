// The P2 pop-up's violation window. /v1/alarms delivers EVERY violation
// the fold detected — by design, the route is the full truth and P9 (the
// alarm bell) is its full surface. A pop-up is a SUMMARY, though: the
// 2026-12-30 incident (632 overnight drift violations) turned every room
// click into a 632-chip wall that read like an error dump. This is the
// window contract: the first CAP rows in ROUTE ORDER — the route's order
// is the contract, and a second ordering authority invented client-side
// is how two surfaces drift apart — plus the honest count of what the
// window leaves out, pointing at P9 for the rest.
//
// Pure core for tests (project discipline); the DOM wiring lives in the
// P2 renderer in index.ts.

export const P2_VIOLATION_CAP = 10;

export interface ViolationWindow<T> {
  /** The rows to render, in route order. */
  shown: T[];
  /** Rows beyond the window. 0 = the whole list fits. */
  hidden: number;
}

export function violationWindow<T>(
  violations: readonly T[],
  cap: number = P2_VIOLATION_CAP,
): ViolationWindow<T> {
  if (violations.length <= cap) {
    return { shown: [...violations], hidden: 0 };
  }
  return { shown: violations.slice(0, cap), hidden: violations.length - cap };
}