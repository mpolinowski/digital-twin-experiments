"""M2 gates — quality gates, exceptions, emergency storage, scenario factory.

Real sqlite files, real event logs, no mocks (MISSION non-negotiable). Every
injection must trip its intended gate, and the closed loop must close:
exception recorded -> certified spare keeps the line running -> human
adjudicates the removed item -> the pool identity holds at cycle end.
"""
from __future__ import annotations

import json

import pytest

from milestone_1_app import quality, scenarios
from milestone_1_app.process import (
    BOX_WEIGHT_TARGET_G,
    CANS_PER_BOX,
    POOL_REORDER_BATCH,
    POOL_SEEDS,
    QTY_BOXES_OUT,
    QTY_CANS,
    QTY_PINEAPPLES,
    run_cycle,
)
from milestone_1_app.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    yield s
    s.close()


def _run(store, scenario, seed=42):
    return run_cycle(store, scenario=scenario, seed=seed)


def _pool_qty(store, stage):
    rows = store.query("SELECT qty FROM emergency_stock WHERE stage = ?",
                       (stage,))
    return rows[0]["qty"] if rows else 0


def _movements(store, stage):
    return [dict(r) for r in store.query(
        "SELECT kind, qty FROM emergency_movements WHERE stage = ?", (stage,))]


def _log_events(store, event_type):
    with store.events_path.open() as fh:
        return [json.loads(line) for line in fh if line.strip()
                and f'"{event_type}"' in line]


# --- gate bands and deduction model (unit level, pure functions) ------------

def test_gate_band_boundaries():
    assert quality.gate_band(10.0) == "pass"
    assert quality.gate_band(7.0) == "pass"      # pass band is inclusive
    assert quality.gate_band(6.9) == "conditional"
    assert quality.gate_band(5.0) == "conditional"
    assert quality.gate_band(4.9) == "fail"


def test_clean_profile_passes_for_any_seed():
    # The scenario cap is what keeps a clean run clean: 10 - sum >= 7.0
    # whatever the rng draws.
    import random
    for seed in range(50):
        rng = random.Random(seed)
        result = quality.evaluate_pineapple(
            scenarios.pineapple_scores(rng, "PIN-001", "clean"))
        assert result["gate"] == "pass", seed
        result = quality.evaluate_can(
            scenarios.can_scores(rng, "CAN-001", "clean"))
        assert result["gate"] == "pass", seed


def test_discolouration_ladder_actions():
    clean = {"size": 0, "colour": 0, "damage": 0, "defects": 0,
             "discolouration": 0}
    assert quality.evaluate_pineapple(clean)["actions"] == []

    slight = {**clean, "discolouration": 1}
    result = quality.evaluate_pineapple(slight)
    assert result["gate"] == "pass"               # score 9.0 still passes
    assert result["actions"] == ["trim_reinspect"]
    assert "slight_browning" in result["reasons"]

    moderate = {**clean, "discolouration": 2}
    result = quality.evaluate_pineapple(moderate)
    assert result["gate"] == "fail"               # hard override regardless
    assert result["reasons"] == ["discolouration_moderate"]

    severe = {**clean, "discolouration": 3}
    result = quality.evaluate_pineapple(severe)
    assert set(result["actions"]) == {
        "reject_unit", "quarantine_lot", "telemetry_correlation"}


def test_conditional_band_routes_to_human():
    # Four 1-point deductions -> 6.0: inside the conditional band.
    result = quality.evaluate_pineapple(
        {"size": 1, "colour": 1, "damage": 1, "defects": 1,
         "discolouration": 0})
    assert result["score_total"] == 6.0
    assert result["gate"] == "conditional"
    assert result["decision"] == "human"


def test_cut_gate_is_binary_with_reason_codes():
    assert quality.evaluate_cut({"cut_ok": 1})["gate"] == "pass"
    result = quality.evaluate_cut({"cut_ok": 0},
                                  ["damaged_flesh", "wrong_shape"])
    assert result["gate"] == "fail"
    assert result["reasons"] == ["damaged_flesh", "wrong_shape"]
    # Interior discolouration quarantines the lot.
    result = quality.evaluate_cut({"cut_ok": 0}, ["interior_discolouration"])
    assert result["actions"] == ["quarantine_lot"]


