"""L1 — ported process core + formal asset model.

No mocks, no network: real sqlite files, real event logs. The m1 package is
imported from the repo (stdlib-only) for the A/B replay comparison — a port
is only trustworthy if it reproduces the store of record, and the only
honest proof is running both stores over the same committed log and
diffing every table row.

The headline proof is ``test_ported_core_reproduces_committed_log_event_for_event``:
the committed m1 log was produced by the same deterministic code with the
same seed, so the ported core must regenerate it event-for-event (modulo
the documented naive-vs-aware timestamp form). Replay IS the recovery
mechanism (ROADMAP §5) — this test rehearses it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from milestone_3_app import registry
from milestone_3_app.process import run_cycle
from milestone_3_app.store import Store

APP_DIR = Path(__file__).resolve().parents[1]
M1_SRC = APP_DIR.parent / "milestone-1-app" / "src"
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
M3_PKG = APP_DIR / "src" / "milestone_3_app"

# The scoped port: byte-identical copies of m1's core (MISSION L1).
PORTED = ("process.py", "store.py", "zones.py", "motion.py",
          "schema.sql", "quality.py", "scenarios.py")

# Every table in schema.sql — the A/B dump compares all of them.
TABLES = (
    "orders", "purchase_orders", "invoices", "deliveries", "entities",
    "inspections", "counts", "disposals", "escalations", "telemetry",
    "emergency_stock", "emergency_movements", "payments", "findings", "meta",
)


def _m1_store_class():
    """Import milestone-1-app's Store from the repo (stdlib-only package)."""
    if str(M1_SRC) not in sys.path:
        sys.path.insert(0, str(M1_SRC))
    from milestone_1_app.store import Store as M1Store
    return M1Store


def _table_dump(store) -> dict[str, list[tuple]]:
    return {
        table: [tuple(row) for row in store.conn.execute(
            f"SELECT * FROM {table} ORDER BY rowid")]
        for table in TABLES
    }


# --- the port is the port ------------------------------------------------------
def test_ported_modules_are_byte_identical_to_m1():
    """No drift: every ported file is a verbatim copy of m1's."""
    for name in PORTED:
        m1_bytes = (M1_SRC / "milestone_1_app" / name).read_bytes()
        m3_bytes = (M3_PKG / name).read_bytes()
        assert m1_bytes == m3_bytes, f"{name} drifted from milestone-1-app"


# --- the declared asset model ---------------------------------------------------
def test_registry_dump_is_versioned_and_serializable():
    import json

    dump = registry.dump()
    assert dump["registry_version"] == registry.REGISTRY_VERSION
    json.dumps(dump)  # gate evidence must be pure data


def test_registry_covers_the_full_emitter_vocabulary():
    """Every event the ported store can emit is declared in the model —
    the registry is the schema everything keys off, so it cannot lag the
    store's projector table."""
    from milestone_3_app.store import PROJECTORS

    undeclared = set(PROJECTORS) - set(registry.CLASSES)
    assert not undeclared, f"store can emit undeclared types: {undeclared}"


def test_declared_telemetry_matches_the_quality_model():
    """The registry's telemetry dimensions are the real inspection
    vocabulary — pinned to quality.py's deduction model and the cut/box
    emissions, so the model cannot drift from the emitter."""
    from milestone_3_app import quality

    pineapple = registry.KINDS["pineapple"].telemetry
    assert set(quality.PINEAPPLE_DEDUCTIONS) <= set(pineapple)
    assert "cut_ok" in pineapple  # the cut step's emission

    can = registry.KINDS["can"].telemetry
    assert set(quality.CAN_DEDUCTIONS) <= set(can)

    box_out = registry.KINDS["box_out"].telemetry
    assert {"weight_g", "label_match", "exterior_defects"} <= set(box_out)


# --- migration: the committed log survives the model ----------------------------
def test_committed_m1_log_validates_against_registry():
    """Migration test, model half: every record of m1's committed log is a
    declared event class, and every lineage it encodes satisfies the
    hierarchy constraints (ROADMAP §5 item 2)."""
    report = registry.validate_log(M1_LOG)
    assert report["undeclared_types"] == []
    assert report["violations"] == []
    assert report["events"] == 263


