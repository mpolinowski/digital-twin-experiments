"""O5 — the grounded ask and the advisory-approval extension.

Mike-approved scope, two halves:

1. POST /v1/ask — the edge-owned grounded ask. decide() validates and
   authorizes it like every other route (pure, no sockets); the handler
   does the I/O (grounding from the twin, one model call, citation
   validation). These tests drive decide() directly, exactly like
   test_r1 drives the rest of the edge — the LLM itself is never called
   here (it is the live proof's job, lean and sequential).
2. The decision matrix extension — ``approve`` on a ``recommendation``
   target (the ADVISORY rule: approval lands in the audit lane, nothing
   executes). ack/resolve keep the O4 vocabulary untouched; a cross pair
   is a 400 that names the rule.

The grounding bundle, citation extraction, and citation validation are
PURE functions — asserted without a twin, a model, or a network.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
GATEWAY_PATH = (APP_DIR / "src" / "milestone_6_app" / "deploy" / "gateway"
                / "gateway.py")
POLICIES_PATH = (APP_DIR / "src" / "milestone_6_app" / "api"
                 / "policies.json")

_spec = importlib.util.spec_from_file_location("m6_gateway_o5", GATEWAY_PATH)
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")


@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(POLICIES_PATH)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def ask_body(question: str) -> str:
    return json.dumps({"question": question})


# ---------------------------------------------------------------------------
# decide() — the ask route: authn, method, authz, body, in that order
# ---------------------------------------------------------------------------
def test_ask_ops_post_is_allowed_with_the_stripped_question(policies, tokens):
    # GIVEN a valid ask from the ops subject:
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/ask", policies, tokens,
                       ask_body("  How did the shift go?  "))
    # THEN the edge allows it and hands the handler the STRIPPED question:
    assert d["status"] == 200
    assert d["payload"] == {"question": "How did the shift go?"}
    assert d["log"]["action"] == "read:ask"
    assert d["log"]["decision"] == "allow"


def test_ask_non_post_is_405_before_anything_else_probes(policies, tokens):
    for method in ("GET", "PUT", "PATCH", "DELETE"):
        d = gateway.decide(method, "Bearer tok-ops", "/v1/ask", policies,
                           tokens)
        assert d["status"] == 405, method
        assert "POST-only" in d["payload"]["detail"]


def test_ask_stranger_is_401_not_a_route_hint(policies, tokens):
    # Authn before method discipline — a stranger's ask is a 401 even
    # with a wrong method (the edge never hints at the route's shape).
    d = gateway.decide("GET", None, "/v1/ask", policies, tokens)
    assert d["status"] == 401


def test_ask_contractor_is_403_citing_the_policy(policies, tokens):
    # contractor's narrow allow (events/health/telemetry) keeps the ask
    # out — default-deny does the rest, and the 403 names the row.
    d = gateway.decide("POST", "Bearer tok-con", "/v1/ask", policies, tokens,
                       ask_body("why?"))
    assert d["status"] == 403
    assert d["log"]["action"] == "read:ask"
    assert "contractor" in d["payload"]["detail"] or "denied" in d["payload"]["detail"]


def test_ask_read_prefix_subjects_are_allowed(policies, tokens):
    # read:ask rides the existing "read" prefix grant: analytics and
    # auditor get it; only an explicit deny would take it away.
    for subject, token in (("analytics", "tok-analytics"),
                           ("auditor", "tok-auditor")):
        d = gateway.decide("POST", f"Bearer {token}", "/v1/ask", policies,
                           tokens, ask_body("why?"))
        assert d["status"] == 200, subject


def test_ask_unknown_subject_is_default_deny(policies, tokens):
    d = gateway.decide("POST", "Bearer tok-nope", "/v1/ask", policies, tokens,
                       ask_body("why?"))
    assert d["status"] == 401  # unknown token fails authn before policy


def test_ask_bad_bodies_are_400_naming_the_problem(policies, tokens):
    cases = [
        (None, "no body"),
        ("not json", "invalid json"),
        (json.dumps(["question"]), "non-object"),
        (json.dumps({}), "missing question"),
        (json.dumps({"question": "   "}), "blank question"),
        (json.dumps({"question": 42}), "non-string question"),
        (json.dumps({"question": "ok", "context": {"entity_id": "WC-1"}}),
         "extra field"),
        (json.dumps({"question": "q" * (gateway.ASK_MAX_QUESTION + 1)}),
         "over cap"),
    ]
    for body, why in cases:
        d = gateway.decide("POST", "Bearer tok-ops", "/v1/ask", policies,
                           tokens, body)
        assert d["status"] == 400, why
        assert d["payload"]["detail"], why


def test_ask_question_at_the_cap_is_allowed(policies, tokens):
    # The cap is inclusive at the boundary — an off-by-one here would
    # silently truncate a legitimate question.
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/ask", policies, tokens,
                       ask_body("q" * gateway.ASK_MAX_QUESTION))
    assert d["status"] == 200


# ---------------------------------------------------------------------------
# decide() — the advisory-approval extension (O5 gate-mandated)
# ---------------------------------------------------------------------------
def _decision(action: str, kind: str, tid: str = "T-1") -> str:
    return json.dumps({"action": action, "target": {"kind": kind, "id": tid}})


def test_approve_recommendation_is_201_with_the_audit_record(policies, tokens):
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/alarms/decisions",
                       policies, tokens,
                       _decision("approve", "recommendation", "ADV-000001"))
    assert d["status"] == 201
    record = d["payload"]
    assert record["action"] == "approve"
    assert record["target"] == {"kind": "recommendation", "id": "ADV-000001"}
    assert record["actor"] == "ops"
    assert record["origin"] == "ui"
    assert record["at"]


def test_decision_matrix_rejects_cross_pairs(policies, tokens):
    # approve owns recommendations; ack/resolve own violations+findings.
    # A cross pair is a 400 naming the rule — the lane never guesses.
    for action, kind in (("approve", "violation"), ("approve", "finding"),
                         ("ack", "recommendation"),
                         ("resolve", "recommendation")):
        d = gateway.decide("POST", "Bearer tok-ops", "/v1/alarms/decisions",
                           policies, tokens, _decision(action, kind))
        assert d["status"] == 400, (action, kind)
        assert "does not apply" in d["payload"]["detail"]


def test_o4_vocabulary_is_untouched(policies, tokens):
    for action, kind in (("ack", "violation"), ("ack", "finding"),
                         ("resolve", "violation"), ("resolve", "finding")):
        d = gateway.decide("POST", "Bearer tok-ops", "/v1/alarms/decisions",
                           policies, tokens, _decision(action, kind))
        assert d["status"] == 201, (action, kind)


def test_approve_stays_ops_only(policies, tokens):
    # The single write path's authz is unchanged: contractor never
    # reaches body validation (a denied subject never probes the schema).
    d = gateway.decide("POST", "Bearer tok-con", "/v1/alarms/decisions",
                       policies, tokens,
                       _decision("approve", "recommendation"))
    assert d["status"] == 403


# ---------------------------------------------------------------------------
# the grounding bundle — PURE, compact, honest about its own edges
# ---------------------------------------------------------------------------
def _events_doc(*events, truncated=False):
    return {"events": list(events), "truncated": truncated,
            "limit": 1000, "evidence": {}}


def _inspection(event_id, model, gate, score, at):
    return {"event_id": event_id, "at": at, "type": "inspection_recorded",
            "payload": {"inspection_id": f"INQ-{event_id}", "model": model,
                        "gate": gate, "score_total": score,
                        "entity_id": "PIN-001", "step": "quality"}}


def test_grounding_carries_the_shift_shape_and_gate_fold():
    # GIVEN a small honest log:
    doc = _events_doc(
        {"event_id": "EV-000001", "at": "2026-12-25T08:00:00",
         "type": "order_placed", "payload": {"order_id": "ORD-1", "qty": 10}},
        _inspection("EV-000002", "cv_quality", "pass", 9.0,
                    "2026-12-25T08:10:00"),
        _inspection("EV-000003", "cv_quality", "pass", 8.0,
                    "2026-12-25T08:20:00"),
        _inspection("EV-000004", "cv_cut", "pass", 1.0,
                    "2026-12-25T08:15:00"),
        {"event_id": "EV-000005", "at": "2026-12-25T08:30:00",
         "type": "entity_packed", "payload": {"box_out_id": "BOXOUT-1"}},
    )
    findings = {"findings": [], "note": "the shift's record is clean",
                "truncated": False}
    # WHEN the bundle is built:
    bundle = gateway.build_grounding(doc, findings, None)
    # THEN every fold in it is a fold over the log — nothing invented:
    assert "5 events" in bundle
    assert "order_placed×1" in bundle
    assert "cv_quality: 2/2 pass" in bundle
    assert "cv_cut: 1/1 pass" in bundle
    assert "EV-000001" in bundle and "EV-000005" in bundle
    assert "the shift's record is clean" in bundle  # the honest findings note
    assert "KPIs: unavailable" in bundle            # kpis was None — said so
    assert "complete log" in bundle


def test_grounding_names_truncation_and_lists_findings():
    doc = _events_doc(
        {"event_id": "EV-000009", "at": "2026-12-25T09:00:00",
         "type": "entity_packed", "payload": {"box_out_id": "B"}},
        truncated=True)
    findings = {"findings": [
        {"finding_id": "FND-001", "status": "open",
         "sentence": "Emergency draw below threshold",
         "evidence": {"escalation_id": "ESC-006", "qty": 7}}],
        "note": None, "truncated": False}
    bundle = gateway.build_grounding(doc, findings, {})
    assert "log truncated" in bundle
    assert "FND-001" in bundle
    assert "Emergency draw below threshold" in bundle
    assert "escalation_id=ESC-006" in bundle


def test_grounding_refuses_a_log_with_no_event_list():
    # An ungrounded ask is a 502 — the bundle builder refuses to guess.
    with pytest.raises(gateway.AskError):
        gateway.build_grounding({"events": "not a list"}, {}, None)


def test_grounding_respects_the_recent_window():
    events = [{"event_id": f"EV-{i:06d}", "at": f"2026-12-25T08:{i:02d}:00",
               "type": "telemetry_read", "payload": {"machine": "WC-CANN"}}
              for i in range(1, 61)]
    bundle = gateway.build_grounding(_events_doc(*events), {"findings": []},
                                     None, recent=10)
    assert "EV-000060" in bundle   # the newest is in
    assert "EV-000051" in bundle   # the window's oldest edge (10 of 60)
    assert "EV-000050" not in bundle  # just outside the window
    assert "EV-000001" not in bundle  # the rest are folded, not dumped


# ---------------------------------------------------------------------------
# citations — extraction never vouches; validation is the only trust
# ---------------------------------------------------------------------------
def test_extract_citations_dedupes_and_keeps_order():
    text = ("Pineapples passed inspection [EV-000002] and again [EV-000002]; "
            "the cut gate also passed EV-000004. Nothing else is cited here.")
    assert gateway.extract_citations(text) == ["EV-000002", "EV-000004"]


def test_extract_citations_finds_none():
    assert gateway.extract_citations("The shift was fine. No ids here.") == []


def test_validate_citations_drops_and_names_the_unknown():
    cited = ["EV-000002", "EV-999999", "EV-000004"]
    known = {"EV-000002", "EV-000004", "EV-000005"}
    valid, unknown = gateway.validate_citations(cited, known)
    # The order the model cited in survives for the valid ones; the
    # invented one is dropped AND named — never laundered.
    assert valid == ["EV-000002", "EV-000004"]
    assert unknown == ["EV-999999"]


def test_validate_citations_all_unknown_is_the_ungrounded_case():
    valid, unknown = gateway.validate_citations(["EV-999998", "EV-999999"],
                                                {"EV-000001"})
    assert valid == []
    assert unknown == ["EV-999998", "EV-999999"]


def test_build_ask_prompt_carries_bundle_then_question():
    prompt = gateway.build_ask_prompt("BUNDLE-TEXT", "THE QUESTION")
    assert prompt.index("BUNDLE-TEXT") < prompt.index("THE QUESTION")
    assert "=== QUESTION ===" in prompt


def test_system_prompt_forbids_the_three_lies():
    # The prompt's job: no invented ids, no filled gaps, no claimed
    # actions. If someone loosens it, this test says so out loud.
    p = gateway.ASK_SYSTEM_PROMPT
    assert "Never invent" in p
    assert "Never fill a gap" in p
    assert "never claim an" in p


# ---------------------------------------------------------------------------
# the edge's own surface stays separate from the twin's route map
# ---------------------------------------------------------------------------
def test_ask_is_not_in_the_twin_route_maps(policies, tokens):
    # ACTION_MAP mirrors the twin's ROUTES (drift test, test_r1); the
    # ask is the EDGE's own surface — it must never creep into either.
    assert "/v1/ask" not in gateway.ACTION_MAP
    assert "/v1/ask" not in gateway.WRITE_PATHS
    assert gateway.route_action("/v1/ask") is None
