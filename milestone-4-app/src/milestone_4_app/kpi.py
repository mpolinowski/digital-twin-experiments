"""KPI service (3.3): derived, read-only, pure folds of (events, t).

Every number here is a pure function of the canonical log — same log in,
same number out, no clock reads, no network, no mutation. That is the
scrub-safe contract: the KPI sidecar can be regenerated from the log alone,
and a reviewer can recompute any figure by hand from the cited records.

Declared definitions (the log is the only source — nothing is invented):

**Cycle time** — per step: the first material event at the step
(``entity_created`` / ``entity_step_passed`` with ``payload.step``) to the
floor's own ``count_checked`` for that step. Declared boundary steps
(``shipped``) have no material events; their window opens at
``order_shipped``. Order level: first ``entity_created`` to
``order_shipped`` (production) and to ``cycle_closed`` (order cycle).

**WIP age** — at time t: every flow entity (kinds the hierarchy attaches
to steps — ``statemachine.flow_kinds``, one derivation, two consumers)
that was created at or before t and is not yet complete. Completion is
declared per kind, each rule citing the floor's own records:

- ``box_in``    → complete at its order's ``quality`` count (its contents
                  are extracted and counted downstream of the box)
- ``pineapple`` → complete at its order's ``cut`` count (the cut boundary
                  is where the fruit batch is accounted for)
- ``can``       → complete at its order's ``packing`` count (the pack
                  boundary is where the can batch is accounted for)
- ``box_out``   → complete at ``order_shipped`` (it IS the shipping unit)
- anything else → complete at the order's ``cycle_closed`` (the order's
                  end closes everything left open)

Rejected/disposed entities are SCRAP, not WIP — excluded (their position
is frozen by the entity index; they left the flow, not through it).

**Gate pass rates** — ``inspection_recorded`` grouped by step: passed /
total, plus the overall rate. The gate is the floor's own verdict; the
twin only counts it.

**OEE** — availability x performance x quality, at order level:

- availability = (production window - downtime) / production window,
  where the production window is first ``entity_created`` to
  ``order_shipped`` and downtime is the time any work-center spent in a
  down state per the C2 fold (no second state derivation — no drift).
- performance = total ``counted`` / total ``expected`` across every
  ``count_checked``. The log declares NO takt time or ideal cycle time,
  so the honest substitute is the floor's own batch declaration: what the
  floor expected vs what the floor counted. A future log carrying a
  declared takt would replace this term; until then this is it.
- quality = gate passes / gate total (above).

Per-center availability: busy minutes (C2 fold history) over planned
minutes (the step's cycle window). A zero-width window (an event pair
inside the log's 1-minute granularity — the clean shift's quality step
opens and closes in the same minute) yields ``null`` with a reason, not
a fabricated 1.0: the twin reports what it knows, including the edges of
what it knows.

**Material fulfillment** (m8 T4, Mike's metric 2026-12-30) — ``box_out``
entities that passed an inspection gate ÷ ``box_in`` entities received,
at time t. "Shipped at the gate" is the gate's verdict (``gate=pass`` in
``inspection_recorded``), counted once per box at its FIRST pass. The
ratio is NOT a 0..1 fulfillment rate and does not pretend to be: raw-
material boxes received and finished boxes shipped are different units
(the PoC log receives 2 boxes of pineapples, ships 4 finished boxes —
emergency stock bridges the gap and is not counted as received). The
basis string carries that caveat into the payload; the tile says what it
measures where the eye lands. An incoming/shipped-orders RATIO would
need an order stream — a separate emitter-scope decision, named so it
doesn't leak in. Both folds read the twin's EVENT STREAM — the canonical
log plus the live lane when the API is wired to one — and normalize
every stamp as they read it: the two lanes' stamp vocabularies differ
(naive, minute-granular vs aware, microsecond), and text-comparing them
is a lie. The payload's stamps speak ONE naive vocabulary, at whatever
resolution the records arrived with.

**Windowed throughput** (m8 T4, roll-in Main 4) — the same box traffic
as cumulative ramps per selector window (24 h / 6 h / 1 h / 30 m /
10 m / 1 m), one fold for every window so the client never re-derives a
count: each point carries the cumulative boxes received and shipped
inside the window, plus its elapsed ``minutes`` from the window's start
(the client draws geometry, never timestamp math). Bucket counts are
adaptive — the largest divisor of the window that is at most 12 — so
every edge lands on an exact minute: the log's vocabulary is
minute-granularity, and a fold that reports half-minutes invents
precision the log never had. A flat ramp says "nothing happened in this
window" — honest, never a fabricated rate. §5's throughput idiom is the
cumulative ramp; the banded-timeseries grammar supplies its own
vocabulary where the data has honest thresholds (this one does not — no
limit band is invented).

Nulls are first-class: any ratio without a positive denominator is
``None`` + a declared reason. The twin never rounds a zero into a one.

Scope: one order per log (declared; a second order id is a loud
``KpiError`` — the KPI contract is per-order and the fold would have to
guess how to split shared events).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import energy, hierarchy, statemachine
from .statemachine import StateError
from .store import iter_jsonl

# ---------------------------------------------------------------------------
# declared WIP completion rules (kind -> completing record; see module doc)
# ---------------------------------------------------------------------------
WIP_COMPLETE_AT_COUNT = {
    "box_in": "quality",
    "pineapple": "cut",
    "can": "packing",
}
WIP_SHIPPED_KIND = "box_out"     # complete at order_shipped
WIP_CLOSES_AT_CYCLE = True       # any other flow kind closes at cycle_closed


class KpiError(ValueError):
    """The log cannot yield an honest KPI — broken refs or scope drift."""


def _ts(value: str) -> datetime:
    """Parse an ISO-8601 stamp; naive stamps normalize to UTC.

    The log's stamps are naive ISO; an as_of from a caller may carry a
    timezone. Subtracting an aware stamp from a naive one is a
    TypeError, and comparing them as strings is a lie whenever the
    formats diverge ("…T06:00:00+01:00" sorts after "…T05:30:00" as
    text but is earlier as an instant). Normalize, then measure.
    """
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp


def _minutes(later: str, earlier: str) -> float:
    return (_ts(later) - _ts(earlier)).total_seconds() / 60.0


# ---------------------------------------------------------------------------
# the fold inputs — read once, derive everything
# ---------------------------------------------------------------------------
def _order_ids(records: list[tuple[int, dict]]) -> set[str]:
    orders = set()
    for _, rec in records:
        payload = rec.get("payload") or {}
        if payload.get("order_id"):
            orders.add(payload["order_id"])
    if len(orders) > 1:
        raise KpiError(f"log carries {len(orders)} order ids "
                       f"{sorted(orders)} — the KPI contract is per-order; "
                       f"split the log or fold one order at a time")
    if not orders:
        raise KpiError("log carries no order id — nothing to measure")
    return orders


def _first_material_at_step(records: list[tuple[int, dict]],
                            step: str) -> tuple[str, int] | None:
    """First (ts, line) of entity_created/entity_step_passed at step."""
    for line, rec in records:
        payload = rec.get("payload") or {}
        if rec.get("type") in ("entity_created", "entity_step_passed") \
                and payload.get("step") == step:
            return rec["at"], line
    return None


def _count_at_step(records: list[tuple[int, dict]],
                   step: str) -> tuple[str, int, dict] | None:
    for line, rec in records:
        payload = rec.get("payload") or {}
        if rec.get("type") == "count_checked" and payload.get("step") == step:
            return rec["at"], line, payload
    return None


def cycle_times(records: list[tuple[int, dict]],
                tree: dict) -> dict:
    """Per-step and order-level cycle times, each with its evidence refs."""
    # Steps come from the hierarchy's own derivation (step -> center),
    # plus the declared boundary steps — never a hard-coded list.
    steps = sorted(set(hierarchy.step_center_map(tree))
                   | set(tree.get("boundary_steps") or {}))
    boundary = set(tree.get("boundary_steps") or {})
    per_step: dict[str, dict] = {}
    for step in steps:
        count = _count_at_step(records, step)
        if count is None:
            continue                      # step never reconciled: no window
        end, end_line, payload = count
        start = None
        if step in boundary:
            shipped = next((rec for _, rec in records
                            if rec.get("type") == "order_shipped"), None)
            if shipped is not None:
                start = (shipped["at"], 0, shipped.get("event_id"))
        else:
            first = _first_material_at_step(records, step)
            if first is not None:
                start = (first[0], first[1], None)
        if start is None:
            continue                      # no opening signal: no honest window
        per_step[step] = {
            "start": start[0], "end": end,
            "minutes": round(_minutes(end, start[0]), 1),
            "boundary": step in boundary,
            "evidence": {"start_line": start[1], "end_line": end_line,
                         "start_event_id": start[2],
                         "end_event_id": _event_id_at(records, end_line)},
        }

    first_created = min((rec["at"] for _, rec in records
                         if rec.get("type") == "entity_created"),
                        default=None)
    shipped_rec = next((rec for _, rec in records
                        if rec.get("type") == "order_shipped"), None)
    closed_rec = next((rec for _, rec in records
                       if rec.get("type") == "cycle_closed"), None)
    order_level = {
        "first_material_at": first_created,
        "shipped_at": shipped_rec["at"] if shipped_rec else None,
        "cycle_closed_at": closed_rec["at"] if closed_rec else None,
        "production_minutes": (
            round(_minutes(shipped_rec["at"], first_created), 1)
            if shipped_rec and first_created else None),
        "order_minutes": (
            round(_minutes(closed_rec["at"], first_created), 1)
            if closed_rec and first_created else None),
    }
    return {"per_step": per_step, "order": order_level}


def _event_id_at(records: list[tuple[int, dict]], line: int) -> str | None:
    for n, rec in records:
        if n == line:
            return rec.get("event_id")
    return None


# ---------------------------------------------------------------------------
# WIP — declared completion rules over the entity index
# ---------------------------------------------------------------------------
def wip_at(records: list[tuple[int, dict]], tree: dict, t: str) -> dict:
    """WIP count + oldest age at time t. Pure: same (log, t) in, same out."""
    # t is a caller-supplied ISO stamp; the log's stamps are naive ISO.
    # Parse BOTH sides once and compare instants — raw string comparison
    # only works while every format happens to match, and _minutes()
    # would TypeError on a mixed naive/aware pair.
    cutoff = _ts(t)
    flows = statemachine.flow_kinds(tree)
    index = hierarchy.EntityIndex()
    counts_by_step_order: dict[tuple[str, str], str] = {}   # (order, step) -> ts
    shipped_at: str | None = None
    closed_at: str | None = None

    for line, rec in records:
        etype = rec.get("type")
        payload = rec.get("payload") or {}
        index.ingest(rec, line)
        if etype == "count_checked":
            counts_by_step_order[(payload.get("order_id"), payload.get("step"))] = \
                rec["at"]
        elif etype == "order_shipped":
            shipped_at = rec["at"]
        elif etype == "cycle_closed":
            closed_at = rec["at"]

    def complete_at(row: hierarchy.EntityRow) -> str | None:
        """The declaring record that completes this entity, or None."""
        order = row.order_id
        if order is None:
            return closed_at             # no lineage: the order's end closes it
        step = WIP_COMPLETE_AT_COUNT.get(row.kind)
        if step is not None:
            done = counts_by_step_order.get((order, step))
            if done is not None:
                return done
        if row.kind == WIP_SHIPPED_KIND and shipped_at is not None:
            return shipped_at
        if WIP_CLOSES_AT_CYCLE:
            return closed_at
        return None

    wip = []
    by_line = dict(records)
    for row in index.entities.values():
        if row.kind not in flows:
            continue
        if row.ended:
            continue                     # scrap left the flow, not through it
        rec = by_line.get(row.created_line)
        created = ((rec or {}).get("payload") or {}).get("created_at") \
            or (rec or {}).get("at")
        if created is None or _ts(created) > cutoff:
            continue
        done = complete_at(row)
        if done is not None and _ts(done) <= cutoff:
            continue                     # complete at or before t
        wip.append({"entity_id": row.entity_id, "kind": row.kind,
                    "created_at": created,
                    "age_minutes": round(_minutes(t, created), 1)})
    wip.sort(key=lambda e: (-e["age_minutes"], e["entity_id"]))
    return {
        "as_of": t,
        "count": len(wip),
        "oldest": wip[0] if wip else None,
        "entities": wip,
    }


# ---------------------------------------------------------------------------
# gates — the floor's own verdicts, counted
# ---------------------------------------------------------------------------
def gate_pass_rates(records: list[tuple[int, dict]]) -> dict:
    per_step: dict[str, dict] = {}
    passed_total = total = 0
    for _, rec in records:
        if rec.get("type") != "inspection_recorded":
            continue
        payload = rec.get("payload") or {}
        step = payload.get("step") or "?"
        bucket = per_step.setdefault(step, {"passed": 0, "total": 0})
        bucket["total"] += 1
        total += 1
        if payload.get("gate") == "pass":
            bucket["passed"] += 1
            passed_total += 1
    for bucket in per_step.values():
        bucket["rate"] = (bucket["passed"] / bucket["total"]
                          if bucket["total"] else None)
    return {
        "per_step": dict(sorted(per_step.items())),
        "overall": {"passed": passed_total, "total": total,
                    "rate": passed_total / total if total else None},
    }


# ---------------------------------------------------------------------------
# material fulfillment (m8 T4) — boxes shipped at the gate ÷ boxes received
# ---------------------------------------------------------------------------
# Mike's metric (2026-12-30, twice over: m7 roll-in Main 1 + m8 T4). The
# counts ride the log's own vocabulary — ``box_in``/``box_out`` entities in
# ``entity_created``, gate passes in ``inspection_recorded`` — so the fold
# invents nothing: same log in, same ratio out, no clock, no network.
#
# The basis is declared because the ratio is NOT a 0..1 fulfillment rate
# and never pretends to be: raw-material boxes received and finished boxes
# shipped are different units (the PoC log receives 2 boxes of pineapples
# and ships 4 finished boxes — emergency stock bridges the gap). The tile
# says what it measures where the eye lands; the basis string carries the
# caveat into the payload.
#
# The basis names the EVENT STREAM, not "the canonical log": the snapshot
# machinery (server._read_log) merges the live lane into every fold's
# input when the API is wired to one, so the honest description of what
# these counts fold is canonical log + live lane. A basis that claimed
# otherwise would be the payload lying about its own provenance.
FULFILLMENT_BASIS = (
    "material fulfillment — box_out entities that passed an inspection "
    "gate ÷ box_in entities received; both counts folded from the twin's "
    "event stream — the canonical log plus the live lane when the API is "
    "wired to one (entity_created kinds box_in/box_out, gate passes from "
    "inspection_recorded gate=pass); single-order contract; a ratio above "
    "1.0 is possible — finished boxes and raw-material boxes are different "
    "units, and emergency stock is not counted as received"
)

# The windowed throughput chart's selector (m8 T4 / roll-in Main 4):
# 24 h / 6 h / 1 h / 30 m / 10 m / 1 m, in minutes, widest first. The
# chart is a cumulative ramp (§5's throughput idiom) per window — the
# backend folds every window in one pass so the client never re-derives a
# count (the rejected (b) variant: UI-side windowed counts over the event
# tail duplicate the fold, and two sources of truth for one fact is how
# numbers drift).
THROUGHPUT_WINDOW_MINUTES = (1440, 360, 60, 30, 10, 1)
_THROUGHPUT_MAX_BUCKETS = 12  # drawing choice, not a contract — see below


def _bucket_count(minutes: int) -> int:
    """Buckets for a window: the largest divisor of ``minutes`` that is at
    most 12.

    A fixed 12-bucket grid would emit sub-minute edge stamps for windows
    that don't divide by 12 (a 30 m window buckets at 2.5 m — edges like
    "09:38:30"). The log's own vocabulary is minute-granularity, and a
    fold that reports half-minutes invented precision the log never had.
    Divisor buckets land every edge exactly on a minute: 30 m buckets at
    5 m, 10 m at 1 m, 1 m at 1 m (two points — start and as_of). Fewer,
    honest points beat twelve fabricated ones.
    """
    for n in range(_THROUGHPUT_MAX_BUCKETS, 0, -1):
        if minutes % n == 0:
            return n
    return 1  # unreachable for positive ints (1 always divides); belt-and-braces


def _stamp(dt: datetime) -> str:
    """A window stamp in the log's own naive-ISO vocabulary.

    _ts() normalizes to UTC for MEASURING; output must match the log's
    stamps ("2026-12-25T07:12:00", no suffix) or two problems ride along:
    the payload's stamps drift format from everything else, and string
    comparisons against the log's stamps become format-dependent lies
    (an event exactly at a window's start edge would compare wrong).
    """
    return dt.replace(tzinfo=None).isoformat()


def _box_events(records: list[tuple[int, dict]], t: str | None,
                ) -> tuple[dict[str, str], dict[str, str]]:
    """The box traffic up to t: (received, shipped) entity -> at.

    received: every ``box_in`` entity_created. shipped: every ``box_out``
    entity that passed AN inspection gate — "shipped at the gate" is the
    gate's verdict, not the packing line's opinion. A box that was created
    but never passed is not shipped; a box that passed twice (packing,
    then loading) counts once, at its FIRST pass — the ramp steps when the
    box becomes shippable, not when it is loaded twice.

    Stamps are normalized as they are read (``_stamp(_ts(at))``): the
    snapshot merges two lanes whose stamp vocabularies differ — the
    canonical log's naive minute-granular stamps and the live lane's
    aware microsecond ones — and comparing those as TEXT is the
    format-dependent lie ``_ts`` exists to prevent (an aware record sorts
    past its own naive edge; a microsecond tail sorts past the window's
    last edge and drops out of it). Normalize, then compare: instants,
    not strings. The stamps stored here are the normalized ones, so the
    fold's output speaks ONE vocabulary — naive ISO, at whatever
    resolution the record arrived with.
    """
    t_norm = _stamp(_ts(t)) if t is not None else None
    box_in: dict[str, str] = {}
    box_out: dict[str, str] = {}
    gate_pass_at: dict[str, str] = {}
    for _, rec in records:
        at = _stamp(_ts(rec["at"]))
        if t_norm is not None and at > t_norm:
            continue
        rtype = rec.get("type")
        payload = rec.get("payload") or {}
        if rtype == "entity_created":
            kind = payload.get("kind")
            entity_id = payload.get("entity_id")
            if not entity_id:
                continue
            if kind == "box_in":
                box_in.setdefault(entity_id, at)
            elif kind == "box_out":
                box_out.setdefault(entity_id, at)
        elif rtype == "inspection_recorded" and payload.get("gate") == "pass":
            entity_id = payload.get("entity_id")
            if entity_id:
                gate_pass_at.setdefault(entity_id, at)
    shipped = {eid: gate_pass_at[eid] for eid in box_out if eid in gate_pass_at}
    return box_in, shipped


def material_fulfillment(records: list[tuple[int, dict]], *,
                         t: str | None = None) -> dict:
    """Boxes shipped at the gate ÷ boxes received, at time t.

    Pure fold of the twin's event stream — the canonical log plus the
    live lane when the API is wired to one (the snapshot machinery merges
    them before any fold sees a record). Same discipline as every fold
    here: no clock reads, no network, no mutation. The single-order
    contract is honored by the same loud guard the rest of the KPI
    surface uses — a second order id raises KpiError, and an
    incoming/shipped-orders RATIO would need an order stream: a separate
    emitter-scope decision, named here so it doesn't leak in (m7 roll-in
    Main 1 constraint).
    """
    _order_ids(records)  # scope guard (loud) — per-order contract
    if t is None:
        t = records[-1][1]["at"]
    t = _stamp(_ts(t))  # the fold's own vocabulary — see _stamp
    box_in, shipped = _box_events(records, t)
    received = len(box_in)
    shipped_n = len(shipped)
    if received == 0:
        # Never a zero standing in for a denominator that never arrived —
        # the energy tile's discipline (a ratio without a denominator is
        # not 0, it is undefined, and the reason names the missing piece).
        tail = (f" — {shipped_n} box(es) shipped so far"
                if shipped_n else "")
        return {"available": False,
                "reason": f"no boxes received yet — fulfillment has no "
                          f"denominator{tail}"}
    counted = sorted([*box_in.values(), *shipped.values()])
    return {
        "available": True,
        "ratio": round(shipped_n / received, 4),
        "received": received,
        "shipped": shipped_n,
        "basis": FULFILLMENT_BASIS,
        "first_at": counted[0],
        "last_at": counted[-1],
    }


def throughput_windows(records: list[tuple[int, dict]], *,
                       t: str | None = None,
                       windows: tuple[int, ...] = THROUGHPUT_WINDOW_MINUTES,
                       ) -> dict:
    """The windowed throughput chart's data — cumulative ramps per window.

    One fold, every selector window: for each window length, cumulative
    boxes received and shipped from the window's start up to each bucket
    edge, the last edge exactly at as_of. Each point carries its elapsed
    ``minutes`` from the window's start, so the client draws geometry
    without doing ANY timestamp math (T4's discipline: the web renders
    what arrives; the fold owns the arithmetic).

    Bucket counts are adaptive (``_bucket_count``): every edge lands on
    an exact minute, because the log's vocabulary is minute-granularity
    and a fold that reports half-minutes invents precision the log never
    had. A flat ramp says "nothing happened in this window" — honest,
    never a fabricated rate.
    """
    _order_ids(records)  # same per-order contract as the fulfillment fold
    if t is None:
        t = records[-1][1]["at"]
    # One vocabulary for the whole fold — edges, ``end`` and ``as_of``
    # alike: the live lane's stamps arrive aware with microseconds, the
    # canonical log's naive at minute granularity, and the window's last
    # point must equal ``end`` EXACTLY (the chart's now-marker sits
    # there). Normalize once, at the entry, and every comparison below
    # is instants, not text.
    t = _stamp(_ts(t))
    box_in, shipped = _box_events(records, None)  # the full traffic; windows slice it
    out_windows = []
    for minutes in windows:
        start_dt = _ts(t) - timedelta(minutes=minutes)
        start = _stamp(start_dt)
        buckets = _bucket_count(minutes)
        # minutes % buckets == 0 by construction (_bucket_count), so the
        # elapsed coordinate is exact integer arithmetic — no float dust
        # in the payload's coordinates.
        points = []
        for k in range(buckets + 1):
            point_dt = start_dt + timedelta(minutes=minutes * k // buckets)
            point_at = _stamp(point_dt)
            received = sum(1 for at in box_in.values()
                           if start <= at <= point_at)
            shipped_n = sum(1 for at in shipped.values()
                            if start <= at <= point_at)
            points.append({"at": point_at, "minutes": minutes * k // buckets,
                           "received": received, "shipped": shipped_n})
        out_windows.append({"minutes": minutes, "start": start, "end": t,
                            "points": points})
    return {"as_of": t, "windows": out_windows}


# ---------------------------------------------------------------------------
# OEE — availability x performance x quality, off the same fold
# ---------------------------------------------------------------------------
def oee(records: list[tuple[int, dict]], tree: dict,
        cycles: dict, gates: dict) -> dict:
    order = cycles["order"]
    prod_start, prod_end = order["first_material_at"], order["shipped_at"]
    if prod_start is None or prod_end is None:
        return {"availability": None, "performance": None, "quality": None,
                "oee": None,
                "reason": "no production window (missing first material "
                          "event or order_shipped)"}

    # Downtime: time any work-center spent down, per the C2 fold. One
    # state derivation — the KPI does not re-derive machine state.
    # A down span runs from its declaring transition to the next one (or,
    # still down, to the window's end); spans are clipped to the window.
    machine_events = statemachine.derive_machine_events(records, tree)
    fold = statemachine.fold(machine_events, statemachine.machines_in(tree))
    downtime = 0.0
    for run in fold.machines.values():
        history = run.history
        for i, entry in enumerate(history):
            if not entry["state"].startswith("down_"):
                continue
            span_start = max(entry["ts"], prod_start)
            # ISO strings in one log sort lexicographically — the log's own
            # clock, no timezone arithmetic to get wrong.
            span_end = (history[i + 1]["ts"] if i + 1 < len(history)
                        else prod_end)
            span_end = min(span_end, prod_end)
            if span_end > span_start:
                downtime += _minutes(span_end, span_start)
    window = _minutes(prod_end, prod_start)
    availability = ((window - downtime) / window
                    if window > 0 else None)

    # Performance: the floor's own batch declaration (see module doc).
    counted = expected = 0
    for _, rec in records:
        if rec.get("type") == "count_checked":
            payload = rec.get("payload") or {}
            counted += payload.get("counted", 0)
            expected += payload.get("expected", 0)
    performance = counted / expected if expected else None

    quality = gates["overall"]["rate"]
    oee_value = (availability * performance * quality
                 if availability is not None and performance is not None
                 and quality is not None else None)

    per_center = _per_center_availability(records, tree, cycles, fold)
    return {
        "availability": round(availability, 4) if availability is not None else None,
        "performance": round(performance, 4) if performance is not None else None,
        "quality": round(quality, 4) if quality is not None else None,
        "oee": round(oee_value, 4) if oee_value is not None else None,
        "detail": {
            "window_minutes": round(window, 1),
            "downtime_minutes": round(downtime, 1),
            "performance_basis": "count_checked counted/expected "
                                 "(floor-declared batches; no takt time in log)",
            "counted": counted, "expected": expected,
        },
        "per_center_availability": per_center,
    }


def _per_center_availability(records, tree, cycles, fold) -> dict:
    """Busy (C2 fold) / planned (step cycle window) per work-center."""
    center_by_step = hierarchy.step_center_map(tree)
    out: dict[str, dict | float | None] = {}
    for step, center in sorted(center_by_step.items()):
        window = cycles["per_step"].get(step)
        run = fold.machines.get(center)
        if window is None or run is None:
            continue
        planned = window["minutes"]
        if planned <= 0:
            out[center] = {"availability": None, "step": step,
                           "reason": "zero-width window at log granularity"}
            continue
        busy = _busy_minutes(run.history)
        out[center] = {"availability": round(min(busy / planned, 1.0), 4),
                       "step": step,
                       "busy_minutes": round(busy, 1),
                       "planned_minutes": planned}
    return out


def _busy_minutes(history: list[dict]) -> float:
    """Up-and-busy minutes across the fold history (last span open-ended)."""
    busy = 0.0
    for i, entry in enumerate(history):
        if entry["state"] != "up_and_busy":
            continue
        end = history[i + 1]["ts"] if i + 1 < len(history) else None
        if end is None:
            # Still busy at the fold's end: the caller clips to the window;
            # here the span is open, so it contributes nothing measurable.
            continue
        busy += _minutes(end, entry["ts"])
    return busy


# ---------------------------------------------------------------------------
# the pure entry point
# ---------------------------------------------------------------------------
TARIFF_EUR_PER_KWH = 0.24  # named billing assumption — a constant, not a knob


def energy_summary(energy_records: list[dict] | None, *,
                   as_of: str | None = None) -> dict:
    """The fifth fold: what the virtual meter says about the plant day.

    Sums the sidecar's readings at or before ``as_of`` (ISO stamps sort
    lexicographically — the log's own clock, same discipline as the rest
    of this module). No sidecar or no readings = an honest unavailable,
    never a zero: a missing stream is not a zero-energy plant.

    The numbers are MODELED (see energy.py's BASIS) — the summary carries
    the label so no consumer can render a virtual meter's estimate as if
    a submeter produced it.
    """
    if energy_records is None:
        return {"available": False,
                "reason": "no energy sidecar configured — start the twin "
                          "with --energy-log (write one with m4-energy)"}
    if not energy_records:
        return {"available": False,
                "reason": "energy sidecar carries no readings — run "
                          "m4-energy to write the virtual meter's stream"}

    counted = sorted((r for r in energy_records
                      if as_of is None or r.get("at", "") <= as_of),
                     key=lambda r: r.get("at", ""))
    if not counted:
        return {"available": False,
                "reason": f"no energy readings at or before {as_of}"}

    kwh = sum(r["energy_kwh"] for r in counted)
    return {
        "available": True,
        "kwh": round(kwh, 2),
        "power_kw_now": counted[-1]["total_power_kw"],
        "peak_kw": max(r["total_power_kw"] for r in counted),
        "cost_eur": round(kwh * TARIFF_EUR_PER_KWH, 2),
        "tariff_eur_per_kwh": TARIFF_EUR_PER_KWH,
        "readings": len(counted),
        "first_at": counted[0]["at"],
        "last_at": counted[-1]["at"],
        "basis": energy.BASIS,
    }


def compute(records: list[tuple[int, dict]], tree: dict, *,
            t: str | None = None,
            energy_records: list[dict] | None = None) -> dict:
    """The whole KPI picture at time t. Pure: (log, tree, t) in, values out.

    t defaults to the log's last timestamp — the honest 'as of the end of
    the record' reading. No clock is ever read. ``energy_records`` (the
    virtual meter's stream, read separately by the caller) folds into the
    fifth KPI; None degrades to an honest unavailable section.
    """
    if not records:
        raise KpiError("empty log — no records to measure")
    _order_ids(records)                       # scope guard (loud)
    if t is None:
        t = records[-1][1]["at"]
    cycles = cycle_times(records, tree)
    gates = gate_pass_rates(records)
    return {
        "as_of": t,
        "cycle": cycles,
        "wip": wip_at(records, tree, t),
        "gates": gates,
        "oee": oee(records, tree, cycles, gates),
        "fulfillment": material_fulfillment(records, t=t),
        "throughput": throughput_windows(records, t=t),
        "energy": energy_summary(energy_records, as_of=t),
        "events": len(records),
    }


# ---------------------------------------------------------------------------
# the sidecar — append-only, beside the log, findings-sidecar discipline
# ---------------------------------------------------------------------------
def _next_kpi_id(sidecar_path: Path) -> str:
    """The next collision-free KPI id: max existing + 1.

    store.next_sidecar_id numbers ``finding_id`` keys only, and store.py
    is byte-pinned — so the KPI sidecar carries its own numbering with
    the same discipline (max-per-prefix, collision-free across writers
    and passes), for its own ``kpi_id`` key.
    """
    best = 0
    if sidecar_path.exists():
        for _, rec in iter_jsonl(sidecar_path):
            kid = rec.get("kpi_id")
            if isinstance(kid, str) and kid.startswith("KPI-"):
                tail = kid[len("KPI-"):]
                if tail.isdigit():
                    best = max(best, int(tail))
    return f"KPI-{best + 1:03d}"


def write_sidecar(events_path: str | Path, sidecar_path: str | Path, *,
                  t: str | None = None) -> dict:
    """Compute the KPIs and append one record to the sidecar.

    The sidecar is derived state: regenerable from the log alone, and the
    log is never touched. Ids follow the store's sidecar discipline
    (max-per-prefix, collision-free across writers and passes).
    """
    sidecar_path = Path(sidecar_path)
    records = list(iter_jsonl(events_path))
    tree = hierarchy.load_hierarchy()
    values = compute(records, tree, t=t)
    stamp = t or (records[-1][1]["at"] if records else None)
    record = {
        "kpi_id": _next_kpi_id(sidecar_path),
        "source": "kpi",
        "computed_at": stamp,
        "order_id": sorted(_order_ids(records))[0],
        "values": values,
        "evidence": {
            "log": str(events_path),
            "events": len(records),
            "basis": "pure fold of the canonical log — see kpi.py docstring",
        },
    }
    with open(sidecar_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-kpi",
        description="KPI service: OEE, cycle time, WIP age, gate pass "
                    "rates — a pure fold of the canonical log.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("compute", help="compute KPIs (optionally to a sidecar)")
    p.add_argument("--events", required=True)
    p.add_argument("--as-of", default=None,
                   help="as-of timestamp (default: the log's last event)")
    p.add_argument("--out", default=None,
                   help="append the result to this KPI sidecar (JSONL)")
    args = parser.parse_args(argv)

    try:
        records = list(iter_jsonl(args.events))
        tree = hierarchy.load_hierarchy()
        values = compute(records, tree, t=args.as_of)
        print(json.dumps(values, indent=2, sort_keys=True))
        if args.out:
            record = write_sidecar(args.events, args.out, t=args.as_of)
            print(f"sidecar: {record['kpi_id']} -> {args.out}",
                  file=sys.stderr)
        return 0
    except (KpiError, StateError, ValueError,
            hierarchy.HierarchyError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "KpiError", "compute", "cycle_times", "wip_at", "gate_pass_rates",
    "oee", "material_fulfillment", "throughput_windows",
    "FULFILLMENT_BASIS", "THROUGHPUT_WINDOW_MINUTES",
    "energy_summary", "TARIFF_EUR_PER_KWH", "write_sidecar", "main",
]