"""Chaos runner (R3 / ROADMAP 5.4): inject → observe → assert.

The Harness is the injection surface. It runs the REAL pipeline and the
REAL lifecycle monitor over a REAL jsonl log in a scratch run dir — the
only simulated things are the clock (deterministic, seeded) and the
transport facts (``transport_lost``/``transport_connected`` are exactly
the callbacks ``MqttSource`` fires on TCP drop/reconnect, so the code
under test is the production code).

Every scenario asserts the gate's contract against the log and the
health doc — **named gap, no silent data loss, clean recovery** — and
the runner records the whole injection timeline (marks + checks, with
sim-clock offsets) so the result is auditable and renderable:

    m6-chaos --run-dir run/chaos --seed 7 --latency-n 10
    m6-chaos --run-dir run/chaos --scenario clock_skew --svg chaos.svg

Exit code: 0 = every scenario passed, 1 = at least one failed.
Determinism: same seed → byte-identical logs (the clock never touches
wall time; every stamp flows through ``SimClock``). The one wall-clock
exception is ``measure_latency`` — it measures, and says so.
"""
from __future__ import annotations

import argparse
import html
import json
import random
import shutil
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .. import health
from ..adapter import METHOD_EMULATOR, IngestPipeline, load_mapping
from ..lifecycle import LifecycleMonitor
from .scenarios import SCENARIOS, SCENARIOS_BY_NAME, Scenario

# A fixed origin so logs are byte-identical across runs at the same
# seed — determinism includes the timestamps, not just the shapes.
_ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()


class ScenarioFailure(Exception):
    """A scenario blew up in a way the named checks did not catch —
    an unexpected exception inside the run, wrapped with the scenario
    name so the report always says WHICH scenario failed and WHY."""

    def __init__(self, scenario_name: str, error: str) -> None:
        super().__init__(f"{scenario_name}: {error}")
        self.scenario_name = scenario_name
        self.error = error


class SimClock:
    """The suite's only clock. ``epoch()`` for the monitor's float
    clock, ``stamp(offset)`` for the pipeline's record stamps.
    ``advance(s)`` moves time; nothing here ever reads wall time —
    a chaos suite that depends on the wall clock is not a chaos suite,
    it's a coin flip with extra steps."""

    def __init__(self, origin: float = _ORIGIN) -> None:
        self._epoch = origin

    def epoch(self) -> float:
        return self._epoch

    def advance(self, dt: float) -> None:
        self._epoch += dt

    def stamp(self, offset: float = 0.0) -> str:
        """Aware ISO stamp in the m3+ dialect — and ``offset`` is how
        clock skew enters: the source's clock lags, the log's line
        order stays arrival order."""
        return datetime.fromtimestamp(self._epoch + offset,
                                      tz=timezone.utc).isoformat()


