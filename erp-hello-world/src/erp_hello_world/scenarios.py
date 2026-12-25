"""P4 data factory — synthetic canonical streams from ZONES + SEAMS.

DT as data factory ([02]): the twin generates the very event streams
the detectors must survive, so anomaly handling is validated BEFORE
real ERP data exists. Seeded => reproducible (all randomness flows
through random.Random(seed)); injectable anomalies close the loop:
inject -> scan -> caught.

Injection kinds: dwell_jam (process dwell 60-120 min), misroute
(skip cold_store: receiving -> process), phantom_exit (exit@ship for
a tote that never entered ship), ts_regression (a stray packed event
with an earlier timestamp).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
from datetime import datetime, timedelta, timezone

from . import anomaly

# The tote journey follows the flow graph: receiving -> cold_store ->
# process -> pack. (ship is order-level: order.shipped, no unit events.)
CHAIN = ["receiving", "cold_store", "process", "pack"]
INJECTIONS = ("dwell_jam", "misroute", "phantom_exit", "ts_regression")


def generate_scenario(seed: int = 7, orders: int = 2,
                      totes_per_order: int = 2,
                      inject: frozenset[str] = frozenset()) -> list[dict]:
    """One synthetic shift as canonical events (adapter schema).

    Same seed => identical stream. Injected anomalies land on
    deterministic tote picks, so tests can assert the closed loop.
    """
    rng = random.Random(seed)
    events: list[dict] = []
    clock = {"t": datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)}

    def emit(**fields) -> dict:
        ev = {"ts": clock["t"].isoformat(), "meta": {}}
        ev.update(fields)
        events.append(ev)
        return ev

    def advance(minutes: float) -> None:
        clock["t"] += timedelta(minutes=minutes)

    def dwell_minutes() -> float:
        return rng.uniform(5.0, 25.0)

    customers = ["Acme Foods", "Baltic Market", "Nordic Grocers"]
    order_ids = [f"SO-{9000 + seed + i}" for i in range(orders)]
    base_unit = 400 + (seed % 50) * 3
    unit_ids = [f"TOTE-{base_unit + i}"
                for i in range(orders * totes_per_order)]

    # deterministic injection targets (last/first tote)
    jam_target = unit_ids[-1] if "dwell_jam" in inject else None
    misroute_target = unit_ids[0] if "misroute" in inject else None
    phantom_target = unit_ids[-1] if "phantom_exit" in inject else None
    regression_target = unit_ids[0] if "ts_regression" in inject else None

    for oi, order_id in enumerate(order_ids):
        advance(rng.uniform(0.2, 1.0))
        emit(event="order.received", order_id=order_id,
             meta={"due": "2026-12-26",
                   "customer": customers[rng.randrange(len(customers))]})

        for ti in range(totes_per_order):
            uid = unit_ids[oi * totes_per_order + ti]
            skip_cold = uid == misroute_target
            jam = uid == jam_target

            emit(event="material.intake", unit_id=uid, order_id=order_id,
                 zone="receiving", sku=f"SKU-{rng.randrange(1000, 9999)}",
                 meta={})
            advance(dwell_minutes())

            zones = [z for z in CHAIN[1:] if not (skip_cold and z == "cold_store")]
            for zone in zones:
                emit(event="unit.stage.enter", unit_id=uid, order_id=order_id,
                     zone=zone,
                     station="station_mixer_01" if zone == "process" else None,
                     meta={})
                d = rng.uniform(60.0, 120.0) if (jam and zone == "process") \
                    else dwell_minutes()
                advance(d)
                if zone != "pack":
                    emit(event="unit.stage.exit", unit_id=uid,
                         order_id=order_id, zone=zone, station=None, meta={})
                    advance(rng.uniform(2.0, 6.0))  # seam transit

            emit(event="order.packed", unit_id=uid, order_id=order_id,
                 zone="pack", meta={})
            advance(rng.uniform(1.0, 5.0))

            if uid == phantom_target:
                # exit at a zone the unit never entered
                emit(event="unit.stage.exit", unit_id=uid, order_id=order_id,
                     zone="ship", station=None, meta={})
            if uid == regression_target:
                # stray event with an earlier timestamp: ordering broken
                stray = emit(event="order.packed", unit_id=uid,
                             order_id=order_id, zone="pack", meta={})
                stray["ts"] = (clock["t"] - timedelta(minutes=10)).isoformat()

        advance(rng.uniform(5.0, 20.0))
        emit(event="order.shipped", order_id=order_id,
             meta={"units": str(totes_per_order)})

    return events


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Generate a synthetic canonical scenario (data factory) "
                    "and run the anomaly scan on it — closed loop.")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--orders", type=int, default=2)
    parser.add_argument("--totes", type=int, default=2)
    parser.add_argument("--inject", action="append", default=[],
                        choices=INJECTIONS)
    parser.add_argument("--out", type=pathlib.Path,
                        default=pathlib.Path("run/scenario-events.jsonl"))
    args = parser.parse_args(argv)

    events = generate_scenario(args.seed, args.orders, args.totes,
                               frozenset(args.inject))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(e) + "\n" for e in events),
                        encoding="utf-8")

    findings = anomaly.run_anomaly_scan(events)
    print(f"scenario seed={args.seed} "
          f"inject={sorted(args.inject) or 'clean'} -> {len(events)} events "
          f"at {args.out}")
    for f in findings:
        print(f"[{f.severity.upper()}] {f.ts[11:16]} {f.kind} "
              f"{f.unit_id or ''} {f.zone or ''}: {f.detail}")

    expected = {"dwell_jam": "dwell_outlier", "misroute": "zone_jump",
                "phantom_exit": "exit_unknown",
                "ts_regression": "ts_regression"}
    caught = {f.kind for f in findings}
    for kind in args.inject:
        mark = "CAUGHT" if expected[kind] in caught else "MISSED"
        print(f"  {kind}: {mark} ({expected[kind]})")
    if not args.inject:
        print("clean scenario:", "0 findings" if not findings
              else f"{len(findings)} findings (unexpected!)")


if __name__ == "__main__":
    main()