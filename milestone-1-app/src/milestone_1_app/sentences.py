"""Prepared sentences for the watchdog + first-inspection-action routing (M3).

Pattern source: netops_iot_alarmserver_agent (rules -> incidents -> dispatcher
sentences) and erp_p2p_reconciliation_agent (evidence.py: every anomaly carries
its evidence refs before anything is routed).

A violation dict from watchdog.py looks like::

    {"kind": "timing_desync", "subject": "CAN-003", "severity": "high",
     "fields": {...}, "evidence": {"event_ids": [...], "inspection_ids": [...]}}

``compose(violation)`` turns it into (sentence, first_action):

- **sentence** — the human-readable statement the agent receives verbatim.
  Deterministic: same violation -> same sentence, always.
- **first_action** — the tool call a competent investigator would make first.
  This routing table is the demo-grade stand-in for a fine-tuned router
  (MISSION: "sentence template -> first-inspection-action routing table").
  The seam is deliberately data, not code: a fine-tuned agent would replace
  the table, not the pipeline.

Every sentence embeds its evidence refs (event/inspection ids), so a finding
mirrored to the sidecar is traceable to the log without any further query.
"""
from __future__ import annotations

# kind -> (severity default, sentence template, first-action template).
# Templates are format strings over the violation's `fields` dict; the
# evidence refs are appended to every sentence by ``compose``.
TEMPLATES: dict[str, tuple[str, str, str]] = {
    "count_gap": (
        "high",
        ("Count mismatch at {step} for {order_id}: expected {expected}, "
         "counted {counted} (delta {delta}). The boundary did not reconcile."),
        ("sql_readonly",
         "SELECT * FROM counts WHERE step = '{step}' AND order_id = '{order_id}'; "
         "then entities + emergency_movements for {order_id}."),
    ),
    "lineage_orphan": (
        "high",
        ("Entity {entity_id} ({kind}) cites parent {parent_id}, which does not "
         "exist in the lineage tree — the chain of custody is broken."),
        ("get_lineage", "get_lineage(entity_id='{entity_id}') — walk the tree "
         "and check {parent_id} against the entities table."),
    ),
    "lineage_box_incomplete": (
        "high",
        ("Box {box_id} left for loading with {packed} of {required} cans packed "
         "— the box was not complete at ship time."),
        ("get_lineage",
         "get_lineage(entity_id='{box_id}') — list the packed cans and compare "
         "against the 6-can rule."),
    ),
    "timing_desync": (
        "high",
        ("Can {can_id} was canned at {can_at} — {offset_min} min BEFORE its "
         "source fruit {parent_id} passed cut at {cut_at}. The canning feed's "
         "clock lags the cut station; the record is impossible as written."),
        ("get_inspection",
         "get_inspection(entity_id='{can_id}') and "
         "get_inspection(entity_id='{parent_id}', step='cut') — compare the "
         "timestamps against the entity_created parent link."),
    ),
    "timing_step_order": (
        "high",
        ("Entity {entity_id} has steps out of order: {later_step} recorded at "
         "{later_at} before {earlier_step} at {earlier_at}. Material cannot "
         "pass a later step before an earlier one."),
        ("get_lineage",
         "get_lineage(entity_id='{entity_id}') — pull the full inspection "
         "history and check the step sequence against the process order."),
    ),
    "telemetry_quality_drift": (
        "medium",
        ("Cold store warmed from {first_c} C to {last_c} C (+{rise_c} C) during "
         "the wait — inside the 2.0-6.0 window, so no per-step gate fired — "
         "and {drift_count} quality units show discolouration drift "
         "(sub-scale >= 1). The warming and the drift are correlated."),
        ("get_telemetry",
         "get_telemetry(zone='cold_store') — then get_inspection on the "
         "drifting units listed in the evidence to confirm the browning."),
    ),
}

# Fallback for a violation kind nobody has templated yet: the sentence still
# ships with its evidence refs, the first action is the generic SQL look.
_FALLBACK = (
    "medium",
    "Cross-step anomaly {kind} on {subject}: {detail}",
    ("sql_readonly",
     "SELECT * FROM entities WHERE entity_id = '{subject}'; then walk its "
     "inspections and events."),
)


def compose(violation: dict) -> tuple[str, tuple[str, str]]:
    """Return (sentence, (tool, query)) for one watchdog violation.

    The sentence always ends with its evidence refs — a finding without them
    is not reportable (MISSION: "all results carry evidence refs").
    """
    kind = violation["kind"]
    severity, sentence_t, (tool, action_t) = TEMPLATES.get(kind, _FALLBACK)
    fields = dict(violation.get("fields", {}))
    fields.setdefault("subject", violation.get("subject", "?"))
    fields.setdefault("kind", kind)
    if "detail" not in fields:
        fields["detail"] = f"see evidence {violation.get('evidence', {})}"
    sentence = sentence_t.format(**fields)
    refs = violation.get("evidence", {})
    ev_ids = refs.get("event_ids") or refs.get("inspection_ids") or []
    if ev_ids:
        sentence += f" [evidence: {', '.join(ev_ids)}]"
    action = action_t.format(**fields)
    return sentence, (tool, action)


def severity_of(violation: dict) -> str:
    """Severity for a violation: the check's own, else the template default."""
    kind = violation["kind"]
    return violation.get("severity") or TEMPLATES.get(kind, _FALLBACK)[0]