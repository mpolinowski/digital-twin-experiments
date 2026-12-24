"""Unit motion derived from canonical ERP events — nothing fabricated.

The ERP log records where a unit *is* (intake/enter/packed) and when it
left a zone (exit), never where it was in between. This module fills
that gap with the minimum honest assumptions:

- **dwell** at the unit's zone anchor between an arrival and its exit,
- **straight-line interpolation** between the zone anchors while in
  transit (the log has no lateral detail, so straight seams are the
  honest minimum — no fabricated paths),
- an ``intake`` doubles as the departure from the intake zone: the log
  has no exit event for the first zone, so that transit spans
  [intake, first enter],
- ``order.packed`` counts as arrival at the ``pack`` zone (same
  convention as the viewer State), and ``order.shipped`` is the floor
  exit for every unit of the order,
- after the last recorded stop a unit **parks** at its last anchor
  ("exit" does not move a unit — same semantics as the viewer State)
  until its order ships or the shift ends.

Zone anchors come from :mod:`.zones` (shared Blender layout), so the
motion lives exactly on the floor the twin renders.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterator

from .zones import MACHINES, UNIT_Z, ZONES, unit_anchor

# Stop kinds. "intake" and "exit" are departures: the unit leaves the
# recorded zone at that timestamp (intake = departure from the intake
# zone, see the module docstring).
_DEPARTURES = {"intake", "exit"}


@dataclass(frozen=True)
class UnitPath:
    """One tote's motion timeline, derived only from canonical events."""

    unit_id: str
    # (ts, kind, zone) in ts order; kind in intake/enter/exit/packed.
    stops: tuple[tuple[datetime, str, str], ...]
    floor_exit: datetime | None  # order.shipped, or None (still on floor)


def _stop_of(ev: dict) -> tuple[str, str] | None:
    """(kind, zone) for a unit-moving canonical event, or None."""
    event = ev.get("event")
    if event == "material.intake":
        return "intake", ev["zone"]
    if event == "unit.stage.enter":
        return "enter", ev["zone"]
    if event == "unit.stage.exit":
        return "exit", ev["zone"]
    if event == "order.packed":
        return "packed", "pack"
    return None


def build_paths(events: list[dict]) -> dict[str, UnitPath]:
    """Per-unit motion paths from the canonical event log.

    Events may arrive in any order (the adapter's malformed-line
    fallback can emit a late out-of-order ts); each unit's events are
    sorted by ts before building stops.
    """
    unit_events: dict[str, list[dict]] = defaultdict(list)
    unit_order: dict[str, str] = {}
    ship_times: dict[str, datetime] = {}

    for ev in events:
        event = ev.get("event")
        if event == "order.shipped":
            ship_times[ev["order_id"]] = datetime.fromisoformat(ev["ts"])
            continue
        unit_id = ev.get("unit_id")
        if unit_id is None or _stop_of(ev) is None:
            continue
        unit_events[unit_id].append(ev)
        unit_order.setdefault(unit_id, ev.get("order_id", ""))

    paths: dict[str, UnitPath] = {}
    for unit_id, evts in unit_events.items():
        evts.sort(key=lambda e: e["ts"])
        stops = tuple(
            (datetime.fromisoformat(e["ts"]), *_stop_of(e)) for e in evts
        )
        paths[unit_id] = UnitPath(
            unit_id=unit_id,
            stops=stops,
            floor_exit=ship_times.get(unit_order[unit_id]),
        )
    return paths


def position_at(
    path: UnitPath, t: datetime
) -> tuple[float, float, float] | None:
    """Anchor or interpolated position at time *t*.

    ``None`` when the unit is not on the floor (before its intake, or
    at/after its order's ship time).
    """
    stops = path.stops
    if not stops or t < stops[0][0]:
        return None
    if path.floor_exit is not None and t >= path.floor_exit:
        return None

    for (t0, kind0, zone0), (t1, _kind1, zone1) in zip(stops, stops[1:]):
        if not (t0 <= t < t1):
            continue
        if kind0 in _DEPARTURES:
            # In transit: straight line between the two anchors, so the
            # endpoints are exact and progress is monotonic per axis.
            a = unit_anchor(zone0, path.unit_id)
            b = unit_anchor(zone1, path.unit_id)
            frac = (t - t0).total_seconds() / (t1 - t0).total_seconds()
            return tuple(x + (y - x) * frac for x, y in zip(a, b))
        return unit_anchor(zone0, path.unit_id)  # dwelling

    # After the last stop: parked at the last anchor (an exit leaves
    # the unit at its last zone until the order ships, matching State).
    return unit_anchor(stops[-1][2], path.unit_id)


def zone_at(path: UnitPath, t: datetime) -> str | None:
    """Zone the unit belongs to at *t* (for color); None if off-floor.

    During a transit segment this is the target zone — the tote's color
    switches as it departs, so it reads as "heading to" that zone.
    """
    if position_at(path, t) is None:
        return None
    stops = path.stops
    for (t0, kind0, zone0), (t1, _kind1, zone1) in zip(stops, stops[1:]):
        if t0 <= t < t1:
            return zone1 if kind0 in _DEPARTURES else zone0
    return stops[-1][2]


def sample_times(
    t0: datetime, t1: datetime, dt_seconds: float
) -> Iterator[datetime]:
    """Sample times strictly inside (t0, t1) — viewer interpolation.

    The endpoints belong to the events themselves (exact anchor
    positions); this only fills the gap between two consecutive events.
    """
    steps = math.ceil((t1 - t0).total_seconds() / dt_seconds)
    for k in range(1, steps):
        yield t0 + timedelta(seconds=k * dt_seconds)


# Seam centerlines: the four legs of the factory flow. Endpoints are the
# parking-side points (zone center minus the machine offset), so tote
# anchors — zone anchor plus a small per-unit jitter — sit within a few
# decimetres of every seam.
SEAMS = (
    ("receiving", "cold_store"),
    ("cold_store", "process"),
    ("process", "pack"),
    ("pack", "ship"),
)


def park_point(zone_id: str) -> tuple[float, float, float]:
    """Zone anchor without per-unit jitter — the seam endpoint."""
    x, y, _ = ZONES[zone_id]
    dx, dy, _, _ = MACHINES[zone_id]
    return (x - dx * 0.9, y - dy * 0.9, UNIT_Z)


def conveyor_centerlines(
) -> list[tuple[str, list[tuple[float, float, float]]]]:
    """(conv_id, endpoints) per seam, for ``world/conveyors/<conv_id>``."""
    return [
        (f"{a}_to_{b}", [park_point(a), park_point(b)]) for a, b in SEAMS
    ]