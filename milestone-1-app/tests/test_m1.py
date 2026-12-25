"""M1 gates — process core + SQL store.

Real sqlite files, real event logs, no mocks (MISSION non-negotiable). Every
assertion is against the store of record or the canonical log, never a stub.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from milestone_1_app.process import (
    CANS_PER_BOX,
    PINEAPPLES_PER_BOX_IN,
    QTY_BOXES_OUT,
    QTY_CANS,
    QTY_PINEAPPLES,
    run_happy_cycle,
)
from milestone_1_app.store import Store

EXPECTED_TABLES = {
    "orders", "purchase_orders", "invoices", "deliveries", "entities",
    "inspections", "counts", "disposals", "escalations", "telemetry",
    "emergency_stock", "emergency_movements", "payments", "findings",
}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    yield s
    s.close()


@pytest.fixture
def run(store):
    return run_happy_cycle(store)


def _tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def _rows(conn, table):
    return sorted(tuple(r) for r in conn.execute(f"SELECT * FROM {table}"))


def _log_event_ids(events_path):
    # A missing file means the log was never written to — still a valid
    # "no events" state (e.g. an emit rejected before touching the log).
    ids = set()
    try:
        with open(events_path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    ids.add(json.loads(line)["event_id"])
    except FileNotFoundError:
        return ids
    return ids


def test_schema_creates_all_tables(store):
    # GIVEN a fresh store: THEN every table in the entity map exists.
    assert EXPECTED_TABLES <= _tables(store.conn)


def test_emit_creates_event_and_sql_row_carrying_the_event_id(tmp_path):
    # GIVEN a store: WHEN one order event is emitted:
    store = Store(tmp_path / "p.db", tmp_path / "e.jsonl")
    event_id = store.emit("order_placed", {
        "order_id": "O1", "customer": "C", "product": "P",
        "qty_cans": 1, "qty_boxes": 1, "placed_at": "2026-12-25T06:00:00",
    })
    # THEN the log has the event AND the SQL row cites it.
    assert event_id in _log_event_ids(tmp_path / "e.jsonl")
    row = store.query("SELECT event_id FROM orders WHERE order_id='O1'")[0]
    assert row["event_id"] == event_id
    store.close()


def test_unknown_event_type_raises_and_never_pollutes_the_log(tmp_path):
    store = Store(tmp_path / "p.db", tmp_path / "e.jsonl")
    with pytest.raises(ValueError):
        store.emit("not_a_real_event", {})
    # THEN nothing was appended: the canonical log stays clean.
    assert _log_event_ids(tmp_path / "e.jsonl") == set()
    store.close()


def test_every_sql_row_cites_an_event_in_the_log(store, run):
    # GIVEN a full cycle: THEN every event_id stamped on a business row
    # exists in the canonical log (motion honesty, applied to data).
    logged = _log_event_ids(store.events_path)
    for table in ("orders", "purchase_orders", "invoices", "deliveries",
                  "entities", "inspections", "counts", "payments"):
        for row in store.query(f"SELECT event_id FROM {table}"):
            assert row["event_id"] in logged, f"{table} row cites unknown event"


def test_replay_reproduces_the_store_of_record(tmp_path, store, run):
    # GIVEN the canonical log: WHEN replayed into a fresh database:
    fresh = Store(tmp_path / "replay.db", tmp_path / "events.jsonl")
    fresh.replay(tmp_path / "events.jsonl")
    # THEN it is row-for-row identical to the live store (deterministic projection).
    for table in sorted(EXPECTED_TABLES):
        assert _rows(fresh.conn, table) == _rows(store.conn, table), table
    fresh.close()


def test_happy_path_runs_all_twelve_steps_and_closes(store, run):
    # GIVEN the happy path: THEN the order exists and reached 'closed'.
    assert run["order_status"] == "closed"
    assert run["order_id"] == "ORD-2026-0001"
    # AND all seven count boundaries were checked.
    steps = {c["step"] for c in run["counts"]}
    assert steps == {"receiving", "quality", "cut", "canning",
                     "packing", "loading", "shipped"}


def test_counts_reconcile_with_zero_delta_everywhere(store, run):
    # GIVEN every step boundary: THEN expected == counted (delta 0).
    deltas = [r["delta"] for r in store.query("SELECT delta FROM counts")]
    assert deltas, "no count rows were written"
    assert all(d == 0 for d in deltas)


def test_lineage_is_complete_and_traceable_to_the_order(store, run):
    # GIVEN the finished cycle: THEN the lineage tree is intact.
    order = "ORD-2026-0001"
    pineapples = store.query(
        "SELECT entity_id, parent_id FROM entities WHERE kind='pineapple'")
    cans = store.query(
        "SELECT entity_id, parent_id, packed_into FROM entities WHERE kind='can'")
    boxes_out = store.query(
        "SELECT entity_id FROM entities WHERE kind='box_out'")
    assert len(pineapples) == QTY_PINEAPPLES == 24
    assert len(cans) == QTY_CANS == 24
    assert len(boxes_out) == QTY_BOXES_OUT == 4
    # every pineapple descends from a box_in of the same order
    box_in_ids = {r["entity_id"] for r in store.query(
        "SELECT entity_id FROM entities WHERE kind='box_in'")}
    assert all(p["parent_id"] in box_in_ids for p in pineapples)
    # every can descends from a pineapple
    pin_ids = {p["entity_id"] for p in pineapples}
    assert all(c["parent_id"] in pin_ids for c in cans)
    # every can is packed into exactly one box_out; 6 cans per box
    box_out_ids = {b["entity_id"] for b in boxes_out}
    assert all(c["packed_into"] in box_out_ids for c in cans)
    per_box = {}
    for c in cans:
        per_box[c["packed_into"]] = per_box.get(c["packed_into"], 0) + 1
    assert all(n == CANS_PER_BOX for n in per_box.values())
    # every entity carries the order
    stray = store.query(
        "SELECT COUNT(*) AS n FROM entities WHERE order_id != ?", (order,))[0]["n"]
    assert stray == 0


def test_three_way_match_is_recorded(store, run):
    # GIVEN receiving: THEN the farm invoice is OCR'd and three-way matched.
    inv = store.query(
        "SELECT status, verified_at, ocr_source FROM invoices"
        " WHERE invoice_id='INV-F-0001'")[0]
    assert inv["status"] == "verified"
    assert inv["verified_at"] is not None
    assert inv["ocr_source"] is not None
    dlv = store.query(
        "SELECT status, verified_at FROM deliveries WHERE delivery_id='DLV-0001'")[0]
    assert dlv["status"] == "verified"


def test_cycle_closes_with_matched_payments(store, run):
    # GIVEN step 12: THEN both payments settled and matched, cycle closed.
    payments = store.query("SELECT direction, matched, settled_at FROM payments")
    assert len(payments) == 2
    assert all(p["matched"] == 1 and p["settled_at"] for p in payments)
    directions = {p["direction"] for p in payments}
    assert directions == {"pay_farm", "receive_customer"}


def test_cold_chain_telemetry_is_written(store, run):
    # GIVEN cold storage: THEN temperature telemetry landed in the store.
    rows = store.query(
        "SELECT value FROM telemetry WHERE zone='cold_store' AND metric='temp_c'")
    assert len(rows) >= 3
    assert all(0 < r["value"] < 10 for r in rows)


def test_process_arithmetic_matches_the_draft():
    # GIVEN the draft's spec: THEN the module constants agree with it.
    assert QTY_BOXES_OUT * CANS_PER_BOX == QTY_CANS == 24
    assert PINEAPPLES_PER_BOX_IN * 2 == QTY_PINEAPPLES == 24
