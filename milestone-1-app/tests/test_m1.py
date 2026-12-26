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


# --- durability (REVIEW.md): the log must survive its own crash remnants ---

def test_torn_tail_is_quarantined_and_the_run_survives(tmp_path):
    """A SIGKILL mid-write leaves a partial last line. It was never
    committed, so it is crash debris: quarantine it for forensics, keep
    the committed records, and carry on — the next append must not turn
    the debris into mid-file corruption."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    store.emit("emergency_stock_set", {"stage": "can", "qty": 6,
                                       "certified_at": "2026-12-24T22:00:00+00:00"})
    store.close()
    debris = '{"event_id": "EV-000002", "type": "order_plac'  # half-written
    with log.open("a") as fh:
        fh.write(debris)

    # WHEN the store reopens on the crash remnants:
    store2 = Store(db, log)

    # THEN the debris moved aside, byte for byte, and the committed line stands:
    assert (tmp_path / "events.jsonl.torn").read_text() == debris
    committed = log.read_text().splitlines()
    assert len(committed) == 1
    assert json.loads(committed[0])["event_id"] == "EV-000001"
    # AND the sequence resumes after the last committed record — the next
    # append lands on a clean line, not inside the old debris:
    assert store2.emit("emergency_stock_set",
                       {"stage": "box", "qty": 4,
                        "certified_at": "2026-12-24T22:00:00+00:00"}) == "EV-000002"
    store2.close()
    with log.open() as fh:
        for line in fh:  # every line parses — no mid-file corruption
            json.loads(line)


def test_replay_of_a_corrupt_log_fails_loudly_and_names_the_offender(tmp_path):
    """Replay must never rebuild a store that quietly lacks history.
    Bad JSON mid-file raises with the line number; a record without a
    projector raises naming the event AND the line. Torn tails are the
    only tolerated damage (covered above) — anything else is fatal."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    store.emit("emergency_stock_set", {"stage": "can", "qty": 6,
                                       "certified_at": "2026-12-24T22:00:00+00:00"})
    store.emit("emergency_stock_set", {"stage": "box", "qty": 4,
                                       "certified_at": "2026-12-24T22:00:00+00:00"})
    store.close()
    clean = log.read_text().splitlines()

    # (a) GIVEN bad JSON spliced into the MIDDLE of the log:
    lines = list(clean)
    lines.insert(1, '{"event_id": "EV-000002", "type": "order_plac')
    log.write_text("\n".join(lines) + "\n")
    # THEN even merely OPENING the store fails loudly — no silent skip:
    with pytest.raises(ValueError, match=r"corrupt line 2"):
        Store(tmp_path / "p2.db", log)

    # (b) GIVEN a record with no projector spliced into a clean log:
    lines = list(clean)
    lines.insert(1, json.dumps({"event_id": "EV-000099", "type": "time_travel",
                                "at": "2026-12-25T07:00:00+00:00", "payload": {}}))
    log.write_text("\n".join(lines) + "\n")
    store3 = Store(tmp_path / "p3.db", log)  # readers tolerate...
    # ...but the rebuild refuses, naming the offending event and line:
    with pytest.raises(ValueError, match=r"EV-000099 at line 2"):
        store3.replay()
    store3.close()


