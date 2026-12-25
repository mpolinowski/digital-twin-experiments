"""The toy shift: pure data, canonical log, reference motion (B1-B3).

One simulated shift: three totes walk the factory flow
(receiving -> cold_store -> process -> pack -> ship) while cold-store
telemetry ticks and the shift clock runs. Everything the browser shows is
derived from the canonical event log this module emits — the log is the
source of truth, the scene is a view over it (same philosophy as
milestone-1-app; see MISSION.md).

Determinism is a feature, not an accident: the schedule is fixed, the
telemetry wobble flows through ``random.Random(SEED)`` — the same pattern
milestone-1-app's scenarios.py uses. Same seed -> same log bytes, every run.

Motion semantics port the *ideas* of milestone-1-app's motion.py (not the
code): entities dwell at stops and travel in straight lines between zone
anchors; the travel window (``TRAVEL_MIN``) ends exactly at the next
arrival and compresses when the gap is shorter; before the first arrival
an entity is off-floor; after the last arrival it parks at the final
anchor. The browser's ``position.ts`` is the TS mirror — headless tests
assert both agree at known t.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

# --- shift frame ------------------------------------------------------------
SHIFT_START = datetime(2026, 12, 25, 6, 0)  # naive UTC — the log's `at` frame
SHIFT_LEN_MIN = 120.0
DWELL_MIN = 15.0        # dwell at every zone, final one included
TRAVEL_MIN = 5.0        # straight-line travel window (motion.py parity)
TELEMETRY_EVERY_MIN = 10
SEED = 42               # telemetry wobble seed (scenarios.py pattern)
PACE_S_PER_MIN = 0.25   # wall seconds per shift minute while emitting
                        # (120-min shift -> ~30 s live demo; the client
                        #  clock rate derives from this via layout.json)

# --- layout (mirrors rerun-hello-world's zone frame so B4 compares
# like with like; served to the client via /layout.json — the Python side
# owns the layout, the client never duplicates it) ----------------------------
# zone_id -> (x, z, r, g, b); meters, origin at factory center, Z = screen up
ZONES: dict[str, tuple[float, float, tuple[int, int, int]]] = {
    "receiving":  (-8.0,  0.0, (90, 140, 200)),
    "cold_store": (-2.0,  5.0, (120, 190, 230)),
    "process":    ( 4.0,  0.0, (230, 170, 90)),
    "pack":       ( 4.0, -6.0, (150, 200, 120)),
    "ship":       (-4.0, -6.0, (200, 120, 120)),
}
FLOW = ["receiving", "cold_store", "process", "pack", "ship"]
PAD = 6.0  # zone pad size (meters)

TOTES = [
    {"id": "TOTE-01", "start": 0.0,  "color": (255, 200,  60)},
    {"id": "TOTE-02", "start": 12.0, "color": (120, 220, 130)},
    {"id": "TOTE-03", "start": 24.0, "color": (230, 130, 200)},
]
ORDERS = [
    {"id": "SO-88121", "tote": "TOTE-01", "sku": "SKU-1123", "qty": 24},
    {"id": "SO-88122", "tote": "TOTE-02", "sku": "SKU-2087", "qty": 12},
    {"id": "SO-88123", "tote": "TOTE-03", "sku": "SKU-3301", "qty": 48},
]


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def tote_stops(tote_id: str) -> list[tuple[str, float]]:
    """(zone, arrival_minute) per flow stop — the schedule, as facts."""
    start = next(t["start"] for t in TOTES if t["id"] == tote_id)
    step = DWELL_MIN + TRAVEL_MIN
    return [(zone, start + i * step) for i, zone in enumerate(FLOW)]


def schedule() -> list[tuple[float, str, dict]]:
    """(at_minute, event_type, payload) for the whole shift, unsorted."""
    raw: list[tuple[float, str, dict]] = []
    for tote in TOTES:
        s = tote["start"]
        order = next(o for o in ORDERS if o["tote"] == tote["id"])
        raw.append((s, "order_placed", {
            "order_id": order["id"], "tote_id": tote["id"],
            "sku": order["sku"], "qty": order["qty"],
        }))
        for i, zone in enumerate(FLOW):
            arrived = s + i * (DWELL_MIN + TRAVEL_MIN)
            payload: dict = {"tote_id": tote["id"], "zone": zone}
            if i == 0:
                payload["qty"] = order["qty"]
            raw.append((arrived, "tote_arrived", payload))
            if i < len(FLOW) - 1:
                raw.append((arrived + DWELL_MIN, "tote_departed", {
                    "tote_id": tote["id"], "from_zone": zone,
                    "to_zone": FLOW[i + 1],
                }))
        last = s + (len(FLOW) - 1) * (DWELL_MIN + TRAVEL_MIN)
        raw.append((last + DWELL_MIN, "order_shipped", {
            "order_id": order["id"], "tote_id": tote["id"],
        }))

    rng = random.Random(SEED)
    for minute in range(0, int(SHIFT_LEN_MIN) + 1, TELEMETRY_EVERY_MIN):
        raw.append((float(minute), "telemetry_read", {
            "sensor": "cold_store",
            "temp_c": round(3.5 + rng.uniform(-0.7, 0.7), 1),
        }))

    # The shift clock itself, one tick per minute: the timeline spine the
    # browser's live clock clamps against (rerun-hello-world logged every
    # frame; this is the same idea at business-event resolution).
    for minute in range(0, int(SHIFT_LEN_MIN) + 1):
        raw.append((float(minute), "shift_tick", {"minute": minute}))

    return raw


def events() -> list[dict]:
    """The canonical log: sorted by time, monotonic EV ids, naive-UTC ISO."""
    raw = sorted(schedule(), key=lambda e: e[0])  # stable: construction order breaks ties
    out: list[dict] = []
    for n, (minute, typ, payload) in enumerate(raw, start=1):
        out.append({
            "at": (SHIFT_START + timedelta(minutes=minute)).isoformat(),
            "event_id": f"EV-{n:06d}",
            "type": typ,
            "payload": payload,
        })
    return out


def positions_at(t_min: float) -> dict[str, tuple[float, float] | None]:
    """Reference motion mirror (Python side of the TS position function).

    tote_id -> (x, z) at shift minute t, or None when off-floor (before
    first arrival). Dwell + straight-line travel; parks at the final anchor.
    Used by tests as the oracle the browser implementation must match.
    """
    result: dict[str, tuple[float, float] | None] = {}
    for tote in TOTES:
        stops = tote_stops(tote["id"])
        if t_min < stops[0][1]:
            result[tote["id"]] = None
            continue
        result[tote["id"]] = _interp(stops, t_min)
    return result


def _interp(stops: list[tuple[str, float]], t_min: float) -> tuple[float, float]:
    zone_pos = {z: ZONES[z][:2] for z in ZONES}
    idx = 0
    for k, (_, arr) in enumerate(stops):
        if arr <= t_min:
            idx = k
        else:
            break
    zone_a, arr_a = stops[idx]
    if t_min <= arr_a + DWELL_MIN or idx == len(stops) - 1:
        return zone_pos[zone_a]
    zone_b, arr_b = stops[idx + 1]
    travel_len = min(TRAVEL_MIN, max(0.0, (arr_b - arr_a) - DWELL_MIN))
    window_start = arr_b - travel_len
    if t_min < window_start:
        return zone_pos[zone_a]
    frac = 1.0 if travel_len == 0 else min(1.0, (t_min - window_start) / travel_len)
    (xa, za), (xb, zb) = zone_pos[zone_a], zone_pos[zone_b]
    return (xa + (xb - xa) * frac, za + (zb - za) * frac)


def layout_json() -> dict:
    """The layout contract the browser fetches (zones are data, not code)."""
    return {
        "shiftStart": SHIFT_START.isoformat(),
        "shiftLenMin": SHIFT_LEN_MIN,
        "dwellMin": DWELL_MIN,
        "travelMin": TRAVEL_MIN,
        "paceSPerMin": PACE_S_PER_MIN,
        "flow": FLOW,
        "zones": [
            {"id": zid, "label": zid, "x": x, "z": z, "w": PAD, "h": PAD,
             "color": _hex(rgb)}
            for zid, (x, z, rgb) in ZONES.items()
        ],
        "totes": [
            {"id": t["id"], "color": _hex(t["color"]), "startMin": t["start"]}
            for t in TOTES
        ],
    }


def write_log(path, paced: bool = True) -> int:
    """Emit the canonical log; returns the event count.

    paced=True writes each event when its wall time comes
    (minute * PACE_S_PER_MIN), flushing per line so the browser's live
    polling sees the log grow. paced=False writes it all at once
    (--emit-only; identical bytes, no delay).
    """
    import time

    log = events()
    path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with path.open("w", encoding="utf-8") as f:
        for ev in log:
            if paced:
                at = datetime.fromisoformat(ev["at"])
                target = (at - SHIFT_START).total_seconds() / 60.0 * PACE_S_PER_MIN
                delay = target - (time.monotonic() - t0)
                if delay > 0:
                    time.sleep(delay)
            f.write(json.dumps(ev, sort_keys=True) + "\n")
            f.flush()
    return len(log)