def test_can_gate_rejects_mislabels_outright():
    # Label deduction at maximum: hard fail even though the score is 8.0.
    result = quality.evaluate_can(
        {"seal": 0, "label": 2, "dents": 0, "fill": 0, "contents": 0})
    assert result["score_total"] == 8.0
    assert result["gate"] == "fail"
    assert "mislabelled" in result["reasons"]


def test_box_gate_window_match_and_defects():
    assert quality.evaluate_box(2700.0, 2700.0, label_match=1,
                                exterior_defects=0)["gate"] == "pass"
    # Exactly at the +3% window edge: still inside.
    assert quality.evaluate_box(2700.0 * 1.03, 2700.0, label_match=1,
                                exterior_defects=0)["gate"] == "pass"
    result = quality.evaluate_box(2950.0, 2700.0, label_match=1,
                                  exterior_defects=0)   # +9.3%
    assert result["gate"] == "fail"
    assert "weight_out_of_window" in result["reasons"]
    assert quality.evaluate_box(2700.0, 2700.0, label_match=0,
                                exterior_defects=0)["gate"] == "fail"
    assert quality.evaluate_box(2700.0, 2700.0, label_match=1,
                                exterior_defects=2)["gate"] == "fail"


def test_ocr_gate_confidence_threshold():
    assert quality.evaluate_ocr({"vendor": 0.9, "invoice_no": 0.85})["gate"] \
        == "pass"
    result = quality.evaluate_ocr({"vendor": 0.9, "invoice_no": 0.84})
    assert result["gate"] == "conditional"
    assert result["decision"] == "human"
    assert quality.evaluate_ocr({})["gate"] == "fail"   # no evidence at all


def test_cold_chain_window():
    assert not quality.cold_chain_excursion(3.8)
    assert not quality.cold_chain_excursion(2.0)
    assert not quality.cold_chain_excursion(6.0)
    assert quality.cold_chain_excursion(8.5)
    assert quality.cold_chain_excursion(1.5)


def test_pool_identity_from_movements():
    movements = [
        {"kind": "draw", "qty": 1},
        {"kind": "draw", "qty": 1},
        {"kind": "reorder_in", "qty": POOL_REORDER_BATCH},
        {"kind": "return", "qty": 1},
    ]
    # 6 seeded - 2 drawn + 6 reordered + 1 returned = 11
    assert quality.pool_identity(6, movements) == 11


# --- clean run: the baseline ------------------------------------------------

def test_clean_run_is_finding_free(store):
    # GIVEN the clean scenario: WHEN the cycle runs: THEN zero exceptions.
    summary = _run(store, "clean")
    # THEN the order still closes and every count reconciles:
    assert summary["order_status"] == "closed"
    assert all(c["delta"] == 0 for c in summary["counts"])
    # AND nothing was escalated, disposed, flagged, or drawn:
    ex = summary["exceptions"]
    assert ex["escalations"] == {}
    assert ex["disposals"] == 0
    assert ex["findings"] == {}
    assert ex["spares_drawn"] == {}
    # AND the pool is untouched at its seeded quantities:
    assert ex["pool"] == POOL_SEEDS


def test_clean_run_scores_are_computed_not_hardcoded(store):
    # M1 fudged score_total (recorded 9.2 against deductions summing to 7).
    # M2 must compute it honestly: score = 10 - sum(deductions), banded.
    _run(store, "clean")
    rows = store.query("SELECT scores_json, score_total, gate "
                       "FROM inspections WHERE model = 'cv_quality'")
    assert len(rows) == QTY_PINEAPPLES
    for row in rows:
        deductions = sum(json.loads(row["scores_json"]).values())
        assert row["score_total"] == pytest.approx(10 - deductions)
        assert row["gate"] == "pass"


# --- the five injections ------------------------------------------------------

