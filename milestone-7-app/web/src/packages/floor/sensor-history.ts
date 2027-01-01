// The rail's sensor-tile history — a ring buffer over the readings the
// lane has actually carried since the tile appeared.
//
// WHY THIS EXISTS: the store keeps latest-wins (one value per metric),
// so a sparkline cannot fold a HISTORICAL series for a placed sensor
// the way the cold tile folds the event log — the history was never
// recorded. The hub's reading deltas arrive every sensor cycle, and
// the mailbox notifies on each; this buffer is the honest fold of what
// was observed WHILE THE SURFACE WAS WATCHING. Nothing here back-fills
// or interpolates: empty at first, growing a point per new instant,
// and the line only ever spans the window it was built from.
//
// LATEST-WINS BY INSTANT, THIRD COPY: the store enforces it, the hub
// enforces it, the mailbox enforces it — and so does this buffer
// (push() refuses a stamp that does not advance). A surface that keeps
// a stale value would be a fourth, wrong copy of the discipline.

/** One history point: an instant (ms since epoch) and the reading's
 * value at it. `at` is parsed from the hub's ISO stamp by the caller —
 * this module never re-parses a timestamp. */
export interface HistoryPoint {
  at: number;
  value: number;
}

export class SensorHistory {
  private points: HistoryPoint[] = [];

  /** The longest series kept — the oldest point falls off the front
   * once the buffer is full (the tile is a readout, not an archive). */
  readonly capacity: number;

  constructor(capacity: number) {
    this.capacity = capacity;
  }

  /** Record one observation. True when the point landed; false when
   * the stamp does not advance (a late-arriving or duplicate reading —
   * latest-wins, same rule as the store/hub/mailbox) or the inputs are
   * not finite numbers (a missing reading is not a zero). */
  push(at: number, value: number): boolean {
    if (!Number.isFinite(at) || !Number.isFinite(value)) return false;
    const last = this.points.at(-1);
    if (last !== undefined && at <= last.at) return false;
    this.points.push({ at, value });
    if (this.points.length > this.capacity) this.points.shift();
    return true;
  }

  /** The series as points (oldest first) — a copy, so a caller's draw
   * can never mutate the buffer. */
  snapshot(): HistoryPoint[] {
    return [...this.points];
  }

  get length(): number {
    return this.points.length;
  }

  clear(): void {
    this.points = [];
  }
}