"""O6 — the simulation lane: lane params, the sim fold, and /v1/sim.

Mike-approved scope: "?lane=sim" folds the m5 sim artifacts at the EDGE
(the twin never learns they exist), plus the edge-owned read-only
GET /v1/sim index (scenario menu + both deviation folds). Three layers,
three kinds of test:

1. PURE brains — parse_lane_params, scan_sim_scenarios, read_sim_log,
   fold_sim_events, build_sim_index. Driven directly with tmp roots; no
   sockets, no twin.
2. decide() — lane validation for EVERY request (authn first, then the
   rule, then the branch), the read:sim action swap (STRICTER than the
   route's own read:events — contractor's narrow allow stays denied),
   and lane=sim refused by name on every route that cannot fold it.
3. The live edge — a gateway whose upstream is a DEAD port: if lane=sim
   or /v1/sim still answers 200, the fold provably happens at the edge
   (the physical lane, forwarded, 502s — the contrast is the proof).

The drift test (test_r1) keeps /v1/sim OUT of ACTION_MAP; re-asserted
here so a future edit cannot quietly fold the sim route into the twin's
route table.
"""
from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
GATEWAY_PATH = (APP_DIR / "src" / "milestone_6_app" / "deploy" / "gateway"
                / "gateway.py")
POLICIES_PATH = (APP_DIR / "src" / "milestone_6_app" / "api"
                 / "policies.json")

_spec = importlib.util.spec_from_file_location("m6_gateway_o6", GATEWAY_PATH)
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


# ---------------------------------------------------------------------------
# fixtures — a fake m5 artifact root, built to the discipline scan/read
# expect: baseline log + deviation report, one servable scenario, one
# half-written one, one with an unservable slug.
# ---------------------------------------------------------------------------
SIM_LINES = [
    {"at": "2026-12-25T08:00:00+00:00", "event_id": "SIM-000001",
     "payload": {"entity_id": "PIN-001", "step": "quality"},
     "source": "sim", "type": "entity_step_passed"},
    {"at": "2026-12-25T08:05:00+00:00", "event_id": "SIM-000002",
     "payload": {"batch_id": "B1", "count": 24, "step": "quality"},
     "source": "sim", "type": "count_checked"},
    # line 3 is blank on purpose — blank lines are skipped, but the line
    # numbers of the records after them must stay true to the file.
    {"at": "2026-12-25T08:10:00+00:00", "event_id": "SIM-000003",
     "payload": {"entity_id": "PIN-002", "step": "cut"},
     "source": "sim", "type": "entity_step_passed"},
    {"at": "2026-12-25T09:00:00+00:00", "event_id": "SIM-000004",
     "payload": {"batch_id": "B1", "cycle": 1},
     "source": "sim", "type": "cycle_closed"},
]

# Line 3 of the file is blank ON PURPOSE: blank lines are skipped, but
# the records after them must keep their true file line numbers.
SIM_LOG_TEXT = (json.dumps(SIM_LINES[0]) + "\n"
                + json.dumps(SIM_LINES[1]) + "\n"
                + "\n"
                + json.dumps(SIM_LINES[2]) + "\n"
                + json.dumps(SIM_LINES[3]) + "\n")

GOOD_REPORT = {
    "label": "Test scenario — quality slows",
    "question": "What if quality ran at a quarter speed?",
    "ams_problem_type": "micro_planning",
    "summary": {"by_type": {"count_checked": 2, "cycle_closed": 1}},
}