def test_discolouration_lot_trips_the_quality_gate_and_replaces_units(store):
    summary = _run(store, "discolouration_lot")
    # Every unit of box_in 2 hard-failed quality, and nothing else did.
    failed = {r["entity_id"] for r in store.query(
        "SELECT entity_id FROM inspections "
        "WHERE model = 'cv_quality' AND gate = 'fail'")}
    assert failed == scenarios.DISCOLOURATION_LOT
    # Every failed unit was rejected and disposed of as garbage — none vanished.
    disposed = {r["entity_id"] for r in
                store.query("SELECT entity_id FROM disposals")}
    assert disposed == scenarios.DISCOLOURATION_LOT
    # Twelve certified spares replaced them, all carrying the order + origin.
    spares = store.query("SELECT entity_id, origin, parent_id FROM entities "
                         "WHERE origin = 'emergency_draw'")
    assert len(spares) == 12
    box_ins = {r["entity_id"] for r in store.query(
        "SELECT entity_id FROM entities WHERE kind = 'box_in'")}
    assert all(s["parent_id"] in box_ins for s in spares)
    # The pool identity holds: 6 seeded - 12 draws + 12 reordered = 6.
    assert _pool_qty(store, "pineapple") == quality.pool_identity(
        POOL_SEEDS["pineapple"], _movements(store, "pineapple"))
    assert _pool_qty(store, "pineapple") == POOL_SEEDS["pineapple"]
    # Every escalation was adjudicated by a human; none left open.
    assert store.query(
        "SELECT COUNT(*) AS n FROM escalations WHERE status = 'open'")[0]["n"] \
        == 0
    # The line still shipped the full order.
    assert summary["order_status"] == "closed"
    assert all(c["delta"] == 0 for c in summary["counts"])
    good_cans = store.query(
        "SELECT COUNT(*) AS n FROM entities "
        "WHERE kind = 'can' AND status != 'disposed'")[0]["n"]
    assert good_cans == QTY_CANS


def test_mislabel_rejects_cans_and_draws_can_spares(store):
    _run(store, "mislabel")
    failed = {r["entity_id"] for r in store.query(
        "SELECT entity_id FROM inspections "
        "WHERE model = 'cv_label' AND gate = 'fail'")}
    assert failed == scenarios.MISLABEL_CANS
    disposed = {r["entity_id"] for r in
                store.query("SELECT entity_id FROM disposals")}
    assert disposed == scenarios.MISLABEL_CANS
    # Three can spares were drawn: the pool paid out exactly three.
    assert _pool_qty(store, "can") == POOL_SEEDS["can"] - 3
    assert _pool_qty(store, "pineapple") == POOL_SEEDS["pineapple"]
    # The line still shipped 24 good cans in 4 boxes.
    good_cans = store.query(
        "SELECT COUNT(*) AS n FROM entities "
        "WHERE kind = 'can' AND status != 'disposed'")[0]["n"]
    assert good_cans == QTY_CANS
    shipped = store.query(
        "SELECT COUNT(*) AS n FROM entities "
        "WHERE kind = 'box_out' AND status = 'shipped'")[0]["n"]
    assert shipped == QTY_BOXES_OUT


def test_weight_outlier_fails_the_box_gate_and_reworks(store):
    summary = _run(store, "weight_outlier")
    # BOXOUT-2 fails the packed-box gate on weight alone; BOXOUT-3 passes
    # packing but fails the loading re-check — both recovery paths run
    # (the loading one was dead code until the injection seeded a second
    # outlier, REVIEW.md).
    fails = store.query(
        "SELECT entity_id, reason_codes_json FROM inspections "
        "WHERE model = 'cv_box' AND gate = 'fail' ORDER BY inspected_at")
    assert [r["entity_id"] for r in fails] == \
        [scenarios.WEIGHT_OUTLIER_BOX, scenarios.LOADING_OUTLIER_BOX]
    assert all("weight_out_of_window" in r["reason_codes_json"]
               for r in fails)
    # Both outlier boxes were pulled; certified spares took their places
    # and shipped.
    for box_id in (scenarios.WEIGHT_OUTLIER_BOX,
                   scenarios.LOADING_OUTLIER_BOX):
        assert store.query(
            "SELECT status FROM entities WHERE entity_id = ?",
            (box_id,))[0]["status"] == "disposed"
    assert _pool_qty(store, "box") == POOL_SEEDS["box"] - 2
    shipped = {r["entity_id"] for r in store.query(
        "SELECT entity_id FROM entities "
        "WHERE kind = 'box_out' AND status = 'shipped'")}
    assert len(shipped) == QTY_BOXES_OUT
    assert summary["order_status"] == "closed"
    assert all(c["delta"] == 0 for c in summary["counts"])
    # Lineage: every shipped box carries its full six cans. The loading
    # spare's takeover re-emits entity_packed for the cans it inherits —
    # without that, the spare would ship with an empty lineage, and the
    # watchdog's shipped-box count would flag the recovery's own output.
    for box_id in sorted(shipped):
        packed = store.query(
            "SELECT COUNT(*) AS n FROM entities WHERE packed_into = ?",
            (box_id,))[0]["n"]
        assert packed == CANS_PER_BOX, f"{box_id} shipped with {packed} cans"


