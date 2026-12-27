"""Exit test — the viewer replays each lane's log into Rerun.

m3's viewer-test pattern (no recording stream, no viewer, real
replay() with rr.log/rr.set_time captured) plus the pure panel
function: the bottleneck must reproduce as entity congestion AND as
dwell findings citing SIM- rows; the physical log must be byte-identical
after any replay.

No mocks beyond the rr capture (the m3 precedent — the capture IS the
test seam); every log is a real run.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import rerun as rr

from milestone_5_app import deviation, viewer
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


def _physical_dir(tmp_path: Path, scenario: str) -> Path:
    d = tmp_path / f"phys-{scenario}"
    d.mkdir()
    store = Store(d / "plant.db", d / "events.jsonl")
    try:
        run_cycle(store, scenario=scenario, seed=42)
    finally:
        store.close()
    return d


def _sim_dir(tmp_path: Path, scenario: str) -> Path:
    d = tmp_path / f"sim-{scenario}"
    d.mkdir()
    write_sim_log(SimEngine(seed=42, scenario=scenario).run(),
                  d / "events.jsonl")
    return d


def _replay_with_capture(monkeypatch, run_dir: Path, lane: str):
    """Real replay(), rr.log/rr.set_time captured (m3's test_l4 pattern).

    Returns (calls, timelines, summary): (path, args, kwargs) triples,
    every timeline name set_time saw, and the replay summary.
    """
    calls: list[tuple[str, tuple, dict]] = []
    timelines: list[str] = []
    monkeypatch.setattr(
        rr, "set_time",
        lambda timeline, *a, **k: timelines.append(timeline))
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a, k)))
    summary = viewer.replay(run_dir, lane)
    return calls, timelines, summary


# ---------------------------------------------------------------------------
# Exit test — the simulated bottleneck reproduces in the viewer
# ---------------------------------------------------------------------------
def test_bottleneck_replay_reproduces_congestion_and_names_dwell(tmp_path,
                                                                 monkeypatch):
    log_dir = Path(whatif.run_scenario(
        "bottleneck", seed=42, run_dir=tmp_path / "wif")["log"]).parent
    before = _sha256(log_dir / "events.jsonl")

    calls, timelines, summary = _replay_with_capture(
        monkeypatch, log_dir, "sim")

    # THEN the replay is real: one shared timeline scrubs everything,
    # entity dots move along the line, count boundaries log scalars.
    assert set(timelines) == {viewer.CYCLE_TIMELINE}
    paths = {path for path, _, _ in calls}
    assert "world/entities/PIN-001" in paths   # traffic dots logged
    assert "world/entities/CAN-001" in paths
    assert "counts/receiving" in paths          # boundary scalars
    assert "deviations/doc" in paths            # the panel landed

    # AND the panel names the bottleneck: dwell deviations with the
    # finding's own numbers and SIM- evidence (the gate's namesake).
    report = deviation.analyze(log_dir / "events.jsonl", "sim",
                               deviation.sim_plan())
    md = viewer.panel_markdown(report)
    assert "dwell_deviation" in md and "quality" in md
    assert "+15.0" in md and "135.0" in md and "150.0" in md
    sim_ids = {i for f in report["findings"] for i in f["evidence"]}
    assert sim_ids and all(i.startswith("SIM-") for i in sim_ids)
    for ev_id in sim_ids:
        assert f"`{ev_id}`" in md   # every cited id appears in the panel

    # AND the summary agrees with the log itself.
    events = _records(log_dir / "events.jsonl")
    assert summary["events"] == len(events)
    assert summary["findings_by_kind"] == {"dwell_deviation": 5}
    assert summary["log_sha256"] == _sha256(log_dir / "events.jsonl")

    # AND the canonical log is byte-identical after — read-only replay.
    assert _sha256(log_dir / "events.jsonl") == before


def test_replay_summary_counts_are_derived_from_the_log(tmp_path,
                                                        monkeypatch):
    sim_dir = _sim_dir(tmp_path, "clean")
    calls, _, summary = _replay_with_capture(monkeypatch, sim_dir, "sim")

    events = _records(sim_dir / "events.jsonl")
    entity_ids = {
        ev["payload"]["entity_id"]
        for ev in events
        if ev["type"] in ("entity_created", "entity_step_passed")
        and ev["payload"].get("entity_id")
    }
    assert summary["entities"] == len(entity_ids)
    assert summary["boundaries"] == sum(
        1 for ev in events if ev["type"] == "count_checked")

    # Every entity the log names gets a dot path (no invented extras,
    # no dropped entities).
    logged = {p.split("/")[-1] for p, _, _ in calls
              if p.startswith("world/entities/")}
    assert logged == entity_ids


# ---------------------------------------------------------------------------
# Exit test — clean lanes: the panel says so, in words
# ---------------------------------------------------------------------------
def test_clean_sim_replay_panel_reports_no_deviations(tmp_path,
                                                      monkeypatch):
    sim_dir = _sim_dir(tmp_path, "clean")
    _, _, summary = _replay_with_capture(monkeypatch, sim_dir, "sim")
    report = deviation.analyze(sim_dir / "events.jsonl", "sim",
                               deviation.sim_plan())
    md = viewer.panel_markdown(report)

    assert summary["findings_by_kind"] == {}
    assert "no deviations" in md
    # The plan-vs-actual table still renders every contract boundary.
    for step in deviation.physical_plan():
        assert f"| {step} |" in md


def test_physical_lane_replays_and_stays_sacred(tmp_path, monkeypatch):
    phys_dir = _physical_dir(tmp_path, "clean")
    log = phys_dir / "events.jsonl"
    assert _sha256(log) == ORACLE_SHA256

    _, _, summary = _replay_with_capture(monkeypatch, phys_dir,
                                         "physical")

    # The physical lane replays against the CONTRACT plan and finds
    # nothing (contract-perfect) — and the oracle log is byte-identical.
    assert summary["lane"] == "physical"
    assert summary["findings_by_kind"] == {}
    assert _sha256(log) == ORACLE_SHA256


# ---------------------------------------------------------------------------
# Exit test — the panel is a pure function of the S3 report
# ---------------------------------------------------------------------------
def test_panel_markdown_renders_findings_with_evidence_and_stance():
    # GIVEN the bottleneck report (real run, real findings):
    import tempfile
    with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
        log_dir = Path(
            whatif.run_scenario("bottleneck", seed=42,
                                run_dir=Path(tmp))["log"]).parent
        report = deviation.analyze(log_dir / "events.jsonl", "sim",
                                   deviation.sim_plan())

    md = viewer.panel_markdown(report)

    # THEN every finding renders with its id, kind, subject, evidence,
    # and the panel carries the plan source and the stance line.
    for f in report["findings"]:
        assert f"`{f['deviation_id']}`" in md
        assert f"**{f['kind']}**" in md
        assert f["subject"] in md
        for ev_id in f["evidence"]:
            assert f"`{ev_id}`" in md
    assert "clean sim schedule" in md       # plan source named
    assert report["stance"] in md           # stance carried verbatim
    assert md.startswith("# Deviation panel — sim lane")


def test_missing_log_fails_loudly(tmp_path):
    # No events.jsonl in the run dir — the viewer must say so, not
    # replay an empty world.
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit, match="events.jsonl"):
        viewer.replay(tmp_path / "empty", "sim")