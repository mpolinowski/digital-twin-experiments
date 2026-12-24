"""P2.5 gate tests: source seam, ts monotonicity fix, fast-start snapshot.

Same discipline as the rest of the suite: real pipeline runs (fake_erp
scenario -> connectors -> adapter -> snapshots -> replay), no mocks
except where a component must talk to the real world.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import pytest
import rerun as rr

from erp_hello_world import viewer
from erp_hello_world.adapter import read_events, run_adapter
from erp_hello_world.connectors import (
    FileDropConnector,
    SqliteDbConnector,
)
from erp_hello_world.fake_erp import SCENARIO, write_db, write_export
from erp_hello_world.snapshot import (
    build_snapshot,
    load_snapshot,
    restore,
)
from erp_hello_world.state import State


# --- source seam: file drop vs DB stand-in --------------------------------


def test_file_and_sqlite_sources_produce_identical_canonical_logs(tmp_path):
    # GIVEN the same scenario as a file drop and as DB rows:
    export = tmp_path / "erp-export.txt"
    write_export(export)
    db = tmp_path / "erp.db"
    write_db(db)
    events_file = tmp_path / "events-file.jsonl"
    events_db = tmp_path / "events-db.jsonl"

    # WHEN each source runs through the SAME adapter:
    run_adapter(FileDropConnector(export), events_file,
                tmp_path / "cursor-file.json")
    run_adapter(SqliteDbConnector(db), events_db,
                tmp_path / "cursor-db.json")

    # THEN the canonical logs are identical — the seam holds: swapping
    # the source changed nothing downstream.
    assert read_events(events_file) == read_events(events_db)
    assert len(read_events(events_file)) == len(SCENARIO)


def test_sqlite_adapter_is_idempotent_and_processes_appended_rows(tmp_path):
    # GIVEN a DB stand-in with the first five scenario rows:
    db = tmp_path / "erp.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE erp_raw (rowid INTEGER PRIMARY KEY, "
                 "raw TEXT NOT NULL)")
    conn.executemany("INSERT INTO erp_raw (rowid, raw) VALUES (?, ?)",
                     enumerate(SCENARIO[:5], 1))
    conn.commit()
    conn.close()
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    connector = SqliteDbConnector(db)

    first = run_adapter(connector, events, cursor)

    # GIVEN the ERP appends the rest of the shift (a live poller's
    # append, NOT a full replace):
    conn = sqlite3.connect(db)
    conn.executemany("INSERT INTO erp_raw (rowid, raw) VALUES (?, ?)",
                     enumerate(SCENARIO[5:], 6))
    conn.commit()
    conn.close()
    second = run_adapter(connector, events, cursor)

    # THEN only the new tail is processed, and a third run against the
    # unchanged table adds nothing (rowid cursor is idempotent):
    assert first["added"] == 5
    assert second["added"] == len(SCENARIO) - 5
    assert len(read_events(events)) == len(SCENARIO)
    assert run_adapter(connector, events, cursor)["added"] == 0


def test_sqlite_adapter_refuses_when_table_was_replaced(tmp_path):
    # GIVEN a fully processed DB stand-in:
    db = tmp_path / "erp.db"
    write_db(db)
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    connector = SqliteDbConnector(db)
    run_adapter(connector, events, cursor)

    # WHEN the table is replaced by a shorter one (new shift):
    write_db(db, SCENARIO[:2])

    # THEN the adapter refuses instead of silently duplicating state:
    with pytest.raises(SystemExit, match="--fresh"):
        run_adapter(connector, events, cursor)


def test_cursor_kind_mismatch_refuses_with_fresh_hint(tmp_path):
    # GIVEN a cursor written by the file-drop connector:
    export = tmp_path / "erp-export.txt"
    write_export(export)
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    run_adapter(FileDropConnector(export), events, cursor)

    # WHEN the same cursor is presented to a different source kind:
    db = tmp_path / "erp.db"
    write_db(db)

    # THEN the adapter refuses with the --fresh hint instead of
    # silently double-counting:
    with pytest.raises(SystemExit, match="--fresh"):
        run_adapter(SqliteDbConnector(db), events, cursor)


def test_legacy_p1_offset_cursor_migrates_to_kind_aware_shape(tmp_path):
    # GIVEN a P1-era setup: five lines processed, cursor in the old
    # {"offset": N} shape (no kind — predates connectors):
    export = tmp_path / "erp-export.txt"
    write_export(export, SCENARIO[:5])
    events = tmp_path / "events.jsonl"
    cursor = tmp_path / "cursor.json"
    run_adapter(FileDropConnector(export), events, cursor)
    cursor.write_text(json.dumps({"offset": export.stat().st_size}))

    # WHEN the ERP appends the rest and the adapter runs again:
    write_export(export, SCENARIO)
    result = run_adapter(FileDropConnector(export), events, cursor)

    # THEN the legacy cursor migrated (file_drop is its only valid
    # kind) and only the new tail is processed:
    assert result["added"] == len(SCENARIO) - 5
    assert json.loads(cursor.read_text())["kind"] == "file_drop"


# --- ts monotonicity (the P2.5 alert-fallback fix) ------------------------


def test_canonical_log_is_ts_monotonic_including_alert_fallbacks(tmp_path):
    # GIVEN the full scenario, whose last two lines are bad: an unknown
    # type at 11:20, then garbage with no ts at all:
    export = tmp_path / "erp-export.txt"
    events = tmp_path / "events.jsonl"
    write_export(export)
    run_adapter(FileDropConnector(export), events, tmp_path / "cursor.json")
    logged = read_events(events)

    # THEN the canonical log never runs backwards: the malformed
    # fallback rides the last EMITTED ts (the 11:20 FOO alert), not the
    # older last-successful ts (11:05 STAGE_IN) — that gap was the bug.
    timestamps = [e["ts"] for e in logged]
    assert timestamps == sorted(timestamps)
    assert timestamps[-1] == "2026-12-24T11:20:00+00:00"
    assert timestamps[-2] == "2026-12-24T11:20:00+00:00"


# --- fast-start snapshots --------------------------------------------------


def test_snapshot_restore_equals_full_replay_state_at_same_ts(tmp_path):
    # GIVEN the full shift's canonical events:
    export = tmp_path / "erp-export.txt"
    events_path = tmp_path / "events.jsonl"
    write_export(export)
    run_adapter(FileDropConnector(export), events_path,
                tmp_path / "cursor.json")
    events = read_events(events_path)

    # WHEN a snapshot is taken at 11:05 (before the bad-line tail):
    at = "2026-12-24T11:05:00+00:00"
    snapshot = build_snapshot(events, events_path=events_path, at=at)
    restored, line_count = restore(snapshot, len(events))

    # THEN the restored state equals a full replay stopped at the same
    # ts — the snapshot is a projection, not a summary.
    partial = State()
    for ev in events:
        if ev["ts"] <= at:
            partial.apply(ev)
    assert restored.orders == partial.orders
    assert restored.units == partial.units
    assert restored.throughput == partial.throughput
    assert restored.alerts == partial.alerts
    assert line_count == sum(1 for e in events if e["ts"] <= at)


def test_snapshot_rejects_a_log_that_was_replaced(tmp_path):
    # GIVEN a snapshot built from the full event log:
    export = tmp_path / "erp-export.txt"
    events_path = tmp_path / "events.jsonl"
    write_export(export)
    run_adapter(FileDropConnector(export), events_path,
                tmp_path / "cursor.json")
    snapshot = build_snapshot(read_events(events_path),
                              events_path=events_path)

    # WHEN the log it came from is gone (only a few events remain):
    # THEN restore refuses instead of projecting state the log
    # cannot back:
    with pytest.raises(ValueError, match="replaced"):
        restore(snapshot, 5)


def test_snapshot_rejects_a_different_event_log(tmp_path):
    # GIVEN a snapshot built from one log:
    snapshot = build_snapshot([], events_path=tmp_path / "a.jsonl")
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snapshot))

    # WHEN validated against a different log:
    # THEN load_snapshot refuses:
    with pytest.raises(ValueError, match="erp-snapshot"):
        load_snapshot(path, tmp_path / "b.jsonl")


def test_snapshot_started_replay_logs_restored_state_then_tail(
        monkeypatch, tmp_path):
    # GIVEN the full shift's events + a snapshot at 11:05:
    export = tmp_path / "erp-export.txt"
    events_path = tmp_path / "events.jsonl"
    write_export(export)
    run_adapter(FileDropConnector(export), events_path,
                tmp_path / "cursor.json")
    events = read_events(events_path)
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps(
        build_snapshot(events, events_path=events_path,
                       at="2026-12-24T11:05:00+00:00")))

    calls: list = []
    monkeypatch.setattr(rr, "set_time", lambda *a, **k: calls.append((a, k)))
    state = viewer.replay(events_path, snapshot_path)

    # THEN the first timeline position is the snapshot ts (restored
    # state logged there), the tail's events follow, and the returned
    # state is the full-shift projection:
    assert calls[0][1]["timestamp"] == datetime.fromisoformat(
        "2026-12-24T11:05:00+00:00")
    assert calls[1][1]["timestamp"] > datetime.fromisoformat(
        "2026-12-24T11:05:00+00:00")
    assert len(state.alerts) == 3
    assert state.orders["SO-88123"]["status"] == "shipped"