class Harness:
    """One scenario's world: scratch run dir, seeded rng, sim clock,
    and the real pipeline + monitor over it. ``restart()`` is the real
    restart — a fresh pipeline and monitor constructed over the same
    log, which exercises the actual resume path (WAL truncation,
    seq/id continuation, blind-window reconstruction)."""

    MQTT_ID = "chaos"

    def __init__(self, run_dir: str | Path, seed: int = 7) -> None:
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.seed = seed
        self.rng = random.Random(seed)
        self.clock = SimClock()
        self.timeline: list[dict] = []
        self._skew = 0.0
        self._mapping = load_mapping()
        self._build()

    def _build(self) -> None:
        # The production shapes, exactly: pipeline stamps records from
        # the clock (+skew for injection), the monitor accounts wires.
        self.pipeline = IngestPipeline(
            self.run_dir, self.MQTT_ID, mapping=self._mapping,
            clock=lambda: self.clock.stamp(self._skew),
            method=METHOD_EMULATOR)
        self.monitor = LifecycleMonitor(self.pipeline, clock=self.clock.epoch)

    # -- injection surface ----------------------------------------------------
    def feed(self, n: int = 1, skew_s: float = 0.0) -> list[dict]:
        """Feed n wire messages through the real decode → append path.
        ``skew_s`` backdates the record stamps (clock-skew injection);
        arrival order and seqs stay honest."""
        topic = f"{self.pipeline.root}/mute/state/0"  # heartbeat rule
        records = []
        for _ in range(n):
            self.clock.advance(1.0)
            self._skew = skew_s
            payload = json.dumps({"val": self.rng.randint(0, 999)})
            record = self.monitor.ingest(topic, payload)
            self._skew = 0.0
            records.append(record)
        return records

    def partition(self, detail: str) -> None:
        """Drop the transport — the exact callback MqttSource fires on
        TCP loss. The monitor declares the death; nothing else."""
        self.mark("inject", "network partition", detail)
        self.monitor.transport_lost(detail)

    def heal(self) -> None:
        self.monitor.transport_connected()
        self.mark("inject", "transport heal", "paho on_connect fires; "
                   "rebirth waits for the first wire message")

    def restart(self) -> None:
        """Process restart: fresh pipeline + monitor over the same log.
        The real resume code runs — truncation, seq/id continuation,
        blind-window reconstruction, hole dedup."""
        self.mark("inject", "process restart",
                  "new pipeline + monitor constructed over the same log")
        self._build()

    def append_raw(self, text: str) -> None:
        """Append raw bytes to the log without a trailing newline —
        simulating a writer that died mid-flush. Deliberately bypasses
        the pipeline: this is the crash, not the writer."""
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(text)

    # -- observation surface --------------------------------------------------
    @property
    def log_path(self) -> Path:
        return self.pipeline.log_path

    def log_bytes(self) -> bytes:
        if self.log_path.exists():
            return self.log_path.read_bytes()
        return b""

    def records(self) -> tuple[list[dict], bool, list[int]]:
        """(events, torn_tail, corrupt_lines) — the reader's honest
        view: dirt reported as data, never swallowed."""
        return health.read_ingest_log(self.log_path)

    def doc(self, t: float | None = None):
        """The health doc at sim time t (default: now), torn flag wired
        through exactly as the health CLI wires it."""
        events, torn, corrupt = self.records()
        if t is None:
            t = self.clock.epoch()
        return health.health_doc(events, t, torn_tail=torn), torn, corrupt

    # -- accounting -----------------------------------------------------------
    def mark(self, phase: str, what: str, detail: str = "") -> None:
        self.timeline.append({"at": self.clock.epoch(), "kind": "mark",
                              "phase": phase, "what": what, "detail": detail})

    def check(self, name: str, ok: bool, why: str) -> bool:
        """Record a named assertion. Failures are collected, not raised
        at the first one — a chaos report that stops at failure #1
        hides failures #2 and #3, and debugging one at a time is how
        suites rot."""
        self.timeline.append({"at": self.clock.epoch(), "kind": "check",
                              "check": name, "ok": bool(ok), "why": why})
        return bool(ok)


# ---------------------------------------------------------------------------
# latency: measured, never extrapolated
# ---------------------------------------------------------------------------
def measure_latency(n: int = 10) -> dict:
    """Own-measured append-path latency (ingestion-standards.md:
    "measure your own latency" — no borrowing Cho & Noh's numbers).

    What is measured: ``IngestPipeline.ingest`` — route, decode, stamp,
    append, close — wall-clock, on a real file with a growing log (the
    production shape), on this machine, now. No fsync: the pipeline
    commits through OS buffering, so the number describes the seam the
    twin actually runs, not an idealized one. n samples; the raw
    samples travel with the summary so nobody has to trust an
    average alone."""
    with _scratch_dir() as run_dir:
        pipeline = IngestPipeline(run_dir, "latency")  # real wall clock
        topic = f"{pipeline.root}/mute/state/0"
        samples_ms: list[float] = []
        for i in range(n):
            payload = json.dumps({"val": i})
            t0 = time.perf_counter()
            pipeline.ingest(topic, payload)
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
    ordered = sorted(samples_ms)
    return {
        "what": "IngestPipeline.ingest: wire message -> committed log "
                "line (OS-buffered, no fsync), real file, growing log",
        "n": n,
        "unit": "ms",
        "min": round(ordered[0], 3),
        "median": round(statistics.median(ordered), 3),
        "mean": round(statistics.mean(ordered), 3),
        "max": round(ordered[-1], 3),
        "samples": [round(s, 3) for s in samples_ms],
    }


class _scratch_dir:
    """Temp run dir for latency measurement — removed on exit, never
    mixed with scenario output."""

    def __enter__(self) -> Path:
        import tempfile
        self._path = Path(tempfile.mkdtemp(prefix="m6-chaos-latency-"))
        return self._path

    def __exit__(self, *exc) -> None:
        shutil.rmtree(self._path, ignore_errors=True)