def test_count_shortfall_trips_the_substitution_loop(store):
    _run(store, "count_shortfall")
    # The gap was escalated and flagged, and a human decided: substitute.
    esc = store.query("SELECT status, resolution FROM escalations "
                      "WHERE step = 'quality'")
    assert len(esc) == 1
    assert esc[0]["status"] == "resolved"
    assert esc[0]["resolution"] == "substitute"
    findings = store.query("SELECT sentence, status, evidence_json "
                           "FROM findings")
    assert len(findings) == 1
    evidence = json.loads(findings[0]["evidence_json"])
    assert evidence["expected"] == QTY_PINEAPPLES
    assert evidence["counted"] == QTY_PINEAPPLES - 1
    # One certified spare was drawn to close the gap, carrying the order.
    spares = store.query(
        "SELECT entity_id, origin FROM entities WHERE origin = 'emergency_draw'")
    assert len(spares) == 1
    assert _pool_qty(store, "pineapple") == POOL_SEEDS["pineapple"] - 1
    # The log keeps the shortfall episode (the gap was seen, not papered over)...
    shortfalls = [e for e in _log_events(store, "count_checked")
                  if e["payload"]["counted"] < e["payload"]["expected"]]
    assert len(shortfalls) == 1
    # ...but the final counts reconcile after substitution.
    rows = store.query("SELECT delta FROM counts")
    assert all(r["delta"] == 0 for r in rows)


def test_cold_chain_excursion_escalates_and_reports(store):
    summary = _run(store, "cold_chain_excursion")
    # The excursion is a high-severity escalation left OPEN for a human,
    # plus a cited finding — the cycle is not blocked by it.
    esc = store.query("SELECT entity_id, step, severity, status "
                      "FROM escalations")
    assert len(esc) == 1
    assert esc[0]["severity"] == "high"
    assert esc[0]["status"] == "open"
    findings = store.query("SELECT sentence, status, evidence_json "
                           "FROM findings")
    assert len(findings) == 1
    evidence = json.loads(findings[0]["evidence_json"])
    assert evidence["value"] == scenarios.COLD_CHAIN_EXCURSION_C
    assert evidence["zone"] == "cold_store"
    # The telemetry reading itself is in the store of record.
    assert store.query(
        "SELECT COUNT(*) AS n FROM telemetry WHERE value = ?",
        (scenarios.COLD_CHAIN_EXCURSION_C,))[0]["n"] == 1
    assert summary["order_status"] == "closed"


# --- test seams: gate routes the five injections don't reach ------------------

def test_conditional_band_reaches_a_human_and_releases(store):
    _run(store, "conditional_release")
    insp = store.query(
        "SELECT entity_id, decision FROM inspections "
        "WHERE model = 'cv_quality' AND gate = 'conditional'")
    assert [r["entity_id"] for r in insp] == [scenarios.CONDITIONAL_RELEASE_UNIT]
    assert insp[0]["decision"] == "human"
    esc = store.query("SELECT resolution, resolved_by FROM escalations")
    assert len(esc) == 1
    assert esc[0]["resolution"] == "released"
    assert esc[0]["resolved_by"] == "human"
    # The unit continued: nothing disposed, nothing drawn, full line shipped.
    assert store.query("SELECT COUNT(*) AS n FROM disposals")[0]["n"] == 0
    assert store.query(
        "SELECT COUNT(*) AS n FROM emergency_movements")[0]["n"] == 0
    assert _pool_qty(store, "pineapple") == POOL_SEEDS["pineapple"]


