"""The live feed's plant stand-in — a deterministic telemetry emitter.

Mike's unattended directive (2026-12-29) approved the live feed as
MISSION Next item 6: the twin gains a ``--live-log`` it folds into the
canonical records, and SOMETHING has to append to that log. This is it —
the PoC's stand-in for a plant that reports while you watch.

The honest-failure cycle (the ruling's shape, kept deterministic):

    NOMINAL  readings inside the declared cold-chain band — the bell
             stays quiet, the readings lane moves, LIVE rides the tail;
    DRIFT    one reading OUT of the band, AND the plant's own verdict on
             what that excursion means: a probe entity is created, fails
             its gate inspection (the alarm doc's gate-failed rule fires
             on exactly that record — the violation's fields carry the
             evidence), and is rejected. The full entity arc keeps the
             state machine's fold clean (busy → down_remedial → idle):
             the violation stays OPEN in the scan, but no machine is
             left stranded in a failed state;
    RECOVERY readings back inside the band — but the violation STAYS
             OPEN until a human acks it (the O4 story: the log cannot
             close a violation, only a decision can).

Then the cycle repeats, so a walkthrough always finds a fresh violation
even if an earlier one was acked during verification.

Values come from the DECLARED window (``quality.COLD_CHAIN_MIN_C`` /
``COLD_CHAIN_MAX_C`` — one source of truth with the fold and the panels),
never from a random generator: the same cycle step always reports the
same reading, and a test can pin every byte. The stamps are real
wall-clock (the LIVE toggle is literally live), unless ``--steps`` pins
them for a deterministic run.

Discipline mirrors the discovery emitter (devices.py): append-only to
its OWN lane file, refusal named on stderr with exit 2, and the canonical
log is touched READ-ONLY (it seeds the event-id sequence, nothing else).
Silence is a failure mode too: kill this process and the readings go
stale — the twin serves what it has, the UI says nothing new arrived.
Nobody fabricates a heartbeat.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import quality
from .store import iter_jsonl

__all__ = ["LiveError", "CYCLE", "cycle_step", "build_step",
           "next_event_id", "main"]

EV_ID_RE = re.compile(r"^EV-(\d+)$")

# The declared failure cycle. Nominal readings sit inside the cold-chain
# band; the drift reading is outside it ON PURPOSE (that is the whole
# point of the DRIFT phase); recovery returns inside the band while the
# violation stays open for a human. The self-check below refuses to let
# the story drift into dishonesty at import time.
CYCLE: tuple[tuple[str, float], ...] = (
    ("nominal", 3.2),
    ("nominal", 4.1),
    ("drift", 7.4),
    ("recovery", 5.6),
    ("recovery", 4.4),
)


def _check_cycle() -> None:
    """The cycle must tell the truth about the band, forever."""
    for phase, value in CYCLE:
        in_band = quality.COLD_CHAIN_MIN_C <= value <= quality.COLD_CHAIN_MAX_C
        if in_band == (phase == "drift"):
            raise RuntimeError(
                f"live cycle is dishonest: {phase!r} reading {value} is "
                f"{'inside' if in_band else 'outside'} the declared "
                f"{quality.COLD_CHAIN_MIN_C}-{quality.COLD_CHAIN_MAX_C}C "
                "window — a drift phase must be out of band, every other "
                "phase must be in it")


_check_cycle()


class LiveError(Exception):
    """A refusal the operator can act on — named, never swallowed."""


def cycle_step(step: int) -> tuple[str, float]:
    """The (phase, value) of one absolute step — the cycle repeats."""
    if step < 0:
        raise LiveError(f"step must be non-negative — got {step}")
    return CYCLE[step % len(CYCLE)]


def build_step(step: int, *, stamp: str, next_event_id: int,
               zone: str, metric: str) -> tuple[list[dict], int]:
    """The records one cycle step emits, and the next free event id.

    Every step emits one ``telemetry_read`` in the canonical record
    shape (payload: metric/ts/value/zone — the readings lane's contract).
    A DRIFT step emits three more — the plant's own verdict arc, in the
    order the state machine's fold needs them:

    1. ``entity_created``   — the probe entity enters the flow (busy);
    2. ``inspection_recorded`` with a FAILED gate — the alarm doc's
       gate-failed rule fires on exactly this record, and the violation's
       fields carry the evidence; the fold drops the center to
       down_remedial;
    3. ``entity_rejected``  — remedial complete; the fold returns the
       center to idle, so no machine is left stranded and no second
       verdict on the same entity can collide.

    The reasons quote the actual reading and the declared window —
    evidence a human can check, never a vague "anomaly". Nothing here
    closes the violation: recovery only moves the readings back in band
    (the O4 story — a decision closes it).
    """
    phase, value = cycle_step(step)
    ev = f"EV-{next_event_id:06d}"
    records: list[dict] = [
        {"at": stamp, "event_id": ev, "type": "telemetry_read",
         "payload": {"metric": metric, "ts": stamp, "value": value,
                     "zone": zone}},
    ]
    if phase == "drift":
        probe = f"PROBE-{step:04d}"
        inspection = f"INQ-LIVE-{step:04d}"
        reason = (f"{metric} {value}C is outside the declared "
                  f"{quality.COLD_CHAIN_MIN_C}-"
                  f"{quality.COLD_CHAIN_MAX_C}C cold-chain window")
        # No order_id on the probe's birth: the KPI contract is
        # per-order (a second order id is a loud KpiError), and a
        # verdict probe is not production — it declares no order the
        # ledger never ran. The fold's job_started guard is "always",
        # so the absent job id flows through cleanly.
        records += [
            {"at": stamp, "event_id": f"EV-{next_event_id + 1:06d}",
             "type": "entity_created",
             "payload": {"created_at": stamp, "entity_id": probe,
                         "kind": "box_in", "step": "receiving"}},
            {"at": stamp, "event_id": f"EV-{next_event_id + 2:06d}",
             "type": "inspection_recorded",
             "payload": {"inspection_id": inspection, "entity_id": probe,
                         "gate": "fail", "inspected_at": stamp,
                         "model": "cold_chain_probe", "reasons": [reason],
                         "decision": "auto", "actions": []}},
            {"at": stamp, "event_id": f"EV-{next_event_id + 3:06d}",
             "type": "entity_rejected",
             "payload": {"entity_id": probe, "rejected_at": stamp,
                         "reason": f"{inspection} failed: {reason}"}},
        ]
        return records, next_event_id + 4
    return records, next_event_id + 1


def next_event_id(*paths: str | Path) -> int:
    """The first free EV- number across the seed logs + the lane itself.

    The canonical log is FROZEN by convention (263 records, sha-pinned),
    so scanning it read-only for its highest EV- id and taking the live
    lane's own maximum keeps the sequence collision-free without either
    writer knowing the other's schedule.
    """
    highest = 0
    for path in paths:
        if path is None:
            continue
        p = Path(path)
        if not p.exists():
            continue
        for _line, rec in iter_jsonl(p):
            m = EV_ID_RE.match(str(rec.get("event_id", "")))
            if m:
                highest = max(highest, int(m.group(1)))
    return highest + 1


def _parse_stamp(value: str | None) -> datetime:
    stamp = value or datetime.now(timezone.utc).isoformat()
    try:
        parsed = datetime.fromisoformat(stamp)
    except (TypeError, ValueError) as exc:
        raise LiveError(f"--at is not a parseable ISO-8601 timestamp: "
                        f"{stamp!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="m4-live",
        description="The live feed's plant stand-in: append a "
                    "deterministic NOMINAL/DRIFT/RECOVERY telemetry "
                    "cycle to a live lane the twin folds (--live-log). "
                    "The canonical log is never written.",
    )
    p.add_argument("--out", required=True,
                   help="the live lane to append to (run artifact, "
                        "never the canonical log)")
    p.add_argument("--events", default=None,
                   help="canonical log to seed the event-id sequence "
                        "from (read-only)")
    p.add_argument("--interval", type=float, default=15.0,
                   help="seconds between steps in loop mode (default 15)")
    p.add_argument("--steps", type=int, default=None,
                   help="emit exactly N steps with deterministic stamps "
                        "(test/walkthrough mode) and exit — instead of "
                        "looping on the wall clock")
    p.add_argument("--at", default=None,
                   help="base stamp for --steps mode (ISO-8601; default "
                        "now) — loop mode always stamps real time")
    p.add_argument("--zone", default="cold_store",
                   help="telemetry zone (default cold_store)")
    p.add_argument("--metric", default="temp_c",
                   help="telemetry metric (default temp_c)")
    args = p.parse_args(argv)

    out = Path(args.out)
    try:
        base = _parse_stamp(args.at)
        start_id = next_event_id(args.events, out)
    except LiveError as exc:
        print(f"m4-live: refused — {exc}", file=sys.stderr)
        return 2

    if args.steps is not None and args.steps < 0:
        print("m4-live: refused — --steps must be non-negative",
              file=sys.stderr)
        return 2

    step = 0
    ev_id = start_id
    try:
        while True:
            if args.steps is not None and step >= args.steps:
                return 0
            if args.steps is not None:
                # Deterministic mode: stamps spaced by the interval from
                # the base — the same run writes the same bytes twice.
                stamp = (base + timedelta(seconds=step * args.interval)
                         ).isoformat()
            else:
                stamp = datetime.now(timezone.utc).isoformat()
            records, ev_id = build_step(
                step, stamp=stamp, next_event_id=ev_id,
                zone=args.zone, metric=args.metric)
            with out.open("a", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
                fh.flush()
            step += 1
            if args.steps is not None:
                continue
            time.sleep(args.interval)
    except KeyboardInterrupt:
        # A stopped plant is silence, not corruption — the lane keeps
        # what was committed; the twin's torn-tail reader covers the rest.
        return 0
    except OSError as exc:
        print(f"m4-live: refused — cannot write {out}: {exc}",
              file=sys.stderr)
        return 2