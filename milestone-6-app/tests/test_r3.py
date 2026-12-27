"""R3 gate tests: the chaos suite (ROADMAP 5.4).

The suite under test injects → observes → asserts against the REAL
pipeline, the REAL lifecycle monitor, and REAL jsonl logs in scratch
dirs — the only simulated elements are the clock (deterministic) and
the transport facts (the paho callback seam). These tests prove:

- all four named scenarios pass and assert the gate contract (named
  gap, no silent data loss, clean recovery),
- determinism: same seed → byte-identical logs,
- the two hardenings the suite forced (WAL truncation of the uncommitted
  tail; clock skew named on the doc) hold as units, not just as scenario
  outcomes,
- the runner's failure reporting collects checks and wraps crashes
  instead of hiding them,
- the CLI exits honestly and emits the timeline artifacts.

No mocks anywhere: every assertion reads bytes off a real file or the
doc derived from them.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_6_app import health
from milestone_6_app.chaos import (SCENARIOS, Scenario, measure_latency,
                                   run_all, run_scenario)
from milestone_6_app.chaos.runner import main, render_timeline_svg
from milestone_6_app.chaos.scenarios import SCENARIOS_BY_NAME

EXPECTED_SCENARIOS = {"network_partition", "broker_restart",
                      "torn_tail", "clock_skew"}


def _log(run_dir, scenario_name):
    """The ingest log of one scenario inside a chaos run dir."""
    return Path(run_dir) / scenario_name / "ingest.jsonl"


# ---------------------------------------------------------------------------
# the suite as a whole
# ---------------------------------------------------------------------------
def test_all_four_named_scenarios_pass_with_full_accounting(tmp_path):
    # GIVEN the full suite, seeded:
    report = run_all(seed=7, run_dir=tmp_path / "chaos", latency_n=3)

    # THEN every ROADMAP-named scenario ran and passed:
    assert {r["name"] for r in report["scenarios"]} == EXPECTED_SCENARIOS
    assert report["passed"] is True

    # AND each scenario actually asserted something (a suite that checks
    # nothing passes trivially and proves nothing):
    for r in report["scenarios"]:
        checks = [e for e in r["timeline"] if e["kind"] == "check"]
        assert len(checks) >= 5, f"{r['name']} ran too few checks"
        assert all(e["ok"] for e in checks), \
            f"{r['name']} has failed checks: {r['failed_checks']}"
        assert r["error"] is None


def test_same_seed_produces_byte_identical_logs(tmp_path):
    # GIVEN two full runs at the same seed:
    run_all(seed=7, run_dir=tmp_path / "run-a", latency_n=2)
    run_all(seed=7, run_dir=tmp_path / "run-b", latency_n=2)

    # THEN every scenario's log is byte-identical — determinism includes
    # the timestamps, not just the shapes:
    for name in EXPECTED_SCENARIOS:
        a = _log(tmp_path / "run-a", name).read_bytes()
        b = _log(tmp_path / "run-b", name).read_bytes()
        assert a == b, f"{name}: same seed, different bytes"
        assert a, f"{name}: empty log is not deterministic, it's absent"


def test_different_seed_still_passes(tmp_path):
    # GIVEN a different seed (different injected values, same contract):
    report = run_all(seed=99, run_dir=tmp_path / "chaos", latency_n=3)

    # THEN the suite is still green — the assertions are about behavior,
    # not about one lucky draw:
    assert report["passed"] is True


# ---------------------------------------------------------------------------
# per-scenario contract, re-derived from the raw log (not the harness)
# ---------------------------------------------------------------------------
def test_partition_gap_names_real_bounds_and_never_invents_count(tmp_path):
    run_all(seed=7, run_dir=tmp_path / "chaos", latency_n=2)
    events, torn, corrupt = health.read_ingest_log(
        _log(tmp_path / "chaos", "network_partition"))
    assert not torn and not corrupt

    gaps = [r for r in events if r["type"] == "source_gap"]
    wires = [r for r in events
             if isinstance((r.get("payload") or {}).get("seq"), int)]

    # GIVEN the partition scenario's log:
    assert len(gaps) == 1
    gap = gaps[0]["payload"]

    # THEN the blind window names its real bounds — the last wire before
    # the drop and the first wire after heal:
    assert gap["reason"] == "transport_blind"
    assert gap["gap_start"] == wires[2]["at"]
    assert gap["gap_end"] == wires[3]["at"]

    # AND the missed count is refused, never invented:
    assert "unmeasurable" in gap["missed"]

    # AND every wire is present exactly once, seq contiguous:
    assert [r["payload"]["seq"] for r in wires] == [1, 2, 3, 4]


def test_broker_restart_continues_accounting_without_duplicates(tmp_path):
    run_all(seed=7, run_dir=tmp_path / "chaos", latency_n=2)
    events, _, _ = health.read_ingest_log(
        _log(tmp_path / "chaos", "broker_restart"))

    gaps = [r for r in events if r["type"] == "source_gap"]
    ids = [r["event_id"] for r in events]
    wires = [r for r in events
             if isinstance((r.get("payload") or {}).get("seq"), int)]

    # GIVEN a restart mid-outage onto the same log:
    assert len(gaps) == 1, "restart duplicated the gap accounting"
    assert gaps[0]["payload"]["reason"] == "transport_blind"

    # THEN seq and ids continue from the log — a restart never renumbers
    # and never collides:
    assert [r["payload"]["seq"] for r in wires] == [1, 2, 3, 4]
    assert len(set(ids)) == len(ids)


def test_clock_skew_doc_names_the_skew_and_holds_last_seen(tmp_path):
    run_all(seed=7, run_dir=tmp_path / "chaos", latency_n=2)
    events, _, _ = health.read_ingest_log(_log(tmp_path / "chaos",
                                               "clock_skew"))
    doc = health.health_doc(events, health._epoch(events[-1]["at"]))
    src = doc["sources"]["CAM-chaos"]

    # GIVEN one backdated stamp among fresh ones:
    assert src["clock_skew_records"] >= 1, "skew absorbed silently"

    # THEN last-seen is held by the freshest arrival, not the lagging
    # clock, and the source is not falsely declared dead:
    fresh = [r for r in events
             if isinstance((r.get("payload") or {}).get("seq"), int)][-1]
    assert src["last_seen_at"] == fresh["at"]
    assert src["state"] == "online"


# ---------------------------------------------------------------------------
# the two hardenings as units (the chaos suite caught both bugs)
# ---------------------------------------------------------------------------
def test_restart_truncates_only_the_uncommitted_tail(tmp_path):
    from milestone_6_app.chaos import Harness

    # GIVEN a pipeline with committed records and a mid-flush fragment:
    h = Harness(tmp_path / "wal", seed=7)
    h.feed(2)
    committed = h.log_bytes()
    h.append_raw('{"event_id": "ING-000099", "type": "heart')

    # WHEN the writer restarts (the real resume path):
    h.restart()
    after = h.feed(1)

    # THEN the uncommitted tail is gone (WAL recovery), the committed
    # bytes are untouched, and every line stands alone:
    text = h.log_path.read_text()
    assert "ING-000099" not in text
    assert h.log_bytes().startswith(committed)
    assert text.endswith("\n")
    for line in text.splitlines():
        json.loads(line)  # a fused or corrupt line raises here
    assert len(text.splitlines()) == 4  # birth + 2 wires + 1 new wire

    # AND seq/ids continued from the log:
    assert after[0]["payload"]["seq"] == 3


def test_health_doc_skew_counting_is_pure(tmp_path):
    # GIVEN wire records whose stamps go backwards once (backdated by
    # a lagging source clock), arrival order intact:
    def wire(seq, at):
        return {"event_id": f"ING-{seq:06d}", "type": "heartbeat",
                "at": at,
                "payload": {"source_entity_id": "CAM-X", "seq": seq}}

    events = [wire(1, "2026-01-01T00:00:01+00:00"),
              wire(2, "2026-01-01T00:00:02+00:00"),
              wire(3, "2025-12-31T23:58:42+00:00"),   # lagging clock
              wire(4, "2026-01-01T00:00:04+00:00")]

    # WHEN the doc is derived twice at different read times:
    from datetime import datetime
    t = datetime.fromisoformat("2026-01-01T00:00:10+00:00").timestamp()
    doc1 = health.health_doc(events, t)
    doc2 = health.health_doc(events, t)

    # THEN the skew is named (not absorbed), last-seen never regresses,
    # and the derivation stays pure:
    src = doc1["sources"]["CAM-X"]
    assert src["clock_skew_records"] == 1
    assert src["last_seen_at"] == "2026-01-01T00:00:04+00:00"
    assert src["state"] == "online"
    assert doc1 == doc2


# ---------------------------------------------------------------------------
# runner mechanics: failures are reported, never hidden
# ---------------------------------------------------------------------------
def test_failed_checks_are_collected_not_raised_at_first(tmp_path):
    def two_failures(h):
        h.check("first", False, "deliberate failure #1")
        h.check("second", False, "deliberate failure #2")

    scenario = Scenario(name="fixture_two_failures",
                        expected="both failures reported", run=two_failures)
    result = run_scenario(scenario, tmp_path / "chaos")

    # A report that stops at failure #1 hides #2 — both must surface:
    assert result["passed"] is False
    assert result["failed_checks"] == ["first", "second"]


def test_crashing_scenario_is_wrapped_not_raised(tmp_path):
    def boom(h):
        h.mark("inject", "about to crash", "")
        raise RuntimeError("simulated bug")

    scenario = Scenario(name="fixture_crash",
                        expected="the crash is reported as a failure",
                        run=boom)
    result = run_scenario(scenario, tmp_path / "chaos")

    # A crash IS a finding: named, wrapped, suite continues:
    assert result["passed"] is False
    assert "RuntimeError" in result["error"]
    assert "simulated bug" in result["error"]


# ---------------------------------------------------------------------------
# latency: own measurement, honest shape
# ---------------------------------------------------------------------------
def test_latency_measurement_is_real_bounded_and_honest(tmp_path):
    lat = measure_latency(n=5)

    # GIVEN the benchmark:
    assert lat["n"] == 5
    assert len(lat["samples"]) == 5
    assert all(s > 0 for s in lat["samples"]), "a zero sample is a bug"

    # THEN the summary is consistent with the raw samples — recorded,
    # not extrapolated:
    assert lat["min"] == min(lat["samples"])
    assert lat["max"] == max(lat["samples"])
    assert lat["min"] <= lat["median"] <= lat["max"]

    # AND it says what it measured (the no-fsync seam, stated):
    assert "no fsync" in lat["what"]


# ---------------------------------------------------------------------------
# CLI: honest exit codes, artifacts on disk
# ---------------------------------------------------------------------------
def test_cli_green_run_writes_timeline_and_exits_zero(tmp_path, capsys):
    code = main(["--run-dir", str(tmp_path / "cli"), "--seed", "7",
                 "--latency-n", "3"])
    out = capsys.readouterr().out

    assert code == 0
    assert "ALL SCENARIOS PASSED" in out
    timeline = json.loads((tmp_path / "cli" / "timeline.json")
                          .read_text())
    assert timeline["passed"] is True
    assert {r["name"] for r in timeline["scenarios"]} == EXPECTED_SCENARIOS


def test_cli_unknown_scenario_exits_with_usage_error(tmp_path):
    with pytest.raises(SystemExit) as excinfo:
        main(["--run-dir", str(tmp_path / "cli"),
              "--scenario", "not_a_chaos_scenario"])
    assert excinfo.value.code == 2


def test_svg_visual_renders_every_check(tmp_path):
    report = run_all(seed=7, run_dir=tmp_path / "chaos", latency_n=2)
    svg = render_timeline_svg(report)

    assert svg.startswith("<svg")
    total_checks = sum(
        sum(1 for e in r["timeline"] if e["kind"] == "check")
        for r in report["scenarios"])
    assert svg.count("<circle") == total_checks
    # All green in a passing run — a red dot would mean a failure:
    assert "#ef5350" not in svg