def _write_json(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture()
def sim_root(tmp_path):
    base = tmp_path / "sim-run"
    (base / "whatif-good").mkdir(parents=True)
    (base / "whatif-half").mkdir(parents=True)
    (base / "whatif-BAD SLUG").mkdir(parents=True)
    (base / "notes.txt").write_text("not a scenario dir", encoding="utf-8")
    (base / "events.jsonl").write_text(SIM_LOG_TEXT, encoding="utf-8")
    _write_json(base / "deviation-report.json",
                {"lane": "simulation", "findings": [], "deltas_min": {}})
    _write_json(tmp_path / "run" / "deviation-report.json",
                {"lane": "physical", "findings": [], "deltas_min": {}})
    (base / "whatif-good" / "events.jsonl").write_text(
        json.dumps(SIM_LINES[0]) + "\n", encoding="utf-8")
    _write_json(base / "whatif-good" / "report.json", GOOD_REPORT)
    # whatif-half: report only — events.jsonl missing -> NOT servable,
    # and named in skipped (a vanished directory is how deployments lie).
    _write_json(base / "whatif-half" / "report.json", GOOD_REPORT)
    # whatif-BAD SLUG: both files, but the slug fails the discipline.
    (base / "whatif-BAD SLUG" / "events.jsonl").write_text("", encoding="utf-8")
    _write_json(base / "whatif-BAD SLUG" / "report.json", GOOD_REPORT)
    return tmp_path


# ---------------------------------------------------------------------------
# layer 1 — parse_lane_params: every refusal names its rule
# ---------------------------------------------------------------------------
def test_no_params_default_to_the_physical_lane():
    # The default lane is never a param lie: absent means physical.
    assert gateway.parse_lane_params("") == ("physical", None)
    assert gateway.parse_lane_params("limit=500") == ("physical", None)


def test_explicit_physical_lane_passes():
    assert gateway.parse_lane_params("lane=physical") == ("physical", None)


def test_sim_lane_with_a_valid_scenario_passes():
    assert gateway.parse_lane_params(
        "lane=sim&scenario=good-1_x2") == ("sim", "good-1_x2")


@pytest.mark.parametrize("query", [
    "lane=banana",
    "lane=",                       # blank is malformed, not absent
    "lane=sim&lane=physical",      # given twice
    "lane=sim&scenario=a&scenario=b",
    "scenario=good",               # no lane=sim: physical has no scenarios
    "lane=physical&scenario=good",
    "lane=sim&scenario=",          # blank slug
    "lane=sim&scenario=../etc",    # traversal
    "lane=sim&scenario=a/b",       # slashes
    "lane=sim&scenario=Bad",       # case games
    "lane=sim&scenario=_lead",     # leading underscore
    "lane=sim&scenario=has space",
    "lane=sim&scenario=a.b",       # dots
])
def test_malformed_lane_or_scenario_is_a_400_naming_the_rule(query):
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.parse_lane_params(query)
    assert excinfo.value.status == 400
    assert len(str(excinfo.value)) > 20  # the detail is a sentence, not a shrug


def test_unknown_lane_detail_names_the_allowed_lanes():
    with pytest.raises(gateway.SimLaneError, match="physical"):
        gateway.parse_lane_params("lane=banana")


def test_scenario_on_physical_names_its_requirement():
    with pytest.raises(gateway.SimLaneError, match="lane=sim"):
        gateway.parse_lane_params("scenario=good")


# ---------------------------------------------------------------------------
# layer 1 — scan_sim_scenarios / read_sim_log / fold_sim_events
# ---------------------------------------------------------------------------
def test_scan_names_servable_scenarios_and_skips_with_reasons(sim_root):
    valid, skipped = gateway.scan_sim_scenarios(sim_root)
    assert valid == ["good"]
    names = {s["name"]: s["reason"] for s in skipped}
    # the half-written run is named, with what it is missing:
    assert "events.jsonl" in names["whatif-half"]
    # the unservable slug is named too:
    assert "whatif-BAD SLUG" in names


def test_scan_of_a_root_without_sim_run_is_empty_not_an_error(tmp_path):
    assert gateway.scan_sim_scenarios(tmp_path) == ([], [])


def test_read_sim_log_keeps_line_numbers_true_across_blank_lines(sim_root):
    records = gateway.read_sim_log(sim_root / "sim-run" / "events.jsonl")
    # the blank line 3 is skipped, but the records after it keep their
    # true file line numbers — the evidence refs must survive the fold:
    assert [n for n, _ in records] == [1, 2, 4, 5]
    assert records[0][1]["event_id"] == "SIM-000001"


def test_read_sim_log_names_the_line_of_a_corrupt_artifact(tmp_path):
    log = tmp_path / "events.jsonl"
    log.write_text('{"at": "2026-12-25T08:00:00+00:00"}\n{not json}\n',
                   encoding="utf-8")
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.read_sim_log(log)
    assert excinfo.value.status == 502
    assert "line 2" in str(excinfo.value)


def test_read_sim_log_of_a_missing_file_is_a_502(tmp_path):
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.read_sim_log(tmp_path / "nope.jsonl")
    assert excinfo.value.status == 502


def test_fold_answers_in_the_twins_envelope_with_source_preserved(sim_root):
    doc = gateway.fold_sim_events(sim_root / "sim-run" / "events.jsonl", {})
    # the twin's shape, exactly — the UI's one poll loop cannot tell:
    assert set(doc) == {"events", "truncated", "limit", "evidence"}
    assert doc["truncated"] is False and doc["limit"] == 200
    first = doc["events"][0]
    # {"line": n, **rec} pass-through: source:"sim" rides at the TOP
    # level (the gate's end-to-end naming), line numbers are true:
    assert first["source"] == "sim"
    assert first["line"] == 1
    assert first["event_id"] == "SIM-000001"
    assert doc["evidence"]["events"] == 4
    assert doc["evidence"]["as_of"] == "2026-12-25T09:00:00+00:00"


def test_fold_filters_by_type_and_since(sim_root):
    log = sim_root / "sim-run" / "events.jsonl"
    by_type = gateway.fold_sim_events(log, {"type": "entity_step_passed"})
    assert [e["event_id"] for e in by_type["events"]] == ["SIM-000001",
                                                          "SIM-000003"]
    # since is inclusive and compares as instants — a naive caller stamp
    # normalizes to UTC, never compares raw against the aware log:
    since = gateway.fold_sim_events(
        log, {"since": "2026-12-25T08:05:00+00:00"})
    naive = gateway.fold_sim_events(log, {"since": "2026-12-25T08:05:00"})
    assert [e["event_id"] for e in since["events"]] == ["SIM-000002",
                                                        "SIM-000003",
                                                        "SIM-000004"]
    assert since == naive


def test_fold_caps_like_the_twin_and_flags_truncation(sim_root):
    log = sim_root / "sim-run" / "events.jsonl"
    doc = gateway.fold_sim_events(log, {"limit": "2"})
    assert doc["truncated"] is True
    assert [e["event_id"] for e in doc["events"]] == ["SIM-000001",
                                                      "SIM-000002"]
    # the evidence counts the WHOLE log, not the served slice:
    assert doc["evidence"]["events"] == 4
    # beyond the twin's MAX, the cap holds:
    capped = gateway.fold_sim_events(log, {"limit": "99999"})
    assert capped["limit"] == 1000


@pytest.mark.parametrize("args", [
    {"limit": "0"},
    {"limit": "-5"},
    {"limit": "abc"},
    {"since": "yesterday"},
])
def test_fold_refuses_bad_params_naming_the_rule(sim_root, args):
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.fold_sim_events(sim_root / "sim-run" / "events.jsonl", args)
    assert excinfo.value.status == 400


def test_fold_of_an_empty_log_is_honest_not_an_error(tmp_path):
    log = tmp_path / "events.jsonl"
    log.write_text("", encoding="utf-8")
    doc = gateway.fold_sim_events(log, {})
    assert doc["events"] == []
    assert doc["evidence"]["as_of"] is None


# ---------------------------------------------------------------------------
# layer 1 — build_sim_index: the menu, the folds, the named gaps
# ---------------------------------------------------------------------------
def test_sim_index_serves_menu_and_both_deviation_folds(sim_root):
    index = gateway.build_sim_index(sim_root)
    assert index["lane"] == "sim"
    (scenario,) = index["scenarios"]
    assert scenario["slug"] == "good"
    assert scenario["label"] == GOOD_REPORT["label"]
    assert scenario["question"] == GOOD_REPORT["question"]
    assert scenario["ams_problem_type"] == "micro_planning"
    assert scenario["events"] == 3  # summary.by_type census summed
    assert scenario["report"] == GOOD_REPORT  # embedded whole, no 2nd trip
    # both deviation folds, each named by its lane:
    assert index["deviation"]["physical"]["lane"] == "physical"
    assert index["deviation"]["simulation"]["lane"] == "simulation"
    assert index["deviation_notes"] == {}
    assert "read-only" in index["note"]


def test_sim_index_without_a_root_is_503_by_name(tmp_path):
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.build_sim_index(tmp_path / "missing")
    assert excinfo.value.status == 503


def test_sim_index_names_a_corrupt_scenario_report(tmp_path):
    base = tmp_path / "sim-run" / "whatif-bad"
    base.mkdir(parents=True)
    (base / "events.jsonl").write_text("", encoding="utf-8")
    (base / "report.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(gateway.SimLaneError) as excinfo:
        gateway.build_sim_index(tmp_path)
    assert excinfo.value.status == 502
    assert "bad" in str(excinfo.value)  # the slug is named


def test_sim_index_names_a_missing_deviation_report(tmp_path):
    # No deviation reports anywhere: the index still answers — the gap is
    # NAMED per lane, never a silent null.
    index = gateway.build_sim_index(tmp_path)
    assert index["scenarios"] == []
    assert index["deviation"]["physical"] is None
    assert index["deviation"]["simulation"] is None
    assert "deviation-report.json" in index["deviation_notes"]["physical"]


# ---------------------------------------------------------------------------
# layer 2 — decide(): the lane rules meet authn, authz, and the branches
# ---------------------------------------------------------------------------
def test_lane_params_are_validated_for_every_request(policies, tokens):
    # authn FIRST — a stranger's malformed lane is a 401, not a hint:
    d = gateway.decide("GET", None, "/v1/events", policies, tokens,
                       query="lane=banana")
    assert d["status"] == 401
    # a known subject's malformed lane is a 400 naming the rule:
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/events", policies,
                       tokens, query="lane=banana")
    assert d["status"] == 400
    assert "physical" in d["payload"]["detail"]


def test_sim_lane_on_events_carries_the_stricter_read_sim_action(
        policies, tokens):
    # The fold answers from derived state (the m5 artifacts), so the
    # action is read:sim — NOT the route's own read:events:
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/events", policies,
                       tokens, query="lane=sim")
    assert d["status"] == 200
    assert d["log"]["action"] == "read:sim"