def test_query_is_read_only_and_says_so(store):
    """The projection is rebuildable from the log; a write through query()
    would be lost at the next rebuild — or silently diverge until it did.
    Only SELECT/WITH pass; every write is refused before it executes."""
    # Reads work (including CTEs):
    assert store.query("SELECT name FROM sqlite_master "
                       "WHERE type = 'table' AND name = 'orders'")
    assert store.query("WITH t AS (SELECT 1 AS n) SELECT n FROM t")[0]["n"] == 1
    # Writes are refused, whatever they are:
    for sql in ("UPDATE orders SET status = 'closed'",
                "DELETE FROM orders",
                "INSERT INTO orders (order_id) VALUES ('X')",
                "DROP TABLE orders",
                "PRAGMA foreign_keys = OFF"):
        with pytest.raises(ValueError, match="read-only"):
            store.query(sql)
    # AND the projection is untouched — the refusals executed nothing:
    assert store.query("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 0


def _horizon(store) -> int:
    row = store.conn.execute(
        "SELECT value FROM meta WHERE key = 'projection_seq'").fetchone()
    return int(row[0])


def test_projection_behind_the_log_rebuilds_loudly(tmp_path, capsys):
    """REVIEW.md: emit() writes the log BEFORE the projector commits, so a
    crash in between leaves the log carrying events the projection never
    got. The horizon row (stamped in the same transaction as the rows)
    finds that gap at open time — and heals it by rebuilding from the log,
    loudly, instead of letting the two tiers drift apart silently."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    run_happy_cycle(store)
    n = _horizon(store)
    assert n > 0
    orders_before = store.query("SELECT COUNT(*) AS n FROM orders")[0]["n"]
    # GIVEN the emit() gap: a valid event lands in the canonical log that
    # the projection never saw (hand-appended — the projector's side):
    with log.open("a") as fh:
        fh.write(json.dumps({
            "event_id": f"EV-{n + 1:06d}", "type": "order_placed",
            "at": "2026-12-25T09:00:00+00:00",
            "payload": {"order_id": "ORD-REBUILT", "customer": "Rebuild Co.",
                        "product": "cut-preserved pineapple", "qty_cans": 24,
                        "qty_boxes": 4,
                        "placed_at": "2026-12-25T09:00:00+00:00"},
        }, sort_keys=True) + "\n")
    store.close()

    # WHEN the store reopens:
    store2 = Store(db, log)

    # THEN it says so on stderr and rebuilds from the canonical log:
    err = capsys.readouterr().err
    assert "diverged" in err and "rebuilding" in err
    # The missing event is projected now:
    assert store2.query(
        "SELECT order_id FROM orders WHERE order_id = 'ORD-REBUILT'")
    # Every earlier row survived the wipe-and-replay (nothing is lost that
    # the log does not hold), and the horizon caught up:
    assert store2.query("SELECT COUNT(*) AS n FROM orders")[0]["n"] \
        == orders_before + 1
    assert _horizon(store2) == n + 1
    store2.close()


def test_projection_ahead_of_the_log_refuses_to_open(tmp_path):
    """A populated projection AHEAD of the log means the log itself was
    truncated or removed — that is data loss, and the store of record
    refuses to paper over it. Restoring the log is the cure: the log is
    the truth."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    run_happy_cycle(store)
    store.close()
    backup = tmp_path / "events.backup.jsonl"
    backup.write_bytes(log.read_bytes())

    # (a) GIVEN the log truncated under the store:
    log.write_text("\n".join(log.read_text().splitlines()[:3]) + "\n")
    # THEN opening refuses — projection ahead of the canonical log:
    with pytest.raises(SystemExit, match="AHEAD"):
        Store(db, log)

    # (b) GIVEN the log restored: THEN the store opens again, reconciled.
    log.write_bytes(backup.read_bytes())
    store2 = Store(db, log)
    assert store2.query("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 1
    store2.close()

    # (c) GIVEN the log removed entirely: THEN a populated projection with
    # no log is data loss, and opening refuses that too.
    log.rename(tmp_path / "events.removed.jsonl")
    with pytest.raises(SystemExit, match="is gone"):
        Store(db, log)


def test_legacy_database_without_a_horizon_opens_silently(tmp_path, capsys):
    """A database predating the horizon — the committed evidence shape:
    no meta row, possibly no meta table at all — must open WITHOUT
    reconciliation noise. Divergence detection begins with the first emit,
    not retroactively. This is the path that keeps the committed run/
    evidence openable under the new schema (REVIEW.md durability work)."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    run_happy_cycle(store)
    store.close()
    # Simulate the pre-horizon shape: drop the meta table entirely, the
    # way a database written before schema.sql grew meta looks.
    con = sqlite3.connect(db)
    con.execute("DROP TABLE meta")
    con.commit()
    con.close()

    # GIVEN the legacy store: THEN opening recreates the schema, finds no
    # horizon, and says nothing — no wipe, no rebuild, no warning:
    store2 = Store(db, log)
    assert store2.query("SELECT COUNT(*) AS n FROM orders")[0]["n"] == 1
    captured = capsys.readouterr()
    assert "diverged" not in captured.err
    assert "rebuilding" not in captured.err
    store2.close()


def test_replay_of_a_poisoned_log_names_the_offending_event(tmp_path):
    """A log carrying an event the projection refuses — a duplicate
    escalation_id, the watchdog-collision failure mode REVIEW.md walked —
    must fail loudly AT REBUILD TIME WITH THE OFFENDER NAMED, not throw a
    bare constraint violation at the one moment the operator is already
    having a bad day. Replay is the last recovery path; it cannot be the
    one that dies mute."""
    db, log = tmp_path / "plant.db", tmp_path / "events.jsonl"
    store = Store(db, log)
    run_happy_cycle(store)
    # Emit a real escalation so the table carries exactly one id:
    store.emit("escalation_opened", {
        "escalation_id": "ESC-POISON",
        "severity": "high",
        "opened_at": "2026-12-25T06:00:00+00:00",
    })
    store.close()

    # Poison the log: append a SECOND escalation_opened carrying the same
    # id — what a colliding watchdog write leaves behind (the sidecar
    # tolerates duplicates; the escalations PRIMARY KEY does not).
    poison = json.dumps({
        "event_id": "EV-999999",
        "type": "escalation_opened",
        "at": "2026-12-25T07:00:00+00:00",
        "payload": {
            "escalation_id": "ESC-POISON",
            "severity": "high",
            "opened_at": "2026-12-25T07:00:00+00:00",
        },
    })
    with log.open("a") as fh:
        fh.write(poison + "\n")

    # WHEN replaying into a fresh projection:
    store2 = Store(tmp_path / "plant2.db", log)
    # THEN the failure names the offending event — not a bare UNIQUE
    # constraint violation with no pointer into the log:
    with pytest.raises(ValueError, match=r"EV-999999.*cannot be projected"):
        store2.replay()
    store2.close()
