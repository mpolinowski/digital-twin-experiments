"""S3 — plan-vs-actual deviation: the anomaly trio (dwell, ts-regression,
count drift) on both lanes, same detector code, separate sidecars, no
cross-contamination.

No mocks, no network: every log is a real run — the physical lane through
``run_cycle`` (scenario-injected where the gate needs an anomaly), the sim
lane through the DES engine and the what-if menu. Findings are asserted
against the events they cite: evidence ids must exist in the log the
finding derives from (motion honesty).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_5_app import deviation
from milestone_5_app.process import run_cycle
from milestone_5_app.sim import whatif
from milestone_5_app.sim.engine import SimEngine, write_sim_log
from milestone_5_app.store import Store

ORACLE_SHA256 = ("2a50445c058078f255cb087bae1958404f6b4f8fd2299105e025957"
                 "49f4d6d40")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _physical_log(tmp_path: Path, scenario: str) -> Path:
    store = Store(tmp_path / f"{scenario}.db", tmp_path / f"{scenario}.jsonl")
    try:
        run_cycle(store, scenario=scenario, seed=42)
    finally:
        store.close()
    return tmp_path / f"{scenario}.jsonl"


def _sim_log(tmp_path: Path, scenario: str) -> Path:
    engine = SimEngine(seed=42, scenario=scenario)
    return write_sim_log(engine.run(), tmp_path / f"sim-{scenario}.jsonl")


def _ids(path: Path) -> set[str]:
    return {r["event_id"] for r in _records(path)}


# ---------------------------------------------------------------------------
# S3 gate — the clean lanes are contract-perfect: zero deviations
# ---------------------------------------------------------------------------
def test_clean_logs_on_both_lanes_have_zero_deviations(tmp_path):
    physical = _physical_log(tmp_path, "clean")
    assert _sha256(physical) == ORACLE_SHA256   # the oracle itself
    sim = _sim_log(tmp_path, "clean")

    # GIVEN each lane against its own plan — the physical contract and
    # the clean sim's schedule:
    assert deviation.scan_lane(_records(physical),
                               deviation.physical_plan(), "physical") == []
    # THEN the sim lane is equally clean against its own plan —
    # pipelining is the model, not drift (S2 verification log).
    assert deviation.scan_lane(_records(sim), deviation.sim_plan(),
                               "sim") == []


def test_sim_plan_is_seed_invariant_and_physical_plan_is_the_contract():
    # GIVEN the clock is contract-determined (station rates come from the
    # contract's windows) while the seed drives scores:
    assert deviation.sim_plan(seed=42) == deviation.sim_plan(seed=43)
    # THEN the physical plan is the contract table itself, cited to
    # process.py's clock schedule — receiving 125 ... close 246.
    plan = deviation.physical_plan()
    assert plan == {"receiving": 125.0, "quality": 130.0, "cut": 136.0,
                    "canning": 142.0, "packing": 160.0, "loading": 166.0,
                    "shipped": 245.0, "cycle_closed": 246.0}


# ---------------------------------------------------------------------------
# S3 gate — deviations flagged on the sim-vs-actual comparison
# ---------------------------------------------------------------------------
def test_bottleneck_whatif_flags_dwell_deviations_citing_sim_events(tmp_path):
    log = Path(whatif.run_scenario("bottleneck", seed=42,
                                   run_dir=tmp_path)["log"])
    findings = deviation.scan_lane(_records(log), deviation.sim_plan(),
                                   "sim")

    # GIVEN the bottleneck what-if run: every line station's count
    # boundary lands behind the clean sim's schedule — quality first
    # (the fault), the rest dragged by the queue.
    assert {f.subject for f in findings} == {
        "quality", "cut", "canning", "packing", "loading"}
    assert all(f.kind == "dwell_deviation" and f.severity == "warn"
               for f in findings)
    quality = next(f for f in findings if f.subject == "quality")
    assert quality.delta == pytest.approx(15.0)   # measured: 150 vs 135

    # THEN every finding cites events that exist in the log it derives
    # from (motion honesty — evidence rows, not verdicts).
    ids = _ids(log)
    for f in findings:
        assert f.evidence and set(f.evidence) <= ids
        assert all(i.startswith("SIM-") for i in f.evidence)


def test_machine_down_and_demand_spike_flag_what_they_should(tmp_path):
    down = Path(whatif.run_scenario("machine_down", seed=42,
                                    run_dir=tmp_path / "down")["log"])
    spike = Path(whatif.run_scenario("demand_spike", seed=42,
                                     run_dir=tmp_path / "spike")["log"])
    plan = deviation.sim_plan()

    # machine_down: the outage's stations drift, upstream (quality/cut)
    # stays on plan — the detector localises the fault.
    down_findings = deviation.scan_lane(_records(down), plan, "sim")
    assert {f.subject for f in down_findings} == {
        "canning", "packing", "loading"}

    # demand_spike: the doubled order pushes every station behind the
    # 24-unit plan — the AMS process-specification question answered
    # with deltas, not adjectives.
    spike_findings = deviation.scan_lane(_records(spike), plan, "sim")
    assert {f.subject for f in spike_findings} == {
        "quality", "cut", "canning", "packing", "loading"}


def test_dock_anchored_tail_never_drifts_across_the_menu(tmp_path):
    # The docstring's rationale, measured: the dock appointment (230)
    # and the tail (shipped 245, close 246) are fixed contract anchors
    # that absorb line slip — no dwell finding may ever name them, or
    # the "no dead detector" claim is fiction.
    for key in sorted(whatif.SCENARIOS):
        log = Path(whatif.run_scenario(key, seed=42,
                                       run_dir=tmp_path / key)["log"])
        subjects = {f.subject for f in
                    deviation.scan_lane(_records(log),
                                        deviation.sim_plan(), "sim")}
        assert subjects.isdisjoint({"shipped", "cycle_closed",
                                    "receiving"})


# ---------------------------------------------------------------------------
# S3 — the other two trio members, on real injected runs
# ---------------------------------------------------------------------------
def test_ts_desync_flags_cross_entity_regression_on_both_lanes(tmp_path):
    for lane, log, id_prefix in (
        ("physical", _physical_log(tmp_path, "ts_desync"), "EV-"),
        ("sim", _sim_log(tmp_path, "ts_desync"), "SIM-"),
    ):
        findings = deviation.scan_lane(
            _records(log),
            deviation.physical_plan() if lane == "physical"
            else deviation.sim_plan(),
            lane)
        regressions = [f for f in findings if f.kind == "ts_regression"]
        # CAN-003 is the injection's unit: created before its parent
        # PIN-003 completed cut — the cross-entity form this dialect
        # takes (the erp corpus: "the watchdog's cross-entity timing
        # check").
        assert len(regressions) == 1
        f = regressions[0]
        assert f.subject == "CAN-003" and f.severity == "info"
        ids = _ids(log)
        assert set(f.evidence) <= ids and len(f.evidence) == 2
        assert all(i.startswith(id_prefix) for i in f.evidence)


def test_count_shortfall_flags_count_drift_on_both_lanes(tmp_path):
    for lane, log, id_prefix in (
        ("physical", _physical_log(tmp_path, "count_shortfall"), "EV-"),
        ("sim", _sim_log(tmp_path, "count_shortfall"), "SIM-"),
    ):
        findings = deviation.scan_lane(
            _records(log),
            deviation.physical_plan() if lane == "physical"
            else deviation.sim_plan(),
            lane)
        drift = [f for f in findings if f.kind == "count_drift"]
        # The plan said 24, the log counted 23 — the gap is the finding.
        assert len(drift) == 1
        f = drift[0]
        assert f.subject == "quality" and f.severity == "warn"
        assert f.expected == 24.0 and f.actual == 23.0 and f.delta == -1.0
        assert f.evidence and set(f.evidence) <= _ids(log)
        assert all(i.startswith(id_prefix) for i in f.evidence)


# ---------------------------------------------------------------------------
# S3 gate — same detector, separate sidecars, no cross-contamination
# ---------------------------------------------------------------------------
def test_sidecars_are_lane_segregated_and_canonical_logs_are_sacred(tmp_path):
    # GIVEN one anomalous run per lane (physical ts_desync, sim
    # bottleneck — so the segregation assertions have real findings to
    # judge, not vacuous empties):
    physical = _physical_log(tmp_path, "ts_desync")
    sim = Path(whatif.run_scenario("bottleneck", seed=42,
                                   run_dir=tmp_path / "wif")["log"])
    before = (_sha256(physical), _sha256(sim))

    rep_p = deviation.analyze(physical, "physical", deviation.physical_plan())
    rep_s = deviation.analyze(sim, "sim", deviation.sim_plan())
    assert rep_p["findings"] and rep_s["findings"]
    out = tmp_path / "out"
    deviation.write_sidecars(out / "run", rep_p)
    deviation.write_sidecars(out / "sim-run", rep_s)

    # THEN each sidecar cites only its own lane's events, and each
    # report is tied to the exact bytes it scanned.
    for report, prefix in ((rep_p, "EV-"), (rep_s, "SIM-")):
        for f in report["findings"]:
            assert f["lane"] == ("physical" if prefix == "EV-" else "sim")
            assert all(i.startswith(prefix) for i in f["evidence"])
        assert report["log_sha256"] == _sha256(
            Path(report["scanned_log"]))
        assert report["plan_source"]
    assert rep_p["plan_source"] == deviation.CONTRACT_PLAN_SOURCE
    assert (out / "run" / "deviations.jsonl").exists()
    assert (out / "sim-run" / "deviation-report.json").exists()

    # AND the canonical logs are byte-identical after — the sidecar
    # write is read-only with respect to the log contract.
    assert (_sha256(physical), _sha256(sim)) == before


def test_cli_writes_sidecars_for_both_lanes(tmp_path, capsys):
    # GIVEN a project root with both lanes present:
    root = tmp_path / "project"
    (root / "run").mkdir(parents=True)
    (root / "sim-run").mkdir()
    store = Store(root / "run" / "plant.db", root / "run" / "events.jsonl")
    try:
        run_cycle(store, scenario="clean", seed=42)
    finally:
        store.close()
    write_sim_log(SimEngine(seed=42, scenario="clean").run(),
                  root / "sim-run" / "events.jsonl")

    # WHEN the CLI runs:
    deviation.main(["--run-dir", str(root)])

    # THEN both sidecar pairs exist and the summary names the lanes.
    out = capsys.readouterr().out
    assert "physical:" in out and "sim:" in out
    assert (root / "run" / "deviations.jsonl").exists()
    assert (root / "run" / "deviation-report.json").exists()
    assert (root / "sim-run" / "deviations.jsonl").exists()
    assert (root / "sim-run" / "deviation-report.json").exists()
    # The sacred log is untouched by the CLI run itself.
    assert _sha256(root / "run" / "events.jsonl") == ORACLE_SHA256


# --- sacred-log guard survives -O (review-fix regression) --------------------
def test_require_log_untouched_raises_runtime_error_not_assertion():
    # GIVEN a before/after pair that differs (the log was touched):
    # WHEN the guard runs:
    # THEN it raises RuntimeError — an assert would be stripped under
    # `python -O`, and this guard is the only enforcement of the
    # invariant that makes the sha256 pinning meaningful.
    with pytest.raises(RuntimeError, match="mutated"):
        deviation.require_log_untouched("sim", "aaa", "bbb", "test")

    # Identical digests pass silently:
    deviation.require_log_untouched("sim", "aaa", "aaa", "test")


def test_guard_still_raises_under_python_o():
    # The whole point: the check must NOT evaporate in optimized runs.
    # GIVEN a child interpreter started with -O (where any assert-based
    # guard would vanish without a trace):
    import os
    import subprocess
    import sys

    script = (
        "from milestone_5_app import deviation\n"
        "try:\n"
        "    deviation.require_log_untouched('sim', 'aaa', 'bbb', 'test')\n"
        "except RuntimeError:\n"
        "    print('RAISED')\n"
        "else:\n"
        "    print('SILENT')\n"
    )
    # WHEN the guard runs under -O (same interpreter, so the same
    # editable install is importable):
    proc = subprocess.run([sys.executable, "-O", "-c", script],
                          capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    # THEN the guard still fires:
    assert proc.stdout.strip() == "RAISED"
