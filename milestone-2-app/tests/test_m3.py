"""M3 gates — cross-step watchdog, MCP tools, agent-loop demo.

Real sqlite files, real event logs, no mocks (MISSION non-negotiable).
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from milestone_2_app import scenarios
from milestone_2_app.mcp_server import (
    handle_message, serve, TOOL_SCHEMAS, HANDLERS,
)
from milestone_2_app.process import run_cycle
from milestone_2_app.store import Store
from milestone_2_app.watchdog import scan_once, scan_violations, CHECKS


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "plant.db", tmp_path / "events.jsonl")
    yield s
    s.close()


def _run(store, scenario, seed=42):
    return run_cycle(store, scenario=scenario, seed=seed)


def _findings(store, **filters):
    sql = "SELECT * FROM findings WHERE 1=1"
    params = []
    for k, v in filters.items():
        sql += f" AND {k} = ?"
        params.append(v)
    return [dict(r) for r in store.query(sql, params)]


def _escalations(store, **filters):
    sql = "SELECT * FROM escalations WHERE 1=1"
    params = []
    for k, v in filters.items():
        sql += f" AND {k} = ?"
        params.append(v)
    return [dict(r) for r in store.query(sql, params)]


def _log_events(store, event_type):
    with store.events_path.open() as fh:
        return [json.loads(line) for line in fh if line.strip()
                and f'"{event_type}"' in line]


# --- cross-step injections: per-step gates stay silent ----------------------

def test_ts_desync_passes_all_per_step_gates(store):
    """Every count boundary reconciles; no process findings or escalations."""
    _run(store, "ts_desync")
    # All counts delta == 0
    rows = store.query("SELECT step, order_id, expected, counted, delta FROM counts")
    for r in rows:
        assert r["delta"] == 0, f"count mismatch at {r['step']}: {dict(r)}"
    # No process-sourced findings
    assert _findings(store, source="process") == []
    # No escalations (all gates passed)
    assert _escalations(store) == []


def test_cold_drift_passes_all_per_step_gates(store):
    """Warming stays inside the cold-chain window; per-step excursion gate silent."""
    _run(store, "cold_drift")
    rows = store.query("SELECT step, order_id, expected, counted, delta FROM counts")
    for r in rows:
        assert r["delta"] == 0, f"count mismatch at {r['step']}: {dict(r)}"
    assert _findings(store, source="process") == []
    assert _escalations(store) == []


# --- watchdog detects what per-step gates cannot ----------------------------

def test_ts_desync_detected_only_by_watchdog(store):
    _run(store, "ts_desync")
    findings = scan_once(store)
    assert len(findings) == 1
    f = findings[0]
    assert f["kind"] == "timing_desync"
    assert f["subject"] == "CAN-003"
    assert f["check"] == "timing_plausibility"
    # Evidence refs in sentence
    assert "CAN-003" in f["sentence"]
    assert "PIN-003" in f["sentence"]
    # Escalation created and linked
    escs = _escalations(store, finding_id=f["finding_id"])
    assert len(escs) == 1
    assert escs[0]["status"] == "open"
    assert escs[0]["severity"] == "high"


def test_cold_drift_detected_only_by_watchdog(store):
    _run(store, "cold_drift")
    findings = scan_once(store)
    assert len(findings) == 1
    f = findings[0]
    assert f["kind"] == "telemetry_quality_drift"
    assert f["subject"] == "cold_store"
    assert f["check"] == "telemetry_quality_correlation"
    assert f["severity"] == "medium"
    # Evidence: 6 drift units
    ev = json.loads(f["evidence_json"]) if "evidence_json" in f else f["evidence"]
    assert ev.get("drift_count", 0) == 6 or f.get("fields", {}).get("drift_count") == 6


def test_clean_run_watchdog_silent(store):
    _run(store, "clean")
    findings = scan_once(store)
    assert findings == []


# --- dedup and sidecar invariants -------------------------------------------

def test_dedup_same_violation_not_reported_twice(store):
    _run(store, "ts_desync")
    first = scan_once(store)
    assert len(first) == 1
    second = scan_once(store)
    assert second == []  # already known


def _plant_timing_pair(store, *, n):
    """Plant one timing_plausibility violation straight into SQL.

    check_timing is pure SQL over entities + inspections, so a planted pair
    is indistinguishable from an emitted one: no fabricated events, the
    canonical log stays clean until the watchdog itself emits. The
    zero-sequence event_id stamp keeps horizon math honest -- these rows are
    fixtures, not log.
    """
    order, pin, can = f"ORD-{n}", f"PIN-{n}", f"CAN-{n}"
    store.conn.execute(
        "INSERT INTO orders (order_id, customer, product, qty_cans, qty_boxes,"
        " placed_at, event_id)"
        " VALUES (?, 'plant-test', 'cans', 0, 0,"
        " '2026-03-01T00:00:00+00:00', 'EV-000000')", (order,))
    store.conn.execute(
        "INSERT INTO entities (entity_id, kind, order_id, parent_id,"
        " current_step, created_at, event_id)"
        " VALUES (?, 'pineapple', ?, NULL, 'cut',"
        " '2026-03-01T02:00:00+00:00', 'EV-000000')", (pin, order))
    store.conn.execute(
        "INSERT INTO entities (entity_id, kind, order_id, parent_id,"
        " current_step, created_at, event_id)"
        " VALUES (?, 'can', ?, ?, 'canning',"
        " '2026-03-01T03:00:00+00:00', 'EV-000000')", (can, order, pin))
    store.conn.execute(
        "INSERT INTO inspections (inspection_id, entity_id, step, model,"
        " inspected_at, event_id) VALUES (?, ?, 'cut', 'cv_cut',"
        " '2026-03-01T02:30:00+00:00', 'EV-000000')", (f"INSP-CUT-{n}", pin))
    # Canned 90 min before the fruit was cut -> timing_desync.
    store.conn.execute(
        "INSERT INTO inspections (inspection_id, entity_id, step, model,"
        " inspected_at, event_id) VALUES (?, ?, 'canning', 'cv_quality',"
        " '2026-03-01T01:00:00+00:00', 'EV-000000')", (f"INSP-CAN-{n}", can))
    store.conn.commit()


def test_watchdog_two_pass_ids_do_not_collide_and_replay_survives(store, tmp_path):
    """The REVIEW.md fault line: len-based ids reused across passes,
    collided on the escalations PRIMARY KEY mid-emit, and poisoned
    replay() -- the documented recovery path -- forever."""
    # GIVEN two violations on the floor:
    _plant_timing_pair(store, n=900)
    _plant_timing_pair(store, n=901)

    # WHEN pass 1 reports both, then a new violation arrives and pass 2 runs:
    first = scan_once(store)
    _plant_timing_pair(store, n=902)
    second = scan_once(store)

    # THEN ids never repeat: pass 1 issues 001+002 back-to-back (the old
    # scheme skipped to 003 -- len(sidecar) grows as the pass appends), and
    # pass 2 gets 003 instead of colliding with one already issued:
    assert [f["finding_id"] for f in first] == ["FND-W-001", "FND-W-002"]
    assert [f["finding_id"] for f in second] == ["FND-W-003"]
    sidecar = [json.loads(line) for line in
               store.findings_path.read_text().splitlines() if line.strip()]
    assert sorted(r["finding_id"] for r in sidecar) == \
        ["FND-W-001", "FND-W-002", "FND-W-003"]

    # THEN every escalation landed in SQL, exactly once (the old collision
    # died here: escalation_opened appended to the log, projector hit the
    # escalations PRIMARY KEY, log and projection diverged):
    assert [r["escalation_id"] for r in
            store.query("SELECT escalation_id FROM escalations"
                        " ORDER BY escalation_id")] == \
        ["ESC-W-001", "ESC-W-002", "ESC-W-003"]

    # AND the recovery path the collision poisoned still rebuilds the store
    # from the canonical log:
    s2 = Store(tmp_path / "plant2.db", store.events_path)
    s2.replay()
    assert [r["escalation_id"] for r in
            s2.query("SELECT escalation_id FROM escalations"
                     " ORDER BY escalation_id")] == \
        ["ESC-W-001", "ESC-W-002", "ESC-W-003"]
    s2.close()


def test_sidecar_append_only_and_synced(store):
    _run(store, "ts_desync")
    scan_once(store)
    # Sidecar exists and has one line
    sidecar = store.findings_path
    assert sidecar.exists()
    lines = [l for l in sidecar.read_text().splitlines() if l.strip()]
    assert len(lines) == 1
    # SQL findings table mirrors sidecar
    rows = _findings(store, source="watchdog")
    assert len(rows) == 1
    assert rows[0]["status"] == "open"
    assert rows[0]["event_id"] is None  # sidecar-mirrored


# --- resolution lifecycle ---------------------------------------------------

def test_resolve_escalation_closes_finding_and_escalation(store):
    _run(store, "ts_desync")
    scan_once(store)
    esc = _escalations(store)[0]
    finding = _findings(store)[0]
    # Resolve via MCP tool (real store, real events)
    result = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "resolve_escalation", "arguments": {
            "escalation_id": esc["escalation_id"],
            "resolution": "Feed NTP re-synced; records annotated.",
            "resolved_by": "human",
        }}
    })
    payload = json.loads(result["result"]["content"][0]["text"])
    assert payload["status"] == "resolved"
    assert payload["finding_id"] == finding["finding_id"]
    # Events in log
    assert _log_events(store, "escalation_resolved")
    assert _log_events(store, "finding_resolved")
    # Store of record updated
    esc_after = _escalations(store)[0]
    assert esc_after["status"] == "resolved"
    assert esc_after["resolved_by"] == "human"
    finding_after = _findings(store)[0]
    assert finding_after["status"] == "resolved"
    assert finding_after["resolved_by"] == "human"


def test_resolved_finding_survives_resync(store):
    """Sidecar still says 'open'; event-backed resolved status wins."""
    _run(store, "ts_desync")
    scan_once(store)
    esc = _escalations(store)[0]
    handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "resolve_escalation", "arguments": {
            "escalation_id": esc["escalation_id"],
            "resolution": "Closed.",
            "resolved_by": "human",
        }}
    })
    # Resync: sidecar still open, but SQL keeps resolved
    store.sync_findings()
    finding = _findings(store)[0]
    assert finding["status"] == "resolved"


def test_resolve_escalation_refusal_leaves_everything_open(store):
    """REVIEW.md: escalation_resolved was emitted BEFORE the linked-finding
    lookup, so "refusing to resolve blind" was a lie — the escalation was
    already resolved, and the agent's retry heard "already resolved". The
    refusal must fire before any emit."""
    _run(store, "ts_desync")
    scan_once(store)
    esc = _escalations(store)[0]
    # GIVEN the store of record missing the linked finding — the exact state
    # the guard exists for (no FK on escalations.finding_id, so the row can
    # legitimately vanish):
    store.conn.execute("DELETE FROM findings WHERE finding_id = ?",
                       (esc["finding_id"],))
    store.conn.commit()

    # WHEN resolution is attempted:
    resp = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "resolve_escalation", "arguments": {
            "escalation_id": esc["escalation_id"],
            "resolution": "Done.",
            "resolved_by": "human",
        }}
    })

    # THEN the refusal fires and NOTHING was resolved — no committed event,
    # no flipped status, retry gets the same honest error:
    assert resp["result"]["isError"] is True
    assert "refusing to resolve blind" in resp["result"]["content"][0]["text"]
    assert _escalations(store)[0]["status"] == "open"
    assert _log_events(store, "escalation_resolved") == []


# --- replay determinism -----------------------------------------------------

def test_replay_reproduces_store_row_for_row(tmp_path):
    """Two stores, same event log: entities, findings, escalations match."""
    db1 = tmp_path / "plant1.db"
    db2 = tmp_path / "plant2.db"
    events = tmp_path / "events.jsonl"
    s1 = Store(db1, events)
    _run(s1, "ts_desync")
    scan_once(s1)
    esc = _escalations(s1)[0]
    handle_message(s1, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "resolve_escalation", "arguments": {
            "escalation_id": esc["escalation_id"],
            "resolution": "Done.",
            "resolved_by": "human",
        }}
    })
    s1.close()

    s2 = Store(db2, events)
    s2.replay()
    # Compare key tables (s1 rows captured before close would be cleaner,
    # but s1 is closed; re-open it read-only for the comparison)
    s1b = Store(db1, events)
    for table in ("entities", "inspections", "counts", "escalations", "findings"):
        rows1 = [dict(r) for r in s1b.query(f"SELECT * FROM {table} ORDER BY 1,2")]
        rows2 = [dict(r) for r in s2.query(f"SELECT * FROM {table} ORDER BY 1,2")]
        assert rows1 == rows2, f"{table} mismatch"
    s1b.close()
    s2.close()


# --- MCP surface -------------------------------------------------------------

def test_mcp_tools_exactly_ten():
    assert len(TOOL_SCHEMAS) == 10
    names = {t["name"] for t in TOOL_SCHEMAS}
    assert len(names) == 10  # no duplicates
    assert "get_entity" in names
    assert "report_finding" in names
    assert "resolve_escalation" in names


def test_mcp_initialize_and_list(store):
    resp = handle_message(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert resp["result"]["protocolVersion"]
    assert "serverInfo" in resp["result"]
    resp = handle_message(store, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = resp["result"]["tools"]
    assert len(tools) == 10


def test_mcp_unknown_tool_error(store):
    resp = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "nonexistent", "arguments": {}}
    })
    assert resp["result"]["isError"] is True
    assert "unknown tool" in resp["result"]["content"][0]["text"].lower()


def test_mcp_report_finding(store):
    result = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "report_finding", "arguments": {
            "sentence": "Manual observation: anomaly at step X.",
            "evidence": {"note": "operator report"},
        }}
    })
    payload = json.loads(result["result"]["content"][0]["text"])
    assert payload["source"] == "agent"
    assert payload["finding_id"].startswith("FND-A-")
    # Sidecar appended
    assert store.findings_path.exists()
    lines = store.findings_path.read_text().splitlines()
    assert len(lines) >= 1
    # SQL mirrored
    rows = _findings(store, source="agent")
    assert len(rows) == 1
    assert rows[0]["sentence"] == "Manual observation: anomaly at step X."


def test_mcp_report_finding_never_reuses_watchdog_id(store):
    """REVIEW.md: line-count numbering minted FND-W-003 while the sidecar
    already held FND-W-001 + FND-W-003, and sync_findings' ON CONFLICT DO
    UPDATE then silently replaced the original watchdog finding. Max-per-
    prefix skips past every existing id instead."""
    # GIVEN a watchdog-written sidecar with skipping numbering:
    store.findings_path.parent.mkdir(parents=True, exist_ok=True)
    for fid, sentence in (("FND-W-001", "First watchdog finding."),
                          ("FND-W-003", "Third watchdog finding.")):
        with store.findings_path.open("a") as fh:
            fh.write(json.dumps({
                "finding_id": fid, "source": "watchdog",
                "sentence": sentence,
                "evidence": {"check": "timing_plausibility"},
                "reported_at": "2026-03-01T00:00:00+00:00",
                "status": "open",
            }, sort_keys=True) + "\n")
    store.sync_findings()

    # WHEN the agent reports as watchdog (the tool schema allows it):
    handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "report_finding", "arguments": {
            "sentence": "Agent relay: another watchdog-shaped finding.",
            "source": "watchdog",
        }}
    })

    # THEN the new id skips past the max, and the original rows stand:
    rows = {r["finding_id"]: r for r in _findings(store)}
    assert set(rows) == {"FND-W-001", "FND-W-003", "FND-W-004"}
    assert rows["FND-W-003"]["sentence"] == "Third watchdog finding."
    assert rows["FND-W-004"]["sentence"] == \
        "Agent relay: another watchdog-shaped finding."


def test_mcp_resolve_escalation_unknown_id(store):
    resp = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "resolve_escalation", "arguments": {
            "escalation_id": "ESC-999",
            "resolution": "Doesn't matter.",
        }}
    })
    assert resp["result"]["isError"] is True
    assert "no escalation" in resp["result"]["content"][0]["text"].lower()


def test_mcp_wire_survives_malformed_input(store):
    """REVIEW.md: a valid-JSON non-object line ([1,2,3], "hello") crashed
    msg.get in handle_message and killed the server process; anything a
    handler raises beyond ValueError/LookupError took the wire down too.
    Both become error responses now — and the loop keeps serving."""
    stream = [
        "[1, 2, 3]\n",                                            # not an object
        '{"id": 1, "method": "tools/call", "params": "boom"}\n',  # AttributeError inside
        "not json at all\n",                                      # parse error
        '{"id": 2, "method": "initialize", "params": {}}\n',      # still alive?
    ]
    out = io.StringIO()
    serve(store, stdin=stream, stdout=out)
    resps = [json.loads(line) for line in out.getvalue().splitlines()]
    # THEN each malformed line gets its proper error code:
    assert [r["error"]["code"] for r in resps[:3]] == [-32600, -32603, -32700]
    assert resps[1]["id"] == 1  # the request id survives the catch-all
    # AND the server is still serving after all three:
    assert resps[3]["result"]["serverInfo"]["name"]


# --- watchdog checks are pure SQL (no side effects) -------------------------

def test_watchdog_checks_read_only(store):
    """scan_violations does not write to the store."""
    _run(store, "ts_desync")
    before_findings = len(_findings(store))
    before_events = store.events_path.stat().st_size
    violations = scan_violations(store)
    after_findings = len(_findings(store))
    after_events = store.events_path.stat().st_size
    assert len(violations) >= 1  # ts_desync caught
    assert before_findings == after_findings
    assert before_events == after_events


def test_mcp_result_caps(store):
    """List tools are capped: caller limit, truncated flag, invalid rejected."""
    _run(store, "clean")
    resp = handle_message(store, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "get_inspections", "arguments": {"limit": 5}}
    })
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert len(payload["inspections"]) == 5
    assert payload["truncated"] is True  # a clean run has far more than 5
    resp = handle_message(store, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "get_inspections", "arguments": {"limit": 0}}
    })
    assert resp["result"]["isError"] is True


# --- end-to-end stdio (subprocess) ------------------------------------------

def test_mcp_server_stdio_e2e(tmp_path):
    """Spawn real server, initialize, list tools, get_findings."""
    db = tmp_path / "plant.db"
    events = tmp_path / "events.jsonl"
    s = Store(db, events)
    _run(s, "clean")
    s.close()

    proc = subprocess.Popen(
        [sys.executable, "-m", "milestone_2_app.mcp_server",
         "--run-dir", str(tmp_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        # initialize
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}
        }) + "\n")
        proc.stdin.flush()
        resp = json.loads(proc.stdout.readline())
        assert resp["result"]["protocolVersion"]

        # tools/list
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}
        }) + "\n")
        proc.stdin.flush()
        resp = json.loads(proc.stdout.readline())
        assert len(resp["result"]["tools"]) == 10

        # get_findings (clean run: empty)
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "get_findings", "arguments": {"status": "open"}}
        }) + "\n")
        proc.stdin.flush()
        resp = json.loads(proc.stdout.readline())
        payload = json.loads(resp["result"]["content"][0]["text"])
        assert payload["findings"] == []
    finally:
        proc.stdin.close()
        proc.wait(timeout=5)