def test_hierarchy_rejects_a_planted_violation(tmp_path):
    """The constraint bites: a can parented to a box_in lot is a violation,
    a pineapple parented to its box_in lot is not."""
    bad = tmp_path / "bad.jsonl"
    bad.write_text(
        '{"at": "2026-12-25T06:00:00", "event_id": "EV-000001", '
        '"type": "entity_created", "payload": {"entity_id": "CAN-001", '
        '"kind": "can", "parent_id": "BOXIN-01"}}\n')
    good = tmp_path / "good.jsonl"
    good.write_text(
        '{"at": "2026-12-25T06:00:00", "event_id": "EV-000001", '
        '"type": "entity_created", "payload": {"entity_id": "PIN-001", '
        '"kind": "pineapple", "parent_id": "BOXIN-01"}}\n')
    assert registry.validate_log(bad)["violations"] != []
    assert registry.validate_log(good)["violations"] == []


# --- migration: the ported store reproduces the store of record ------------------
def test_m1_log_replays_row_for_row_into_m3_store(tmp_path):
    """Migration test, store half: the same committed log through BOTH
    stores produces identical rows in all 15 tables — including the meta
    projection horizon."""
    m1_log = tmp_path / "m1" / "events.jsonl"
    m1_log.parent.mkdir(parents=True)
    m1_log.write_bytes(M1_LOG.read_bytes())
    m3_log = tmp_path / "m3" / "events.jsonl"
    m3_log.parent.mkdir(parents=True)
    m3_log.write_bytes(M1_LOG.read_bytes())

    m1_store = _m1_store_class()(tmp_path / "m1" / "plant.db", m1_log)
    m3_store = Store(tmp_path / "m3" / "plant.db", m3_log)
    try:
        # A fresh DB has no horizon, so open() projects nothing — replay is
        # the explicit recovery path (ROADMAP: replay IS our recovery
        # mechanism). Both stores take it over the same committed log.
        m1_store.replay()
        m3_store.replay()
        m1_dump = _table_dump(m1_store)
        m3_dump = _table_dump(m3_store)
    finally:
        m1_store.close()
        m3_store.close()

    assert m1_dump == m3_dump, "projection diverged from milestone-1-app"
    assert len(m3_dump["entities"]) == 54  # 2 box_in + 24 PIN + 24 CAN + 4 BOXOUT
    assert m3_dump["meta"] == [("projection_seq", "263")]


def test_ported_core_reproduces_committed_log_event_for_event(tmp_path):
    """The ported cycle engine, same scenario + seed, regenerates m1's
    committed log event-for-event: same ids, same types, same payloads, same
    instants.

    The one allowed difference is the timestamp FORM: the committed log
    predates the tz-aware shift clock (process.py's own convention — "naive
    = UTC", documented in schema.sql), while the ported core stamps tz-aware
    UTC. Both sides normalize to the same naive-UTC instants — the
    convention motion.parse_ts applies to every consumer — before diffing.
    Replay IS the recovery mechanism (ROADMAP §5) — this test rehearses it.
    """
    from datetime import datetime

    store = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    try:
        run_cycle(store, scenario="clean", seed=42)
    finally:
        store.close()

    def normalize_ts(value):
        # naive = UTC convention: aware stamps lose their offset, naive
        # stamps already are UTC. Anything else passes through untouched.
        if isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value)
            except ValueError:
                return value
            if dt.tzinfo is not None:
                return dt.replace(tzinfo=None).isoformat(timespec="seconds")
            return value
        if isinstance(value, dict):
            return {k: normalize_ts(v) for k, v in value.items()}
        if isinstance(value, list):
            return [normalize_ts(v) for v in value]
        return value

    def normalized(path: Path) -> list[tuple]:
        rows = []
        for line in path.read_text().splitlines():
            record = json.loads(line)
            at = datetime.fromisoformat(record["at"]).replace(tzinfo=None)
            rows.append((record["event_id"], record["type"], at,
                         json.dumps(normalize_ts(record["payload"]),
                                    sort_keys=True)))
        return rows

    assert normalized(tmp_path / "events.jsonl") == normalized(M1_LOG)


# --- the shift runner honours the registry ---------------------------------------
def test_shift_runner_runs_a_clean_cycle_and_validates(tmp_path, capsys):
    from milestone_3_app import main

    main(["--run-dir", str(tmp_path / "run")])
    out = capsys.readouterr().out
    assert '"order_status": "closed"' in out
    assert '"registry_violations": []' in out
    report = registry.validate_log(tmp_path / "run" / "events.jsonl")
    assert report["violations"] == [] and report["events"] == 263


def test_shift_runner_refuses_to_collide_with_an_existing_cycle(tmp_path):
    import pytest

    from milestone_3_app import main

    run_dir = tmp_path / "run"
    main(["--run-dir", str(run_dir)])
    with pytest.raises(SystemExit, match="already contains a cycle"):
        main(["--run-dir", str(run_dir)])