def test_contractor_cannot_widen_its_grant_through_the_lane(
        policies, tokens):
    # contractor's narrow allow is read:events/read:health/read:telemetry
    # — "no derived state". The lane must not be its back door:
    d = gateway.decide("GET", "Bearer tok-con", "/v1/events", policies,
                       tokens, query="lane=sim")
    assert d["status"] == 403
    assert "read:sim" in d["payload"]["detail"]
    # and the sim index is the same story:
    d = gateway.decide("GET", "Bearer tok-con", "/v1/sim", policies, tokens)
    assert d["status"] == 403


@pytest.mark.parametrize("subject_token", ["tok-analytics", "tok-auditor",
                                           "tok-ops"])
def test_read_prefix_grants_cover_the_sim_lane(policies, tokens,
                                               subject_token):
    for path, query in (("/v1/events", "lane=sim"), ("/v1/sim", "")):
        d = gateway.decide("GET", f"Bearer {subject_token}", path, policies,
                           tokens, query=query)
        assert d["status"] == 200, (subject_token, path)
        assert d["log"]["action"] == "read:sim"


def test_sim_lane_on_routes_without_a_fold_is_refused_by_name(
        policies, tokens):
    # Serving the physical fold under a SIM badge is the lie the gate
    # names — every non-fold route refuses, with the rule attached:
    for path in ("/v1/kpis", "/v1/health", "/v1/alarms", "/v1/findings",
                 "/v1/audit", "/v1/hierarchy", "/v1/layout"):
        d = gateway.decide("GET", "Bearer tok-ops", path, policies, tokens,
                           query="lane=sim")
        assert d["status"] == 400, path
        assert "no sim fold" in d["payload"]["detail"]


