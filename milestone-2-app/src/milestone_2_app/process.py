"""12-step cycle emitter with seeded CV simulation + exception handling (M2).

Deterministic by design: every random value flows through scenarios.py's
seeded rng, so the same scenario + seed always produces the same cycle and
the same gate outcomes. Gate decisions come from quality.py (pure functions);
this module runs the line around them:

- every inspection is scored by the deduction model and banded by quality.py
  (>=7 pass / 5.0-6.9 conditional / <5 hard fail, plus hard overrides);
- a conditional band routes to a human (escalation -> release -> the unit
  continues); a hard fail escalates, rejects the unit, and draws a certified
  spare from emergency storage so the line never waits for a human;
- a human then adjudicates the removed item (garbage / quarantine / rework) —
  or, on false detection, the spare goes back to the pool and the unit is
  reinstated (finding flagged false_positive = detector tuning signal);
- the pool is a ledger: draw -qty, return +qty, reorder_in +qty. Below the
  reorder threshold (or empty) the shortfall loop escalates and a human
  reorders from the farm (slow path, ties back to step 3);
- count boundaries are checked per step; a gap trips the shortfall loop
  (substitute from the pool), never a silent pass.

M1's spine is unchanged: every step emits, counts reconcile, lineage stays
traceable to the order, and the cycle closes with matched payments.

The arithmetic is the draft's, verbatim:
    24 cans = 4 boxes x 6 cans  <-  24 pineapples  <-  2 farm boxes x 12.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from . import quality, scenarios

# Shift start, deterministic — tz-aware UTC on purpose (REVIEW.md): the log
# mixes process-clock stamps with watchdog/MCP stamps (wall clock, +00:00),
# and a naive string is ambiguous to every headless consumer — ES reads
# naive as LOCAL time, which is how viewers end up hours off on non-UTC
# boxes. Committed logs predate this and stay naive; the convention
# "naive = UTC" is documented in schema.sql, and motion.parse_ts (plus the
# TS viewers) normalize both to one naive-UTC clock.
BASE_TIME = datetime(2026, 12, 25, 6, 0, 0, tzinfo=timezone.utc)

QTY_BOXES_IN = 2
PINEAPPLES_PER_BOX_IN = 12
QTY_PINEAPPLES = QTY_BOXES_IN * PINEAPPLES_PER_BOX_IN   # 24
CANS_PER_BOX = 6
QTY_BOXES_OUT = 4
QTY_CANS = QTY_BOXES_OUT * CANS_PER_BOX                 # 24

# Emergency storage: pre-certified spares per stage, seeded at shift start.
# Draws decrement the pool as units are pulled; the line never waits for a
# human. Below the threshold (or empty), a human reorders from the farm.
POOL_SEEDS = {"pineapple": 6, "can": 6, "box": 4}
POOL_REORDER_THRESHOLD = 2
POOL_REORDER_BATCH = 6

# Packed-box weight target (grams). Window = +-3% (quality.BOX_WEIGHT_TOLERANCE_PCT).
BOX_WEIGHT_TARGET_G = 2700.0

# Count boundaries: (step name, expected). Counted is tracked honestly per
# step; only the quality boundary can gap (a unit never arrives), and that
# gap trips the shortfall loop instead of being papered over.
_COUNT_STEPS = [
    ("receiving", QTY_PINEAPPLES),
    ("quality", QTY_PINEAPPLES),
    ("cut", QTY_PINEAPPLES),
    ("canning", QTY_CANS),
    ("packing", QTY_BOXES_OUT),
    ("loading", QTY_BOXES_OUT),
    ("shipped", QTY_BOXES_OUT),
]


def _rewind_minutes(iso_ts: str, minutes: float) -> str:
    """Shift an ISO timestamp back by `minutes` (same format, second precision).

    Used by the ts_desync injection (M3): the canning feed's clock lags the
    cut station, so one can's records are backdated before its source fruit
    passed cut. Pure function of its inputs — the log stays deterministic.
    """
    return (datetime.fromisoformat(iso_ts)
            - timedelta(minutes=minutes)).isoformat(timespec="seconds")


class _Clock:
    """Deterministic shift clock: advances by fixed deltas, never wall time."""

    def __init__(self, start: datetime = BASE_TIME):
        self._t = start

    def set(self, minutes: float) -> None:
        self._t = BASE_TIME + timedelta(minutes=minutes)

    def advance(self, minutes: float) -> None:
        self._t += timedelta(minutes=minutes)

    def now(self) -> str:
        return self._t.isoformat(timespec="seconds")


class _Cycle:
    """One order-to-cash cycle: the 12 steps plus the exception machinery."""

    def __init__(self, store, scenario: str, seed: int, *, order_id: str,
                 po_id: str, customer: str, product: str, farm: str):
        self.store = store
        self.scenario = scenario
        self.seed = seed
        self.rng = random.Random(seed)
        self.clock = _Clock()
        self.order_id = order_id
        self.po_id = po_id
        self.customer = customer
        self.product = product
        self.farm = farm
        # Line state (ids in line order; replaced units swap in place).
        self.units: list[str] = []          # surviving pineapples
        self.unit_parent: dict[str, str] = {}   # unit -> box_in lot
        self.cans: list[str] = []           # surviving cans
        self.can_parent: dict[str, str] = {}    # can -> pineapple
        self.boxes: list[str] = []          # boxes that passed packing+loading
        # Cut-station timestamps per unit (M3): the ts_desync injection
        # backdates one can's records relative to its parent's cut time.
        self.cut_ts: dict[str, str] = {}
        # Id sequences (deterministic per run).
        self.n = {"esc": 0, "dsp": 0, "mov": 0, "fnd": 0, "po": 0,
                  "pineapple": 0, "can": 0, "box": 0}

    # --- event plumbing ----------------------------------------------------
    def _emit(self, event_type: str, payload: dict, *,
              at: str | None = None) -> None:
        # `at` overrides the envelope timestamp (M3 ts_desync backdates one
        # can's records); the shift clock remains the default for everything.
        self.store.emit(event_type, payload, at=at or self.clock.now())

    def _spare_id(self, stage: str) -> str:
        self.n[stage] += 1
        if stage == "pineapple":
            return f"PIN-SPARE-{self.n['pineapple']:03d}"
        if stage == "can":
            return f"CAN-SPARE-{self.n['can']:03d}"
        return f"BOXOUT-S{self.n['box']}"

    # --- exception machinery ------------------------------------------------
    def _escalate(self, entity_id: str | None, step: str | None,
                  severity: str, detail: str) -> str:
        self.n["esc"] += 1
        esc_id = f"ESC-{self.n['esc']:03d}"
        self._emit("escalation_opened", {
            "escalation_id": esc_id, "entity_id": entity_id, "step": step,
            "severity": severity, "opened_at": self.clock.now(),
            "detail": detail,
        })
        return esc_id

    def _resolve_escalation(self, esc_id: str, resolution: str) -> None:
        self._emit("escalation_resolved", {
            "escalation_id": esc_id, "resolution": resolution,
            "resolved_by": "human", "resolved_at": self.clock.now(),
        })

    def _finding(self, sentence: str, evidence: dict,
                 status: str = "open") -> None:
        self.n["fnd"] += 1
        self._emit("finding_reported", {
            "finding_id": f"FND-{self.n['fnd']:03d}", "source": "process",
            "sentence": sentence, "evidence": evidence,
            "reported_at": self.clock.now(), "status": status,
        })

    def _conditional_release(self, entity_id: str, step: str,
                             detail: str) -> None:
        # Conditional band: agent reviews, human may release, unit continues.
        esc = self._escalate(entity_id, step, "medium", detail)
        self.clock.advance(1)
        self._resolve_escalation(esc, "released")

    def _gate_failure(self, *, entity_id: str, kind: str, stage: str,
                      step: str, parent_id: str | None, reasons: list[str],
                      disposition: str, failed_inspection: str) -> dict:
        """Hard fail: escalate, reject, draw a certified spare, adjudicate.

        Returns {"spare_id", "reinstated_original"} — the caller swaps the
        spare into the line, or (false detection) keeps the original.
        """
        esc = self._escalate(entity_id, step, "high", "; ".join(reasons))
        self.clock.advance(1)
        self._emit("entity_rejected", {"entity_id": entity_id})
        spare_id = self._draw_spare(stage, parent_id=parent_id, kind=kind,
                                    step=step)
        false_detection = (self.scenario == "false_positive"
                           and entity_id == scenarios.FALSE_POSITIVE_UNIT)
        if false_detection:
            # Spare back to the pool; original reinstated; tuning finding.
            self.clock.advance(1)
            self.n["mov"] += 1
            self._emit("emergency_return", {
                "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
                "order_id": self.order_id, "entity_id": spare_id,
                "moved_at": self.clock.now(),
            })
            self._emit("entity_reinstated", {"entity_id": entity_id})
            self._finding(
                f"Gate detection on {entity_id} ({step}) adjudicated false "
                f"— detector tuning signal.",
                {"entity_id": entity_id, "step": step,
                 "failed_inspection": failed_inspection,
                 "escalation_id": esc},
                status="false_positive",
            )
            self._resolve_escalation(esc, "false_detection")
            return {"spare_id": spare_id, "reinstated_original": True}
        # Real defect: the removed item is disposed of per its disposition.
        self.clock.advance(1)
        self.n["dsp"] += 1
        self._emit("disposal_recorded", {
            "disposal_id": f"DSP-{self.n['dsp']:03d}", "entity_id": entity_id,
            "reason": "; ".join(reasons), "disposition": disposition,
            "recorded_at": self.clock.now(),
        })
        self._emit("entity_disposed", {"entity_id": entity_id})
        self._resolve_escalation(esc, disposition)
        return {"spare_id": spare_id, "reinstated_original": False}

    # --- emergency storage ledger -------------------------------------------
    def _pool_qty(self, stage: str) -> int:
        rows = self.store.query(
            "SELECT qty FROM emergency_stock WHERE stage = ?", (stage,))
        return rows[0]["qty"] if rows else 0

    def _draw_spare(self, stage: str, *, parent_id: str | None, kind: str,
                    step: str) -> str:
        # The line never waits: draw first, reorder only if the pool is empty.
        if self._pool_qty(stage) <= 0:
            self._pool_reorder(stage, reason="pool_empty")
        self.n["mov"] += 1
        spare_id = self._spare_id(stage)
        self._emit("emergency_draw", {
            "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
            "order_id": self.order_id, "entity_id": spare_id,
            "moved_at": self.clock.now(),
        })
        self._emit("entity_created", {
            "entity_id": spare_id, "kind": kind, "order_id": self.order_id,
            "parent_id": parent_id, "origin": "emergency_draw", "step": step,
            "created_at": self.clock.now(),
        })
        self._check_pool_threshold(stage)
        return spare_id

    def _check_pool_threshold(self, stage: str) -> None:
        qty = self._pool_qty(stage)
        if qty < POOL_REORDER_THRESHOLD:
            self._pool_reorder(stage, reason=f"below_threshold({qty})")

    def _pool_reorder(self, stage: str, *, reason: str) -> None:
        # Shortfall loop: escalate, human decides, reorder PO to the farm
        # (slow path — ties back to step 3), restock the pool.
        self.clock.advance(1)
        esc = self._escalate(None, None, "medium",
                             f"emergency pool '{stage}' needs reorder: {reason}")
        self.n["po"] += 1
        po_id = f"PO-SPARE-{self.n['po']:03d}"
        # purchase_orders is fruit-shaped; the spare stage rides in the log.
        self._emit("po_placed", {
            "po_id": po_id, "order_id": self.order_id, "farm": self.farm,
            "qty_boxes": POOL_REORDER_BATCH,
            "qty_pineapples": (POOL_REORDER_BATCH * PINEAPPLES_PER_BOX_IN
                               if stage == "pineapple" else 0),
            "stage": stage, "placed_at": self.clock.now(),
        })
        self.n["mov"] += 1
        self._emit("emergency_reorder_in", {
            "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
            "order_id": self.order_id, "qty": POOL_REORDER_BATCH,
            "moved_at": self.clock.now(),
        })
        self._finding(
            f"Emergency pool '{stage}' at {self._pool_qty(stage)} (threshold "
            f"{POOL_REORDER_THRESHOLD}) — reorder PO {po_id} placed.",
            {"stage": stage, "qty": self._pool_qty(stage),
             "threshold": POOL_REORDER_THRESHOLD, "po_id": po_id,
             "reason": reason, "escalation_id": esc},
        )
        self._resolve_escalation(esc, "reorder")

    def _admit_spare(self, spare_id: str, step: str, kind: str) -> None:
        # A certified spare joins the line at the step it replaces: one
        # inspection (clean profile — it is pre-certified) + step passed.
        if kind == "pineapple":
            scores = scenarios.pineapple_scores(self.rng, spare_id, "clean")
            result = quality.evaluate_pineapple(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-{spare_id}", "entity_id": spare_id,
                "step": "quality", "model": "cv_quality", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
        elif kind == "can":
            scores = scenarios.can_scores(self.rng, spare_id, "clean")
            result = quality.evaluate_can(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-LBL-{spare_id}", "entity_id": spare_id,
                "step": "canning", "model": "cv_label", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
        else:  # box_out
            weight_g = scenarios.box_weight_g(self.rng, spare_id,
                                              BOX_WEIGHT_TARGET_G)
            result = quality.evaluate_box(weight_g, BOX_WEIGHT_TARGET_G,
                                          label_match=1, exterior_defects=0)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-BOX-{spare_id}", "entity_id": spare_id,
                "step": "packing", "model": "cv_box",
                "scores": {"weight_g": weight_g, "target_g": BOX_WEIGHT_TARGET_G,
                           "tolerance_pct": quality.BOX_WEIGHT_TOLERANCE_PCT,
                           "label_match": 1, "exterior_defects": 0},
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
        self._emit("entity_step_passed", {"entity_id": spare_id, "step": step})

    # --- count reconciliation ------------------------------------------------
    def _count_check(self, step: str, expected: int, counted: int) -> None:
        self._emit("count_checked", {
            "step": step, "order_id": self.order_id, "expected": expected,
            "counted": counted, "checked_at": self.clock.now(),
        })

    def _handle_count_shortfall(self, step: str, expected: int,
                                counted: int) -> None:
        # The gap is escalated and flagged, a human decides (substitute from
        # the pool), and the count is re-checked — never a silent pass.
        delta = counted - expected
        esc = self._escalate(
            None, step, "high",
            f"count shortfall at {step}: expected {expected}, counted {counted}")
        self._finding(
            f"Count shortfall at {step}: {counted} of {expected} units "
            f"accounted for.",
            {"step": step, "expected": expected, "counted": counted,
             "delta": delta, "escalation_id": esc},
        )
        self.clock.advance(1)
        self._resolve_escalation(esc, "substitute")
        spare_id = self._draw_spare(
            "pineapple", parent_id=scenarios.SHORTFALL_UNIT_PARENT,
            kind="pineapple", step="quality")
        self._admit_spare(spare_id, "quality", kind="pineapple")
        self.units.append(spare_id)
        self.clock.advance(1)
        self._count_check(step, expected, len(self.units))

    # --- the 12 steps ---------------------------------------------------------
    def _step_documents(self) -> None:
        # Certified spare pool seeded at shift start (plant-level precondition).
        self.clock.set(0)
        for stage, qty in POOL_SEEDS.items():
            self._emit("emergency_stock_set", {
                "stage": stage, "qty": qty,
                "certified_at": "2026-12-24T22:00:00+00:00",
            })
        # Step 1: customer order placed.
        self._emit("order_placed", {
            "order_id": self.order_id, "customer": self.customer,
            "product": self.product, "qty_cans": QTY_CANS,
            "qty_boxes": QTY_BOXES_OUT, "placed_at": self.clock.now(),
        })
        # Step 2: billing — the sales invoice carries our order ID.
        self.clock.set(5)
        self._emit("invoice_issued", {
            "invoice_id": "INV-S-0001", "kind": "sales", "ref_id": self.order_id,
            "amount_cents": 8640, "issued_at": self.clock.now(),
        })
        # Step 3: purchase order to the farm, attributable to the order.
        self.clock.set(10)
        self._emit("po_placed", {
            "po_id": self.po_id, "order_id": self.order_id, "farm": self.farm,
            "qty_boxes": QTY_BOXES_IN, "qty_pineapples": QTY_PINEAPPLES,
            "placed_at": self.clock.now(),
        })
        # Step 4: farm bill.
        self.clock.set(15)
        self._emit("invoice_issued", {
            "invoice_id": "INV-F-0001", "kind": "farm_bill", "ref_id": self.po_id,
            "amount_cents": 1440, "issued_at": self.clock.now(),
        })

    def _step_arrival(self) -> None:
        # Step 5: arrival — cameras verify plate + driver face.
        self.clock.set(60)
        self._emit("delivery_arrived", {
            "delivery_id": "DLV-0001", "po_id": self.po_id,
            "truck_plate": "PL-88-42", "driver_name": "J. Alvarez",
            "driver_photo_ref": "photos/driver_jalvarez.jpg",
            "arrived_at": self.clock.now(),
        })
        self.clock.set(63)
        self._emit("delivery_verified",
                   {"delivery_id": "DLV-0001", "verified_at": self.clock.now()})

    def _step_receiving(self) -> None:
        # Step 6: receiving — invoice OCR gate, three-way match, QR boxes,
        # cold-store telemetry with excursion checks.
        self.clock.set(66)
        conf = scenarios.ocr_confidences(self.rng, self.scenario)
        self._emit("ocr_completed", {
            "invoice_id": "INV-F-0001", "ocr_source": "ocr/inv_f_0001.txt",
            "field_confidences": conf,
        })
        ocr = quality.evaluate_ocr(conf)
        if ocr["gate"] == "conditional":
            # Confidence gate: exception queue -> human release -> verify.
            esc = self._escalate(
                None, "receiving", "medium",
                f"OCR confidence below {quality.OCR_CONFIDENCE_MIN}: "
                f"{ocr['reasons']}")
            self.clock.advance(1)
            self._resolve_escalation(esc, "released")
        self.clock.set(70)
        self._emit("three_way_match",
                   {"invoice_id": "INV-F-0001", "matched_at": self.clock.now()})
        self.clock.set(72)
        box_in_ids = []
        for i in (1, 2):
            box_id = f"BOXIN-{i:02d}"
            box_in_ids.append(box_id)
            self._emit("entity_created", {
                "entity_id": box_id, "kind": "box_in", "order_id": self.order_id,
                "created_at": self.clock.now(), "step": "receiving",
            })
        # Cold-chain telemetry while the fruit waits (the watchdog's
        # cross-step signal in M3; the excursion check fires here).
        for minutes, value in scenarios.telemetry_readings(self.scenario):
            self.clock.set(minutes)
            self._emit("telemetry_read", {
                "ts": self.clock.now(), "zone": "cold_store",
                "metric": "temp_c", "value": value,
            })
            if quality.cold_chain_excursion(value):
                esc = self._escalate(
                    None, "receiving", "high",
                    f"cold store at {value}C outside "
                    f"{quality.COLD_CHAIN_MIN_C}-{quality.COLD_CHAIN_MAX_C}C")
                self._finding(
                    f"Cold store excursion: {value} deg C at "
                    f"{self.clock.now()} (window {quality.COLD_CHAIN_MIN_C}"
                    f"-{quality.COLD_CHAIN_MAX_C}).",
                    {"zone": "cold_store", "metric": "temp_c", "value": value,
                     "window": [quality.COLD_CHAIN_MIN_C,
                                quality.COLD_CHAIN_MAX_C],
                     "escalation_id": esc},
                )
        # Receiving counts the fruit implied by the sealed farm boxes; the
        # individual fruit are counted at unpack (step 7).
        self.clock.set(125)
        self._count_check("receiving", QTY_PINEAPPLES, QTY_PINEAPPLES)

    def _step_quality(self) -> None:
        # Step 7: unpack + quality CV (one seeded inspection per pineapple).
        self.clock.set(130)
        missing = 1 if self.scenario == "count_shortfall" else 0
        received = QTY_PINEAPPLES - missing
        for idx in range(received):
            box_id = f"BOXIN-{idx // PINEAPPLES_PER_BOX_IN + 1:02d}"
            unit_id = f"PIN-{idx + 1:03d}"
            self.unit_parent[unit_id] = box_id
            self._emit("entity_created", {
                "entity_id": unit_id, "kind": "pineapple",
                "order_id": self.order_id, "parent_id": box_id,
                "created_at": self.clock.now(), "step": "quality",
            })
            scores = scenarios.pineapple_scores(self.rng, unit_id,
                                                self.scenario)
            result = quality.evaluate_pineapple(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-{unit_id}", "entity_id": unit_id,
                "step": "quality", "model": "cv_quality", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
            if result["gate"] == "pass":
                self._emit("entity_step_passed",
                           {"entity_id": unit_id, "step": "quality"})
                self.units.append(unit_id)
            elif result["gate"] == "conditional":
                self._conditional_release(
                    unit_id, "quality",
                    f"conditional band ({result['score_total']})")
                self._emit("entity_step_passed",
                           {"entity_id": unit_id, "step": "quality"})
                self.units.append(unit_id)
            else:
                outcome = self._gate_failure(
                    entity_id=unit_id, kind="pineapple", stage="pineapple",
                    step="quality", parent_id=box_id,
                    reasons=result["reasons"], disposition="garbage",
                    failed_inspection=f"INQ-{unit_id}")
                if outcome["reinstated_original"]:
                    self.units.append(unit_id)   # false detection: back on line
                else:
                    self._admit_spare(outcome["spare_id"], "quality",
                                      kind="pineapple")
                    self.units.append(outcome["spare_id"])
        # Count boundary: the unpack gap (if any) trips the shortfall loop.
        counted = len(self.units)
        self._count_check("quality", QTY_PINEAPPLES, counted)
        if counted != QTY_PINEAPPLES:
            self._handle_count_shortfall("quality", QTY_PINEAPPLES, counted)

    def _step_cut(self) -> None:
        # Step 8: cut CV (binary 1/0 + reason codes).
        self.clock.advance(5)
        for unit_id in list(self.units):
            scores = {"cut_ok": 1}
            result = quality.evaluate_cut(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-CUT-{unit_id}", "entity_id": unit_id,
                "step": "cut", "model": "cv_cut", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
            # M3: remember the cut-station time — the ts_desync injection
            # backdates the can records relative to this anchor.
            self.cut_ts[unit_id] = self.clock.now()
            if result["gate"] == "pass":
                self._emit("entity_step_passed",
                           {"entity_id": unit_id, "step": "cut"})
            else:
                outcome = self._gate_failure(
                    entity_id=unit_id, kind="pineapple", stage="pineapple",
                    step="cut", parent_id=self.unit_parent.get(unit_id),
                    reasons=result["reasons"], disposition="garbage",
                    failed_inspection=f"INQ-CUT-{unit_id}")
                if outcome["reinstated_original"]:
                    pass  # back on the line as-is
                else:
                    self._admit_spare(outcome["spare_id"], "cut",
                                      kind="pineapple")
                    self.units[self.units.index(unit_id)] = outcome["spare_id"]
        self.clock.advance(1)
        self._count_check("cut", QTY_PINEAPPLES, len(self.units))

    def _step_canning(self) -> None:
        # Step 9: canning + label CV (one can per surviving pineapple).
        self.clock.advance(5)
        for unit_id in list(self.units):
            can_id = f"CAN-{len(self.cans) + 1:03d}"
            self.cans.append(can_id)
            self.can_parent[can_id] = unit_id
            # ts_desync (M3): the canning feed's clock lags the cut station,
            # so THIS can's records are backdated before its source fruit
            # passed cut. Every per-step gate is single-entity and single-step,
            # so all of them pass and the counts still reconcile; only the
            # watchdog's cross-entity timing check can see this.
            at = None
            created_at = self.clock.now()
            if (self.scenario == "ts_desync"
                    and unit_id == scenarios.TS_DESYNC_UNIT
                    and unit_id in self.cut_ts):
                at = _rewind_minutes(self.cut_ts[unit_id],
                                     scenarios.TS_DESYNC_OFFSET_MIN)
                created_at = at
            self._emit("entity_created", {
                "entity_id": can_id, "kind": "can", "order_id": self.order_id,
                "parent_id": unit_id, "created_at": created_at,
                "step": "canning",
            }, at=at)
            scores = scenarios.can_scores(self.rng, can_id, self.scenario)
            result = quality.evaluate_can(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-LBL-{can_id}", "entity_id": can_id,
                "step": "canning", "model": "cv_label", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": created_at,
            }, at=at)
            if result["gate"] == "pass":
                self._emit("entity_step_passed",
                           {"entity_id": can_id, "step": "canning"}, at=at)
            elif result["gate"] == "conditional":
                self._conditional_release(
                    can_id, "canning",
                    f"conditional band ({result['score_total']})")
                self._emit("entity_step_passed",
                           {"entity_id": can_id, "step": "canning"})
            else:
                outcome = self._gate_failure(
                    entity_id=can_id, kind="can", stage="can",
                    step="canning", parent_id=unit_id,
                    reasons=result["reasons"], disposition="garbage",
                    failed_inspection=f"INQ-LBL-{can_id}")
                if outcome["reinstated_original"]:
                    pass  # can stays in the line
                else:
                    self._admit_spare(outcome["spare_id"], "canning", kind="can")
                    self.can_parent[outcome["spare_id"]] = unit_id
                    self.cans[self.cans.index(can_id)] = outcome["spare_id"]
        self.clock.advance(1)
        self._count_check("canning", QTY_CANS, len(self.cans))

    def _step_packing(self) -> None:
        # Step 10: pack (6 cans/box) + the packed-box gate (weight window,
        # label match, exterior defects).
        self.clock.advance(5)
        for b in range(QTY_BOXES_OUT):
            box_id = f"BOXOUT-{b + 1}"
            self._emit("entity_created", {
                "entity_id": box_id, "kind": "box_out",
                "order_id": self.order_id, "created_at": self.clock.now(),
                "step": "packing",
            })
            box_cans = self.cans[b * CANS_PER_BOX:(b + 1) * CANS_PER_BOX]
            self.clock.advance(1)
            for can_id in box_cans:
                self._emit("entity_packed",
                           {"box_out_id": box_id, "can_id": can_id})
            self.clock.advance(2)
            weight_g = scenarios.box_weight_g(self.rng, box_id,
                                              BOX_WEIGHT_TARGET_G)
            if (self.scenario == "weight_outlier"
                    and box_id == scenarios.WEIGHT_OUTLIER_BOX):
                weight_g = scenarios.WEIGHT_OUTLIER_G
            result = quality.evaluate_box(weight_g, BOX_WEIGHT_TARGET_G,
                                          label_match=1, exterior_defects=0)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-BOX-{box_id}", "entity_id": box_id,
                "step": "packing", "model": "cv_box",
                "scores": {"weight_g": weight_g,
                           "target_g": BOX_WEIGHT_TARGET_G,
                           "tolerance_pct": quality.BOX_WEIGHT_TOLERANCE_PCT,
                           "label_match": 1, "exterior_defects": 0},
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
            if result["gate"] == "pass":
                self._emit("entity_step_passed",
                           {"entity_id": box_id, "step": "packing"})
                self.boxes.append(box_id)
            else:
                disposition = ("rework"
                               if result["reasons"] == ["weight_out_of_window"]
                               else "garbage")
                outcome = self._gate_failure(
                    entity_id=box_id, kind="box_out", stage="box",
                    step="packing", parent_id=None,
                    reasons=result["reasons"], disposition=disposition,
                    failed_inspection=f"INQ-BOX-{box_id}")
                if outcome["reinstated_original"]:
                    self.boxes.append(box_id)
                else:
                    # The spare box takes over this box's cans; the log keeps
                    # both packing events, the projection keeps the last.
                    spare_id = outcome["spare_id"]
                    for can_id in box_cans:
                        self._emit("entity_packed",
                                   {"box_out_id": spare_id, "can_id": can_id})
                    self._admit_spare(spare_id, "packing", kind="box_out")
                    self.boxes.append(spare_id)
        self.clock.advance(1)
        self._count_check("packing", QTY_BOXES_OUT, len(self.boxes))

    def _step_loading(self) -> None:
        # Step 11: load — final per-box re-check (same bands as packing).
        # enumerate() because the spare takeover below needs this box's
        # position: boxes[i] <-> cans[i*CANS_PER_BOX:(i+1)*CANS_PER_BOX]
        # is the positional invariant _step_packing established.
        self.clock.advance(5)
        for i, box_id in enumerate(list(self.boxes)):
            weight_g = scenarios.box_weight_g(self.rng, box_id,
                                              BOX_WEIGHT_TARGET_G)
            # weight_outlier's second act: BOXOUT-3 passes packing but the
            # loading re-check catches it — exercising the recovery path
            # below, which was dead code until this injection existed
            # (REVIEW.md: untested recovery code in a recovery-focused
            # system). The draw stays unconditional so rng consumption —
            # and every downstream number — is scenario-independent.
            if (self.scenario == "weight_outlier"
                    and box_id == scenarios.LOADING_OUTLIER_BOX):
                weight_g = scenarios.WEIGHT_OUTLIER_G
            result = quality.evaluate_box(weight_g, BOX_WEIGHT_TARGET_G,
                                          label_match=1, exterior_defects=0)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-FINAL-{box_id}", "entity_id": box_id,
                "step": "loading", "model": "cv_box",
                "scores": {"weight_recheck_g": weight_g,
                           "target_g": BOX_WEIGHT_TARGET_G,
                           "tolerance_pct": quality.BOX_WEIGHT_TOLERANCE_PCT,
                           "label_match": 1, "exterior_defects": 0},
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self.clock.now(),
            })
            if result["gate"] == "pass":
                self._emit("entity_step_passed",
                           {"entity_id": box_id, "step": "loading"})
            else:
                outcome = self._gate_failure(
                    entity_id=box_id, kind="box_out", stage="box",
                    step="loading", parent_id=None,
                    reasons=result["reasons"], disposition="rework",
                    failed_inspection=f"INQ-FINAL-{box_id}")
                if outcome["reinstated_original"]:
                    pass  # stays in the load
                else:
                    # Lineage: the spare inherits this position's cans, so
                    # re-emit entity_packed for them (last write wins in the
                    # projection). Without this the spare would ship with an
                    # empty lineage — the watchdog's shipped-box count would
                    # flag the exact box the recovery path produced.
                    spare_id = outcome["spare_id"]
                    for can_id in self.cans[i * CANS_PER_BOX:
                                            (i + 1) * CANS_PER_BOX]:
                        self._emit("entity_packed",
                                   {"box_out_id": spare_id, "can_id": can_id})
                    self._admit_spare(spare_id, "loading",
                                      kind="box_out")
                    self.boxes[i] = spare_id
        self.clock.advance(1)
        self._count_check("loading", QTY_BOXES_OUT, len(self.boxes))

    def _step_ship(self) -> None:
        # Step 12: ship + payment + cycle-close reconciliation.
        self.clock.set(230)
        self._emit("order_shipped", {
            "order_id": self.order_id, "box_out_ids": list(self.boxes),
            "shipped_at": self.clock.now(),
        })
        self.clock.set(238)
        self._emit("payment_settled", {
            "payment_id": "PAY-FARM-0001", "direction": "pay_farm",
            "ref_id": "INV-F-0001", "amount_cents": 1440,
            "due_at": (BASE_TIME + timedelta(minutes=240)).isoformat(timespec="seconds"),
            "settled_at": self.clock.now(), "matched": 1,
        })
        self.clock.set(239)
        self._emit("payment_settled", {
            "payment_id": "PAY-CUST-0001", "direction": "receive_customer",
            "ref_id": "INV-S-0001", "amount_cents": 8640,
            "due_at": (BASE_TIME + timedelta(minutes=240)).isoformat(timespec="seconds"),
            "settled_at": self.clock.now(), "matched": 1,
        })
        self.clock.set(245)
        self._count_check("shipped", QTY_BOXES_OUT, len(self.boxes))
        self.clock.set(246)
        self._emit("cycle_closed", {"order_id": self.order_id})

    def run(self) -> dict:
        self._step_documents()
        self._step_arrival()
        self._step_receiving()
        self._step_quality()
        self._step_cut()
        self._step_canning()
        self._step_packing()
        self._step_loading()
        self._step_ship()
        return _summarise(self.store, self.order_id,
                          scenario=self.scenario, seed=self.seed)


def run_cycle(store, *, scenario: str = "clean", seed: int = 42,
              order_id: str = "ORD-2026-0001", po_id: str = "PO-2026-0001",
              customer: str = "Demo Grocer Co.",
              product: str = "cut-preserved pineapple",
              farm: str = "Sunrise Grove Farm") -> dict:
    """Run one full cycle for a scenario. Same scenario + seed => same cycle."""
    if scenario not in scenarios.ALL_SCENARIOS:
        raise ValueError(
            f"unknown scenario {scenario!r}; choose from {scenarios.ALL_SCENARIOS}")
    return _Cycle(store, scenario, seed, order_id=order_id, po_id=po_id,
                  customer=customer, product=product, farm=farm).run()


def run_happy_cycle(store, *, order_id: str = "ORD-2026-0001",
                    po_id: str = "PO-2026-0001",
                    customer: str = "Demo Grocer Co.",
                    product: str = "cut-preserved pineapple",
                    farm: str = "Sunrise Grove Farm", seed: int = 42) -> dict:
    """M1 entry point: the clean 12-step cycle (delegates to run_cycle)."""
    return run_cycle(store, scenario="clean", seed=seed, order_id=order_id,
                     po_id=po_id, customer=customer, product=product, farm=farm)


def _summarise(store, order_id: str, *, scenario: str = "clean",
               seed: int = 42) -> dict:
    counts = [dict(r) for r in store.query(
        "SELECT step, expected, counted, delta FROM counts ORDER BY rowid")]
    kinds = {r["kind"]: r["n"] for r in store.query(
        "SELECT kind, COUNT(*) AS n FROM entities GROUP BY kind")}
    with store.events_path.open() as fh:
        events_logged = sum(1 for line in fh if line.strip())
    return {
        "order_id": order_id,
        "scenario": scenario,
        "seed": seed,
        "events_logged": events_logged,
        "counts": counts,
        "lineage": kinds,
        "order_status": store.query(
            "SELECT status FROM orders WHERE order_id = ?", (order_id,)
        )[0]["status"],
        "exceptions": {
            "escalations": {r["status"]: r["n"] for r in store.query(
                "SELECT status, COUNT(*) AS n FROM escalations GROUP BY status")},
            "disposals": store.query(
                "SELECT COUNT(*) AS n FROM disposals")[0]["n"],
            "findings": {r["status"]: r["n"] for r in store.query(
                "SELECT status, COUNT(*) AS n FROM findings GROUP BY status")},
            "spares_drawn": {r["stage"]: r["n"] for r in store.query(
                "SELECT stage, COUNT(*) AS n FROM emergency_movements "
                "WHERE kind = 'draw' GROUP BY stage")},
            "pool": {r["stage"]: r["qty"] for r in store.query(
                "SELECT stage, qty FROM emergency_stock")},
        },
    }