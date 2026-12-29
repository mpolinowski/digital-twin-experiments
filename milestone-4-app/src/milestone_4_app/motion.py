"""Entity motion derived from the canonical event log — nothing fabricated.

The log records where an entity *is* (created at a step, passed a step,
packed, shipped, rejected/disposed) and never where it was in between.
This module fills that gap with the minimum honest assumptions:

- **dwell** at the zone anchor between consecutive stops,
- **straight-line interpolation** between zone anchors while in transit
  (the log has no lateral detail, so straight seams are the honest
  minimum — no fabricated paths),
- transit starts ``TRAVEL_MIN`` before the next stop's timestamp and
  always arrives exactly at it — arrival events are ground truth, the
  transit window is the assumption,
- ``entity_packed`` moves the CAN to pack (the box_out is already
  there — it was created at packing) and then takes the can off the
  floor — a boxed can is no longer an independent unit,
- ``order_shipped`` parks every box of the order at the ship anchor;
  boxes are finished good and are never consumed,
- **consumption is inferred, never logged**: the log records creation
  and passage but not transformation. An entity that is the
  ``parent_id`` of created children (crate -> fruit, fruit -> can)
  leaves the floor when its LAST child is created, and a can leaves
  the floor when it is packed. This is the only place the derivation
  goes beyond recorded facts, and it is bounded: it removes entities,
  never moves them,
- ``entity_rejected`` / ``entity_disposed`` take an entity off the
  floor; ``entity_reinstated`` puts it back (parked at its last stop),
- after the last stop an entity **parks** at its last anchor until the
  shift ends or it is consumed / disposed.

``cold_store`` never appears in entity motion: it is ambient in the
log (telemetry only — no entity event references it), so routing
entities through it would be fabricated motion.

Zone anchors come from :mod:`.zones`, so motion lives exactly on the
floor the twin renders.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator

from .zones import STEP_ZONE, UNIT_Z, ZONES, unit_anchor

# Minutes an entity spends walking between two zones. Step gaps in the
# log are ~20 min, so this reads as "wait at the station, then move".
# A gap shorter than TRAVEL_MIN compresses the transit proportionally
# (arrival timestamps are ground truth and must not be overshot).
TRAVEL_MIN = 5.0

# Seam legs of the plant flow: fruit dock->cut, cans canning->pack,
# boxes pack->load->ship. cold_store has no seam (ambient, no entities).
SEAMS = (
    ("dock", "cut"),
    ("cut", "canning"),
    ("canning", "pack"),
    ("pack", "load"),
    ("load", "ship"),
)


@dataclass(frozen=True)
class EntityPath:
    """One entity's motion timeline, derived only from canonical events."""

    entity_id: str
    kind: str
    # (ts, zone) arrivals in ts order.
    stops: tuple[tuple[datetime, str], ...]
    floor_exit: datetime | None  # rejected/disposed, or None (still on floor)


def parse_ts(value: str) -> datetime:
    """Parse an event timestamp, normalizing tz-aware values to naive UTC.

    The plant clock is tz-aware UTC going forward, but committed logs
    predate that and carry naive stamps (the convention — naive = UTC —
    is documented in schema.sql), and the M3 agent demo's resolutions
    carry tzinfo. Mixing kinds breaks every subtraction — including the
    per-entity sorts and the viewer's interpolation — so everything
    lands on one naive-UTC clock.
    """
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts


def _stops_from(ev: dict) -> tuple[tuple[str, str], ...]:
    """(entity_id, zone) pairs an event contributes — empty for the rest.

    One event may contribute several stops (order_shipped parks every
    box of the order at once).
    """
    etype = ev.get("type")
    payload = ev.get("payload", {})
    if etype in ("entity_created", "entity_step_passed"):
        zone = STEP_ZONE.get(payload.get("step"))
        if zone is None:
            return ()
        return ((payload["entity_id"], zone),)
    if etype == "entity_packed":
        # The can arrives at pack; the box_out is already there.
        return ((payload["can_id"], "pack"),)
    if etype == "order_shipped":
        return tuple(
            (box_id, "ship") for box_id in payload.get("box_out_ids", ())
        )
    return ()


