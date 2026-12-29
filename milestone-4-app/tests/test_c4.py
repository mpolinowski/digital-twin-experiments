"""C4 — the twin's surface: HTTP /v1/ + stdio MCP, policy-as-data at the edge.

Two disciplines the gate cares about, tested here:

1. **Policy denials are POLICY tests, not handler tests.** The matrix
   asserts authorize() — the pure data check — against the committed
   policies.json. No handler is involved, because the edge's whole point
   is that handlers contain no authorization logic.
2. **Read-only is structural.** No write tool exists (schema), no write
   handler exists (code), no twin route carries a write action (policy),
   non-GET is refused at the edge (405), and a denial is proven to
   happen BEFORE the handler runs (sentinel patch). The writes that DO
   exist (O4 ack/resolve, O7 device/user/names lanes) terminate at
   the m6 gateway's own surface — pinned in test_r1 there; the twin
   never sees them.

No network anywhere: dispatch() and handle_message() are pure functions,
serve() takes injected stdio streams. The live-server wiring (sockets,
the 401 path) is proven by the gate's curl transcript, not here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from milestone_4_app.api import mcp_server, server as edge

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
POLICIES = edge.load_policies()

# The full action vocabulary — every action either surface can name.
ACTIONS = [
    "read:health", "read:hierarchy", "read:entity", "read:lineage",
    "read:state", "read:events", "read:kpis", "read:alarms",
    "read:findings", "read:telemetry",
    # O1 scope change (Mike-approved): the perception health doc's own
    # action — deliberately NOT read:health, so the contractor's narrow
    # "raw log + liveness only" grant does not widen to derived state.
    "read:perception",
    # O2 scope change (Mike-approved): the floor layout contract. Covered by
    # the ops/analytics/auditor "read" prefix; the contractor's narrow grant
    # does not reach it (floor geometry is derived plant knowledge).
    "read:layout",
    # O4 scope change (Mike-approved): the audit lane — human ack/resolve
    # decisions the gateway's ONE narrow write appends, the twin reads back.
    # Same spirit as findings: analytics gets the folds, not the verdicts;
    # the contractor's narrow grant does not reach it.
    "read:audit",
    # O7 scope change (Mike-approved): the device lane — discovered
    # devices, placements, profiles, users. read:devices is covered by
    # the ops/analytics/auditor "read" prefix (the contractor's narrow
    # grant does not reach it — device state is derived plant knowledge,
    # same spirit as read:layout); the two write actions are the
    # gateway's O7 lanes, ops-only by policy. The display-names lane
    # (Mike-approved): set/clear a room or a placed item's display name —
    # an override, never a rename.
    "read:devices", "write:devices", "write:users", "write:names",
]


@pytest.fixture(scope="module")
def app():
    return edge.TwinAPI(M1_LOG, POLICIES,
                        findings_path=APP_DIR / "run" / "findings.jsonl")


# ---------------------------------------------------------------------------
# policy matrix — the edge's decisions, as data (GIVEN policies.json)
# ---------------------------------------------------------------------------
def test_policy_matrix_every_subject_every_action():
    # ops: full read surface + the four narrow writes.
    for action in ACTIONS:
        allowed, why = edge.authorize(POLICIES, "ops", action)
        assert allowed, why

    # contractor: raw log + liveness only — everything else falls through
    # to default-deny.
    contractor_allowed = {
        "read:events", "read:health", "read:telemetry"}
    for action in ACTIONS:
        allowed, _ = edge.authorize(POLICIES, "contractor", action)
        assert allowed == (action in contractor_allowed), action

    # analytics: deny wins over its broad allow — the verdict lanes AND
    # the O7 device/user/name writes are denied (the writes would fall
    # through to default-deny anyway; the explicit deny states the intent).
    for action in ACTIONS:
        allowed, _ = edge.authorize(POLICIES, "analytics", action)
        assert allowed == (action not in ("read:findings", "read:audit",
                                          "write:devices", "write:users",
                                          "write:names")), \
            action

    # auditor: deny wins over its broad allow — same three O7 writes.
    for action in ACTIONS:
        allowed, _ = edge.authorize(POLICIES, "auditor", action)
        assert allowed == (action not in ("read:kpis",
                                          "write:devices", "write:users",
                                          "write:names")), \
            action


def test_unknown_subject_is_default_deny():
    for action in ACTIONS:
        allowed, why = edge.authorize(POLICIES, "intruder", action)
        assert not allowed
        assert "default deny" in why


def test_twin_surface_has_no_write_and_the_edge_holds_all_four():
    # O4 + O7 scope changes (Mike-approved) replaced the old "no write
    # grant exists anywhere" pin. The honest invariant now, in two parts:
    #
    # 1. The TWIN's surface is still read-only STRUCTURALLY — every route
    #    it serves is a read action; there is no write route to grant to
    #    anybody, and the HTTP handler still refuses non-GET with 405.
    # 2. The stack's writes terminate at the edge: exactly four write
    #    actions exist in the whole policy file (write:alarms — the O4
    #    alarm ack/resolve; write:devices, write:users and write:names —
    #    the O7 device/user/names lanes), and exactly ONE subject holds
    #    all of them (ops). Nobody can widen them by prefix: no other
    #    grant pattern matches a write.
    for path, (action, _) in edge.ROUTES.items():
        assert action.startswith("read:"), f"{path} is not a read route"
    write_grants = {name: [g for g in subj.get("allow", [])
                           if g.startswith("write")]
                    for name, subj in POLICIES["subjects"].items()}
    write_grants = {n: gs for n, gs in write_grants.items() if gs}
    assert write_grants == {"ops": ["write:alarms", "write:devices",
                                    "write:users", "write:names"]}
    assert "write_note" in POLICIES


def test_prefix_matching_is_segment_wise():
    # 'read' matches 'read:kpis'; 'read:k' must NOT match it.
    policies = {"default": "deny",
                "subjects": {"x": {"allow": ["read"], "deny": []}}}
    assert edge.authorize(policies, "x", "read:kpis")[0]
    policies["subjects"]["x"]["allow"] = ["read:k"]
    assert not edge.authorize(policies, "x", "read:kpis")[0]


def test_malformed_policy_file_is_a_loud_refusal(tmp_path):
    bad = tmp_path / "policies.json"
    bad.write_text(json.dumps({"default": "allow", "subjects": {}}))
    with pytest.raises(edge.PolicyError, match="default"):
        edge.load_policies(bad)
    bad.write_text(json.dumps({"default": "deny", "subjects": {"a": {
        "allow": "read"}}}))
    with pytest.raises(edge.PolicyError, match="allow"):
        edge.load_policies(bad)
    with pytest.raises(edge.PolicyError):
        edge.load_policies(tmp_path / "missing.json")


# ---------------------------------------------------------------------------
# authn — tokens are edge configuration
# ---------------------------------------------------------------------------
def test_authenticate_bearer_only():
    tokens = edge.parse_tokens("ops:tok-ops,con:tok-con")
    assert edge.authenticate(tokens, "Bearer tok-ops") == "ops"
    assert edge.authenticate(tokens, "bearer tok-ops") == "ops"
    assert edge.authenticate(tokens, "Bearer nope") is None
    assert edge.authenticate(tokens, "tok-ops") is None        # no scheme
    assert edge.authenticate(tokens, "Basic tok-ops") is None
    assert edge.authenticate(tokens, None) is None


def test_token_parsing_is_loud():
    with pytest.raises(edge.PolicyError):
        edge.parse_tokens("ops")                       # no separator
    with pytest.raises(edge.PolicyError):
        edge.parse_tokens("ops:,con:tok-con")           # empty token
    with pytest.raises(edge.PolicyError):
        edge.parse_tokens("ops:tok,con:tok")            # duplicate tokens
    with pytest.raises(edge.PolicyError):
        edge.parse_tokens("")                          # nothing configured


# ---------------------------------------------------------------------------
# HTTP edge — versioning, read-only, policy denials (pure dispatch)
# ---------------------------------------------------------------------------
def test_only_versioned_paths_exist(app):
    for path in ("/kpis", "/", "/v2/kpis", "/v1x/kpis", "/events"):
        status, payload = app.dispatch("GET", path, "ops")
        assert status == 404, path
        assert "/v1/" in payload["detail"]


def test_write_methods_are_refused_at_the_edge(app):
    for method in edge.WRITE_METHODS:
        status, payload = app.dispatch(method, "/v1/events", "ops")
        assert status == 405, method
        assert "read-only by design" in payload["detail"]


def test_policy_denials_are_403_with_the_policy_cited(app):
    # Narrow allow: contractor asks for KPIs it was never granted.
    status, payload = app.dispatch("GET", "/v1/kpis", "contractor")
    assert status == 403
    assert "policies.json" in payload["detail"]
    assert payload["action"] == "read:kpis"

    # Deny wins: analytics is broadly allowed, findings are denied.
    status, payload = app.dispatch("GET", "/v1/findings", "analytics")
    assert status == 403
    assert "deny wins" in payload["detail"]

    # Unknown subject: default-deny.
    status, payload = app.dispatch("GET", "/v1/health", "intruder")
    assert status == 403
    assert "default deny" in payload["detail"]


def test_denied_responses_carry_no_domain_fields(app):
    # O3 edge enforcement — "absent, not hidden" (DESIGN principle #4):
    # a denied subject gets the refusal envelope and NOTHING else. No
    # kpis, no events, no violations can ride along on a 403, whatever
    # the route would have answered for a granted subject. The UI renders
    # only what arrived; the edge guarantees the "what" for denials.
    denied = [
        ("/v1/kpis", "contractor"),        # narrow allow: no derived state
        ("/v1/layout", "contractor"),      # narrow allow: no floor geometry
        ("/v1/entities", "contractor"),    # narrow allow: no entities
        ("/v1/findings", "analytics"),     # deny wins: verdicts withheld
        ("/v1/audit", "analytics"),        # deny wins: verdicts withheld (O4)
        ("/v1/kpis", "auditor"),           # deny wins: OEE is management's
    ]
    for path, subject in denied:
        status, payload = app.dispatch("GET", path, subject)
        assert status == 403, (path, subject)
        assert set(payload) == {"error", "detail", "subject", "action"}, \
            (path, subject, sorted(payload))
        assert payload["subject"] == subject
        assert payload["action"]  # the policy row that caused the refusal


def test_dynamic_entity_route_enforces_the_same_policy(app):
    status, _ = app.dispatch("GET", "/v1/entities/CAN-001", "contractor")
    assert status == 403          # the dynamic route is not a policy bypass
    status, payload = app.dispatch("GET", "/v1/entities/CAN-001", "ops")
    assert status == 200
    assert payload["entity"]["entity_id"] == "CAN-001"


# ---------------------------------------------------------------------------
# O4 — the audit lane (read side) + stable violation ids
# ---------------------------------------------------------------------------
def test_audit_route_reads_the_sidecar(tmp_path):
    # GIVEN an audit lane with two decisions, written out of order:
    lane = tmp_path / "audit.jsonl"
    rows = [
        {"at": "2026-05-01T09:30:00+00:00", "actor": "ops",
         "action": "resolve", "origin": "ui",
         "target": {"kind": "violation", "id": "gate_failed:CAN-003#1"}},
        {"at": "2026-05-01T09:00:00+00:00", "actor": "ops",
         "action": "ack", "origin": "ui",
         "target": {"kind": "finding", "id": "F-0001"}},
    ]
    lane.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    app = edge.TwinAPI(M1_LOG, POLICIES, audit_path=lane)

    # WHEN ops reads the lane:
    status, payload = app.dispatch("GET", "/v1/audit", "ops")
    # THEN the decisions come back sorted by clock, line-numbered, and
    # stamped with the canonical log's evidence like every other read:
    assert status == 200
    assert [e["action"] for e in payload["entries"]] == ["ack", "resolve"]
    assert payload["entries"][0]["line"] == 2   # later decision, earlier line
    assert payload["truncated"] is False
    assert payload["evidence"]


def test_audit_route_serves_only_decision_shaped_rows(tmp_path):
    # The sidecar is a SHARED journal: the O7 device/user write lanes
    # append records without a `target` (device_id / username plus a
    # version, not a decision), and the O7 names lane appends records
    # WITH a `target` — but a name write is not a decision either. This
    # lane is the DECISION lane — those rows must not leak into it:
    # every client's AuditEntry contract says target is there, and the
    # bell's badge math indexes by it.
    lane = tmp_path / "audit.jsonl"
    rows = [
        {"at": "2026-05-01T09:00:00+00:00", "actor": "ops",
         "action": "ack", "origin": "ui",
         "target": {"kind": "violation", "id": "gate_failed:CAN-003#1"}},
        {"at": "2026-05-01T09:05:00+00:00", "actor": "ops",
         "action": "place", "device_id": "TMP-01", "base_version": 0,
         "version": 1, "origin": "ui", "point": {"x": 1.0, "y": 2.0}},
        {"at": "2026-05-01T09:10:00+00:00", "actor": "ops",
         "action": "add", "username": "mia", "base_version": 1,
         "version": 2, "level": "engineer", "subject": "ops",
         "origin": "ui"},
        {"at": "2026-05-01T09:15:00+00:00", "actor": "ops",
         "action": "set", "base_version": 1, "version": 3,
         "name": "Canning Hall", "origin": "ui",
         "target": {"kind": "room", "id": "canning"}},
    ]
    lane.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    app = edge.TwinAPI(M1_LOG, POLICIES, audit_path=lane)

    # WHEN ops reads the lane:
    status, payload = app.dispatch("GET", "/v1/audit", "ops")
    # THEN only the decision comes back — the write journal stays in the
    # journal, where the gateway's version fold and the evidence chain
    # read it:
    assert status == 200
    assert [e["action"] for e in payload["entries"]] == ["ack"]
    assert payload["entries"][0]["line"] == 1


def test_audit_route_with_no_lane_yet_is_an_honest_empty():
    # No sidecar on disk = the lane has never been written — an empty
    # list WITH a note, never a fabricated history and never a 404:
    # the route exists, the lane just has no entries yet.
    app = edge.TwinAPI(M1_LOG, POLICIES,
                       audit_path="run/definitely-not-here.jsonl")
    status, payload = app.dispatch("GET", "/v1/audit", "ops")
    assert status == 200
    assert payload["entries"] == []
    assert payload["note"]


def test_audit_route_denials(app):
    # contractor's narrow grant does not reach it (default-deny)...
    status, payload = app.dispatch("GET", "/v1/audit", "contractor")
    assert status == 403 and "default deny" in payload["detail"]
    # ...and analytics is denied by name — human verdicts, same spirit as
    # findings (the deny test above pins the envelope; here the policy row):
    status, payload = app.dispatch("GET", "/v1/audit", "analytics")
    assert status == 403 and payload["action"] == "read:audit"
    # auditor reads it: "read" prefix covers read:audit.
    status, _ = app.dispatch("GET", "/v1/audit", "auditor")
    assert status == 200


def test_violation_ids_are_deterministic_and_append_stable(app):
    # O4: the audit lane records decisions against violation ids, so the
    # ids must be stable — same log, same ids; appending events may only
    # ADD numbered occurrences, never renumber existing ones. (kind,
    # subject) alone repeats: two failed inspections on one entity are
    # two violations. GIVEN one created entity and two failed
    # inspections of it (the fold validates entity refs against the
    # log's own entity index — a unit must exist before it can fail):
    created = (1, {"type": "entity_created", "event_id": "ent-1",
                   "at": "2026-05-01T07:55:00+00:00", "payload": {
                       "entity_id": "PIN-001", "kind": "pineapple",
                       "step": "quality", "order_id": "ORD-TEST"}})

    def rec(line, eid, at):
        return (line, {"type": "inspection_recorded", "event_id": eid,
                       "at": at, "payload": {
                           "gate": "fail", "entity_id": "PIN-001",
                           "step": "quality", "inspection_id": eid}})
    records = [created,
               rec(2, "insp-1", "2026-05-01T08:00:00+00:00"),
               rec(3, "insp-2", "2026-05-01T08:05:00+00:00")]

    # WHEN the alarms route folds them (twice — determinism):
    first = edge.read_alarms(records, app.tree, {})
    again = edge.read_alarms(records, app.tree, {})
    gate = [v for v in first["violations"] if v["kind"] == "gate_failed"]
    # THEN both occurrences exist, numbered per (kind, subject):
    assert [v["id"] for v in gate] == ["gate_failed:PIN-001#1",
                                       "gate_failed:PIN-001#2"]
    assert again["violations"] == first["violations"]

    # WHEN a LATER fold sees only the first failure (the log as it was):
    prefix = edge.read_alarms(records[:2], app.tree, {})
    # THEN the existing violation keeps its id — occurrences append:
    assert [v["id"] for v in prefix["violations"]
            if v["kind"] == "gate_failed"] == ["gate_failed:PIN-001#1"]


def test_kpis_route_answers_the_same_oracle_as_c3(app):
    status, payload = app.dispatch("GET", "/v1/kpis", "ops")
    assert status == 200
    assert payload["oee"]["oee"] == 1.0
    assert payload["gates"]["overall"] == {"passed": 80, "total": 80,
                                           "rate": 1.0}
    assert payload["cycle"]["order"]["production_minutes"] == 158.0


def test_as_of_takes_the_fold_prefix(app):
    status, payload = app.dispatch(
        "GET", "/v1/kpis", "ops", {"as_of": ["2026-12-25T08:28:00"]})
    assert status == 200
    # C3's hand-derived checkpoint: 25 units in the flow at 08:28.
    assert payload["wip"]["count"] == 25
    status, payload = app.dispatch(
        "GET", "/v1/machines", "ops", {"as_of": ["2026-12-25T08:28:00"]})
    assert status == 200
    assert payload["as_of"] == "2026-12-25T08:28:00"


def test_machines_route_is_the_c2_fold(app):
    status, payload = app.dispatch("GET", "/v1/machines", "ops")
    assert status == 200
    centers = payload["machines"]
    assert set(centers) == {"WC-RECV", "WC-QUAL", "WC-CUT", "WC-CANN",
                            "WC-PACK", "WC-LOAD"}
    # Clean shift: cycle_closed swept everything back to idle.
    assert all(m["state"] == "idle" for m in centers.values())
    # Mid-shift: WC-CUT was busy at 08:16.
    status, payload = app.dispatch(
        "GET", "/v1/machines", "ops",
        {"as_of": ["2026-12-25T08:16:00"], "machine": ["WC-CUT"]})
    assert status == 200
    assert list(payload["machines"]) == ["WC-CUT"]
    # Unknown machine: 404, not a silent empty.
    status, _ = app.dispatch("GET", "/v1/machines", "ops",
                             {"machine": ["WC-NOPE"]})
    assert status == 404


def test_lineage_reads_the_log_two_relationships_apart(app):
    status, payload = app.dispatch("GET", "/v1/entities/CAN-001", "ops")
    assert status == 200
    assert payload["parent"] == "PIN-001"        # lineage
    assert payload["packed_into"] == "BOXOUT-1"  # container — not parent
    status, payload = app.dispatch("GET", "/v1/lineage", "ops")
    assert status == 200
    assert payload["roots"] == ["BOXIN-01", "BOXIN-02",
                                "BOXOUT-1", "BOXOUT-2", "BOXOUT-3",
                                "BOXOUT-4"]
    def depth(t):
        return 1 + max((depth(c) for c in t["children"]), default=0)
    assert depth(payload["trees"][0]) == 3       # box_in -> pin -> can
    status, _ = app.dispatch("GET", "/v1/entities/PIN-999", "ops")
    assert status == 404


def test_result_caps_and_evidence(app):
    status, payload = app.dispatch(
        "GET", "/v1/events", "ops", {"limit": ["2"]})
    assert status == 200
    assert len(payload["events"]) == 2
    assert payload["truncated"] is True

    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["99999"]})
    assert payload["limit"] == edge.MAX_LIMIT    # clamped, not honored

    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["0"]})
    assert status == 400

    # Every 200 carries its evidence refs — the m1 discipline.
    for path in ("/v1/health", "/v1/kpis", "/v1/machines", "/v1/alarms",
                 "/v1/hierarchy", "/v1/telemetry"):
        status, payload = app.dispatch("GET", path, "ops")
        assert status == 200, path
        assert payload["evidence"]["events"] == 263, path
        assert payload["evidence"]["log"].endswith("events.jsonl")


def test_route_filters(app):
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"type": ["count_checked"]})
    assert status == 200
    assert len(payload["events"]) == 7
    assert all(r["type"] == "count_checked" for r in payload["events"])

    status, payload = app.dispatch("GET", "/v1/telemetry", "ops",
                                   {"zone": ["cold_store"]})
    assert status == 200
    assert [r["value"] for r in payload["telemetry"]] == [3.8, 4.1, 3.9]


def test_alarms_route_never_writes(tmp_path):
    findings = tmp_path / "findings.jsonl"
    scoped = edge.TwinAPI(M1_LOG, POLICIES, findings_path=findings)
    status, payload = scoped.dispatch("GET", "/v1/alarms", "ops")
    assert status == 200
    assert payload["violations"] == []          # clean shift
    assert not findings.exists()                 # the surface writes nothing


def test_empty_log_refuses_to_serve(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    with pytest.raises(edge.ApiError, match="empty log"):
        edge.TwinAPI(empty, POLICIES)


# ---------------------------------------------------------------------------
# MCP edge — read-only by construction, policy checked BEFORE handlers
# ---------------------------------------------------------------------------
def _call(name, arguments=None, subject="ops", app=None):
    app = app or edge.TwinAPI(M1_LOG, POLICIES)
    return mcp_server.handle_message(app, POLICIES, subject, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}}})


def test_tool_surface_is_ten_reads():
    names = [s["name"] for s in mcp_server.TOOL_SCHEMAS]
    assert len(names) == 10
    assert all(n.startswith("get_") for n in names)
    assert set(names) == set(mcp_server.TOOL_ACTIONS) == \
        set(mcp_server.HANDLERS)
    # Every action in the table is a read — there is no write vocabulary.
    assert all(a.startswith("read:") for a in
               mcp_server.TOOL_ACTIONS.values())


def test_no_write_path_exists(app):
    # Write-shaped names — m1's tools included — land on "unknown tool".
    for name in ("report_finding", "resolve_escalation", "emit_event",
                 "write_kpis", "delete_events"):
        resp = _call(name, app=app)
        assert resp["result"]["isError"] is True
        assert "unknown tool" in resp["result"]["content"][0]["text"]
        assert "read-only by design" in resp["result"]["content"][0]["text"]


def test_policy_denial_happens_before_the_handler(app, monkeypatch):
    # The sentinel: if the handler runs at all, the test explodes.
    def sentinel(*args, **kwargs):
        raise AssertionError("handler ran despite a policy denial")

    with monkeypatch.context() as mp:
        mp.setitem(mcp_server.HANDLERS, "get_kpis", sentinel)
        resp = _call("get_kpis", subject="contractor", app=app)
        assert resp["result"]["isError"] is True
        assert "policies.json" in resp["result"]["content"][0]["text"]
    # Sentinel gone with the context: ops (allowed) gets the real handler.
    resp = _call("get_kpis", subject="ops", app=app)
    assert resp["result"]["isError"] is False


def test_handshake_is_ungated_but_data_is_not(app):
    for method in ("initialize", "tools/list"):
        resp = mcp_server.handle_message(app, POLICIES, "intruder",
                                         {"jsonrpc": "2.0", "id": 1,
                                          "method": method})
        assert "result" in resp          # what the server IS, not data
    # The same anonymous subject is denied every data call.
    for tool in mcp_server.TOOL_ACTIONS:
        resp = _call(tool, subject="intruder", app=app)
        assert resp["result"]["isError"] is True


def test_mcp_results_carry_the_same_numbers_as_http(app):
    resp = _call("get_kpis", app=app)
    body = json.loads(resp["result"]["content"][0]["text"])
    assert body["oee"]["oee"] == 1.0
    assert body["evidence"]["events"] == 263

    resp = _call("get_state", {"machine": "WC-CUT"}, app=app)
    body = json.loads(resp["result"]["content"][0]["text"])
    assert list(body["machines"]) == ["WC-CUT"]

    resp = _call("get_events", {"limit": 1}, app=app)
    body = json.loads(resp["result"]["content"][0]["text"])
    assert body["truncated"] is True


def test_stdio_wire_survives_garbage(app):
    # The m1 discipline: one bad request must not take the wire down.
    lines = [
        "not json at all",
        "[1,2,3]",                                        # valid JSON, not object
        json.dumps({"jsonrpc": "2.0", "id": 7,
                    "method": "nonexistent/method"}),
        json.dumps({"jsonrpc": "2.0",
                    "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 8, "method": "initialize"}),
    ]
    out = io.StringIO()
    mcp_server.serve(app, POLICIES, "ops",
                     stdin=io.StringIO("\n".join(lines) + "\n"), stdout=out)
    responses = [json.loads(line) for line in out.getvalue().splitlines()]
    # The notification produced NO response (JSON-RPC discipline) — four
    # requests in, four lines out, the loop never died.
    codes = [r.get("error", {}).get("code") for r in responses]
    assert codes == [-32700, -32600, -32601, None]
    assert responses[-1]["result"]["protocolVersion"] == \
        mcp_server.PROTOCOL_VERSION


def test_mcp_cli_refuses_a_subjectless_session(tmp_path, monkeypatch):
    # A subjectless session is anonymous; anonymous is default-deny;
    # the CLI refuses to start one instead of serving a denied stub.
    monkeypatch.delenv("M4_SUBJECT", raising=False)
    rc = mcp_server.main(["serve", "--events", str(M1_LOG)])
    assert rc == 1
    rc = mcp_server.main(["serve", "--events", str(tmp_path / "nope.jsonl"),
                          "--subject", "ops"])
    assert rc == 1

# ---------------------------------------------------------------------------
# record contract + log liveness — the review's two traps, pinned
# ---------------------------------------------------------------------------
def _write_log(tmp_path, records):
    log = tmp_path / "events.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in records),
                   encoding="utf-8")
    return log


def test_record_missing_a_field_is_refused_at_load_naming_the_line(tmp_path):
    # A record that parses as JSON but lacks a field the readers index is
    # corruption, not a record: served, it turns every read into a 404 'at'
    # that blames the caller's path. Refuse at load, naming the line.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
        {"event_id": "EV-2", "type": "telemetry_read", "payload": {}},
    ])
    with pytest.raises(edge.ApiError) as excinfo:
        edge.TwinAPI(log, POLICIES)
    assert ":2:" in str(excinfo.value)        # the offending line, named
    assert "'at'" in str(excinfo.value)       # the offending field, named


def test_unparseable_at_is_refused_at_load(tmp_path):
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read", "at": "not-a-time",
         "payload": {}},
    ])
    with pytest.raises(edge.ApiError):
        edge.TwinAPI(log, POLICIES)


def test_garbage_time_params_are_refused_400_naming_the_offender(app):
    status, payload = app.dispatch(
        "GET", "/v1/events", "ops", {"since": ["last tuesday"]})
    assert status == 400
    assert "since" in payload["detail"]

    status, payload = app.dispatch(
        "GET", "/v1/kpis", "ops", {"as_of": ["yesterday-ish"]})
    assert status == 400
    assert "as_of" in payload["detail"]


def test_time_filters_compare_instants_not_strings():
    # "06:00+01:00" IS 05:00 UTC — earlier than 05:30, yet it sorts AFTER
    # it as text. String comparison lies; instant comparison does not.
    rec = (1, {"event_id": "EV-1", "type": "telemetry_read",
               "at": "2026-12-25T06:00:00+01:00", "payload": {}})
    # as_of 05:30 UTC: the 05:00-UTC record is IN the prefix (string
    # compare would have dropped it).
    assert edge._prefix([rec], "2026-12-25T05:30:00") == [rec]
    # as_of 04:30 UTC: the record is NOT yet known.
    assert edge._prefix([rec], "2026-12-25T04:30:00") == []


def test_telemetry_since_filters_by_instant(tmp_path):
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00+01:00",       # 05:00 UTC
         "payload": {"ts": "2026-12-25T06:00:00+01:00",
                     "metric": "temp_c", "value": 3.8}},
    ])
    app = edge.TwinAPI(log, POLICIES)
    # since 05:30 UTC: the 05:00-UTC reading is excluded — string
    # comparison would have (wrongly) kept it.
    status, payload = app.dispatch(
        "GET", "/v1/telemetry", "ops",
        {"since": ["2026-12-25T05:30:00"]})
    assert status == 200
    assert payload["telemetry"] == []
    # since 04:30 UTC: it is in.
    status, payload = app.dispatch(
        "GET", "/v1/telemetry", "ops",
        {"since": ["2026-12-25T04:30:00"]})
    assert len(payload["telemetry"]) == 1


def test_log_append_is_visible_without_a_restart(tmp_path):
    # The edge used to serve a snapshot frozen at startup: health lied
    # about what the twin knew, and an append was invisible until
    # restart. The log is alive — re-read on change.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
    ])
    app = edge.TwinAPI(log, POLICIES)
    status, payload = app.dispatch("GET", "/v1/health", "ops")
    assert payload["events"] == 1

    with log.open("a") as fh:
        fh.write(json.dumps({"event_id": "EV-2", "type": "telemetry_read",
                             "at": "2026-12-25T06:01:00",
                             "payload": {}}) + "\n")
    status, payload = app.dispatch("GET", "/v1/health", "ops")
    assert status == 200
    assert payload["events"] == 2


def test_a_rotten_append_keeps_the_last_good_snapshot(tmp_path, capsys):
    # Dirt is data, not a takedown: a log that grew into corruption does
    # not kill the surface — the last validated snapshot keeps serving,
    # and the refusal is announced on stderr, once per change.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
    ])
    app = edge.TwinAPI(log, POLICIES)
    with log.open("a") as fh:
        fh.write(json.dumps({"event_id": "EV-2", "type": "telemetry_read",
                             "at": "yesterday-ish", "payload": {}}) + "\n")

    status, payload = app.dispatch("GET", "/v1/health", "ops")
    assert status == 200
    assert payload["events"] == 1        # the last good snapshot, on duty
    assert "refused" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# /v1/perception-health — the O1 scope change (Mike-approved): the health
# doc was a CLI artifact; the operator surface needs it over /v1/. Same
# pure fold (health.health_doc), one derivation, two surfaces.
# ---------------------------------------------------------------------------
M3_INGEST = APP_DIR.parent / "milestone-3-app" / "run" / "ingest.jsonl"


@pytest.fixture(scope="module")
def app_ingest():
    return edge.TwinAPI(M1_LOG, POLICIES,
                        findings_path=APP_DIR / "run" / "findings.jsonl",
                        ingest_path=M3_INGEST)


def _last_ingest_epoch() -> float:
    """The newest 'at' in the committed ingest stream — the trichotomy's
    reference instant, derived, not hardcoded."""
    from datetime import datetime, timezone

    newest = None
    for line in M3_INGEST.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        dt = datetime.fromisoformat(rec["at"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        newest = dt if newest is None or dt > newest else newest
    assert newest is not None
    return newest.timestamp()


def test_perception_route_serves_the_health_doc(app_ingest):
    last = _last_ingest_epoch()
    # GIVEN the committed m3 ingest stream, evaluated 10s after its last
    # event (inside the silence threshold):
    status, doc = app_ingest.dispatch(
        "GET", "/v1/perception-health", "ops", query={"t": [str(last + 10)]})
    # THEN the doc is m4-health's doc: states, gaps, the pure fold's fields.
    assert status == 200
    assert doc["log"].endswith("ingest.jsonl")
    cam = doc["sources"]["CAM-224"]
    assert cam["state"] == "online"
    assert cam["silent_for_s"] == 10.0
    # AND the schema stamp names the era instead of guessing: the committed
    # stream predates the versioning seam — every record untagged, stale
    # visible, never hidden.
    assert doc["schema"]["stale"] is True
    assert doc["schema"]["untagged"] > 0


def test_perception_route_is_scrub_safe(app_ingest):
    last = _last_ingest_epoch()
    # Same log, same doc function, two fixed instants: one hour past the
    # last event the silence-derived camera_offline appears — the state is
    # a function of (log, t), never of when you asked.
    _, stale = app_ingest.dispatch(
        "GET", "/v1/perception-health", "ops",
        query={"t": [str(last + 3600)]})
    assert stale["sources"]["CAM-224"]["state"] == "camera_offline"
    assert (stale["sources"]["CAM-224"]["reason"]
            == "silence_threshold")
    assert stale["sources"]["CAM-224"]["silent_for_s"] == 3600.0


def test_perception_route_503s_without_an_ingest_log(app):
    # The `app` fixture has no --ingest-log: unknown is not healthy.
    status, payload = app.dispatch("GET", "/v1/perception-health", "ops")
    assert status == 503
    assert "--ingest-log" in payload["detail"]


def test_perception_route_denies_contractor_with_the_policy_cited(app_ingest):
    # The narrow grant must NOT widen: contractor keeps raw log + liveness,
    # and derived perception state falls through to default-deny.
    status, payload = app_ingest.dispatch(
        "GET", "/v1/perception-health", "contractor")
    assert status == 403
    assert "read:perception" in payload["action"]
    assert "policies.json" in payload["detail"]


def test_perception_route_refuses_bad_query_params(app_ingest):
    status, payload = app_ingest.dispatch(
        "GET", "/v1/perception-health", "ops", query={"t": ["banana"]})
    assert status == 400
    assert "epoch seconds" in payload["detail"]

    status, _ = app_ingest.dispatch(
        "GET", "/v1/perception-health", "ops", query={"silence": ["-5"]})
    assert status == 400


# ---------------------------------------------------------------------------
# /v1/layout — the O2 scope change (Mike-approved): the floor geometry over
# /v1/. The m2 viewer served the layout contract at /layout.json; the
# operator surface needs it from the twin like everything else. Static
# geometry: no log fold, no ingest dependency — always available, and the
# jitter parity oracle holds because the client reproduces offsets from
# THIS contract's jitterExtent, not a hard-coded copy.
# ---------------------------------------------------------------------------
def test_layout_route_serves_the_contract(app):
    status, layout = app.dispatch("GET", "/v1/layout", "ops")
    assert status == 200
    # The contract's shape — zones + kind colours + step map + jitter + floor.
    assert set(layout) == {
        "zones", "kindColors", "stepZone", "jitterExtent", "floor"}
    # The jitter extent is zones.py's single number — the served contract
    # and the jitter math cannot drift apart.
    assert layout["jitterExtent"] == edge.zones.JITTER_EXTENT
    floor = layout["floor"]
    assert set(floor) == {"rooms", "doors", "doorWidth", "conveyor"}
    # Every zone: id + plan coords + a #rrggbb colour. The client draws
    # from this and never re-derives geometry.
    for z in layout["zones"]:
        assert set(z) == {"id", "x", "y", "color"}
        assert z["color"].startswith("#") and len(z["color"]) == 7
    # Rooms carry the plan frame + the label + the step they host, so the
    # floor makes all 12 steps legible.
    for r in floor["rooms"]:
        assert {"id", "x0", "y0", "x1", "y1", "color",
                "label", "steps"} <= set(r)
    # Doors name the two rooms they join; conveyor endpoints are {x, y}.
    for d in floor["doors"]:
        assert set(d) == {"a", "b", "x", "y"}
    for p in floor["conveyor"]:
        assert set(p) == {"x", "y"}


def test_layout_route_denies_contractor_with_the_policy_cited(app):
    # Floor geometry is derived plant knowledge — the contractor's narrow
    # "raw log + liveness only" grant does not reach it. Denial cites the row.
    status, payload = app.dispatch("GET", "/v1/layout", "contractor")
    assert status == 403
    assert "read:layout" in payload["action"]


def test_layout_route_is_static_geometry_not_a_log_fold(app):
    # No evidence stamp: layout is the twin's own geometry, not a fold of
    # the record — the same discipline as read_hierarchy. And it needs no
    # ingest log (unlike perception-health), so it answers 200 even on the
    # bare `app` fixture.
    status, layout = app.dispatch("GET", "/v1/layout", "ops")
    assert status == 200
    assert "evidence" not in layout
