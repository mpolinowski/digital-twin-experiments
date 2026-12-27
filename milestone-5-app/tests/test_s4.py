"""S4 — rules-first predictive maintenance: the seed rules fire on
planted failure history (seeded scenario runs through the real engines),
every recommendation is ADVISORY and cites its evidence, and ML stays a
documented seam — not built.

No mocks, no network: the "failure history" is real — injection scenarios
through the physical process engine and the DES engine, what-if runs
through the menu. The AST scan doubles as the structural proof that no
write-back path exists from this layer: predictive.py imports stdlib +
the S3 detectors, nothing else — it cannot reach the store, the adapter,
or the network even by accident.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from milestone_5_app import deviation, predictive
from milestone_5_app.process import run_cycle
from milestone_5_app.sim import whatif
from milestone_5_app.sim.engine import SimEngine, write_sim_log
from milestone_5_app.store import Store

ORACLE_SHA256 = ("2a50445c058078f255cb087bae1958404f6b4f8fd2299105e025957"
                 "49f4d6d40")
ALLOWED_IMPORTS = frozenset({
    "__future__", "argparse", "json", "dataclasses", "pathlib",
    "milestone_5_app", "milestone_5_app.deviation",
})


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _ids(path: Path) -> set[str]:
    return {r["event_id"] for r in _records(path)}


def _physical_log(tmp_path: Path, scenario: str) -> Path:
    store = Store(tmp_path / f"{scenario}.db", tmp_path / f"{scenario}.jsonl")
    try:
        run_cycle(store, scenario=scenario, seed=42)
    finally:
        store.close()
    return tmp_path / f"{scenario}.jsonl"


def _sim_log(tmp_path: Path, scenario: str) -> Path:
    return write_sim_log(SimEngine(seed=42, scenario=scenario).run(),
                         tmp_path / f"sim-{scenario}.jsonl")


def _whatif_log(tmp_path: Path, key: str) -> Path:
    return Path(whatif.run_scenario(key, seed=42,
                                    run_dir=tmp_path / key)["log"])


# ---------------------------------------------------------------------------
# S4 gate — rules fire on planted failure history, named with evidence
# ---------------------------------------------------------------------------
def test_seed_rules_fire_on_planted_history_named_with_evidence(tmp_path):
    # GIVEN the planted failure history — injected scenarios through the
    # real engines, what-if runs through the menu:
    planted = [
        ("physical", _physical_log(tmp_path, "count_shortfall"),
         deviation.physical_plan()),
        ("physical", _physical_log(tmp_path, "ts_desync"),
         deviation.physical_plan()),
        ("sim", _sim_log(tmp_path, "ts_desync"), deviation.sim_plan()),
        ("sim", _whatif_log(tmp_path, "bottleneck"), deviation.sim_plan()),
    ]
    fired: set[str] = set()
    for lane, log, plan in planted:
        report = predictive.analyze(log, lane, plan)
        recs = report["recommendations"]
        ids = _ids(log)

        # THEN every recommendation is ADVISORY (human approves — nothing
        # executes), named by the rule that fired, and cites events that
        # exist in the log it derives from.
        assert recs, f"{lane} {log.name}: no rule fired on planted history"
        for r in recs:
            assert r["status"] == "ADVISORY"
            assert r["rule"] in predictive.SEED_RULES
            assert r["kind"] == r["rule"]
            assert r["evidence"] and set(r["evidence"]) <= ids
            fired.add(r["rule"])

    # AND all three seed rules fire somewhere in the history — dwell,
    # ts-regression, count drift, no dead templates.
    assert fired == set(predictive.SEED_RULES) == {
        "dwell_deviation", "ts_regression", "count_drift"}


def test_recommendations_carry_the_findings_numbers(tmp_path):
    log = _whatif_log(tmp_path, "bottleneck")
    recs = predictive.analyze(log, "sim", deviation.sim_plan())[
        "recommendations"]
    quality = next(r for r in recs if r["subject"] == "quality")
    # The template is filled with the finding's own numbers — a human
    # reads the delta, not a verdict.
    assert "+15.0" in quality["recommendation"]
    assert "135" in quality["recommendation"] and "150" in quality[
        "recommendation"]


# ---------------------------------------------------------------------------
# S4 — a clean contract run is a fixture, not a failure history
# ---------------------------------------------------------------------------
def test_clean_history_produces_no_recommendations(tmp_path):
    physical = _physical_log(tmp_path, "clean")
    assert _sha256(physical) == ORACLE_SHA256
    sim = _sim_log(tmp_path, "clean")
    assert predictive.analyze(physical, "physical",
                              deviation.physical_plan())[
        "recommendations"] == []
    assert predictive.analyze(sim, "sim", deviation.sim_plan())[
        "recommendations"] == []


# ---------------------------------------------------------------------------
# S4 gate — ML documented as a later seam, not built
# ---------------------------------------------------------------------------
def test_ml_is_a_documented_seam_not_built():
    seam = predictive.ML_SEAM
    # The seam says what ROADMAP 4.4 says: rules first, ML only after
    # failure history exists — which we don't have — and it is NOT BUILT.
    assert "ROADMAP 4.4" in seam and "failure history" in seam
    assert "Not built" in seam
    # And the module's import set proves it structurally: stdlib + the
    # S3 detectors only. No ML library, no store, no adapter, no network
    # — there is no write-back path from this layer even by accident.
    tree = ast.parse(Path(predictive.__file__).read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:      # relative import inside the package
                imported.add("milestone_5_app")
                if node.module:
                    imported.add(f"milestone_5_app.{node.module}")
                imported.update(f"milestone_5_app.{a.name}"
                                for a in node.names)
            else:
                imported.add(node.module or "")
    assert imported <= ALLOWED_IMPORTS, f"unexpected imports: {imported}"


# ---------------------------------------------------------------------------
# S4 gate — recommendation sidecar dump
# ---------------------------------------------------------------------------
def test_cli_dumps_recommendation_sidecars_and_leaves_logs_sacred(tmp_path,
                                                                  capsys):
    root = tmp_path / "project"
    (root / "run").mkdir(parents=True)
    (root / "sim-run").mkdir()
    # Planted history in both lanes: physical count shortfall, sim
    # bottleneck — so the dumps have real ADVISORY rows to show.
    store = Store(root / "run" / "plant.db", root / "run" / "events.jsonl")
    try:
        run_cycle(store, scenario="count_shortfall", seed=42)
    finally:
        store.close()
    bottleneck = _whatif_log(root, "bottleneck")
    (root / "sim-run" / "events.jsonl").write_bytes(bottleneck.read_bytes())
    before = _sha256(root / "run" / "events.jsonl")

    predictive.main(["--run-dir", str(root)])

    out = capsys.readouterr().out
    assert "physical:" in out and "sim:" in out and "ADVISORY" in out
    for lane_dir in ("run", "sim-run"):
        dump = root / lane_dir / "recommendations.jsonl"
        report_path = root / lane_dir / "recommendations-report.json"
        assert dump.exists() and report_path.exists()
        rows = [json.loads(line) for line in dump.read_text().splitlines()]
        assert rows and all(r["status"] == "ADVISORY" for r in rows)
        report = json.loads(report_path.read_text())
        assert report["ml_seam"] == predictive.ML_SEAM
        assert report["log_sha256"] == _sha256(
            Path(report["scanned_log"]))
    # The canonical log is byte-identical after — recommendations are a
    # read-only shadow.
    assert _sha256(root / "run" / "events.jsonl") == before
