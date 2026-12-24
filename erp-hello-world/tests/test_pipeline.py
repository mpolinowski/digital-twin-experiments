"""Adapter + projection tests for the ERP hello-world (P1).

GIVEN/WHEN/THEN throughout; names state the scenario and the outcome.
"""

from __future__ import annotations

import json

import pytest
import rerun as rr

from erp_hello_world import viewer
from erp_hello_world.adapter import (
    LineError,
    alert_event,
    normalize_line,
    read_events,
    run_adapter,
)
from erp_hello_world.connectors import FileDropConnector
from erp_hello_world.fake_erp import SCENARIO, write_export
from erp_hello_world.viewer import State  # re-exported from state.py


# --- normalization -------------------------------------------------------


def test_normalize_order_line_maps_to_order_received():
    # GIVEN a raw ORDER line in the simulated ERP shape:
    line = "2026-12-24T09:00:00Z|ORDER|SO-88123|due=2026-12-25|customer=Acme Foods"

    # WHEN we normalize it:
    event = normalize_line(line)

    # THEN it becomes the canonical order.received event:
    assert event["event"] == "order.received"
    assert event["order_id"] == "SO-88123"
    assert event["ts"] == "2026-12-24T09:00:00+00:00"
    assert event["meta"] == {"due": "2026-12-25", "customer": "Acme Foods"}


def test_normalize_stage_in_line_maps_to_unit_stage_enter():
    line = ("2026-12-24T09:25:00Z|STAGE_IN|TOTE-00417|order=SO-88123"
            "|zone=process|station=station_mixer_01")

    event = normalize_line(line)

    assert event["event"] == "unit.stage.enter"
    assert event["unit_id"] == "TOTE-00417"
    assert event["zone"] == "process"
    assert event["station"] == "station_mixer_01"


def test_normalize_stage_line_without_zone_raises_malformed():
    line = "2026-12-24T09:25:00Z|STAGE_IN|TOTE-00417|order=SO-88123"

    with pytest.raises(LineError) as excinfo:
        normalize_line(line)

    assert excinfo.value.reason == "malformed"


def test_normalize_unknown_raw_type_raises_unknown_type_not_malformed():
    line = "2026-12-24T11:20:00Z|FOO|bar|baz=qux"

    with pytest.raises(LineError) as excinfo:
        normalize_line(line)

    assert excinfo.value.reason == "unknown_type"
    assert excinfo.value.ts == "2026-12-24T11:20:00+00:00"


def test_normalize_garbage_line_raises_malformed():
    with pytest.raises(LineError) as excinfo:
        normalize_line("this line is not an ERP record at all")

    assert excinfo.value.reason == "malformed"


def test_every_scenario_line_normalizes_or_raises_known_error():
    # GIVEN the full simulated shift (including its two bad lines):
    # WHEN each line is normalized:
    # THEN every line either yields a canonical event or a known error —
    # nothing crashes and nothing is silently unclassifiable.
    outcomes = []
    for line in SCENARIO:
        try:
            outcomes.append(normalize_line(line)["event"])
        except LineError as err:
            outcomes.append(err.reason)

    assert outcomes.count("alert.raised") == 1          # the ALARM line
    assert outcomes.count("unknown_type") == 1          # FOO line
    assert outcomes.count("malformed") == 1             # garbage line
    assert outcomes.count("order.received") == 2
    assert outcomes.count("material.intake") == 3
    assert outcomes.count("unit.stage.enter") == 6
    assert outcomes.count("unit.stage.exit") == 5
    assert outcomes.count("order.packed") == 2
    assert outcomes.count("order.shipped") == 1


# --- adapter: idempotency and cursor -------------------------------------


def test_adapter_replaying_unchanged_export_adds_nothing(tmp_path):
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    write_export(export)

    # GIVEN the export was already fully processed:
    connector = FileDropConnector(export)
    first = run_adapter(connector, events, cursor)
    before = read_events(events)

    # WHEN the adapter runs again against the same file:
    second = run_adapter(connector, events, cursor)

    # THEN nothing is appended (byte-offset cursor):
    assert first["added"] == len(SCENARIO)
    assert second["added"] == 0
    assert read_events(events) == before


def test_adapter_processes_only_lines_appended_after_cursor(tmp_path):
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    connector = FileDropConnector(export)
    write_export(export, SCENARIO[:5])
    run_adapter(connector, events, cursor)

    # GIVEN five lines already processed, WHEN the ERP appends more:
    write_export(export, SCENARIO)
    result = run_adapter(connector, events, cursor)

    # THEN only the new tail is appended:
    assert result["added"] == len(SCENARIO) - 5
    assert len(read_events(events)) == len(SCENARIO)


def test_adapter_bad_lines_become_alerts_never_dropped(tmp_path):
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    write_export(export, SCENARIO)

    result = run_adapter(FileDropConnector(export), events, cursor)
    logged = read_events(events)

    # GIVEN a scenario containing an unknown type and garbage:
    # WHEN the adapter processes it:
    # THEN both bad lines land in the log as alert.raised (19 operational
    # + 1 ALARM + 2 wrapped alerts = all 22 lines accounted for).
    assert result["alerts"] == 2
    assert len(logged) == len(SCENARIO)
    reasons = [e["meta"]["reason"] for e in logged
               if e["event"] == "alert.raised" and "reason" in e["meta"]]
    assert sorted(reasons) == ["malformed", "unknown_type"]


