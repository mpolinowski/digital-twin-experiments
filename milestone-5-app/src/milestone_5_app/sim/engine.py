"""Discrete-event simulation engine — the sim lane (S1, MISSION 4.1).

**What-if without contaminating what-did.** The physical lane (``process.py``)
advances a shift clock and emits; the sim lane runs a genuine event queue:
single-server stations, FIFO queues, entities flowing through the same
12-step contract. Same asset model (registry-validated), same backend gates
(``quality.py``) and seeded score generators (``scenarios.py``), different
source: every record carries ``source: "sim"`` and its own ``SIM-`` id
space, and the physical log is never opened for writing — sha256-gated.

Calibration — the contract's arithmetic, verbatim:
    24 cans = 4 boxes x 6 cans  <-  24 pineapples  <-  2 farm boxes x 12.
Station rates are derived from the physical step windows (process.py's
clock schedule): each station's total work equals the contract's batch
window (quality 24 units in 5 min, cut 6, canning 6, packing 3 min/box).
The sim flows units individually, so line stations PIPELINE — the line
completes ahead of the batch windows, while the anchors reproduce
exactly: quality window 130->135, dock appointment 230, payments +8/+9,
shipped count +15, cycle close +16. Faults (bottleneck, machine down,
demand spike — S2) push actual past plan; the deviation detectors (S3)
read exactly that out of the log — and S3's plan for the sim lane is the
clean sim's own schedule, because pipelining is the model, not drift.

The exception machinery is the physical lane's, mirrored event-for-event:
conditional bands escalate and release (+1 min), hard fails reject, draw
a certified spare, and adjudicate (+2 min), false detections return the
spare to the pool and reinstate the original, pool shortfalls escalate
and reorder, count boundaries reconcile per step (receiving/quality/cut/
canning/packing/loading/shipped — the same seven as the physical log),
and the seeded injections (count_shortfall, ts_desync, weight_outlier,
false_positive) behave here exactly as they do on the physical lane, so
a detector calibrated on one reads the other unchanged.

Purity: ``SimEngine.run()`` is a pure function of (seed, scenario, faults,
order). Every random value flows through one ``random.Random(seed)``;
queue tie-breaks are (time, insertion-seq); there is no wall clock
anywhere (``tests/test_s1.py`` scans the AST for one). Same inputs =>
same bytes, byte-for-byte replayable.

Faults live in the what-if report (sidecar), never in the sim log: the
log carries the *consequences* — dwell and drift — which is what the
detectors and the viewer read (motion honesty: the report cites the
events that show the impact). The sim lane writes only its own log; the
physical lane's files are never opened here, not even for reading.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import random
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from .. import quality, scenarios
from ..process import (BASE_TIME, BOX_WEIGHT_TARGET_G, CANS_PER_BOX,
                       POOL_REORDER_BATCH, POOL_REORDER_THRESHOLD,
                       POOL_SEEDS, PINEAPPLES_PER_BOX_IN, QTY_BOXES_OUT,
                       QTY_CANS, QTY_PINEAPPLES)

# --- the sim lane's envelope (S1: separate log, own id space) ----------------
SOURCE_TAG = "sim"
EVENT_ID_PREFIX = "SIM"

# --- shift schedule anchors (process.py's clock.set/advance sequence) --------
LINE_START_MIN = 130.0          # unpack + quality (contract: clock.set(130))
DOCK_APPOINTMENT_MIN = 230.0    # ship appointment (contract: clock.set(230))
PAY_DUE_MIN = 240.0             # contract's fixed payment due anchor
SHIP_TO_PAY_MIN = 8             # contract: 230 -> 238/239
SHIP_TO_SHIPPED_COUNT_MIN = 15  # contract: 230 -> 245
SHIP_TO_CLOSE_MIN = 16          # contract: 230 -> 246

# --- station rates (minutes per unit), calibrated from the physical windows --
# quality 24 units in 5 min (130->135), cut 24 in 6 (135->141), canning 24 in
# 6 (141->147), packing 3 min/box (147->159), loading 1 min/box re-check.
RATE_QUALITY = 5.0 / 24.0
RATE_CUT = 6.0 / 24.0
RATE_CANNING = 6.0 / 24.0
RATE_PACKING = 3.0
RATE_LOADING = 1.0

# --- commercial rates derived from the contract's invoice amounts ------------
SALES_CENTS_PER_CAN = 8640 // 24        # INV-S-0001: 8640 / 24 cans
FARM_CENTS_PER_PINEAPPLE = 1440 // 24   # INV-F-0001: 1440 / 24 pineapples

# The certified spare pool, seeded at shift start (plant-level precondition).
POOL_CERTIFIED_AT = "2026-12-24T22:00:00+00:00"


@dataclass(frozen=True)
class Fault:
    """A station fault window — what-if input, never a log event.

    ``mode="down"`` stops the station (rate 0); ``mode="slow"`` divides
    its rate by ``factor`` (0.25 = a quarter of normal throughput — the
    CAM-224-style inspection bottleneck). ``end_min=None`` runs through
    the end of the shift; a ``down`` fault needs an end (fail-fast at
    queue time — an endless stop is a shutdown, not a what-if). When
    faults overlap on one station, the first match in declaration order
    wins. The fault itself belongs to the what-if report; the log
    carries the consequences (dwell, drift) the detectors read.
    """
    station: str
    mode: str
    start_min: float
    end_min: float | None = None
    factor: float = 1.0

    def __post_init__(self) -> None:
        if self.mode not in ("down", "slow"):
            raise ValueError(f"fault mode must be down|slow, got {self.mode!r}")
        if self.mode == "slow" and not 0.0 < self.factor < 1.0:
            raise ValueError(f"slow fault factor must be in (0, 1), "
                             f"got {self.factor!r}")
        if self.end_min is not None and self.end_min <= self.start_min:
            raise ValueError("fault end_min must be after start_min")


@dataclass(frozen=True)
class OrderSpec:
    """Order quantities — the contract's, or a what-if scaling.

    The default is the contract verbatim (4 boxes out / 24 cans / 24
    pineapples / 2 farm boxes in). A demand-spike what-if scales
    ``qty_boxes_out``; everything else derives — the arithmetic stays
    the draft's (6 cans/box, 12 pineapples/farm box, 1 can per
    pineapple), and the pool/reorder machinery scales with it.
    """
    qty_boxes_out: int = QTY_BOXES_OUT

    @property
    def qty_cans(self) -> int:
        return self.qty_boxes_out * CANS_PER_BOX

    @property
    def qty_pineapples(self) -> int:
        return self.qty_cans

    @property
    def qty_boxes_in(self) -> int:
        return math.ceil(self.qty_pineapples / PINEAPPLES_PER_BOX_IN)

    @property
    def sales_cents(self) -> int:
        return self.qty_cans * SALES_CENTS_PER_CAN

    @property
    def farm_cents(self) -> int:
        return self.qty_pineapples * FARM_CENTS_PER_PINEAPPLE


class _Station:
    """Single-server station: FIFO queue + fault-aware processing rate.

    One unit at a time; arrivals queue. A ``down`` fault active at a
    unit's start defers the start to the fault's end; a ``slow`` fault
    stretches the processing. Rates are re-evaluated at every start, so
    a fault that ends mid-queue resumes the line without bookkeeping.
    """

    def __init__(self, engine: "SimEngine", name: str, base_rate: float,
                 handler) -> None:
        self.engine = engine
        self.name = name
        self.base_rate = base_rate
        self.handler = handler          # (item, finish_min) -> None
        self.waiting: list = []
        self.busy = False
        self.finish_at: float | None = None
        # Stats for the what-if report (impact numbers, not verdicts).
        self.units_processed = 0
        self.max_queue = 0
        self.first_complete: float | None = None
        self.last_complete: float | None = None

    def slowdown_at(self, t: float) -> float | None:
        """Rate multiplier at t; ``None`` means the station is down."""
        for f in self.engine.faults:
            if (f.station == self.name and f.start_min <= t
                    and (f.end_min is None or t < f.end_min)):
                if f.mode == "down":
                    return None
                return f.factor
        return 1.0

    def down_resume_at(self, t: float) -> float | None:
        """Earliest end of a down-fault active at t (None if none/endless)."""
        ends = [f.end_min for f in self.engine.faults
                if f.station == self.name and f.mode == "down"
                and f.start_min <= t and f.end_min is not None
                and t < f.end_min]
        return min(ends) if ends else None

    def process_time_at(self, t: float) -> float | None:
        s = self.slowdown_at(t)
        if s is None:
            return None
        return self.base_rate / s

    def record_arrival(self) -> None:
        self.max_queue = max(self.max_queue, len(self.waiting))

    def complete(self, item, t: float) -> None:
        """Completion callback — delegates to the engine (station mechanics
        and event emission live there, not in the station)."""
        self.engine.complete_station(self, item, t)


class SimEngine:
    """One order-to-cash cycle as a discrete-event simulation.

    The office half of the cycle (order, invoices, PO, delivery, OCR,
    receiving count) runs on the contract's fixed schedule; the line
    half (quality -> cut -> canning -> packing -> loading -> dock) runs
    on the event queue, so faults queue units and stretch dwell exactly
    where a real line would. Gates are the physical backend's:
    ``quality.py`` bands seeded ``scenarios.py`` scores; conditional
    bands escalate and release, hard fails reject, draw a certified
    spare, and adjudicate — the same exception machinery the physical
    lane runs, in the sim's own log.
    """

    def __init__(self, *, seed: int, scenario: str = "clean",
                 faults: tuple[Fault, ...] = (), order: OrderSpec | None = None,
                 order_id: str = "ORD-2026-0001",
                 po_id: str = "PO-2026-0001",
                 customer: str = "Demo Grocer Co.",
                 product: str = "cut-preserved pineapple",
                 farm: str = "Sunrise Grove Farm") -> None:
        if scenario not in scenarios.ALL_SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; one of "
                             f"{scenarios.ALL_SCENARIOS}")
        self.seed = seed
        self.scenario = scenario
        self.faults = tuple(faults)
        self.order = order or OrderSpec()
        self.order_id = order_id
        self.po_id = po_id
        self.customer = customer
        self.product = product
        self.farm = farm

        self.rng = random.Random(seed)
        self._events: list[dict] = []
        self._seq = 0            # SIM- event id sequence (own id space)
        self._qseq = 0           # queue insertion tie-break
        self._q: list[tuple[float, int, object]] = []

        # Line state (ids in line order; spares swap in place, as physical).
        self.units: list[str] = []       # surviving pineapples
        self.unit_parent: dict[str, str] = {}
        self.cut_ts: dict[str, float] = {}   # cut anchor (ts_desync reads)
        self.cans: list[str] = []
        self.can_parent: dict[str, str] = {}
        self.boxes: list[str] = []
        self.box_cans: dict[str, list[str]] = {}
        self.can_buffer: list[str] = []  # waiting to fill the next box
        self.pool = dict(POOL_SEEDS)     # certified spare ledger
        self.n = {"esc": 0, "dsp": 0, "mov": 0, "ret": 0, "fnd": 0,
                  "po": 0, "pineapple": 0, "can": 0, "box": 0}
        self.quality_done = 0    # released units through the quality gate
        self.cut_done = 0        # units through cut
        self.boxes_loaded = 0
        self.released_count = 0  # pineapples unpacked (qty or qty-1)
        self.ship_time: float | None = None

        self.stations = {
            name: _Station(self, name, rate, handler) for name, rate, handler in (
                ("quality", RATE_QUALITY, self._quality_complete),
                ("cut", RATE_CUT, self._cut_complete),
                ("canning", RATE_CANNING, self._canning_complete),
                ("packing", RATE_PACKING, self._packing_complete),
                ("loading", RATE_LOADING, self._loading_complete),
            )
        }

    # --- event plumbing (the sim lane's own writer) --------------------------
    def _stamp(self, minutes: float) -> str:
        return (BASE_TIME + timedelta(minutes=minutes)).isoformat(
            timespec="seconds")

    def _emit(self, event_type: str, payload: dict, at: float) -> str:
        self._seq += 1
        event_id = f"{EVENT_ID_PREFIX}-{self._seq:06d}"
        self._events.append({
            "event_id": event_id,
            "type": event_type,
            "at": self._stamp(at),
            "payload": payload,
            "source": SOURCE_TAG,
        })
        return event_id

    def _schedule(self, t: float, callback) -> None:
        self._qseq += 1
        heapq.heappush(self._q, (t, self._qseq, callback))

    # --- station mechanics ----------------------------------------------------
    def _feed(self, station: _Station, item, t: float) -> None:
        station.waiting.append(item)
        station.record_arrival()
        self._try_start(station, t)

    def _try_start(self, station: _Station, t: float) -> None:
        if station.busy:
            return  # the completion callback re-tries at finish time
        if not station.waiting:
            return
        duration = station.process_time_at(t)
        if duration is None:
            resume = station.down_resume_at(t)
            if resume is None:
                raise RuntimeError(
                    f"station {station.name} is down through the end of the "
                    "shift — a down fault needs an end_min")
            self._schedule(resume, lambda tt, s=station: self._try_start(s, tt))
            return
        item = station.waiting.pop(0)
        station.busy = True
        station.finish_at = t + duration
        self._schedule(station.finish_at,
                       lambda tt, s=station, i=item: s.complete(i, tt))

    def complete_station(self, station: _Station, item, t: float) -> None:
        station.busy = False
        station.finish_at = None
        station.units_processed += 1
        if station.first_complete is None:
            station.first_complete = t
        station.last_complete = t
        station.handler(item, t)
        self._try_start(station, t)

    # --- the office half (contract's fixed schedule) --------------------------
    def _schedule_office(self) -> None:
        e = self._emit
        o = self.order
        for stage, qty in POOL_SEEDS.items():
            self._schedule(0.0, lambda tt, st=stage, q=qty: (
                e("emergency_stock_set",
                  {"stage": st, "qty": q, "certified_at": POOL_CERTIFIED_AT},
                  tt)))
        self._schedule(0.0, lambda tt: e("order_placed", {
            "order_id": self.order_id, "customer": self.customer,
            "product": self.product, "qty_cans": o.qty_cans,
            "qty_boxes": o.qty_boxes_out, "placed_at": self._stamp(tt),
        }, tt))
        self._schedule(5.0, lambda tt: e("invoice_issued", {
            "invoice_id": "INV-S-0001", "kind": "sales",
            "ref_id": self.order_id, "amount_cents": o.sales_cents,
            "issued_at": self._stamp(tt),
        }, tt))
        self._schedule(10.0, lambda tt: e("po_placed", {
            "po_id": self.po_id, "order_id": self.order_id, "farm": self.farm,
            "qty_boxes": o.qty_boxes_in, "qty_pineapples": o.qty_pineapples,
            "placed_at": self._stamp(tt),
        }, tt))
        self._schedule(15.0, lambda tt: e("invoice_issued", {
            "invoice_id": "INV-F-0001", "kind": "farm_bill",
            "ref_id": self.po_id, "amount_cents": o.farm_cents,
            "issued_at": self._stamp(tt),
        }, tt))
        self._schedule(60.0, lambda tt: e("delivery_arrived", {
            "delivery_id": "DLV-0001", "po_id": self.po_id,
            "truck_plate": "PL-88-42", "driver_name": "J. Alvarez",
            "driver_photo_ref": "photos/driver_jalvarez.jpg",
            "arrived_at": self._stamp(tt),
        }, tt))
        self._schedule(63.0, lambda tt: e("delivery_verified", {
            "delivery_id": "DLV-0001", "verified_at": self._stamp(tt),
        }, tt))
        # OCR at the invoice gate — the same seeded backend the physical
        # lane runs; a conditional band escalates and releases (+1 min).
        self._schedule(66.0, self._ocr_gate)
        self._schedule(70.0, lambda tt: e("three_way_match", {
            "invoice_id": "INV-F-0001", "matched_at": self._stamp(tt),
        }, tt))
        for i in range(1, o.qty_boxes_in + 1):
            box_id = f"BOXIN-{i:02d}"
            self._schedule(72.0, lambda tt, b=box_id: e("entity_created", {
                "entity_id": b, "kind": "box_in", "order_id": self.order_id,
                "created_at": self._stamp(tt), "step": "receiving",
            }, tt))
        # Cold-store telemetry while the fruit waits (contract's readings).
        for minutes, value in scenarios.telemetry_readings(self.scenario):
            self._schedule(float(minutes),
                           lambda tt, v=value: self._telemetry_read(tt, v))
        self._schedule(125.0, lambda tt: self._count_check(
            "receiving", o.qty_pineapples, o.qty_pineapples, tt))
        self._schedule(LINE_START_MIN, lambda tt: self._release_line())

    def _ocr_gate(self, t: float) -> None:
        conf = scenarios.ocr_confidences(self.rng, self.scenario)
        self._emit("ocr_completed", {
            "invoice_id": "INV-F-0001", "ocr_source": "ocr/inv_f_0001.txt",
            "field_confidences": conf,
        }, t)
        ocr = quality.evaluate_ocr(conf)
        if ocr["gate"] == "conditional":
            esc = self._escalate(None, "receiving", "medium",
                                 f"OCR confidence below "
                                 f"{quality.OCR_CONFIDENCE_MIN}: "
                                 f"{ocr['reasons']}", t)
            self._resolve_escalation(esc, "released", t + 1.0)

    def _telemetry_read(self, t: float, value: float) -> None:
        self._emit("telemetry_read", {
            "ts": self._stamp(t), "zone": "cold_store",
            "metric": "temp_c", "value": value,
        }, t)
        if quality.cold_chain_excursion(value):
            esc = self._escalate(None, "receiving", "high",
                                 f"cold store at {value}C outside "
                                 f"{quality.COLD_CHAIN_MIN_C}-"
                                 f"{quality.COLD_CHAIN_MAX_C}C", t)
            self._finding(
                f"Cold store excursion: {value} deg C at {self._stamp(t)} "
                f"(window {quality.COLD_CHAIN_MIN_C}-{quality.COLD_CHAIN_MAX_C}).",
                {"zone": "cold_store", "metric": "temp_c", "value": value,
                 "window": [quality.COLD_CHAIN_MIN_C, quality.COLD_CHAIN_MAX_C],
                 "escalation_id": esc}, t)

    # --- exception machinery (the physical lane's, mirrored) ------------------
    def _escalate(self, entity_id, step, severity: str, detail: str,
                  t: float) -> str:
        self.n["esc"] += 1
        esc_id = f"ESC-{self.n['esc']:03d}"
        self._emit("escalation_opened", {
            "escalation_id": esc_id, "entity_id": entity_id, "step": step,
            "severity": severity, "opened_at": self._stamp(t),
            "detail": detail,
        }, t)
        return esc_id

    def _resolve_escalation(self, esc_id: str, resolution: str,
                            t: float) -> None:
        self._emit("escalation_resolved", {
            "escalation_id": esc_id, "resolution": resolution,
            "resolved_by": "human", "resolved_at": self._stamp(t),
        }, t)

    def _finding(self, sentence: str, evidence: dict, t: float,
                 status: str = "open") -> None:
        self.n["fnd"] += 1
        self._emit("finding_reported", {
            "finding_id": f"FND-{self.n['fnd']:03d}", "source": "process",
            "sentence": sentence, "evidence": evidence,
            "reported_at": self._stamp(t), "status": status,
        }, t)

    def _spare_id(self, stage: str) -> str:
        # Same id families as the physical lane (process._spare_id).
        self.n[stage] += 1
        if stage == "pineapple":
            return f"PIN-SPARE-{self.n['pineapple']:03d}"
        if stage == "can":
            return f"CAN-SPARE-{self.n['can']:03d}"
        return f"BOXOUT-S{self.n['box']}"

    def _pool_qty(self, stage: str) -> int:
        return self.pool.get(stage, 0)

    def _draw_spare(self, stage: str, *, parent_id, kind: str, step: str,
                    t: float) -> tuple[str, float]:
        # The line never waits: draw first, reorder only if the pool is
        # empty. Returns (spare_id, t) — a reorder advances t by a minute
        # (the human decision takes time), and the caller keeps that time.
        if self._pool_qty(stage) <= 0:
            t = self._pool_reorder(stage, reason="pool_empty", t=t)
        self.n["mov"] += 1
        spare_id = self._spare_id(stage)
        self.pool[stage] -= 1
        self._emit("emergency_draw", {
            "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
            "order_id": self.order_id, "entity_id": spare_id,
            "moved_at": self._stamp(t),
        }, t)
        self._emit("entity_created", {
            "entity_id": spare_id, "kind": kind, "order_id": self.order_id,
            "parent_id": parent_id, "origin": "emergency_draw", "step": step,
            "created_at": self._stamp(t),
        }, t)
        t = self._check_pool_threshold(stage, t)
        return spare_id, t

    def _check_pool_threshold(self, stage: str, t: float) -> float:
        if self._pool_qty(stage) < POOL_REORDER_THRESHOLD:
            return self._pool_reorder(
                stage, reason=f"below_threshold({self._pool_qty(stage)})",
                t=t)
        return t

    def _pool_reorder(self, stage: str, *, reason: str, t: float) -> float:
        # Shortfall loop: escalate, human decides, reorder PO to the farm
        # (slow path), restock the pool. Mirrors process._pool_reorder.
        t += 1.0
        esc = self._escalate(None, None, "medium",
                             f"emergency pool '{stage}' needs reorder: "
                             f"{reason}", t)
        self.n["po"] += 1
        po_id = f"PO-SPARE-{self.n['po']:03d}"
        self._emit("po_placed", {
            "po_id": po_id, "order_id": self.order_id, "farm": self.farm,
            "qty_boxes": POOL_REORDER_BATCH,
            "qty_pineapples": (POOL_REORDER_BATCH * PINEAPPLES_PER_BOX_IN
                               if stage == "pineapple" else 0),
            "stage": stage, "placed_at": self._stamp(t),
        }, t)
        self.n["mov"] += 1
        self.pool[stage] += POOL_REORDER_BATCH
        self._emit("emergency_reorder_in", {
            "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
            "order_id": self.order_id, "qty": POOL_REORDER_BATCH,
            "moved_at": self._stamp(t),
        }, t)
        self._finding(
            f"Emergency pool '{stage}' at {self._pool_qty(stage)} "
            f"(threshold {POOL_REORDER_THRESHOLD}) — reorder PO {po_id} "
            f"placed.",
            {"stage": stage, "qty": self._pool_qty(stage),
             "threshold": POOL_REORDER_THRESHOLD, "po_id": po_id,
             "reason": reason, "escalation_id": esc}, t)
        self._resolve_escalation(esc, "reorder", t)
        return t

    def _admit_spare(self, spare_id: str, step: str, kind: str,
                     t: float) -> None:
        """A certified spare joins the line at its station: one clean-profile
        inspection + step passed (pre-certified stock, as the physical lane)."""
        if kind == "pineapple":
            scores = scenarios.pineapple_scores(self.rng, spare_id, "clean")
            result = quality.evaluate_pineapple(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-{spare_id}", "entity_id": spare_id,
                "step": "quality", "model": "cv_quality", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self._stamp(t),
            }, t)
        elif kind == "can":
            scores = scenarios.can_scores(self.rng, spare_id, "clean")
            result = quality.evaluate_can(scores)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-LBL-{spare_id}", "entity_id": spare_id,
                "step": "canning", "model": "cv_label", "scores": scores,
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self._stamp(t),
            }, t)
        else:  # box_out
            weight_g = scenarios.box_weight_g(self.rng, spare_id,
                                              BOX_WEIGHT_TARGET_G)
            result = quality.evaluate_box(weight_g, BOX_WEIGHT_TARGET_G,
                                          label_match=1, exterior_defects=0)
            self._emit("inspection_recorded", {
                "inspection_id": f"INQ-BOX-{spare_id}", "entity_id": spare_id,
                "step": "packing", "model": "cv_box",
                "scores": {"weight_g": weight_g,
                           "target_g": BOX_WEIGHT_TARGET_G,
                           "tolerance_pct": quality.BOX_WEIGHT_TOLERANCE_PCT,
                           "label_match": 1, "exterior_defects": 0},
                "score_total": result["score_total"], "gate": result["gate"],
                "decision": result["decision"], "reasons": result["reasons"],
                "actions": result["actions"], "inspected_at": self._stamp(t),
            }, t)
        self._emit("entity_step_passed",
                   {"entity_id": spare_id, "step": step}, t)

    def _gate_failure(self, *, entity_id: str, kind: str, stage: str,
                      step: str, parent_id, reasons: list[str],
                      disposition: str, failed_inspection: str,
                      t: float) -> tuple[str, float, bool]:
        """Hard fail: escalate, reject, draw a certified spare, adjudicate.

        Mirrors the physical lane's timing (escalate, +1 reject/draw, +1
        disposal/resolve) and its false-detection branch: a false
        detection returns the spare to the pool, reinstates the original,
        and records a tuning finding. Returns (spare_id, t, reinstated).
        """
        esc = self._escalate(entity_id, step, "high", "; ".join(reasons), t)
        t += 1.0
        self._emit("entity_rejected", {"entity_id": entity_id}, t)
        spare_id, t = self._draw_spare(stage, parent_id=parent_id, kind=kind,
                                       step=step, t=t)
        if (self.scenario == "false_positive"
                and entity_id == scenarios.FALSE_POSITIVE_UNIT):
            # Spare back to the pool; original reinstated; tuning finding.
            t += 1.0
            self.n["mov"] += 1
            self.n["ret"] += 1
            self.pool[stage] += 1   # pool_identity: return is +qty
            self._emit("emergency_return", {
                "movement_id": f"MOV-{self.n['mov']:03d}", "stage": stage,
                "order_id": self.order_id, "entity_id": spare_id,
                "moved_at": self._stamp(t),
            }, t)
            self._emit("entity_reinstated", {"entity_id": entity_id}, t)
            self._finding(
                f"Gate detection on {entity_id} ({step}) adjudicated false "
                f"— detector tuning signal.",
                {"entity_id": entity_id, "step": step,
                 "failed_inspection": failed_inspection,
                 "escalation_id": esc}, t, status="false_positive")
            self._resolve_escalation(esc, "false_detection", t)
            return spare_id, t, True
        # Real defect: the removed item is disposed of per its disposition.
        t += 1.0
        self.n["dsp"] += 1
        self._emit("disposal_recorded", {
            "disposal_id": f"DSP-{self.n['dsp']:03d}", "entity_id": entity_id,
            "reason": "; ".join(reasons), "disposition": disposition,
            "recorded_at": self._stamp(t),
        }, t)
        self._emit("entity_disposed", {"entity_id": entity_id}, t)
        self._resolve_escalation(esc, disposition, t)
        return spare_id, t, False

    # --- count boundaries (the contract's reconciliation, per step) -----------
    def _count_check(self, step: str, expected: int, counted: int,
                     t: float) -> None:
        self._emit("count_checked", {
            "step": step, "order_id": self.order_id, "expected": expected,
            "counted": counted, "checked_at": self._stamp(t),
        }, t)

    def _handle_count_shortfall(self, step: str, expected: int, counted: int,
                                t: float) -> None:
        # The gap is escalated and flagged, a human decides (substitute from
        # the pool), the substitute flows on, and the count is re-checked —
        # never a silent pass. Mirrors process._handle_count_shortfall.
        delta = counted - expected
        esc = self._escalate(None, step, "high",
                             f"count shortfall at {step}: expected {expected}, "
                             f"counted {counted}", t)
        self._finding(
            f"Count shortfall at {step}: {counted} of {expected} units "
            f"accounted for.",
            {"step": step, "expected": expected, "counted": counted,
             "delta": delta, "escalation_id": esc}, t)
        t += 1.0
        self._resolve_escalation(esc, "substitute", t)
        spare_id, t = self._draw_spare(
            "pineapple", parent_id=scenarios.SHORTFALL_UNIT_PARENT,
            kind="pineapple", step="quality", t=t)
        self._admit_spare(spare_id, "quality", "pineapple", t)
        self.units.append(spare_id)
        self._feed(self.stations["cut"], spare_id, t)
        t += 1.0
        self._count_check(step, expected, len(self.units), t)

    # --- the line: quality ----------------------------------------------------
    def _release_line(self) -> None:
        """Unpack at LINE_START: every pineapple created, then fed to the
        quality station in id order (FIFO — a fault never reorders the
        line, only stretches it)."""
        o = self.order
        # count_shortfall: one unit never arrives (physical: QTY - 1).
        received = o.qty_pineapples - (
            1 if self.scenario == "count_shortfall" else 0)
        self.released_count = received
        for idx in range(received):
            box_id = f"BOXIN-{idx // PINEAPPLES_PER_BOX_IN + 1:02d}"
            unit_id = f"PIN-{idx + 1:03d}"
            self.unit_parent[unit_id] = box_id
            self._emit("entity_created", {
                "entity_id": unit_id, "kind": "pineapple",
                "order_id": self.order_id, "parent_id": box_id,
                "created_at": self._stamp(LINE_START_MIN), "step": "quality",
            }, LINE_START_MIN)
        for idx in range(received):
            self._feed(self.stations["quality"], f"PIN-{idx + 1:03d}",
                       LINE_START_MIN)

    def _quality_complete(self, unit_id: str, t: float) -> None:
        box_id = self.unit_parent.get(unit_id)
        scores = scenarios.pineapple_scores(self.rng, unit_id, self.scenario)
        result = quality.evaluate_pineapple(scores)
        self._emit("inspection_recorded", {
            "inspection_id": f"INQ-{unit_id}", "entity_id": unit_id,
            "step": "quality", "model": "cv_quality", "scores": scores,
            "score_total": result["score_total"], "gate": result["gate"],
            "decision": result["decision"], "reasons": result["reasons"],
            "actions": result["actions"], "inspected_at": self._stamp(t),
        }, t)
        if result["gate"] == "pass":
            self._emit("entity_step_passed",
                       {"entity_id": unit_id, "step": "quality"}, t)
            self.units.append(unit_id)
            self._after_unit_complete(unit_id, t)
        elif result["gate"] == "conditional":
            esc = self._escalate(unit_id, "quality", "medium",
                                 f"conditional band ({result['score_total']})",
                                 t)
            self._resolve_escalation(esc, "released", t + 1.0)
            self._emit("entity_step_passed",
                       {"entity_id": unit_id, "step": "quality"}, t + 1.0)
            self.units.append(unit_id)
            self._after_unit_complete(unit_id, t + 1.0)
        else:
            spare_id, t2, reinstated = self._gate_failure(
                entity_id=unit_id, kind="pineapple", stage="pineapple",
                step="quality", parent_id=box_id, reasons=result["reasons"],
                disposition="garbage", failed_inspection=f"INQ-{unit_id}",
                t=t)
            if reinstated:
                self.units.append(unit_id)   # false detection: back on line
                survivor = unit_id
            else:
                self._admit_spare(spare_id, "quality", "pineapple", t2)
                self.units.append(spare_id)
                survivor = spare_id
            self._after_unit_complete(survivor, t2)

    def _after_unit_complete(self, unit_id: str, t: float) -> None:
        # Quality count boundary after the last released unit; then on to cut.
        self._feed(self.stations["cut"], unit_id, t)
        self.quality_done += 1
        if self.quality_done == self.released_count:
            counted = len(self.units)
            self._count_check("quality", self.order.qty_pineapples, counted, t)
            if counted != self.order.qty_pineapples:
                self._handle_count_shortfall("quality",
                                             self.order.qty_pineapples,
                                             counted, t)

    # --- the line: cut ----------------------------------------------------------
    def _cut_complete(self, unit_id: str, t: float) -> None:
        result = quality.evaluate_cut({"cut_ok": 1})
        self._emit("inspection_recorded", {
            "inspection_id": f"INQ-CUT-{unit_id}", "entity_id": unit_id,
            "step": "cut", "model": "cv_cut", "scores": {"cut_ok": 1},
            "score_total": result["score_total"], "gate": result["gate"],
            "decision": result["decision"], "reasons": result["reasons"],
            "actions": result["actions"], "inspected_at": self._stamp(t),
        }, t)
        # Cut-station time — the ts_desync injection backdates this unit's
        # can records relative to this anchor (physical: cut_ts).
        self.cut_ts[unit_id] = t
        if result["gate"] == "pass":
            self._emit("entity_step_passed",
                       {"entity_id": unit_id, "step": "cut"}, t)
            self._finish_cut(unit_id, t)
        else:
            spare_id, t2, reinstated = self._gate_failure(
                entity_id=unit_id, kind="pineapple", stage="pineapple",
                step="cut", parent_id=self.unit_parent.get(unit_id),
                reasons=result["reasons"], disposition="garbage",
                failed_inspection=f"INQ-CUT-{unit_id}", t=t)
            if reinstated:
                survivor = unit_id   # back on the line as-is
            else:
                self._admit_spare(spare_id, "cut", "pineapple", t2)
                self.units[self.units.index(unit_id)] = spare_id
                survivor = spare_id
            self._finish_cut(survivor, t2)

    def _finish_cut(self, unit_id: str, t: float) -> None:
        self.cut_done += 1
        if self.cut_done == self.order.qty_pineapples:
            self._count_check("cut", self.order.qty_pineapples,
                              len(self.units), t)
        self._feed(self.stations["canning"], unit_id, t)

    # --- the line: canning -------------------------------------------------------
    def _canning_complete(self, unit_id: str, t: float) -> None:
        can_id = f"CAN-{len(self.cans) + 1:03d}"
        self.cans.append(can_id)
        self.can_parent[can_id] = unit_id
        # ts_desync (mirrors physical _step_canning): the canning feed's
        # clock lags the cut station, so THIS can's records are backdated
        # before its source fruit passed cut. Every per-step gate is
        # single-entity, so all pass and the counts still reconcile; only
        # the watchdog's cross-entity timing check can see this.
        at = t
        if (self.scenario == "ts_desync"
                and unit_id == scenarios.TS_DESYNC_UNIT
                and unit_id in self.cut_ts):
            at = self.cut_ts[unit_id] - scenarios.TS_DESYNC_OFFSET_MIN
        self._emit("entity_created", {
            "entity_id": can_id, "kind": "can", "order_id": self.order_id,
            "parent_id": unit_id, "created_at": self._stamp(at),
            "step": "canning",
        }, at)
        scores = scenarios.can_scores(self.rng, can_id, self.scenario)
        result = quality.evaluate_can(scores)
        self._emit("inspection_recorded", {
            "inspection_id": f"INQ-LBL-{can_id}", "entity_id": can_id,
            "step": "canning", "model": "cv_label", "scores": scores,
            "score_total": result["score_total"], "gate": result["gate"],
            "decision": result["decision"], "reasons": result["reasons"],
            "actions": result["actions"], "inspected_at": self._stamp(at),
        }, at)
        if result["gate"] == "pass":
            self._emit("entity_step_passed",
                       {"entity_id": can_id, "step": "canning"}, at)
            self._finish_can(can_id, t)
        elif result["gate"] == "conditional":
            esc = self._escalate(can_id, "canning", "medium",
                                 f"conditional band ({result['score_total']})",
                                 t)
            self._resolve_escalation(esc, "released", t + 1.0)
            self._emit("entity_step_passed",
                       {"entity_id": can_id, "step": "canning"}, t + 1.0)
            self._finish_can(can_id, t + 1.0)
        else:
            spare_id, t2, reinstated = self._gate_failure(
                entity_id=can_id, kind="can", stage="can", step="canning",
                parent_id=unit_id, reasons=result["reasons"],
                disposition="garbage", failed_inspection=f"INQ-LBL-{can_id}",
                t=t)
            if not reinstated:
                self.can_parent[spare_id] = unit_id
                self.cans[self.cans.index(can_id)] = spare_id
                self._admit_spare(spare_id, "canning", "can", t2)
            self._finish_can(spare_id if not reinstated else can_id, t2)

    def _finish_can(self, can_id: str, t: float) -> None:
        # Canning count boundary once the last can exists (physical: count
        # after the step); then the can waits to fill the next box.
        if len(self.cans) == self.order.qty_cans:
            self._count_check("canning", self.order.qty_cans, len(self.cans), t)
        self.can_buffer.append(can_id)
        if len(self.can_buffer) == CANS_PER_BOX:
            cans = self.can_buffer[:]
            self.can_buffer.clear()
            self._feed(self.stations["packing"], cans, t)

    # --- the line: packing --------------------------------------------------------
    def _packing_complete(self, cans: list[str], t: float) -> None:
        self.n["box"] += 1
        box_id = f"BOXOUT-{self.n['box']}"
        self._emit("entity_created", {
            "entity_id": box_id, "kind": "box_out",
            "order_id": self.order_id, "created_at": self._stamp(t),
            "step": "packing",
        }, t)
        for can_id in cans:
            self._emit("entity_packed",
                       {"box_out_id": box_id, "can_id": can_id}, t)
        self.box_cans[box_id] = list(cans)
        # The draw stays unconditional so rng consumption — and every
        # downstream number — is scenario-independent (physical's rule);
        # the weight_outlier injection overrides the drawn value after.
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
            "actions": result["actions"], "inspected_at": self._stamp(t),
        }, t)
        if result["gate"] == "pass":
            self._emit("entity_step_passed",
                       {"entity_id": box_id, "step": "packing"}, t)
            self.boxes.append(box_id)
            self._after_box_packed(box_id, t)
            return
        disposition = ("rework"
                       if result["reasons"] == ["weight_out_of_window"]
                       else "garbage")
        spare_id, t2, reinstated = self._gate_failure(
            entity_id=box_id, kind="box_out", stage="box", step="packing",
            parent_id=None, reasons=result["reasons"],
            disposition=disposition, failed_inspection=f"INQ-BOX-{box_id}",
            t=t)
        if reinstated:
            self.boxes.append(box_id)
            self._after_box_packed(box_id, t2)
            return
        # The spare box takes over this box's cans; the log keeps both
        # packing events (physical lane's lineage rule: the projection
        # keeps the last write).
        for can_id in cans:
            self._emit("entity_packed",
                       {"box_out_id": spare_id, "can_id": can_id}, t2)
        self._admit_spare(spare_id, "packing", "box_out", t2)
        self.boxes.append(spare_id)
        self.box_cans[spare_id] = list(cans)
        self._after_box_packed(spare_id, t2)

    def _after_box_packed(self, box_id: str, t: float) -> None:
        # Packing count boundary once the last box exists; then on to loading.
        if len(self.boxes) == self.order.qty_boxes_out:
            self._count_check("packing", self.order.qty_boxes_out,
                              len(self.boxes), t)
        self._feed(self.stations["loading"], box_id, t)

    # --- the line: loading ----------------------------------------------------------
    def _loading_complete(self, box_id: str, t: float) -> None:
        weight_g = scenarios.box_weight_g(self.rng, box_id,
                                          BOX_WEIGHT_TARGET_G)
        # weight_outlier's second act: a box can pass packing and fail the
        # loading re-check (physical's LOADING_OUTLIER_BOX) — exercising
        # the recovery path, which was dead code until that injection.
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
            "actions": result["actions"], "inspected_at": self._stamp(t),
        }, t)
        if result["gate"] == "pass":
            self._emit("entity_step_passed",
                       {"entity_id": box_id, "step": "loading"}, t)
        else:
            spare_id, t2, reinstated = self._gate_failure(
                entity_id=box_id, kind="box_out", stage="box", step="loading",
                parent_id=None, reasons=result["reasons"],
                disposition="rework", failed_inspection=f"INQ-FINAL-{box_id}",
                t=t)
            if not reinstated:
                # Lineage: the spare inherits this box's cans, so re-emit
                # entity_packed for them (last write wins in the projection).
                for can_id in self.box_cans.get(box_id, []):
                    self._emit("entity_packed",
                               {"box_out_id": spare_id, "can_id": can_id}, t2)
                self._admit_spare(spare_id, "loading", "box_out", t2)
                self.boxes[self.boxes.index(box_id)] = spare_id
                self.box_cans[spare_id] = self.box_cans.get(box_id, [])
                t = t2
        self.boxes_loaded += 1
        if self.boxes_loaded == self.order.qty_boxes_out:
            self._count_check("loading", self.order.qty_boxes_out,
                              len(self.boxes), t)
            self._schedule_ship(t)

    # --- the dock: appointment, payments, close (contract's tail) ------------------
    def _schedule_ship(self, loaded_at: float) -> None:
        # The dock is an appointment, not a rate: boxes that are ready wait
        # for the truck; a line that runs late ships late (that is the
        # what-if's answer, and the deviation report's signal).
        self._schedule(max(DOCK_APPOINTMENT_MIN, loaded_at), self._ship)

    def _ship(self, t: float) -> None:
        self.ship_time = t
        o = self.order
        due_at = self._stamp(PAY_DUE_MIN)   # the contract's fixed due anchor
        self._emit("order_shipped", {
            "order_id": self.order_id, "box_out_ids": list(self.boxes),
            "shipped_at": self._stamp(t),
        }, t)
        self._emit("payment_settled", {
            "payment_id": "PAY-FARM-0001", "direction": "pay_farm",
            "ref_id": "INV-F-0001", "amount_cents": o.farm_cents,
            "due_at": due_at,
            "settled_at": self._stamp(t + SHIP_TO_PAY_MIN), "matched": 1,
        }, t + SHIP_TO_PAY_MIN)
        self._emit("payment_settled", {
            "payment_id": "PAY-CUST-0001", "direction": "receive_customer",
            "ref_id": "INV-S-0001", "amount_cents": o.sales_cents,
            "due_at": due_at,
            "settled_at": self._stamp(t + SHIP_TO_PAY_MIN + 1), "matched": 1,
        }, t + SHIP_TO_PAY_MIN + 1)
        self._emit("count_checked", {
            "step": "shipped", "order_id": self.order_id,
            "expected": o.qty_boxes_out, "counted": len(self.boxes),
            "checked_at": self._stamp(t + SHIP_TO_SHIPPED_COUNT_MIN),
        }, t + SHIP_TO_SHIPPED_COUNT_MIN)
        self._emit("cycle_closed", {"order_id": self.order_id},
                    t + SHIP_TO_CLOSE_MIN)

    # --- the run -------------------------------------------------------------------
    def run(self) -> list[dict]:
        """Pure function of (seed, scenario, faults, order): the sim log."""
        self._schedule_office()
        while self._q:
            t, _, callback = heapq.heappop(self._q)
            callback(t)
        return self._events

    def summary(self) -> dict:
        """Run summary — computed from the emitted events, no SQL, no DB.

        Station stats are impact numbers for the what-if report (units,
        peak queue, first/last completion), never verdicts.
        """
        by_type: dict[str, int] = {}
        kinds: dict[str, int] = {}
        for rec in self._events:
            by_type[rec["type"]] = by_type.get(rec["type"], 0) + 1
            if rec["type"] == "entity_created":
                k = rec["payload"]["kind"]
                kinds[k] = kinds.get(k, 0) + 1
        close = next((r for r in reversed(self._events)
                      if r["type"] == "cycle_closed"), None)
        return {
            "order_id": self.order_id,
            "scenario": self.scenario,
            "seed": self.seed,
            "faults": [f.__dict__ for f in self.faults],
            "order": {"qty_boxes_out": self.order.qty_boxes_out,
                      "qty_cans": self.order.qty_cans,
                      "qty_pineapples": self.order.qty_pineapples,
                      "qty_boxes_in": self.order.qty_boxes_in},
            "events_logged": len(self._events),
            "by_type": dict(sorted(by_type.items())),
            "lineage": dict(sorted(kinds.items())),
            "cycle_closed_at": close["at"] if close else None,
            "stations": {
                name: {"units_processed": s.units_processed,
                       "max_queue": s.max_queue,
                       "first_complete": s.first_complete,
                       "last_complete": s.last_complete}
                for name, s in self.stations.items()
            },
            "exceptions": {
                "escalations_opened": self.n["esc"],
                "disposals": self.n["dsp"],
                "findings": self.n["fnd"],
                "spares_drawn": self.n["mov"] - self.n["po"] - self.n["ret"],
                "pool": dict(self.pool),
            },
        }


def write_sim_log(events: list[dict], path: str | Path) -> Path:
    """Write the sim lane's log — fully regenerated, never appended.

    The sim log is a pure function of (seed, scenario, faults, order):
    a re-run rewrites it byte-for-byte rather than accumulating runs in
    one file. The physical lane's append-only discipline belongs to the
    physical log, which this never touches.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for record in events:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m5-sim",
        description="Run the discrete-event simulation lane (clean baseline) "
                    "and write sim-run/events.jsonl. The physical log is "
                    "never opened. What-if scenarios live in sim/whatif.py.")
    parser.add_argument("--seed", type=int, default=42,
                        help="rng seed (default 42; same seed => same bytes)")
    parser.add_argument("--scenario", default="clean",
                        help="score-generator scenario (clean by default)")
    parser.add_argument("--run-dir", default="sim-run",
                        help="sim lane's run dir (default: sim-run)")
    parser.add_argument("--out", default=None,
                        help="events.jsonl path (default: <run-dir>/events.jsonl)")
    args = parser.parse_args(argv)

    engine = SimEngine(seed=args.seed, scenario=args.scenario)
    events = engine.run()
    out = Path(args.out) if args.out else Path(args.run_dir) / "events.jsonl"
    write_sim_log(events, out)
    summary = engine.summary()
    summary["log"] = str(out)
    print(json.dumps(summary, indent=2, sort_keys=True))


__all__ = ["SimEngine", "OrderSpec", "Fault", "write_sim_log", "main"]