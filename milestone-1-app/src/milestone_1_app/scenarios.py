"""Seeded CV/OCR simulation + scenario factory (M2).

All randomness flows through ``random.Random(seed)``: the same scenario +
seed always produces the same scores and the same cycle, so gate evidence is
reproducible and tests can assert the closed loop: inject -> gate trips ->
exception recorded -> certified spare keeps the line running -> human
adjudicates the removed item.

Scenario sets
-------------
Mike's five injections (MISSION M2):

``clean``                no anomalies; every gate passes, zero findings.
``discolouration_lot``   box_in 2's lot discolours (moderate, sub-scale 2):
                         every unit hard-fails quality; spares replace them.
``mislabel``             3 cans mislabelled: hard-fail canning gate.
``weight_outlier``       BOXOUT-2 lands ~9% over the packed-box weight
                         window at packing; BOXOUT-3 passes packing but
                         fails the loading re-check — both gate-recovery
                         paths exercised (REVIEW.md).
``count_shortfall``      1 pineapple never arrives: the quality count gap
                         trips the shortfall loop -> substitute from the pool.
``cold_chain_excursion`` one cold-store reading at 8.5 C (outside 2.0-6.0).

Test seams — not part of Mike's five; they exist to exercise gate routes the
injections don't reach end-to-end (MISSION M2: "conditional band routes to
human"):

``conditional_release``  1 unit lands in the conditional band -> human release.
``ocr_low_confidence``   1 OCR field below 0.85 -> exception queue -> release.
``false_positive``       1 detection adjudicated false -> spare returned to
                         the pool, original reinstated, finding flagged
                         ``false_positive`` (detector tuning signal).

M3 cross-step injections (visible only to the watchdog, never to a per-step
gate — MISSION: "at least one injection passes every per-step gate and is
caught only cross-step"):

``ts_desync``            the canning feed's clock lags the cut station: one
                         can's records are backdated before its source fruit
                         passed cut. Every gate, count and lineage check
                         passes; only cross-entity timing sees it.
``cold_drift``           cold store warms during the wait (stays inside the
                         2.0-6.0 window, so the per-step excursion gate stays
                         silent) and six units show slight browning
                         (discolouration 1 -> trim_reinspect, score 9.0 ->
                         pass). Only the telemetry<->quality correlation
                         check connects the two.
"""
from __future__ import annotations

import random

INJECTIONS = (
    "discolouration_lot",
    "mislabel",
    "weight_outlier",
    "count_shortfall",
    "cold_chain_excursion",
)

TEST_SEAMS = (
    "conditional_release",
    "ocr_low_confidence",
    "false_positive",
)

# M3 cross-step injections: every per-step gate passes; the watchdog's
# cross-entity / cross-table checks are the only detectors (see tests).
CROSS_STEP_INJECTIONS = (
    "ts_desync",
    "cold_drift",
)

ALL_SCENARIOS = ("clean",) + INJECTIONS + TEST_SEAMS + CROSS_STEP_INJECTIONS

# --- deterministic injection targets (picked so tests can assert them) ----
# The whole of box_in 2 (PIN-013..PIN-024) discolours: moderate browning
# (sub-scale 2) hard-fails every unit regardless of the total score.
DISCOLOURATION_LOT = frozenset(f"PIN-{i:03d}" for i in range(13, 25))
MISLABEL_CANS = frozenset({"CAN-002", "CAN-009", "CAN-017"})
WEIGHT_OUTLIER_BOX = "BOXOUT-2"
WEIGHT_OUTLIER_G = 2950.0          # vs 2700 target: +9.3%, window is +-3%
LOADING_OUTLIER_BOX = "BOXOUT-3"   # weight_outlier's second act: passes
                                   # packing, fails the loading re-check —
                                   # exercises the loading gate's recovery
                                   # path, dead code until this injection
                                   # existed (REVIEW.md).
SHORTFALL_UNIT_PARENT = "BOXIN-01"  # the lot the missing pineapple came from
COLD_CHAIN_EXCURSION_C = 8.5
CONDITIONAL_RELEASE_UNIT = "PIN-007"
FALSE_POSITIVE_UNIT = "PIN-005"
OCR_LOW_CONFIDENCE_FIELD = "invoice_no"
OCR_LOW_CONFIDENCE_VALUE = 0.72

# ts_desync: the can from PIN-003 is backdated TS_DESYNC_OFFSET_MIN minutes
# before PIN-003's cut inspection — the can appears to have been canned
# before the fruit it came from was cut.
TS_DESYNC_UNIT = "PIN-003"
TS_DESYNC_OFFSET_MIN = 4

