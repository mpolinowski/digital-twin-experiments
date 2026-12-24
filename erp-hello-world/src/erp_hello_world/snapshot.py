"""Fast-start snapshot: the projected state at a point in the shift.

A full replay re-logs every event from 09:00 on each launch — fine for
a 22-event hello-world, expensive for a real shift. A snapshot captures
the ``State`` projection at time T plus how many log lines it consumed;
a snapshot-started viewer restores that state, logs it once at T, and
replays only the tail.

Honest limits (documented, not hidden):

* Motion paths are still built from ALL events — a unit already
  mid-floor at T needs its full history to position correctly; the
  snapshot carries no geometry.
* The timeline starts at T — scrubbing before the snapshot shows
  nothing. The full history lives in ``events.jsonl`` and any
  full-replay ``.rrd``.
"""

from __future__ import annotations

import argparse
import json
import pathlib

from .adapter import read_events
from .state import State

SNAPSHOT_VERSION = 1
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def build_snapshot(events: list[dict], *, events_path: pathlib.Path,
                   at: str | None = None) -> dict:
    """Project ``events`` — all of them, or those with ``ts <= at`` —
    into a JSON-serializable snapshot dict.

    ``at`` compares as ISO-8601 UTC strings in the log's own shape
    (``2026-12-24T11:05:00+00:00``); the canonical log is uniform, so
    string comparison is chronological.
    """
    state = State()
    consumed = 0
    last_ts: str | None = None
    for event in events:
        if at is not None and event["ts"] > at:
            break
        state.apply(event)
        consumed += 1
        last_ts = event["ts"]
    return {
        "version": SNAPSHOT_VERSION,
        "events_path": str(events_path),
        "line_count": consumed,
        "last_ts": last_ts,
        "state": {
            "orders": {
                oid: {**row,
                      "units": sorted(row["units"]),
                      "packed": sorted(row["packed"])}
                for oid, row in state.orders.items()
            },
            "units": {uid: dict(row) for uid, row in state.units.items()},
            "throughput": dict(state.throughput),
            "alerts": [dict(a) for a in state.alerts],
        },
    }


def load_snapshot(path: pathlib.Path, events_path: pathlib.Path) -> dict:
    """Load + validate a snapshot against the event log it must fit."""
    snapshot = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if snapshot.get("version") != SNAPSHOT_VERSION:
        raise ValueError(
            f"unsupported snapshot version {snapshot.get('version')!r} "
            f"(expected {SNAPSHOT_VERSION})")
    if snapshot.get("events_path") != str(events_path):
        raise ValueError(
            f"snapshot was built from '{snapshot.get('events_path')}', "
            f"not '{events_path}' — rebuild it with erp-snapshot")
    return snapshot


def restore(snapshot: dict, events_count: int) -> tuple[State, int]:
    """Rebuild the ``State`` from a snapshot. Returns ``(state, consumed)``.

    A snapshot that consumed more lines than the log now has was built
    from a log that no longer exists — refuse instead of projecting
    state the log cannot back.
    """
    line_count = snapshot["line_count"]
    if line_count > events_count:
        raise ValueError(
            f"snapshot consumed {line_count} events but the log only "
            f"has {events_count} — the log was replaced; run a full "
            f"replay (or --fresh the adapter first)")
    state_data = snapshot["state"]
    state = State()
    for oid, row in state_data["orders"].items():
        state.orders[oid] = {**row, "units": set(row["units"]),
                             "packed": set(row["packed"])}
    for uid, row in state_data["units"].items():
        state.units[uid] = dict(row)
    state.throughput.update(state_data["throughput"])
    state.alerts.extend(state_data["alerts"])
    return state, line_count


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=pathlib.Path,
                        default=REPO_ROOT / "run" / "events.jsonl")
    parser.add_argument("--out", type=pathlib.Path,
                        default=REPO_ROOT / "run" / "snapshot.json")
    parser.add_argument("--at", default=None,
                        help="include events with ts <= --at, in the "
                             "log's own shape (…+00:00); default: all")
    args = parser.parse_args(argv)

    events = read_events(args.events)
    snapshot = build_snapshot(events, events_path=args.events, at=args.at)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, indent=2) + "\n",
                        encoding="utf-8")
    state = snapshot["state"]
    print(f"[snapshot] at {snapshot['last_ts']}: "
          f"orders={len(state['orders'])} units={len(state['units'])} "
          f"alerts={len(state['alerts'])} "
          f"events_consumed={snapshot['line_count']} -> {args.out}")


if __name__ == "__main__":
    main()