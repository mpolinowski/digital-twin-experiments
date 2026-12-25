"""12-step happy-path emitter for one customer order.

Deterministic by design: fixed base time, fixed ids, no randomness in M1.
Seeded CV scores and quality gates arrive in M2 — M1 proves the spine: every
step emits, every count reconciles (delta = 0), every entity stays traceable
to the order, and the cycle closes with matched payments.

The arithmetic is the draft's, verbatim:
    24 cans = 4 boxes x 6 cans  <-  24 pineapples  <-  2 farm boxes x 12.
"""
from __future__ import annotations

from datetime import datetime, timedelta

BASE_TIME = datetime(2026, 12, 25, 6, 0, 0)  # shift start, deterministic

QTY_BOXES_IN = 2
PINEAPPLES_PER_BOX_IN = 12
QTY_PINEAPPLES = QTY_BOXES_IN * PINEAPPLES_PER_BOX_IN   # 24
CANS_PER_BOX = 6
QTY_BOXES_OUT = 4
QTY_CANS = QTY_BOXES_OUT * CANS_PER_BOX                 # 24

# Count boundaries: (step name, expected, counted) — all reconcile in M1.
_COUNT_STEPS = [
    ("receiving", QTY_PINEAPPLES),
    ("quality", QTY_PINEAPPLES),
    ("cut", QTY_PINEAPPLES),
    ("canning", QTY_CANS),
    ("packing", QTY_BOXES_OUT),
    ("loading", QTY_BOXES_OUT),
    ("shipped", QTY_BOXES_OUT),
]

# A fixed passing score for M1; M2 replaces this with seeded scales + gates.
_PASS_SCORE = 9.2


