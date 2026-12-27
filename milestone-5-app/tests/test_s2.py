"""S2 — What-if = forward simulation: seeded scenarios, full shift,
deterministic, and the physical log still sacred.

No mocks, no network: every scenario runs the real engine end-to-end and
is asserted against the real log it writes. Directional claims (the
bottleneck stretches dwell, the outage stalls then recovers, the spike
scales the chain) are measured between two real runs — the clean
baseline and the scenario — never asserted from memory.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from milestone_5_app import registry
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


def _fresh_physical_log(tmp_path: Path) -> Path:
    store = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    try:
        run_cycle(store, scenario="clean", seed=42)
    finally:
        store.close()
    return tmp_path / "events.jsonl"


def _clean_baseline(tmp_path: Path):
    engine = SimEngine(seed=42)
    events = engine.run()
    path = write_sim_log(events, tmp_path / "clean-events.jsonl")
    return engine.summary(), path


def _run(key: str, tmp_path: Path, *, seed: int = 42) -> dict:
    return whatif.run_scenario(key, seed=seed, run_dir=tmp_path)


# ---------------------------------------------------------------------------
# S2 gate 1 — the menu is grounded in AMS 300-1's four problem types
# ---------------------------------------------------------------------------
def test_menu_is_grounded_in_the_ams_problem_frame():
    # GIVEN the menu and the problem-type frame it hangs on:
    assert set(whatif.SCENARIOS) == {"bottleneck", "machine_down",
                                     "demand_spike"}
    assert set(whatif.AMS_PROBLEM_TYPES) == {
        "process_specification", "micro_planning", "re_design",
        "plant_design"}

    # THEN every scenario declares a problem type from the frame, and
    # the fourth type (plant design) is documented as the menu's
    # boundary — a seam, not a faked scenario.
    for spec in whatif.SCENARIOS.values():
        assert spec.ams_problem_type in whatif.AMS_PROBLEM_TYPES
        assert spec.question and spec.label
    seam = whatif.AMS_PROBLEM_TYPES["plant_design"]
    assert "boundary" in seam and "out of scope" in seam.lower()


# ---------------------------------------------------------------------------
# S2 gate 2 — every scenario simulates a full shift on its own lane
# ---------------------------------------------------------------------------
def test_every_scenario_runs_a_full_shift_on_its_own_lane(tmp_path):
    # GIVEN the whole menu, seeded:
    for key in sorted(whatif.SCENARIOS):
        # WHEN the scenario runs end-to-end:
        report = _run(key, tmp_path)
        lane = tmp_path / "sim-run" / f"whatif-{key}"
        log = lane / "events.jsonl"

        # THEN it wrote its own lane: a registry-clean sim log and a
        # report whose citations name events that exist in that log
        # (motion honesty — the report cites what it derives from).
        assert log.exists() and (lane / "report.json").exists()
        recs = _records(log)
        assert any(r["type"] == "cycle_closed" for r in recs)
        assert all(r["source"] == "sim" for r in recs)
        assert all(r["event_id"].startswith("SIM-") for r in recs)
        check = registry.validate_log(log)
        assert check["violations"] == [] and check["undeclared_types"] == []
        ids = {r["event_id"] for r in recs}
        assert report["citations"]
        assert {c["event_id"] for c in report["citations"]} <= ids


# ---------------------------------------------------------------------------
# S2 gate 3 — determinism: same seed + scenario => same bytes
# ---------------------------------------------------------------------------
def test_same_seed_and_scenario_reproduce_byte_for_byte(tmp_path):
    for key in sorted(whatif.SCENARIOS):
        # Two independent run dirs — the lane path is per-run-dir, so
        # comparing the same path against itself would prove nothing.
        first = whatif.run_scenario(key, seed=42, run_dir=tmp_path / "a")
        second = whatif.run_scenario(key, seed=42, run_dir=tmp_path / "b")
        assert _sha256(Path(first["log"])) == _sha256(Path(second["log"]))

        # AND a different seed genuinely moves the bytes (the seed
        # drives the rng; nothing shared smuggles determinism in).
        other = whatif.run_scenario(key, seed=43, run_dir=tmp_path / "c")
        assert _sha256(Path(other["log"])) != _sha256(Path(first["log"]))


# ---------------------------------------------------------------------------
# S2 — bottleneck: dwell stretches, the line still closes
# ---------------------------------------------------------------------------
def test_bottleneck_stretches_dwell_without_breaking_the_line(tmp_path):
    clean, _ = _clean_baseline(tmp_path)
    report = _run("bottleneck", tmp_path)
    summary = report["summary"]

    # GIVEN the clean baseline's station completions: the bottleneck
    # (quality at a quarter rate) must push EVERY station's last
    # completion later than the clean run — the queue is the signal.
    for station in ("quality", "cut", "canning", "packing", "loading"):
        actual = summary["stations"][station]["last_complete"]
        assert actual > clean["stations"][station]["last_complete"], \
            f"{station} did not shift downstream of the bottleneck"

    # AND the line still closes with the counts reconciled — a what-if,
    # not a shutdown.
    recs = _records(Path(report["log"]))
    counts = {r["payload"]["step"]: r["payload"]
              for r in recs if r["type"] == "count_checked"}
    assert counts["canning"]["counted"] == 24
    assert counts["shipped"]["counted"] == 4
    assert any(r["type"] == "cycle_closed" for r in recs)


# ---------------------------------------------------------------------------
# S2 — machine down: stall, queue, recovery
# ---------------------------------------------------------------------------
def test_machine_down_stalls_then_recovers(tmp_path):
    clean, _ = _clean_baseline(tmp_path)
    summary = _run("machine_down", tmp_path)["summary"]

    # GIVEN the clean baseline: the canning outage must (a) leave
    # upstream untouched (cut completes on its own schedule), (b) grow
    # the canning queue while the station is down, and (c) finish
    # canning later than clean — the line recovers, it does not die.
    cut_actual = summary["stations"]["cut"]["last_complete"]
    cut_clean = clean["stations"]["cut"]["last_complete"]
    assert abs(cut_actual - cut_clean) < 1e-9   # upstream unaffected

    canning = summary["stations"]["canning"]
    assert canning["max_queue"] > clean["stations"]["canning"]["max_queue"]
    assert canning["last_complete"] > \
        clean["stations"]["canning"]["last_complete"]
    assert canning["units_processed"] == 24      # every can made


# ---------------------------------------------------------------------------
# S2 — demand spike: the whole chain scales, counts reconcile
# ---------------------------------------------------------------------------
def test_demand_spike_scales_the_whole_chain_as_specified(tmp_path):
    clean, _ = _clean_baseline(tmp_path)
    report = _run("demand_spike", tmp_path)
    recs = _records(Path(report["log"]))

    # GIVEN the doubled order (8 boxes / 48 cans / 48 pineapples /
    # 4 farm boxes in): the contract's arithmetic scales, and every
    # count boundary reconciles at the scaled quantities.
    order = next(r for r in recs if r["type"] == "order_placed")
    assert order["payload"]["qty_cans"] == 48
    assert order["payload"]["qty_boxes"] == 8
    counts = {r["payload"]["step"]: r["payload"]
              for r in recs if r["type"] == "count_checked"}
    for step in ("receiving", "quality", "cut", "canning"):
        assert counts[step]["expected"] == 48
        assert counts[step]["counted"] == 48
    for step in ("packing", "loading", "shipped"):
        assert counts[step]["expected"] == 8
        assert counts[step]["counted"] == 8

    # AND the lineage scales with it: 48 pineapples, 48 cans, 8 boxes
    # out, 4 farm boxes in — and the run is bigger than the clean one.
    kinds: dict[str, int] = {}
    for r in recs:
        if r["type"] == "entity_created":
            k = r["payload"]["kind"]
            kinds[k] = kinds.get(k, 0) + 1
    assert kinds == {"pineapple": 48, "can": 48, "box_out": 8,
                     "box_in": 4}
    assert len(recs) > clean["events_logged"]


# ---------------------------------------------------------------------------
# S2 invariant — the physical log is sacred across every what-if run
# ---------------------------------------------------------------------------
def test_physical_log_is_sacred_across_all_whatif_runs(tmp_path):
    physical = _fresh_physical_log(tmp_path)
    assert _sha256(physical) == ORACLE_SHA256
    before = _sha256(physical)

    for key in sorted(whatif.SCENARIOS):
        _run(key, tmp_path)

    assert _sha256(physical) == before