# ---------------------------------------------------------------------------
# run: scenario -> result, all -> report
# ---------------------------------------------------------------------------
def run_scenario(scenario: Scenario, run_dir: str | Path,
                 seed: int = 7) -> dict:
    """Inject → observe → assert, once, against a clean scratch dir.
    The scenario's own run dir is removed first: a chaos suite reports
    on THIS run, and stale logs from a previous one would lie."""
    scen_dir = Path(run_dir) / scenario.name
    shutil.rmtree(scen_dir, ignore_errors=True)
    harness = Harness(scen_dir, seed=seed)
    t0 = time.perf_counter()
    error = None
    try:
        scenario.run(harness)
    except Exception as exc:  # noqa: BLE001 — a crash IS a finding
        error = f"{type(exc).__name__}: {exc}"
    checks = [e for e in harness.timeline if e["kind"] == "check"]
    failed = [e["check"] for e in checks if not e["ok"]]
    final_doc, _, _ = harness.doc()
    return {
        "name": scenario.name,
        "expected": scenario.expected,
        "seed": seed,
        "passed": not failed and error is None,
        "failed_checks": failed,
        "error": error,
        "duration_s": round(time.perf_counter() - t0, 4),
        "timeline": harness.timeline,
        "final_doc": final_doc,
    }


def run_all(seed: int = 7, run_dir: str | Path = "run/chaos",
            latency_n: int = 10,
            scenarios: list[Scenario] | None = None) -> dict:
    """The whole suite: every scenario + the latency measurement.
    ``scenarios`` defaults to all four named injections."""
    chosen = scenarios if scenarios is not None else SCENARIOS
    results = [run_scenario(s, run_dir, seed) for s in chosen]
    return {
        "seed": seed,
        "run_dir": str(run_dir),
        "passed": all(r["passed"] for r in results),
        "latency": measure_latency(latency_n),
        "scenarios": results,
    }


# ---------------------------------------------------------------------------
# report: console timeline + JSON + SVG
# ---------------------------------------------------------------------------
def _render_console(report: dict) -> str:
    out = [f"chaos suite — seed {report['seed']}, run dir "
           f"{report['run_dir']}", "=" * 64]
    for r in report["scenarios"]:
        verdict = "PASS" if r["passed"] else "FAIL"
        out.append(f"\n{r['name']}  [{verdict}]  {r['duration_s']}s")
        out.append(f"  expected: {r['expected']}")
        for e in r["timeline"]:
            if e["kind"] == "mark":
                out.append(f"  T+{e['at'] - _ORIGIN:6.1f}s  [{e['phase']}] "
                           f"{e['what']}"
                           + (f" — {e['detail']}" if e["detail"] else ""))
            else:
                mark = "ok  " if e["ok"] else "FAIL"
                out.append(f"  T+{e['at'] - _ORIGIN:6.1f}s  [{mark}] "
                           f"{e['check']} — {e['why']}")
        if r["error"]:
            out.append(f"  ERROR: {r['error']}")
    lat = report["latency"]
    out.append("\nlatency (own measurement, n=%d): min %.3f / median %.3f "
               "/ mean %.3f / max %.3f ms" % (lat["n"], lat["min"],
                                              lat["median"], lat["mean"],
                                              lat["max"]))
    out.append(f"samples: {lat['samples']}")
    out.append("\n" + ("ALL SCENARIOS PASSED" if report["passed"]
                       else "SUITE FAILED"))
    return "\n".join(out)