def _t(minutes: float) -> str:
    return (BASE_TIME + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def run_happy_cycle(store, *, order_id: str = "ORD-2026-0001",
                    po_id: str = "PO-2026-0001",
                    customer: str = "Demo Grocer Co.",
                    product: str = "cut-preserved pineapple",
                    farm: str = "Sunrise Grove Farm") -> dict:
    """Run all 12 steps for one order. Returns a reconciliation summary."""

    # --- Step 1: customer order placed ---
    store.emit("order_placed", {
        "order_id": order_id, "customer": customer, "product": product,
        "qty_cans": QTY_CANS, "qty_boxes": QTY_BOXES_OUT, "placed_at": _t(0),
    }, at=_t(0))

    # --- Step 2: billing — the sales invoice carries our order ID ---
    store.emit("invoice_issued", {
        "invoice_id": "INV-S-0001", "kind": "sales", "ref_id": order_id,
        "amount_cents": 8640, "issued_at": _t(5),
    }, at=_t(5))

    # --- Step 3: purchase order to the farm, attributable to the order ---
    store.emit("po_placed", {
        "po_id": po_id, "order_id": order_id, "farm": farm,
        "qty_boxes": QTY_BOXES_IN, "qty_pineapples": QTY_PINEAPPLES,
        "placed_at": _t(10),
    }, at=_t(10))

    # --- Step 4: farm bill (our ID, description, count, ETA, plate, driver) ---
    store.emit("invoice_issued", {
        "invoice_id": "INV-F-0001", "kind": "farm_bill", "ref_id": po_id,
        "amount_cents": 1440, "issued_at": _t(15),
    }, at=_t(15))

    # --- Step 5: arrival — cameras verify plate + driver face ---
    store.emit("delivery_arrived", {
        "delivery_id": "DLV-0001", "po_id": po_id, "truck_plate": "PL-88-42",
        "driver_name": "J. Alvarez", "driver_photo_ref": "photos/driver_jalvarez.jpg",
        "arrived_at": _t(60),
    }, at=_t(60))
    store.emit("delivery_verified",
               {"delivery_id": "DLV-0001", "verified_at": _t(63)}, at=_t(63))

    # --- Step 6: receiving — invoice OCR, three-way match, QR boxes, cold store ---
    store.emit("ocr_completed",
               {"invoice_id": "INV-F-0001", "ocr_source": "ocr/inv_f_0001.txt"},
               at=_t(66))
    store.emit("three_way_match",
               {"invoice_id": "INV-F-0001", "matched_at": _t(70)}, at=_t(70))

    box_in_ids = []
    for i in (1, 2):
        box_id = f"BOXIN-{i:02d}"
        box_in_ids.append(box_id)
        store.emit("entity_created", {
            "entity_id": box_id, "kind": "box_in", "order_id": order_id,
            "created_at": _t(72), "step": "receiving",
        }, at=_t(72))

    # Cold-chain telemetry while the fruit waits (the watchdog's cross-step signal).
    for minutes, value in ((80, 3.8), (100, 4.1), (120, 3.9)):
        store.emit("telemetry_read", {
            "ts": _t(minutes), "zone": "cold_store", "metric": "temp_c", "value": value,
        }, at=_t(minutes))

    # --- Step 7: unpack + quality CV (one inspection per pineapple) ---
    pineapple_ids = []
    for box_index, box_id in enumerate(box_in_ids):
        for j in range(PINEAPPLES_PER_BOX_IN):
            unit_id = f"PIN-{box_index * PINEAPPLES_PER_BOX_IN + j + 1:03d}"
            pineapple_ids.append(unit_id)
            store.emit("entity_created", {
                "entity_id": unit_id, "kind": "pineapple", "order_id": order_id,
                "parent_id": box_id, "created_at": _t(130), "step": "quality",
            }, at=_t(130))
            store.emit("inspection_recorded", {
                "inspection_id": f"INQ-{unit_id}", "entity_id": unit_id,
                "step": "quality", "model": "cv_quality",
                "scores": {"size": 2, "colour": 2, "damage": 2, "defects": 1,
                           "discolouration": 0},
                "score_total": _PASS_SCORE, "gate": "pass", "decision": "auto",
                "reasons": [], "inspected_at": _t(135),
            }, at=_t(135))
            store.emit("entity_step_passed",
                       {"entity_id": unit_id, "step": "quality"}, at=_t(136))

    # --- Step 8: cut CV (binary 1/0 + reason codes; happy path = all pass) ---
    for unit_id in pineapple_ids:
        store.emit("inspection_recorded", {
            "inspection_id": f"INQ-CUT-{unit_id}", "entity_id": unit_id,
            "step": "cut", "model": "cv_cut",
            "scores": {"cut_ok": 1}, "score_total": 1.0, "gate": "pass",
            "decision": "auto", "reasons": [], "inspected_at": _t(150),
        }, at=_t(150))
        store.emit("entity_step_passed",
                   {"entity_id": unit_id, "step": "cut"}, at=_t(151))

    # --- Step 9: canning + label CV (one can per pineapple) ---
    can_ids = []
    for idx, unit_id in enumerate(pineapple_ids):
        can_id = f"CAN-{idx + 1:03d}"
        can_ids.append(can_id)
        store.emit("entity_created", {
            "entity_id": can_id, "kind": "can", "order_id": order_id,
            "parent_id": unit_id, "created_at": _t(170), "step": "canning",
        }, at=_t(170))
        store.emit("inspection_recorded", {
            "inspection_id": f"INQ-LBL-{can_id}", "entity_id": can_id,
            "step": "canning", "model": "cv_label",
            "scores": {"seal": 3, "label": 2, "dents": 2, "fill": 1, "contents": 2},
            "score_total": _PASS_SCORE, "gate": "pass", "decision": "auto",
            "reasons": [], "inspected_at": _t(175),
        }, at=_t(175))
        store.emit("entity_step_passed",
                   {"entity_id": can_id, "step": "canning"}, at=_t(176))

    # --- Step 10: pack (6 cans/box, weight window, label + defect CV) ---
    box_out_ids = []
    for b in range(QTY_BOXES_OUT):
        box_out_id = f"BOXOUT-{b + 1}"
        box_out_ids.append(box_out_id)
        store.emit("entity_created", {
            "entity_id": box_out_id, "kind": "box_out", "order_id": order_id,
            "created_at": _t(190), "step": "packing",
        }, at=_t(190))
        for c in range(CANS_PER_BOX):
            can_id = can_ids[b * CANS_PER_BOX + c]
            store.emit("entity_packed",
                       {"box_out_id": box_out_id, "can_id": can_id}, at=_t(191))
        store.emit("inspection_recorded", {
            "inspection_id": f"INQ-WT-{box_out_id}", "entity_id": box_out_id,
            "step": "packing", "model": "weight",
            "scores": {"weight_g": 2700, "target_g": 2700, "tolerance_pct": 3},
            "score_total": 1.0, "gate": "pass", "decision": "auto",
            "reasons": [], "inspected_at": _t(195),
        }, at=_t(195))
        store.emit("inspection_recorded", {
            "inspection_id": f"INQ-BOX-{box_out_id}", "entity_id": box_out_id,
            "step": "packing", "model": "cv_box",
            "scores": {"label_match": 1, "exterior_defects": 0},
            "score_total": _PASS_SCORE, "gate": "pass", "decision": "auto",
            "reasons": [], "inspected_at": _t(196),
        }, at=_t(196))
        store.emit("entity_step_passed",
                   {"entity_id": box_out_id, "step": "packing"}, at=_t(197))

    # --- Step 11: load — final per-box inspection (truck plate/face verify
    #     rides with M2's verification/escalation paths; see verification log) ---
    for box_out_id in box_out_ids:
        store.emit("inspection_recorded", {
            "inspection_id": f"INQ-FINAL-{box_out_id}", "entity_id": box_out_id,
            "step": "loading", "model": "cv_box",
            "scores": {"id_match": 1, "weight_recheck": 1, "visual": 1},
            "score_total": _PASS_SCORE, "gate": "pass", "decision": "auto",
            "reasons": [], "inspected_at": _t(210),
        }, at=_t(210))
        store.emit("entity_step_passed",
                   {"entity_id": box_out_id, "step": "loading"}, at=_t(211))

    # --- Step 12: ship + payment + cycle-close reconciliation ---
    store.emit("order_shipped", {
        "order_id": order_id, "box_out_ids": box_out_ids, "shipped_at": _t(230),
    }, at=_t(230))
    store.emit("payment_settled", {
        "payment_id": "PAY-FARM-0001", "direction": "pay_farm",
        "ref_id": "INV-F-0001", "amount_cents": 1440, "due_at": _t(240),
        "settled_at": _t(238), "matched": 1,
    }, at=_t(238))
    store.emit("payment_settled", {
        "payment_id": "PAY-CUST-0001", "direction": "receive_customer",
        "ref_id": "INV-S-0001", "amount_cents": 8640, "due_at": _t(240),
        "settled_at": _t(239), "matched": 1,
    }, at=_t(239))

    # Per-step count reconciliation across every boundary.
    for step, expected in _COUNT_STEPS:
        store.emit("count_checked", {
            "step": step, "order_id": order_id, "expected": expected,
            "counted": expected, "checked_at": _t(245),
        }, at=_t(245))

    store.emit("cycle_closed", {"order_id": order_id}, at=_t(246))

    return _summarise(store, order_id)


def _summarise(store, order_id: str) -> dict:
    counts = [dict(r) for r in store.query(
        "SELECT step, expected, counted, delta FROM counts ORDER BY rowid")]
    kinds = {r["kind"]: r["n"] for r in store.query(
        "SELECT kind, COUNT(*) AS n FROM entities GROUP BY kind")}
    with store.events_path.open() as fh:
        events_logged = sum(1 for line in fh if line.strip())
    return {
        "order_id": order_id,
        "events_logged": events_logged,
        "counts": counts,
        "lineage": kinds,
        "order_status": store.query(
            "SELECT status FROM orders WHERE order_id = ?", (order_id,)
        )[0]["status"],
    }
