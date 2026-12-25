"""M3 gates — cross-step watchdog, MCP tools, agent-loop demo.

Real sqlite files, real event logs, no mocks (MISSION non-negotiable).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from milestone_1_app import scenarios
from milestone_1_app.mcp_server import handle_message, TOOL_SCHEMAS, HANDLERS
from milestone_1_app.process import run_cycle
from milestone_1_app.store import Store
from milestone_1_app.watchdog import scan_once, scan_violations, CHECKS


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
        [sys.executable, "-m", "milestone_1_app.mcp_server",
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