def test_sim_lane_does_not_reach_the_ask_or_the_write_path(policies,
                                                            tokens):
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/ask", policies,
                       tokens, body=json.dumps({"question": "hi?"}),
                       query="lane=sim")
    assert d["status"] == 400
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/alarms/decisions",
                       policies, tokens, query="lane=sim")
    assert d["status"] == 400


def test_physical_lane_leaves_every_route_untouched(policies, tokens):
    # No lane param = the O5 edge, byte for byte: read:events stays
    # read:events, and decide() without the query arg still works.
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/events", policies,
                       tokens, query="limit=500")
    assert d["status"] == 200 and d["log"]["action"] == "read:events"
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/events", policies,
                       tokens)
    assert d["status"] == 200 and d["log"]["action"] == "read:events"


def test_sim_path_is_out_of_the_twin_route_table(policies, tokens):
    # The drift test (test_r1) asserts ACTION_MAP == the twin's routes;
    # /v1/sim and /v1/ask must NEVER join it — they are the edge's own.
    assert gateway.SIM_PATH not in gateway.ACTION_MAP
    assert gateway.ASK_PATH not in gateway.ACTION_MAP
    # default-deny for unknown paths is untouched:
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/nope", policies,
                       tokens)
    assert d["status"] == 403
    # with lane=sim the LANE rule fires first (it runs before routing),
    # naming the fold-only discipline — the path rule never gets a say:
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/nope", policies,
                       tokens, query="lane=sim")
    assert d["status"] == 400


