"""Quality scales, gate bands and exception decisions (M2).

Pure decision logic — no store access, no event emission — so every gate can
be unit-tested in isolation. The cycle flow (when to draw a spare, when to
adjudicate, what to escalate) lives in process.py; this module decides WHAT a
gate concludes and builds the escalation/disposal payloads for it.

Scoring model (MISSION M2): every inspection is a set of DEDUCTIONS from a
perfect 10. Each dimension has a maximum deduction; score = 10 - sum. Gate
bands: >=7.0 pass, 5.0-6.9 conditional (agent reviews, human may release),
<5.0 hard fail (reject + escalate). A few dimensions carry hard overrides — a
moderate+ discolouration or a mislabelled can is rejected regardless of the
total, because those defects are unacceptable on their own.
"""
from __future__ import annotations

# --- gate bands -----------------------------------------------------------
GATE_PASS_MIN = 7.0          # >= 7.0 -> pass
GATE_CONDITIONAL_MIN = 5.0   # 5.0 - 6.9 -> conditional; < 5.0 -> fail

# --- deduction ranges (each value = deduction points, 0 = perfect) --------
# Incoming pineapple: size uniformity, colour/maturity, damage, defects and
# surface discolouration, each 0-2 (MISSION M2).
PINEAPPLE_DEDUCTIONS = {"size": 2, "colour": 2, "damage": 2, "defects": 2,
                        "discolouration": 2}
# Can/label: seal 0-3, label 0-2, dents 0-2, fill 0-1, contents 0-2.
CAN_DEDUCTIONS = {"seal": 3, "label": 2, "dents": 2, "fill": 1, "contents": 2}

# Discolouration sub-scale 0-3 -> action ladder (MISSION M2):
#   0 none / 1 slight browning (trim + re-inspect) /
#   2 moderate (reject unit) / 3 severe (reject + quarantine + telemetry corr.)
DISCOLOURATION_LADDER = {
    0: (),
    1: ("trim_reinspect",),
    2: ("reject_unit",),
    3: ("reject_unit", "quarantine_lot", "telemetry_correlation"),
}

# Packed-box gate is boolean, not banded: weight window AND label match AND
# exterior defects <= 1.
BOX_WEIGHT_TOLERANCE_PCT = 3.0
BOX_MAX_EXTERIOR_DEFECTS = 1

# Invoice OCR confidence gate: every field >= 0.85 to auto-verify.
OCR_CONFIDENCE_MIN = 0.85

# Cold-chain telemetry window for the cold store (deg C). Out-of-range reads
# raise a cold-chain excursion escalation.
COLD_CHAIN_MIN_C = 2.0
COLD_CHAIN_MAX_C = 6.0


def gate_band(score: float) -> str:
    """Map a 0-10 score onto a gate band."""
    if score >= GATE_PASS_MIN:
        return "pass"
    if score >= GATE_CONDITIONAL_MIN:
        return "conditional"
    return "fail"


def _decision_for_band(band: str) -> str:
    # pass/fail are automatic (proceed / reject+escalate); conditional waits
    # for a human — the agent reviews and a human may release it.
    return "human" if band == "conditional" else "auto"


def _deduction_score(scores: dict, ranges: dict) -> float:
    total = 0
    for dim, max_deduction in ranges.items():
        value = int(scores.get(dim, 0))
        total += max(0, min(max_deduction, value))
    return float(10 - total)


def evaluate_pineapple(scores: dict) -> dict:
    """Incoming-pineapple CV gate: banded score + discolouration overrides."""
    score = _deduction_score(scores, PINEAPPLE_DEDUCTIONS)
    band = gate_band(score)
    reasons: list[str] = []
    actions: list[str] = []

    disco = int(scores.get("discolouration", 0))
    for action in DISCOLOURATION_LADDER.get(disco, ()):
        if action not in actions:
            actions.append(action)
    if disco == 1:
        reasons.append("slight_browning")
    if disco >= 2:
        # Moderate+ discolouration rejects the unit regardless of the total.
        band = "fail"
        reasons.append("discolouration_moderate" if disco == 2
                       else "discolouration_severe")
    if band == "fail" and not reasons:
        reasons.append("score_below_threshold")

    return {"score_total": score, "gate": band,
            "decision": _decision_for_band(band),
            "reasons": reasons, "actions": actions}