# cold_drift: the store warms 3.8 -> 5.7 C during the wait (inside the
# 2.0-6.0 window: the per-step excursion gate stays silent) and these six
# units carry slight browning (discolouration 1 -> trim_reinspect, score
# exactly 9.0 -> pass band). Deterministic scores, no rng consumed.
COLD_DRIFT_UNITS = frozenset(f"PIN-{i:03d}" for i in range(4, 10))
COLD_DRIFT_READINGS = ((80, 3.8), (100, 4.9), (120, 5.7))

# --- score dimensions (deductions from a perfect 10; see quality.py) ------
PINEAPPLE_DIMS = ("size", "colour", "damage", "defects")
CAN_DIMS = ("seal", "dents", "fill", "contents")
OCR_FIELDS = ("vendor", "invoice_no", "date", "total_cents", "qty_boxes")

# Cold-store readings while the fruit waits (minutes after shift start).
COLD_CHAIN_READINGS = ((80, 3.8), (100, 4.1), (120, 3.9))


def _clean_profile(rng: random.Random, dims: tuple[str, ...],
                   cap: int) -> dict[str, int]:
    """A passing baseline: occasional 1-point deductions, never over `cap`.

    The cap is what makes a clean run clean for ANY seed: score = 10 - sum
    stays >= 7.0, inside the pass band, whatever the rng draws.
    """
    scores = {dim: 0 for dim in dims}
    budget = cap
    for dim in dims:
        if budget and rng.random() < 0.35:
            scores[dim] = 1
            budget -= 1
    return scores


def pineapple_scores(rng: random.Random, unit_id: str,
                     scenario: str) -> dict[str, int]:
    """Seeded incoming-pineapple CV deductions for one unit."""
    if scenario == "discolouration_lot" and unit_id in DISCOLOURATION_LOT:
        # Moderate discolouration: hard-fails the gate on its own (scale 2).
        return {"size": 0, "colour": 0, "damage": 0, "defects": 0,
                "discolouration": 2}
    if scenario == "false_positive" and unit_id == FALSE_POSITIVE_UNIT:
        # Same detection as a discoloured lot — but a human later rules it a
        # false detection (the tuning-signal branch).
        return {"size": 0, "colour": 0, "damage": 0, "defects": 0,
                "discolouration": 2}
    if scenario == "conditional_release" and unit_id == CONDITIONAL_RELEASE_UNIT:
        # Four 1-point deductions -> 6.0: conditional band, human releases.
        return {"size": 1, "colour": 1, "damage": 1, "defects": 1,
                "discolouration": 0}
    if scenario == "cold_drift" and unit_id in COLD_DRIFT_UNITS:
        # Slight browning from the warming store: discolouration 1 ->
        # trim_reinspect action, score exactly 9.0 -> pass band. Every
        # per-step gate passes; only the watchdog's telemetry<->quality
        # correlation connects the drift to the warming (M3).
        return {"size": 0, "colour": 0, "damage": 0, "defects": 0,
                "discolouration": 1}
    scores = _clean_profile(rng, PINEAPPLE_DIMS, cap=3)
    scores["discolouration"] = 0  # a clean lot carries no surface anomaly
    return scores


def can_scores(rng: random.Random, can_id: str, scenario: str) -> dict[str, int]:
    """Seeded can/label CV deductions for one can."""
    if scenario == "mislabel" and can_id in MISLABEL_CANS:
        # Label deduction at maximum: mislabelled -> hard fail regardless of
        # the total (quality.evaluate_can override).
        return {"seal": 0, "label": 2, "dents": 0, "fill": 0, "contents": 0}
    scores = _clean_profile(rng, CAN_DIMS, cap=2)
    scores["label"] = 0  # clean run: every label matches
    return scores


def box_weight_g(rng: random.Random, box_id: str, target_g: float) -> float:
    """Seeded packed-box weight: inside the window unless injected out."""
    # rng jitter stays within +-40 g (~1.5%), comfortably inside the +-3%
    # window; the weight_outlier injection is applied by the caller.
    return target_g + rng.randint(-40, 40)


def ocr_confidences(rng: random.Random, scenario: str) -> dict[str, float]:
    """Seeded per-field OCR confidences for the farm invoice."""
    conf = {field: round(rng.uniform(0.88, 0.99), 3) for field in OCR_FIELDS}
    if scenario == "ocr_low_confidence":
        conf[OCR_LOW_CONFIDENCE_FIELD] = OCR_LOW_CONFIDENCE_VALUE
    return conf


def telemetry_readings(scenario: str) -> tuple[tuple[int, float], ...]:
    """Cold-store temperature readings (minutes, deg C) for the scenario."""
    if scenario == "cold_chain_excursion":
        return ((80, 3.8), (100, COLD_CHAIN_EXCURSION_C), (120, 3.9))
    if scenario == "cold_drift":
        # Warms during the wait but stays inside the 2.0-6.0 window: the
        # per-step excursion gate stays silent, the watchdog's correlation
        # check picks up the trend + the quality drift (M3).
        return COLD_DRIFT_READINGS
    return COLD_CHAIN_READINGS