def build_paths(events: list[dict]) -> dict[str, EntityPath]:
    """Per-entity motion paths from the canonical event log.

    Events arrive in log order (the store emits monotonically), but
    each entity's stops are sorted by ts anyway — a backdated injection
    (ts_desync) must not corrupt the timeline.
    """
    stops_by_entity: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    kinds: dict[str, str] = {}
    exits: dict[str, datetime] = {}
    # Inferred consumption: the log records creation and passage but not
    # transformation, so "when did this entity stop being an independent
    # floor unit" is derived here, never logged (module docstring). Both
    # maps only ever REMOVE entities; they never move them.
    consumed_by_parent: dict[str, datetime] = {}  # parent -> last child created
    packed_at: dict[str, datetime] = {}           # can -> entity_packed ts

    for ev in events:
        etype = ev.get("type")
        payload = ev.get("payload", {})
        ts = parse_ts(ev["at"])
        if etype == "entity_created":
            kinds[payload["entity_id"]] = payload.get("kind", "unknown")
            parent = payload.get("parent_id")
            if isinstance(parent, str) and parent:
                prev = consumed_by_parent.get(parent)
                if prev is None or ts > prev:
                    consumed_by_parent[parent] = ts
        elif etype == "entity_packed":
            can_id = payload.get("can_id")
            if isinstance(can_id, str) and can_id:
                packed_at[can_id] = ts
        for entity_id, zone in _stops_from(ev):
            stops_by_entity[entity_id].append((ts, zone))
        if etype in ("entity_rejected", "entity_disposed"):
            exits[payload["entity_id"]] = ts
        elif etype == "entity_reinstated":
            exits.pop(payload["entity_id"], None)

    paths: dict[str, EntityPath] = {}
    for entity_id, stops in stops_by_entity.items():
        stops.sort(key=lambda stop: stop[0])
        # Exit precedence: explicit reject/dispose (popped by reinstate)
        # wins; otherwise inferred consumption — last-child-created for a
        # parent, packed-at for a can.
        floor_exit = (
            exits.get(entity_id)
            or consumed_by_parent.get(entity_id)
            or packed_at.get(entity_id)
        )
        paths[entity_id] = EntityPath(
            entity_id=entity_id,
            kind=kinds.get(entity_id, "unknown"),
            stops=tuple(stops),
            floor_exit=floor_exit,
        )
    return paths


def _transit_window(t0: datetime, t1: datetime) -> tuple[datetime, float]:
    """(move_start, travel_seconds) for the segment t0 -> t1.

    Transit occupies the last ``TRAVEL_MIN`` before t1 (or the whole
    gap when the gap is shorter), so the entity arrives exactly at t1.
    """
    gap_s = (t1 - t0).total_seconds()
    travel_s = min(TRAVEL_MIN * 60.0, gap_s)
    return t1 - timedelta(seconds=travel_s), travel_s


def position_at(
    path: EntityPath, t: datetime
) -> tuple[float, float, float] | None:
    """Anchor or interpolated position at time *t*.

    ``None`` when the entity is not on the floor (before its first
    stop, or rejected/disposed at/after its floor exit).
    """
    stops = path.stops
    if not stops or t < stops[0][0]:
        return None
    if path.floor_exit is not None and t >= path.floor_exit:
        return None

    for (t0, zone0), (t1, zone1) in zip(stops, stops[1:]):
        if not (t0 <= t < t1):
            continue
        if zone0 == zone1:
            return unit_anchor(zone0, path.entity_id)  # dwelling
        move_start, travel_s = _transit_window(t0, t1)
        if t < move_start:
            return unit_anchor(zone0, path.entity_id)  # waiting at station
        frac = (t - move_start).total_seconds() / travel_s
        a = unit_anchor(zone0, path.entity_id)
        b = unit_anchor(zone1, path.entity_id)
        return tuple(x + (y - x) * frac for x, y in zip(a, b))

    # After the last stop: parked at the last anchor until the shift
    # ends or the entity is disposed.
    return unit_anchor(stops[-1][1], path.entity_id)


def zone_at(path: EntityPath, t: datetime) -> str | None:
    """Zone the entity belongs to at *t* (for WIP counts); None off-floor.

    During a transit segment this is the TARGET zone once the entity is
    moving — it reads as "heading to" that zone, same convention as the
    erp leg.
    """
    if position_at(path, t) is None:
        return None
    stops = path.stops
    for (t0, zone0), (t1, zone1) in zip(stops, stops[1:]):
        if t0 <= t < t1:
            if zone0 == zone1:
                return zone0
            move_start, _ = _transit_window(t0, t1)
            return zone1 if t >= move_start else zone0
    return stops[-1][1]


def wip_at(paths: dict[str, EntityPath], t: datetime) -> dict[str, int]:
    """Entity counts per zone at *t* — the WIP bars, derived only from paths."""
    counts: dict[str, int] = defaultdict(int)
    for path in paths.values():
        zone = zone_at(path, t)
        if zone is not None:
            counts[zone] += 1
    return dict(counts)


def sample_times(
    t0: datetime, t1: datetime, dt_seconds: float
) -> Iterator[datetime]:
    """Sample times strictly inside (t0, t1) — viewer interpolation.

    The endpoints belong to the events themselves (exact anchor
    positions); this only fills the gap between two consecutive events
    so entities travel instead of teleporting.
    """
    steps = math.ceil((t1 - t0).total_seconds() / dt_seconds)
    for k in range(1, steps):
        yield t0 + timedelta(seconds=k * dt_seconds)


def conveyor_centerlines(
) -> list[tuple[str, list[tuple[float, float, float]]]]:
    """(conv_id, endpoints) per seam, for ``world/conveyors/<conv_id>``.

    Endpoints are the zone anchors at UNIT_Z — with no machine boxes on
    this floor, centre-to-centre is honest.
    """
    return [
        (
            f"{a}_to_{b}",
            [(*ZONES[a][:2], UNIT_Z), (*ZONES[b][:2], UNIT_Z)],
        )
        for a, b in SEAMS
    ]