def evaluate_cut(scores: dict, reason_codes: list[str] | None = None) -> dict:
    """Cut CV gate: binary 1/0 plus granular reason codes."""
    ok = int(scores.get("cut_ok", 1))
    if ok == 1:
        return {"score_total": 1.0, "gate": "pass", "decision": "auto",
                "reasons": [], "actions": []}
    reasons = list(reason_codes or ["cut_reject"])
    actions: list[str] = []
    if "interior_discolouration" in reasons:
        actions.append("quarantine_lot")
    return {"score_total": 0.0, "gate": "fail", "decision": "auto",
            "reasons": reasons, "actions": actions}


def evaluate_can(scores: dict) -> dict:
    """Can/label CV gate: banded score; a mislabelled can is rejected outright."""
    score = _deduction_score(scores, CAN_DEDUCTIONS)
    band = gate_band(score)
    reasons: list[str] = []
    if int(scores.get("label", 0)) >= 2:
        band = "fail"
        reasons.append("mislabelled")
    if band == "fail" and not reasons:
        reasons.append("score_below_threshold")
    return {"score_total": score, "gate": band,
            "decision": _decision_for_band(band),
            "reasons": reasons, "actions": []}


def evaluate_box(weight_g: float, target_g: float, label_match: int,
                 exterior_defects: int) -> dict:
    """Packed-box gate: weight window AND label match AND defects <= 1."""
    reasons: list[str] = []
    window_ok = (abs(weight_g - target_g)
                 <= target_g * BOX_WEIGHT_TOLERANCE_PCT / 100.0)
    if not window_ok:
        reasons.append("weight_out_of_window")
    if int(label_match) != 1:
        reasons.append("label_mismatch")
    if int(exterior_defects) > BOX_MAX_EXTERIOR_DEFECTS:
        reasons.append("exterior_defects")
    band = "pass" if not reasons else "fail"
    return {"score_total": 1.0 if band == "pass" else 0.0, "gate": band,
            "decision": "auto", "reasons": reasons, "actions": []}


def evaluate_ocr(field_confidences: dict) -> dict:
    """Invoice OCR gate: every field >= 0.85 to auto-verify, else exception."""
    if not field_confidences:
        return {"score_total": 0.0, "gate": "fail", "decision": "auto",
                "reasons": ["ocr_no_fields"], "actions": []}
    min_conf = min(field_confidences.values())
    if min_conf >= OCR_CONFIDENCE_MIN:
        return {"score_total": round(min_conf, 3), "gate": "pass",
                "decision": "auto", "reasons": [], "actions": []}
    return {"score_total": round(min_conf, 3), "gate": "conditional",
            "decision": "human", "reasons": ["ocr_low_confidence"],
            "actions": []}


def cold_chain_excursion(value_c: float) -> bool:
    """True when a cold-store reading falls outside the safe window."""
    return not (COLD_CHAIN_MIN_C <= value_c <= COLD_CHAIN_MAX_C)


def adjudication_route(is_false_detection: bool) -> str:
    """Human gate on a removed item: garbage, or back to emergency storage."""
    return "emergency_return" if is_false_detection else "garbage"


def pool_identity(seeded_qty: int, movements: list[dict]) -> int:
    """Expected pool quantity from the movement ledger.

    Draws remove spares (-qty); returns and reorder_ins add them (+qty,
    default 1). Garbage adjudication is a disposal of a caught LINE item,
    never a pool movement, so it deliberately does not appear here.
    """
    qty = seeded_qty
    for movement in movements:
        amount = int(movement.get("qty", 1))
        kind = movement["kind"]
        if kind == "draw":
            qty -= amount
        elif kind in ("return", "reorder_in"):
            qty += amount
    return qty


# --- exception payloads (built here, emitted by process.py) ---------------

def escalation_payload(escalation_id: str, entity_id: str | None, step: str,
                       severity: str, at: str) -> dict:
    return {"escalation_id": escalation_id, "entity_id": entity_id,
            "step": step, "severity": severity, "opened_at": at}


def escalation_resolution_payload(escalation_id: str, resolution: str,
                                  resolved_by: str, at: str) -> dict:
    return {"escalation_id": escalation_id, "resolution": resolution,
            "resolved_by": resolved_by, "resolved_at": at}


def disposal_payload(disposal_id: str, entity_id: str, reason: str,
                     disposition: str, at: str) -> dict:
    return {"disposal_id": disposal_id, "entity_id": entity_id,
            "reason": reason, "disposition": disposition, "recorded_at": at}