def test_adapter_fresh_flag_truncates_and_rescans(tmp_path):
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    connector = FileDropConnector(export)
    write_export(export, SCENARIO[:3])
    run_adapter(connector, events, cursor)

    # GIVEN a stale event log from an earlier shift:
    result = run_adapter(connector, events, cursor, fresh=True)

    # THEN --fresh truncates and rebuilds from zero:
    assert result["added"] == 3
    assert len(read_events(events)) == 3


def test_adapter_refuses_to_rescan_when_export_shrank(tmp_path):
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    connector = FileDropConnector(export)
    write_export(export, SCENARIO)
    run_adapter(connector, events, cursor)

    # GIVEN the export file was replaced by a shorter one (new shift):
    write_export(export, SCENARIO[:2])

    # THEN the adapter refuses instead of silently duplicating state:
    with pytest.raises(SystemExit, match="--fresh"):
        run_adapter(connector, events, cursor)


# --- state projection ----------------------------------------------------


def _final_state() -> State:
    state = State()
    for line in SCENARIO:
        try:
            state.apply(normalize_line(line))
        except LineError as err:
            state.apply(alert_event(err.reason, line, ts=err.ts))
    return state


def test_projection_shipped_order_removes_its_units():
    # GIVEN the full simulated shift:
    state = _final_state()

    # WHEN we inspect the projection:
    # THEN SO-88123 is shipped with both totes gone from the floor,
    # and SO-88124's tote is still in production at process.
    assert state.orders["SO-88123"]["status"] == "shipped"
    assert state.orders["SO-88124"]["status"] == "in production"
    assert "TOTE-00417" not in state.units
    assert "TOTE-00418" not in state.units
    assert state.units["TOTE-00419"]["zone"] == "process"


def test_projection_counts_throughput_per_zone_and_collects_alerts():
    state = _final_state()

    assert state.throughput["cold_store"] == 3
    assert state.throughput["process"] == 2
    assert state.throughput["receiving"] == 0
    # 1 real ALARM + unknown_type + malformed:
    assert len(state.alerts) == 3


def test_projection_wip_tracks_units_by_current_zone():
    state = _final_state()

    assert state.wip() == {"process": 1}


# --- replay logging (data-quality regressions) -----------------------------


def _replay_with_capture(monkeypatch, tmp_path, lines: list[str]) -> list:
    """Replay a jsonl event log with rerun.log captured.

    Returns the (entity_path, args) pairs replay() logged; set_time is
    stubbed because tests run without a recording stream.
    """
    events = tmp_path / "events.jsonl"
    events.write_text("\n".join(lines) + "\n")

    calls: list[tuple[str, tuple]] = []
    monkeypatch.setattr(rr, "set_time", lambda *a, **k: None)
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: calls.append((path, a)))
    viewer.replay(events)
    return calls


def test_replay_logs_throughput_including_the_exit_that_triggered_it(
        monkeypatch, tmp_path):
    # GIVEN a tote taken into cold_store and later exiting it:
    calls = _replay_with_capture(monkeypatch, tmp_path, [
        json.dumps({"ts": "2026-12-24T09:00:00+00:00",
                    "event": "material.intake", "order_id": "SO-1",
                    "unit_id": "T-1", "zone": "cold_store"}),
        json.dumps({"ts": "2026-12-24T09:30:00+00:00",
                    "event": "unit.stage.exit", "unit_id": "T-1",
                    "zone": "cold_store"}),
    ])

    # WHEN the replay logs the shift:
    logged = [obj for path, (obj,) in calls
              if path == "erp/throughput/cold_store"]

    # THEN the exit is logged as cumulative throughput 1, not 0 — the
    # pre-fix replay logged before apply() and undercounted every zone
    # by one for the whole shift.
    assert logged == [rr.Scalars([1])]


def test_replay_logs_zero_wip_so_emptied_zones_leave_the_plot(
        monkeypatch, tmp_path):
    # GIVEN a tote that enters cold_store, then moves on to process:
    calls = _replay_with_capture(monkeypatch, tmp_path, [
        json.dumps({"ts": "2026-12-24T09:00:00+00:00",
                    "event": "material.intake", "order_id": "SO-1",
                    "unit_id": "T-1", "zone": "cold_store"}),
        json.dumps({"ts": "2026-12-24T09:30:00+00:00",
                    "event": "unit.stage.enter", "unit_id": "T-1",
                    "zone": "process"}),
    ])

    # WHEN the replay logs each event:
    cold_store_wip = [obj for path, (obj,) in calls
                      if path == "erp/wip/cold_store"]

    # THEN cold_store's final logged value is 0 — every zone is logged
    # on every event, so an emptied zone drops off the WIP plot instead
    # of hanging at its stale count forever.
    assert cold_store_wip == [rr.Scalars([1]), rr.Scalars([0])]