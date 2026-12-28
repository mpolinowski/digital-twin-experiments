"""Energy — the plant's fifth KPI, as a modeled virtual meter.

    m6-energy --events ../milestone-1-app/run/events.jsonl \
              --out run/energy.jsonl

This module is m6's mirror of the O1-scope energy build (m4-energy is
the source of truth). The O1 mission assumed the twin already folded
five KPIs including "energy today". It did not: m1–m6 model one
measured utility (cold-store temperature) and no energy stream exists
anywhere in the repo. This module fills that gap as a Mike-approved
scope change — a deterministic virtual
meter: rated power × observed machine state, written to an energy sidecar
beside the log. The canonical log stays read-only; the sidecar is derived
state, regenerable from the log alone (kpi.jsonl's discipline, m5's
"regenerated, never appended").

Honesty rules (motion-honest, repo-wide):

- Every reading carries its ``basis``: MODELED, never measured. Rated
  power × observed state is a virtual meter's estimate, not a submeter's
  reading — the UI must say so, and this module never lets a reading
  travel without the label.
- ONE derivation for machine state: the same statemachine fold OEE uses
  (``derive_machine_events`` → ``fold``). The energy model does not
  re-guess when machines ran; it reads the same fold the KPI does.
- A machine the spec sheet does not name is a LOUD refusal, not a silent
  zero: an undercount presented as fact is worse than no number.
- E = P · t, exactly. No RNG, no noise, no learned weights: same log in,
  same stream out, byte for byte.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import hierarchy, statemachine
from .statemachine import StateError
from .store import iter_jsonl

# ---------------------------------------------------------------------------
# the spec sheet — plant physics, named and documented like the cold-chain
# window in m1's quality.py. These are synthetic ratings for the demo plant
# (a small fruit-processing line); a real deployment reads them from the
# asset register. They live HERE, not in hierarchy.json, because a rating
# is a billing/energy concern, not an ISA-95 structural fact.
# ---------------------------------------------------------------------------
WORK_CENTER_POWER_KW: dict[str, float] = {
    "WC-RECV": 5.5,   # receiving conveyors + box tipper
    "WC-QUAL": 3.0,   # inspection bench (the camera rig lives here)
    "WC-CUT": 11.0,   # cutting / forming line
    "WC-CANN": 15.0,  # filler + seamer — the line's biggest drive
    "WC-PACK": 9.0,   # case packer + labeler
    "WC-LOAD": 7.5,   # palletizer + dock conveyor
}

# Loads that run whenever the plant is open (the log's window): cold rooms
# do not sleep, and lights are not optional.
CONTINUOUS_POWER_KW: dict[str, float] = {
    "cold_store_refrigeration": 18.0,
    "lighting": 4.0,
}

INTERVAL_MINUTES = 15

ENERGY_ID_PREFIX = "EN-"

# The label every reading carries. Modeled, never measured — this string
# is the contract the UI renders against.
BASIS = ("modeled — rated power × observed machine state "
         "(statemachine fold); virtual meter, not measured")


class EnergyError(ValueError):
    """The energy model refused — loudly, with the missing piece named."""


# ---------------------------------------------------------------------------
# the derivation
# ---------------------------------------------------------------------------
def _parse(at: str) -> datetime:
    """Parse the log's naive ISO stamps; no timezone arithmetic anywhere
    (the log's own clock — same discipline as kpi.py's _ts, minus the
    normalization this module never needs)."""
    return datetime.fromisoformat(at)


def _overlap_minutes(span: tuple[str, str],
                     start: datetime, stop: datetime) -> float:
    """Minutes of [span_start, span_end) that fall inside [start, stop)."""
    lo = max(_parse(span[0]), start)
    hi = min(_parse(span[1]), stop)
    return max(0.0, (hi - lo).total_seconds() / 60.0)


def _busy_spans(history: list[dict], window_start: str,
                window_end: str) -> list[tuple[str, str]]:
    """(start, end) spans where the center was up_and_busy, clipped to the
    window. Mirrors the OEE downtime loop exactly — one state derivation,
    two consumers — with the polarity flipped (busy, not down)."""
    spans: list[tuple[str, str]] = []
    for i, entry in enumerate(history):
        if entry["state"] != "up_and_busy":
            continue
        start = max(entry["ts"], window_start)
        end = min(history[i + 1]["ts"] if i + 1 < len(history)
                  else window_end, window_end)
        if end > start:
            spans.append((start, end))
    return spans


def energy_readings(records: list[tuple[int, dict]], tree: dict, *,
                    interval_minutes: int = INTERVAL_MINUTES) -> list[dict]:
    """The virtual meter's stream: one reading per interval across the
    log's plant day (first event → last event).

    Pure: (log, tree) in, readings out. Each reading's ``loads`` maps
    every nonzero source to its average kW over the interval; continuous
    loads run at full rating, work-center loads run at rating × the
    fraction of the interval the center was up_and_busy. ``energy_kwh``
    is exactly Σ P · Δt over that interval.
    """
    if not records:
        raise EnergyError("empty log — no plant day to meter")
    if interval_minutes <= 0:
        raise EnergyError("interval_minutes must be positive")

    machines = statemachine.machines_in(tree)
    unknown = [m for m in machines if m not in WORK_CENTER_POWER_KW]
    if unknown:
        raise EnergyError(
            f"machines missing from the energy spec sheet: {unknown} — "
            f"a silent zero is an undercount presented as fact")

    window_start = records[0][1]["at"]
    window_end = records[-1][1]["at"]
    if window_end <= window_start:
        raise EnergyError("the log carries no time window to meter")

    # ONE derivation — the same fold OEE's availability uses.
    machine_events = statemachine.derive_machine_events(records, tree)
    fold = statemachine.fold(machine_events, machines)
    busy = {m: _busy_spans(fold.machines[m].history, window_start,
                           window_end)
            for m in machines}

    step = timedelta(minutes=interval_minutes)
    start_dt = _parse(window_start)
    end_dt = _parse(window_end)

    readings: list[dict] = []
    n = 0
    while start_dt < end_dt:
        stop_dt = min(start_dt + step, end_dt)
        minutes = (stop_dt - start_dt).total_seconds() / 60.0
        loads: dict[str, float] = {}
        for name, kw in CONTINUOUS_POWER_KW.items():
            loads[name] = kw
        for m in machines:
            overlap = sum(_overlap_minutes(span, start_dt, stop_dt)
                          for span in busy[m])
            if overlap > 0:
                loads[f"work_center:{m}"] = round(
                    WORK_CENTER_POWER_KW[m] * overlap / minutes, 3)
        total_kw = sum(loads.values())
        kwh = total_kw * minutes / 60.0
        n += 1
        readings.append({
            "energy_id": f"{ENERGY_ID_PREFIX}{n:04d}",
            "at": stop_dt.isoformat(),          # stamped at interval close
            "interval": {"start": start_dt.isoformat(),
                         "end": stop_dt.isoformat(),
                         "minutes": round(minutes, 1)},
            "loads": loads,
            "total_power_kw": round(total_kw, 3),
            "energy_kwh": round(kwh, 4),
            "source_log": None,                 # filled by the writer
            "basis": BASIS,
        })
        start_dt = stop_dt
    return readings


# ---------------------------------------------------------------------------
# the sidecar — regenerated whole, never appended. This stream is ONE
# derivation of ONE plant day; appending across runs would mix two days
# into one meter history (m5's sim-lane discipline, applied here).
# ---------------------------------------------------------------------------
def write_sidecar(events_path: str | Path, sidecar_path: str | Path, *,
                  interval_minutes: int = INTERVAL_MINUTES) -> dict:
    """(Re)write the energy sidecar from the canonical log. Never touches
    the log. Returns a summary for the CLI's stdout."""
    events_path = Path(events_path)
    sidecar_path = Path(sidecar_path)
    records = list(iter_jsonl(events_path))
    tree = hierarchy.load_hierarchy()
    readings = energy_readings(records, tree,
                               interval_minutes=interval_minutes)
    for r in readings:
        r["source_log"] = str(events_path)

    with open(sidecar_path, "w", encoding="utf-8") as fh:
        for r in readings:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    total_kwh = sum(r["energy_kwh"] for r in readings)
    peak_kw = max((r["total_power_kw"] for r in readings), default=0.0)
    return {
        "readings": len(readings),
        "interval_minutes": interval_minutes,
        "total_kwh": round(total_kwh, 2),
        "peak_kw": peak_kw,
        "out": str(sidecar_path),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-energy",
        description="Energy virtual meter: modeled rated-power × observed-"
                    "state readings for the plant day, written to a "
                    "sidecar. The canonical log is read-only; the sidecar "
                    "is regenerated whole, never appended.")
    parser.add_argument("--events", required=True,
                        help="canonical log (read-only)")
    parser.add_argument("--out", required=True,
                        help="energy sidecar to (re)write (JSONL)")
    parser.add_argument("--interval", type=int, default=INTERVAL_MINUTES,
                        help=f"interval minutes (default {INTERVAL_MINUTES})")
    args = parser.parse_args(argv)

    try:
        summary = write_sidecar(args.events, args.out,
                                interval_minutes=args.interval)
    except (EnergyError, StateError, ValueError,
            hierarchy.HierarchyError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "EnergyError", "energy_readings", "write_sidecar", "main",
    "WORK_CENTER_POWER_KW", "CONTINUOUS_POWER_KW", "INTERVAL_MINUTES",
    "BASIS",
]