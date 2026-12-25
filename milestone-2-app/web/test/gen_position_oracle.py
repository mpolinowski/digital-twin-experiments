"""Regenerate the position oracle for the N3 TS tests.

Python ``motion.py`` is the reference implementation of the motion
semantics; ``web/test/position.test.ts`` asserts the browser's pure
``positionAt()``/``wipAt()`` agree with it at every sample. The oracle
carries the full input chain — layout, events, derived samples — so the
TS suite needs neither Python nor the run dir at test time.

Sampling covers: a 2-minute grid over the whole span (coarse sweep),
every event timestamp (segment boundaries), each event ts minus
TRAVEL_MIN/2 (mid-window probes for any transit), and midpoints between
consecutive event ts (catches compressed windows).

Run from the milestone-2-app root:

    uv run python web/test/gen_position_oracle.py

Commit the result; regenerate after schedule/layout/motion changes.
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from milestone_2_app import motion, store, viewer  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]  # milestone-2-app/
OUT = pathlib.Path(__file__).with_name("position_oracle.json")

GRID_MIN = 2.0
TRAVEL_PROBE_MIN = motion.TRAVEL_MIN / 2.0

# Event types that contribute stops (motion._stops_from) — probes only
# make sense around these.
STOP_TYPES = ("entity_created", "entity_step_passed", "entity_packed", "order_shipped")


def sample_times(events: list[dict]) -> list:
    ts = [motion.parse_ts(e["at"]) for e in events]
    t0, t1 = min(ts), max(ts)
    times: set = set()

    steps = int((t1 - t0).total_seconds() // (GRID_MIN * 60)) + 1
    for k in range(steps + 1):
        t = t0 + timedelta(seconds=k * GRID_MIN * 60)
        if t <= t1:
            times.add(t)

    all_ts = sorted(set(ts))
    stop_ts = {motion.parse_ts(e["at"]) for e in events if e["type"] in STOP_TYPES}
    for t in all_ts:
        times.add(t)
        if t in stop_ts:
            times.add(t - timedelta(minutes=TRAVEL_PROBE_MIN))
    for a, b in zip(all_ts, all_ts[1:]):
        times.add(a + (b - a) / 2)
    return sorted(times)


def main() -> None:
    events = store.read_events(ROOT / "run")  # the committed evidence log
    paths = motion.build_paths(events)

    samples = []
    for t in sample_times(events):
        positions = {}
        for entity_id in sorted(paths):
            pos = motion.position_at(paths[entity_id], t)
            positions[entity_id] = None if pos is None else [pos[0], pos[1]]
        samples.append(
            {
                "t": t.isoformat(),
                "positions": positions,
                "wip": motion.wip_at(paths, t),
            }
        )

    payload = {"layout": viewer.layout_json(), "events": events, "samples": samples}
    OUT.write_text(
        json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    size_kb = OUT.stat().st_size // 1024
    print(f"wrote {OUT.name}: {len(samples)} samples x {len(paths)} entities ({size_kb} KB)")


if __name__ == "__main__":
    main()