def render_timeline_svg(report: dict) -> str:
    """The chaos timeline visual (MISSION gate, post 5): one row per
    scenario, sim-clock axis, marks as labeled ticks, checks as dots
    (green = passed, red = failed). Honest and boring on purpose —
    it shows WHEN each injection and assertion happened, nothing else."""
    row_h, label_w, plot_w, pad = 90, 220, 900, 40
    height = 60 + row_h * len(report["scenarios"]) + 60
    width = label_w + plot_w + 2 * pad
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" font-family="monospace" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="#101418"/>',
        f'<text x="{pad}" y="28" fill="#e0e0e0">chaos timeline — seed '
        f'{report["seed"]} (sim-clock seconds from origin)</text>',
    ]
    for i, r in enumerate(report["scenarios"]):
        y0 = 60 + i * row_h
        color = "#2e7d32" if r["passed"] else "#c62828"
        parts.append(
            f'<text x="{pad}" y="{y0 + 24}" fill="{color}">'
            f'{html.escape(r["name"])} [{"PASS" if r["passed"] else "FAIL"}]'
            f'</text>')
        entries = r["timeline"]
        ats = [e["at"] for e in entries] or [0.0]
        lo, hi = min(ats), max(ats)
        span = (hi - lo) or 1.0

        def x(at: float) -> float:
            return label_w + pad + (at - lo) / span * (plot_w - 20)

        parts.append(f'<line x1="{label_w + pad}" y1="{y0 + 40}" '
                     f'x2="{label_w + pad + plot_w - 20}" y2="{y0 + 40}" '
                     f'stroke="#37474f" stroke-width="1"/>')
        # Label layout: place each mark label on the first row that does not
        # collide with one already placed (shelf algorithm, monospace width
        # estimate), and flip the text anchor near the right edge so labels
        # grow inward instead of clipping off the canvas.
        char_w = 7.2  # monospace advance at font-size 12
        shelves: list[float] = []  # right edge of the last label per row
        for e in entries:
            ex = x(e["at"])
            if e["kind"] == "mark":
                parts.append(
                    f'<line x1="{ex}" y1="{y0 + 32}" x2="{ex}" '
                    f'y2="{y0 + 48}" stroke="#90a4ae" stroke-width="1"/>')
                what = html.escape(e["what"])
                w = len(e["what"]) * char_w + 6
                anchor = "end" if ex + w > width - pad else "start"
                lx0, lx1 = (ex - w, ex) if anchor == "end" else (ex, ex + w)
                row = next((k for k, edge in enumerate(shelves)
                            if lx0 >= edge + 8), None)
                if row is None:
                    shelves.append(lx1)
                    row = len(shelves) - 1
                else:
                    shelves[row] = lx1
                parts.append(
                    f'<text x="{ex}" y="{y0 + 62 + row * 12}" '
                    f'text-anchor="{anchor}" '
                    f'fill="#90a4ae">{what}</text>')
            else:
                c = "#66bb6a" if e["ok"] else "#ef5350"
                parts.append(
                    f'<circle cx="{ex}" cy="{y0 + 40}" r="5" fill="{c}">'
                    f'<title>{html.escape(e["check"])} — '
                    f'{html.escape(e["why"])}</title></circle>')
        if r["error"]:
            parts.append(f'<text x="{label_w + pad}" y="{y0 + 84}" '
                         f'fill="#ef5350">ERROR: '
                         f'{html.escape(r["error"])}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="m6-chaos",
        description="chaos suite: inject → observe → assert "
                    "(partition, broker restart, torn tail, clock skew)")
    ap.add_argument("--run-dir", default="run/chaos",
                    help="scratch output (scenario logs + timeline.json)")
    ap.add_argument("--seed", type=int, default=7,
                    help="seed for the injected randomness (default 7)")
    ap.add_argument("--latency-n", type=int, default=10,
                    help="latency samples, own measurement (default 10)")
    ap.add_argument("--scenario", action="append", default=None,
                    metavar="NAME",
                    help="run one scenario by name (repeatable); "
                         f"default: all of {', '.join(s.name for s in SCENARIOS)}")
    ap.add_argument("--timeline", default=None,
                    help="timeline JSON path (default <run-dir>/timeline.json)")
    ap.add_argument("--svg", default=None,
                    help="also render the timeline visual to this .svg path")
    args = ap.parse_args(argv)

    scenarios = None
    if args.scenario:
        unknown = [n for n in args.scenario if n not in SCENARIOS_BY_NAME]
        if unknown:
            ap.error(f"unknown scenario(s): {', '.join(unknown)}")
        scenarios = [SCENARIOS_BY_NAME[n] for n in args.scenario]

    report = run_all(seed=args.seed, run_dir=args.run_dir,
                     latency_n=args.latency_n, scenarios=scenarios)
    print(_render_console(report))

    timeline_path = Path(args.timeline or Path(args.run_dir) / "timeline.json")
    timeline_path.parent.mkdir(parents=True, exist_ok=True)
    timeline_path.write_text(json.dumps(report, indent=2, sort_keys=True)
                             + "\n", encoding="utf-8")
    print(f"\ntimeline: {timeline_path}")
    if args.svg:
        svg_path = Path(args.svg)
        svg_path.parent.mkdir(parents=True, exist_ok=True)
        svg_path.write_text(render_timeline_svg(report), encoding="utf-8")
        print(f"visual:   {svg_path}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())