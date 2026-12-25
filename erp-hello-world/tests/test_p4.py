"""P4 — AI layer: anomaly scan, data factory, grounded ask, advisory
recommendations. Build+assert via extracted helpers, no mocks; the
canonical log is never mutated (read-only invariant)."""

import json

import pytest
import rerun as rr

from erp_hello_world import anomaly, advise, ask, scenarios, viewer
from erp_hello_world.adapter import LineError, alert_event, normalize_line
from erp_hello_world.fake_erp import SCENARIO
from erp_hello_world.state import State


# --- fixture helper (same source as test_p3; no cross-test imports) ---------


def _fixture_events() -> list[dict]:
    """The simulated shift as canonical events (bad lines -> alerts)."""
    events = []
    for line in SCENARIO:
        try:
            events.append(normalize_line(line))
        except LineError as err:
            events.append(alert_event(err.reason, line, ts=err.ts))
    return events


def _twin(events: list[dict]):
    """Projected state + findings from one canonical event list."""
    state = State()
    for ev in events:
        state.apply(ev)
    return state, anomaly.run_anomaly_scan(events)


# --- anomaly scan: the real fixture -----------------------------------------


def test_fixture_scan_yields_exactly_the_predicted_dwell_finding():
    # GIVEN the real shift's events:
    events = _fixture_events()

    # WHEN the scan runs:
    findings = anomaly.run_anomaly_scan(events)

    # THEN exactly the gate-predicted finding appears — TOTE-00419's
    # 45-min cold-store dwell vs the 14-min cohort median:
    assert len(findings) == 1
    f = findings[0]
    assert f.kind == "dwell_outlier"
    assert f.severity == "warn"
    assert f.unit_id == "TOTE-00419"
    assert f.zone == "cold_store"
    assert "45 min" in f.detail


def test_fixture_scan_does_not_flag_the_in_progress_dwell():
    # TOTE-00419 entered process at 11:05 — a 15-min censored dwell is
    # normal, not "stuck". Flagging it would manufacture an anomaly
    # (motion honesty applies to the detector, too).
    events = _fixture_events()

    dwells = [d for d in anomaly.unit_dwells(events)
              if d.unit_id == "TOTE-00419" and d.zone == "process"]
    assert len(dwells) == 1
    assert dwells[0].censored is True

    dwell_findings = [f for f in anomaly.run_anomaly_scan(events)
                      if f.kind == "dwell_outlier"]
    assert len(dwell_findings) == 1
    assert dwell_findings[0].zone == "cold_store"


def test_findings_markdown_shows_the_finding():
    events = _fixture_events()
    md = anomaly.findings_markdown(anomaly.run_anomaly_scan(events))
    assert "TOTE-00419" in md
    assert "dwell_outlier" in md
    assert "cold_store" in md


def test_clean_markdown_says_clean():
    md = anomaly.findings_markdown([])
    assert "clean" in md


# --- read-only invariant ------------------------------------------------------


def test_scan_and_sidecar_leave_the_canonical_log_untouched(tmp_path):
    events = _fixture_events()
    log = tmp_path / "events.jsonl"
    log.write_text("".join(json.dumps(e) + "\n" for e in events))
    before = log.read_bytes()

    loaded = [json.loads(line) for line in log.read_text().splitlines()]
    findings = anomaly.run_anomaly_scan(loaded)
    anomaly.write_sidecar(findings, tmp_path / "anomalies.jsonl")

    assert log.read_bytes() == before
    assert (tmp_path / "anomalies.jsonl").exists()
    assert len(findings) == 1


def test_sidecar_records_every_finding_with_evidence(tmp_path):
    events = _fixture_events()
    findings = anomaly.run_anomaly_scan(events)
    out = tmp_path / "anomalies.jsonl"
    anomaly.write_sidecar(findings, out)

    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(records) == len(findings)
    for rec in records:
        assert rec["kind"] and rec["ts"] and rec["detail"]
        assert rec["evidence"], "every finding must cite its evidence"


# --- data factory: the closed loop -------------------------------------------


def test_clean_scenario_yields_zero_findings():
    events = scenarios.generate_scenario(seed=7)
    assert anomaly.run_anomaly_scan(events) == []


def test_same_seed_generates_identical_stream():
    assert (scenarios.generate_scenario(seed=7)
            == scenarios.generate_scenario(seed=7))


def test_different_seeds_generate_different_streams():
    assert (scenarios.generate_scenario(seed=7)
            != scenarios.generate_scenario(seed=8))


@pytest.mark.parametrize("injection,expected_kind", [
    ("dwell_jam", "dwell_outlier"),
    ("misroute", "zone_jump"),
    ("phantom_exit", "exit_unknown"),
    ("ts_regression", "ts_regression"),
])
def test_injected_anomaly_is_caught_by_its_detector(injection,
                                                     expected_kind):
    # GIVEN a synthetic stream with one injected anomaly:
    events = scenarios.generate_scenario(seed=7,
                                         inject=frozenset([injection]))

    # WHEN the scan runs:
    kinds = {f.kind for f in anomaly.run_anomaly_scan(events)}

    # THEN the matching detector catches it:
    assert expected_kind in kinds


def test_all_injections_together_are_all_caught():
    events = scenarios.generate_scenario(
        seed=7, inject=frozenset(scenarios.INJECTIONS))
    kinds = {f.kind for f in anomaly.run_anomaly_scan(events)}
    assert {"dwell_outlier", "zone_jump", "exit_unknown",
            "ts_regression"} <= kinds