# ---------------------------------------------------------------------------
# layer 3 — the live edge: upstream is a DEAD port. If the sim answers
# come back 200 anyway, the fold provably happens at the edge.
# ---------------------------------------------------------------------------
def _get(url: str, token: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _live(sim_root: Path | None, policies: dict, tokens: dict):
    """A gateway on an ephemeral port, upstream DEAD. serve() resets the
    handler's class attrs each call, so no test leaks into the next.
    (policies/tokens are passed in — this is a plain function; the
    fixtures live at test scope and pytest would never inject here.)"""
    server = gateway.serve(policies, tokens, "http://127.0.0.1:1",
                           host="127.0.0.1", port=0, sim_root=sim_root)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_sim_events_are_folded_at_the_edge_with_a_dead_twin(sim_root,
        policies, tokens):
    server, base = _live(sim_root, policies, tokens)
    try:
        status, payload = _get(f"{base}/v1/events?lane=sim", "tok-ops")
        # THEN the fold answered from the m5 artifacts — the twin was
        # never contacted (it is dead; a forwarded request would 502):
        assert status == 200
        assert payload["events"][0]["source"] == "sim"
        assert payload["events"][0]["event_id"] == "SIM-000001"
        # the contrast is the proof — the physical lane forwards, and a
        # dead upstream answers 502 by name:
        status, payload = _get(f"{base}/v1/events", "tok-ops")
        assert status == 502
        assert "twin unreachable" in payload["detail"]
    finally:
        server.shutdown()
        server.server_close()


def test_scenario_selection_serves_named_logs_and_names_unknown_slugs(
        sim_root, policies, tokens):
    server, base = _live(sim_root, policies, tokens)
    try:
        status, payload = _get(f"{base}/v1/events?lane=sim&scenario=good",
                               "tok-ops")
        assert status == 200
        assert payload["events"][0]["event_id"] == "SIM-000001"

        status, payload = _get(
            f"{base}/v1/events?lane=sim&scenario=does-not-exist", "tok-ops")
        assert status == 404
        # the refusal names the servable slugs — no guessing:
        assert "good" in payload["detail"]
    finally:
        server.shutdown()
        server.server_close()


def test_sim_lane_without_sim_root_is_503_not_a_silent_physical_fold(
        policies, tokens):
    # No --sim-root: every sim request answers 503 BY NAME. The edge
    # never answers from the physical lane under a SIM badge.
    server, base = _live(None, policies, tokens)
    try:
        status, payload = _get(f"{base}/v1/events?lane=sim", "tok-ops")
        assert status == 503
        assert "--sim-root" in payload["detail"]
        status, payload = _get(f"{base}/v1/sim", "tok-ops")
        assert status == 503
        # and the physical lane is untouched by the missing config:
        status, payload = _get(f"{base}/v1/events", "tok-ops")
        assert status == 502  # dead upstream — forwarded, as always
    finally:
        server.shutdown()
        server.server_close()


def test_sim_index_is_served_by_the_edge(sim_root, policies, tokens):
    server, base = _live(sim_root, policies, tokens)
    try:
        status, payload = _get(f"{base}/v1/sim", "tok-ops")
        assert status == 200
        assert payload["lane"] == "sim"
        (scenario,) = payload["scenarios"]
        assert scenario["slug"] == "good"
        assert scenario["report"]["label"] == GOOD_REPORT["label"]
        assert payload["deviation"]["simulation"]["lane"] == "simulation"
        # non-GET is 405 — the index reads artifacts, it writes nothing:
        request = urllib.request.Request(
            f"{base}/v1/sim", method="POST",
            headers={"Authorization": "Bearer tok-ops"})
        try:
            urllib.request.urlopen(request, timeout=5)
            pytest.fail("POST /v1/sim was not refused")
        except urllib.error.HTTPError as exc:
            assert exc.code == 405
    finally:
        server.shutdown()
        server.server_close()


def test_malformed_lane_over_the_wire_is_400_not_500(sim_root, policies,
                                                     tokens):
    # Regression: the handler re-parses lane params after decide() — a
    # refused request's query must NOT be re-parsed into a 500.
    server, base = _live(sim_root, policies, tokens)
    try:
        status, payload = _get(f"{base}/v1/events?lane=banana", "tok-ops")
        assert status == 400
        assert "physical" in payload["detail"]
    finally:
        server.shutdown()
        server.server_close()