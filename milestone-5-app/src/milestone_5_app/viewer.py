"""Replay a lane's log into Rerun (exit test — whole app).

    m5-viewer --run-dir run                       # spawn the viewer (physical)
    m5-viewer --run-dir sim-run --lane sim        # spawn the viewer (sim)
    m5-viewer --run-dir sim-run/whatif-bottleneck --lane sim \\
        --save view.rrd                           # record only (headless)

The m3 viewer port, to this log dialect. m3 renders camera perception;
this corpus has no cameras, so the port carries m3's *discipline* —
static spatial context, one shared timeline, an evidence panel, and
read-only consumption of the canonical log — onto the surfaces this
log dialect actually supports. Nothing is drawn that the log does not
say (m3's docstring rule, verbatim).

Surfaces
--------
* **Line** (static) — the seven contract stations in process order
  (receiving → quality → cut → canning → packing → loading → dock),
  from process.py's clock schedule. Station x-positions are a layout
  schematic (contract order), NOT measured coordinates, and the y-jitter
  on entity dots is a deterministic spread of entity ids, not a
  measured position — both documented here rather than hidden, the same
  honesty rule m3's floor applies to zone pads.
* **Entity traffic** — ``entity_created`` plants a dot at its creation
  station; ``entity_step_passed`` moves it along the line. Colour comes
  from the log's own ``kind`` field (unknown kind → grey; a dot whose
  creation the log never recorded still draws — dropping it would
  invent a silence the log does not claim). Scrub the timeline and the
  bottleneck reproduces as congestion: dots pile up at the starved
  station while the queue forms behind it.
* **Count boundaries** — each ``count_checked`` logs a Scalar of the
  counted figure on its boundary's timeline slot.
* **Deviations panel** — ``deviation.analyze`` (the S3 detectors, the
  single source of truth the CLI uses — no second implementation) over
  the lane's plan, rendered as markdown: plan-vs-actual per station and
  every finding with the event ids it derives from. The panel is the
  exit test's namesake surface: a simulated bottleneck *reproduces* as
  dwell deviations citing SIM- rows, next to the traffic that caused
  them, on the same timeline.

Read-only by construction: the viewer consumes the lane log and never
writes to it (canonical logs are append-only and owned by their
writers); the only artifact is the .rrd you point --save at.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import rerun as rr
import rerun.blueprint as rrb

from . import deviation

APP_ID = "milestone_5_app"
CYCLE_TIMELINE = "cycle"   # one shared timeline: traffic + counts + panel
LOG_NAME = "events.jsonl"

# The line, in contract order (process.py's clock schedule). x is a
# layout schematic — 2 m apart so dots read clearly; dock is the
# appointment anchor that absorbs line slip (S3 verification log).
STATIONS: tuple[tuple[str, float], ...] = (
    ("receiving", 0.0), ("quality", 2.0), ("cut", 4.0), ("canning", 6.0),
    ("packing", 8.0), ("loading", 10.0), ("dock", 12.0),
)
STATION_X = dict(STATIONS)

# Entity colours from the log's own kind field (entity_created payload).
KIND_RGB = {
    "box_in": (150, 155, 165),      # grey — incoming packaging
    "pineapple": (230, 190, 60),    # yellow — the fruit
    "can": (200, 70, 60),           # red — the can
    "box_out": (90, 180, 110),      # green — finished goods
}
UNKNOWN_RGB = (150, 155, 165)
ENTITY_Z = 0.3          # dots hover above the line strip (z=0)
LINE_RGB = (110, 115, 125)


def _epoch(at: str) -> float:
    from datetime import datetime
    return datetime.fromisoformat(at).timestamp()


def _entity_y(entity_id: str) -> float:
    """Deterministic spread so same-station dots stay readable.

    Derived from the entity id's numeric suffix (PIN-007 → 7), never
    from the clock or a RNG — replaying the same log always draws the
    same picture. Not a measured position (module docstring).
    """
    try:
        n = int(entity_id.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return 0.0
    return ((n % 7) - 3) * 0.25


def log_line() -> None:
    """Static line context: the line strip + labelled station pads.

    Same discipline as m3's floor — static spatial context derived from
    the contract, no entity invented onto it.
    """
    rr.log("world", rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)

    rr.log(
        "world/line",
        rr.LineStrips3D(
            [np.array([[x, 0.0, 0.0] for _, x in STATIONS],
                      dtype=np.float32)],
            colors=LINE_RGB,
            radii=rr.Radius.ui_points(3.0),
        ),
        static=True,
    )
    positions = np.array([[x, 0.0, 0.0] for _, x in STATIONS],
                         dtype=np.float32)
    rr.log(
        "world/line/stations",
        rr.Points3D(
            positions=positions,
            colors=np.tile(np.array([[90, 140, 200]], dtype=np.uint8),
                           (len(STATIONS), 1)),
            labels=[name for name, _ in STATIONS],
            radii=rr.Radius.ui_points(6.0),
            show_labels=True,
        ),
        static=True,
    )


def _dot(entity_id: str, step: str, kind: str | None) -> None:
    """Log one entity dot at its step's station (same path over time =
    the dot moves; rerun entity semantics)."""
    x = STATION_X.get(step)
    if x is None:
        return    # a step the line does not have — no position claimed
    rr.log(
        f"world/entities/{entity_id}",
        rr.Points3D(
            positions=np.array([[x, _entity_y(entity_id), ENTITY_Z]],
                               dtype=np.float32),
            colors=np.array([KIND_RGB.get(kind, UNKNOWN_RGB)],
                            dtype=np.uint8),
            labels=[entity_id],
            radii=rr.Radius.ui_points(4.0),
            show_labels=True,
        ),
    )


def panel_markdown(report: dict) -> str:
    """The deviations panel: plan-vs-actual table + findings with
    evidence. Pure function of the S3 report (test-gated directly)."""
    lines = [
        f"# Deviation panel — {report['lane']} lane",
        "",
        f"- log: `{report['scanned_log']}` (sha256 "
        f"`{report['log_sha256'][:16]}…`)",
        f"- plan: {report['plan_source']}",
        "",
        "## Plan vs actual (minutes from 06:00 UTC)",
        "",
        "| step | plan | actual | delta |",
        "|---|---|---|---|",
    ]
    actuals = report["actuals_min"]
    for step in sorted(report["plan"]):
        plan = report["plan"][step]
        actual = actuals.get(step)
        delta = (f"{actual - plan:+.1f}" if actual is not None else "—")
        actual_s = f"{actual:.1f}" if actual is not None else "—"
        lines.append(f"| {step} | {plan:.1f} | {actual_s} | {delta} |")
    lines += ["", f"## Findings ({len(report['findings'])})", ""]
    if not report["findings"]:
        lines.append("_no deviations — the lane matches its plan._")
    for f in report["findings"]:
        ev = ", ".join(f"`{i}`" for i in f["evidence"])
        lines.append(
            f"- `{f['deviation_id']}` **{f['kind']}** ({f['severity']}) — "
            f"{f['subject']} @ {f['at']}: {f['detail']} [evidence: {ev}]")
    lines += ["", report["stance"]]
    return "\n".join(lines)


def replay(run_dir: pathlib.Path, lane: str) -> dict:
    """Replay one lane's log into the active Rerun stream. Read-only:
    the canonical log is consumed, never written."""
    log_path = run_dir / LOG_NAME
    if not log_path.exists():
        raise SystemExit(f"no {log_path} — nothing to replay")

    events = deviation._records(log_path)
    plan = (deviation.physical_plan() if lane == "physical"
            else deviation.sim_plan())

    log_line()

    kinds: dict[str, str] = {}     # entity_id -> kind (from the log)
    entities_seen: set[str] = set()
    boundaries = 0
    for ev in events:
        at = ev.get("at")
        if at:
            rr.set_time(CYCLE_TIMELINE, timestamp=_epoch(at))
        etype = ev.get("type")
        payload = ev.get("payload") or {}
        if etype == "entity_created":
            eid = payload.get("entity_id")
            if eid:
                kinds[eid] = payload.get("kind")
                entities_seen.add(eid)
                _dot(eid, payload.get("step", ""), payload.get("kind"))
        elif etype == "entity_step_passed":
            eid = payload.get("entity_id")
            if eid:
                entities_seen.add(eid)
                _dot(eid, payload.get("step", ""), kinds.get(eid))
        elif etype == "count_checked":
            boundaries += 1
            rr.log(f"counts/{payload.get('step', '?')}",
                   rr.Scalars(payload.get("counted", 0)))

    # Deviations panel: the S3 detectors over the lane's plan — the
    # exit test's namesake surface (bottleneck reproduces as dwell
    # findings citing SIM- rows). End-of-replay, like m3's health doc.
    report = deviation.analyze(log_path, lane, plan)
    rr.log("deviations/doc",
           rr.TextDocument(panel_markdown(report),
                           media_type=rr.MediaType.MARKDOWN))

    by_kind: dict[str, int] = {}
    for f in report["findings"]:
        by_kind[f["kind"]] = by_kind.get(f["kind"], 0) + 1
    return {
        "lane": lane,
        "events": len(events),
        "entities": len(entities_seen),
        "boundaries": boundaries,
        "findings_by_kind": by_kind,
        "log_sha256": report["log_sha256"],
    }


def blueprint() -> rrb.Blueprint:
    return rrb.Blueprint(
        rrb.Tabs(
            rrb.Spatial3DView(origin="world", name="Line"),
            rrb.TextDocumentView(origin="deviations/doc", name="Deviations"),
            active_tab=0,
        ),
        rrb.TimePanel(),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="m5-viewer", description=__doc__)
    rr.script_add_args(parser)
    parser.add_argument("--run-dir", default="run",
                        help="dir containing the lane's events.jsonl "
                             "(run/, sim-run/, or sim-run/whatif-<name>/)")
    parser.add_argument("--lane", choices=("physical", "sim"), default="sim",
                        help="which lane's log to replay (default: sim — "
                             "this milestone's lane; physical needs "
                             "--lane physical --run-dir run)")
    args = parser.parse_args(argv)

    run_dir = pathlib.Path(args.run_dir)
    bp = blueprint()
    rr.script_setup(args, APP_ID, default_blueprint=bp)
    if not (args.stdout or args.save or args.headless):
        rr.send_blueprint(bp)

    summary = replay(run_dir, args.lane)
    kinds = ", ".join(f"{k}={v}" for k, v in
                      sorted(summary["findings_by_kind"].items())) or "none"
    print(f"[viewer] lane={summary['lane']} events={summary['events']} "
          f"entities={summary['entities']} boundaries={summary['boundaries']} "
          f"findings: {kinds} sha={summary['log_sha256'][:16]}…")
    rr.script_teardown(args)


if __name__ == "__main__":
    main()


__all__ = ["STATIONS", "CYCLE_TIMELINE", "log_line", "panel_markdown",
           "replay", "blueprint", "main"]