def test_scenario_stream_applies_to_state_cleanly():
    events = scenarios.generate_scenario(seed=7)
    state = State()
    for ev in events:
        state.apply(ev)
    assert state.orders, "scenario must produce orders"
    for ev in events:
        assert ev["ts"] and ev["event"]


# --- grounded ask-the-factory -------------------------------------------------


QUERIES = [
    "where TOTE-00419",
    "where TOTE-00417",
    "status SO-88123",
    "status SO-88124",
    "dwell TOTE-00419",
    "alerts",
    "wip",
    "anomalies",
    "where TOTE-99999",
    "status SO-00000",
    "what is the meaning of life",
]


@pytest.mark.parametrize("question", QUERIES)
def test_every_answer_is_grounded(question):
    # GIVEN any question:
    events = _fixture_events()
    state, findings = _twin(events)

    # WHEN it is answered:
    a = ask.answer(question, events, state, findings)

    # THEN every citation resolves to a real log event — the twin never
    # states what the log does not support:
    for c in a.citations:
        assert ask.citation_holds(c, events), (
            f"ungrounded citation {c} in answer to {question!r}")


def test_where_answers_the_parked_tote():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("where TOTE-00419", events, state, findings)
    assert "process" in a.text
    assert "SO-88124" in a.text
    assert a.citations


def test_where_on_shipped_tote_reports_the_shipment():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("where TOTE-00417", events, state, findings)
    assert "shipped" in a.text
    assert a.citations


def test_where_on_unknown_unit_refuses_to_speculate():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("where TOTE-99999", events, state, findings)
    assert "no evidence" in a.text
    assert a.citations == ()


def test_status_reports_shipped_order():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("status SO-88123", events, state, findings)
    assert "shipped" in a.text
    assert "2/2" in a.text
    assert a.citations


def test_status_on_unknown_order_refuses():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("status SO-00000", events, state, findings)
    assert "no evidence" in a.text
    assert a.citations == ()


def test_alerts_answer_cites_every_alert():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("alerts", events, state, findings)
    assert "3 alert(s)" in a.text
    assert len(a.citations) == 3
    assert all(c.event == "alert.raised" for c in a.citations)


def test_wip_answer_cites_placing_events():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("wip", events, state, findings)
    assert "TOTE-00419" in a.text
    assert any(c.event == "unit.stage.enter" for c in a.citations)


def test_anomalies_answer_cites_evidence():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("anomalies", events, state, findings)
    assert "1 finding(s)" in a.text
    assert a.citations  # the finding's evidence events


def test_unknown_query_offers_templates_without_speculating():
    events = _fixture_events()
    state, findings = _twin(events)
    a = ask.answer("what is the meaning of life", events, state, findings)
    assert "can't answer" in a.text
    assert a.citations == ()


def test_parse_query_templates():
    assert ask.parse_query("where TOTE-00419") == ("where", "tote-00419")
    assert ask.parse_query("Status SO-88123") == ("status", "so-88123")
    assert ask.parse_query("dwell TOTE-00419") == ("dwell", "tote-00419")
    assert ask.parse_query("alerts") == ("alerts", None)
    assert ask.parse_query("wip") == ("wip", None)
    assert ask.parse_query("anomaly") == ("anomalies", None)
    assert ask.parse_query("blah")[0] == "unknown"


# --- advisory recommendations --------------------------------------------------


def test_recommendations_are_advisory_and_cited():
    events = _fixture_events()
    _, findings = _twin(events)
    recs = advise.recommend(findings)
    assert len(recs) == 1
    r = recs[0]
    assert r.status == "ADVISORY"
    assert r.kind == "dwell_outlier"
    assert r.evidence, "every recommendation cites its evidence"


def test_every_recommendation_evidence_resolves_to_log_events():
    events = _fixture_events()
    _, findings = _twin(events)
    for r in advise.recommend(findings):
        for ev in r.evidence:
            assert any(e["ts"] == ev["ts"] and e["event"] == ev["event"]
                       for e in events), "evidence must be real log events"


def test_recommendations_markdown_marks_every_line_advisory():
    events = _fixture_events()
    _, findings = _twin(events)
    md = advise.recommendations_markdown(advise.recommend(findings))
    assert "ADVISORY" in md
    assert "never executed" in md


def test_clean_log_has_no_recommendations():
    events = scenarios.generate_scenario(seed=7)
    recs = advise.recommend(anomaly.run_anomaly_scan(events))
    assert recs == []
    assert "clean" in advise.recommendations_markdown(recs)


# --- viewer integration --------------------------------------------------------


def test_replay_logs_findings_and_recommendations_as_static_docs(
        monkeypatch, tmp_path):
    # GIVEN the fixture shift written to disk:
    events = _fixture_events()
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("\n".join(json.dumps(e) for e in events) + "\n")

    logged = []
    monkeypatch.setattr(rr, "set_time", lambda *a, **k: None)
    monkeypatch.setattr(
        rr, "log", lambda path, *a, **k: logged.append((path, k)))

    # WHEN the shift is replayed:
    viewer.replay(events_path)

    # THEN the AI-layer documents arrive, static (whole-log analysis,
    # visible at any cursor position — like the flow graph):
    ai = {path: kwargs.get("static", False)
          for path, kwargs in logged
          if path in ("erp/anomalies", "erp/recommendations")}
    assert ai == {"erp/anomalies": True, "erp/recommendations": True}