def test_ocr_low_confidence_goes_to_the_exception_queue(store):
    _run(store, "ocr_low_confidence")
    esc = store.query("SELECT step, resolution FROM escalations")
    assert len(esc) == 1
    assert esc[0]["step"] == "receiving"
    assert esc[0]["resolution"] == "released"
    # Human release -> the invoice verifies as usual.
    assert store.query(
        "SELECT status FROM invoices WHERE invoice_id = 'INV-F-0001'")[0][
        "status"] == "verified"
    # The log carries the per-field confidences that tripped the gate.
    ocr = _log_events(store, "ocr_completed")[0]
    assert ocr["payload"]["field_confidences"][
        scenarios.OCR_LOW_CONFIDENCE_FIELD] == scenarios.OCR_LOW_CONFIDENCE_VALUE


def test_false_detection_returns_the_spare_and_flags_the_finding(store):
    summary = _run(store, "false_positive")
    # The spare went back to the pool; the original was reinstated.
    returned = store.query(
        "SELECT entity_id FROM emergency_movements WHERE kind = 'return'")
    assert len(returned) == 1
    spare_id = returned[0]["entity_id"]
    assert store.query(
        "SELECT status FROM entities WHERE entity_id = ?",
        (spare_id,))[0]["status"] == "returned_to_pool"
    original = store.query(
        "SELECT status FROM entities WHERE entity_id = ?",
        (scenarios.FALSE_POSITIVE_UNIT,))[0]
    assert original["status"] == "passed"   # reinstated, back on the line
    # Pool identity: 6 seeded - 1 drawn + 1 returned = 6.
    assert _pool_qty(store, "pineapple") == POOL_SEEDS["pineapple"]
    # The finding is flagged for detector tuning — nothing was garbage.
    findings = store.query("SELECT status, evidence_json FROM findings")
    assert len(findings) == 1
    assert findings[0]["status"] == "false_positive"
    assert json.loads(findings[0]["evidence_json"])["failed_inspection"] \
        == f"INQ-{scenarios.FALSE_POSITIVE_UNIT}"
    assert store.query("SELECT COUNT(*) AS n FROM disposals")[0]["n"] == 0
    # The full line shipped anyway.
    assert summary["order_status"] == "closed"
    assert all(c["delta"] == 0 for c in summary["counts"])


# --- determinism on an injected run ------------------------------------------

def test_replay_reproduces_an_injected_run(tmp_path, store):
    # GIVEN an injected cycle (12 gate failures, pool reorders, disposals):
    _run(store, "discolouration_lot")
    # WHEN its log is replayed into a fresh database:
    fresh = Store(tmp_path / "replay.db", tmp_path / "events.jsonl")
    fresh.replay(tmp_path / "events.jsonl")
    # THEN every table is row-for-row identical (deterministic projection).
    tables = ["entities", "inspections", "counts", "escalations", "disposals",
              "emergency_stock", "emergency_movements", "findings", "orders",
              "invoices", "payments", "telemetry"]
    for table in tables:
        live = sorted(tuple(r) for r in
                      store.conn.execute(f"SELECT * FROM {table}"))
        replayed = sorted(tuple(r) for r in
                          fresh.conn.execute(f"SELECT * FROM {table}"))
        assert live == replayed, table
    fresh.close()


def test_same_scenario_and_seed_reproduce_the_same_cycle(tmp_path):
    # Two stores, same scenario + seed: identical logs and identical stores.
    a = Store(tmp_path / "a.db", tmp_path / "a.jsonl")
    b = Store(tmp_path / "b.db", tmp_path / "b.jsonl")
    try:
        sa = _run(a, "mislabel", seed=7)
        sb = _run(b, "mislabel", seed=7)
        assert sa == sb
        assert (tmp_path / "a.jsonl").read_text() == \
               (tmp_path / "b.jsonl").read_text()
    finally:
        a.close()
        b.close()