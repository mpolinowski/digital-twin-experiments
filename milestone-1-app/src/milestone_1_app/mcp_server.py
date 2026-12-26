"""Hand-rolled stdio MCP server (M3): exactly 10 tools, no SDK, no framework.

Pattern source: netops_iot_alarmserver_agent/mcp_evidence.py (evidence-first
tool results) and the MISSION tree ("hand-rolled stdio MCP, 10 tools").
Wire protocol: newline-delimited JSON-RPC 2.0 over stdin/stdout, MCP
protocol version 2024-11-05. Stdlib only — the point of M3 is that the tool
surface IS the boundary, hand-built and auditable.

The split is deliberate (MISSION): eight READ tools the agent may call
freely, two WRITE tools that change the store of record and are therefore
explicit:

  read   get_entity, get_lineage, get_inspections, get_inspection,
         get_counts, get_escalations, get_findings, get_telemetry
  write  report_finding        -> append to the findings sidecar (the
                                  agent's only write path for findings)
         resolve_escalation    -> escalation_resolved (+ finding_resolved
                                  when the escalation carries a finding_id):
                                  the human decision, event-sourced like
                                  everything else.

Run it:  python -m milestone_1_app.mcp_server --run-dir run-m3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .store import next_sidecar_id

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "milestone-1-plant", "version": "0.3.0"}

# --------------------------------------------------------------------------
# tool schemas — the advertised surface (10, no more, no less)
# --------------------------------------------------------------------------

def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props,
            "required": required or []}

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "get_entity",
        "description": "One entity row plus its parent and direct children "
                       "from the lineage tree.",
        "inputSchema": _schema({"entity_id": {"type": "string",
                                              "description": "entity id"}},
                               ["entity_id"]),
    },
    {
        "name": "get_lineage",
        "description": "The lineage tree (box_in -> pineapple -> can -> "
                       "box_out). Without entity_id returns every root; with "
                       "one, the subtree rooted there.",
        "inputSchema": _schema({"entity_id": {"type": "string"}}),
    },
    {
        "name": "get_inspections",
        "description": "Inspection rows, optionally filtered by entity or "
                       "step.",
        "inputSchema": _schema({"entity_id": {"type": "string"},
                                "step": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "get_inspection",
        "description": "A single inspection: by inspection_id, or by "
                       "entity_id (+ optional step).",
        "inputSchema": _schema({"inspection_id": {"type": "string"},
                                "entity_id": {"type": "string"},
                                "step": {"type": "string"}}),
    },
    {
        "name": "get_counts",
        "description": "Count boundaries (expected vs counted), optionally "
                       "filtered by step or order.",
        "inputSchema": _schema({"step": {"type": "string"},
                                "order_id": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "get_escalations",
        "description": "Escalations, optionally filtered by status or "
                       "finding_id, joined with the finding they report.",
        "inputSchema": _schema({"status": {"type": "string"},
                                "finding_id": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "get_findings",
        "description": "Findings (process, watchdog, agent), optionally "
                       "filtered by status or source, with resolution info.",
        "inputSchema": _schema({"status": {"type": "string"},
                                "source": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "get_telemetry",
        "description": "Sensor telemetry rows, optionally filtered by zone, "
                       "metric or a lower ts bound.",
        "inputSchema": _schema({"zone": {"type": "string"},
                                "metric": {"type": "string"},
                                "since": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "report_finding",
        "description": "WRITE: append a finding to the findings sidecar "
                       "(the agent's only write path for findings) and "
                       "mirror it into SQL. Never writes the event log.",
        "inputSchema": _schema({"sentence": {"type": "string"},
                                "evidence": {"type": "object"},
                                "source": {"type": "string",
                                           "enum": ["agent", "watchdog",
                                                    "process", "injection"],
                                           "default": "agent"}},
                               ["sentence"]),
    },
    {
        "name": "resolve_escalation",
        "description": "WRITE: record the human (or agent) decision on an "
                       "open escalation: escalation_resolved event, plus "
                       "finding_resolved when the escalation carries a "
                       "finding_id. Closes both rows in the store of record.",
        "inputSchema": _schema({"escalation_id": {"type": "string"},
                                "resolution": {"type": "string"},
                                "resolved_by": {"type": "string",
                                                "enum": ["agent", "human"],
                                                "default": "human"}},
                               ["escalation_id", "resolution"]),
    },
]

READ_TOOLS = frozenset(s["name"] for s in TOOL_SCHEMAS)
WRITE_TOOLS = frozenset(("report_finding", "resolve_escalation"))


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _rows(store, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in store.query(sql, params)]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(store, table: str, key: str, value: str) -> dict | None:
    rows = _rows(store, f"SELECT * FROM {table} WHERE {key} = ?", (value,))
    return rows[0] if rows else None


# Result caps (read-only SQL discipline, the rag-experiments/postgresql
# pattern): list tools never return unbounded results. Default 200 rows,
# hard cap 1000, and the caller learns when a result was truncated.
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


def _limit(args: dict) -> int:
    try:
        limit = int(args.get("limit", DEFAULT_LIMIT))
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if limit <= 0:
        raise ValueError("limit must be positive")
    return min(limit, MAX_LIMIT)


def _capped(store, sql: str, params: list, limit: int) -> tuple[list[dict], bool]:
    """Fetch limit+1 rows so truncation is detected without a count query."""
    rows = _rows(store, sql + " LIMIT ?", tuple(params) + (limit + 1,))
    if len(rows) > limit:
        return rows[:limit], True
    return rows, False


# --------------------------------------------------------------------------
# read tools — pure SQL over the store of record
# --------------------------------------------------------------------------

def tool_get_entity(store, args: dict) -> dict:
    entity_id = args["entity_id"]
    entity = _get(store, "entities", "entity_id", entity_id)
    if entity is None:
        raise LookupError(f"no entity {entity_id}")
    parent = None
    if entity["parent_id"]:
        parent = _get(store, "entities", "entity_id", entity["parent_id"])
    children = _rows(store,
                     "SELECT * FROM entities WHERE parent_id = ?"
                     " ORDER BY entity_id", (entity_id,))
    packed = _rows(store,
                   "SELECT * FROM entities WHERE packed_into = ?"
                   " ORDER BY entity_id", (entity_id,))
    return {"entity": entity, "parent": parent, "children": children,
            "packed": packed}


def tool_get_lineage(store, args: dict) -> dict:
    def _tree(store, row: dict) -> dict:
        children = _rows(store,
                         "SELECT * FROM entities WHERE parent_id = ?"
                         " ORDER BY entity_id", (row["entity_id"],))
        return {**row, "children": [_tree(store, c) for c in children]}

    if args.get("entity_id"):
        root = _get(store, "entities", "entity_id", args["entity_id"])
        if root is None:
            raise LookupError(f"no entity {args['entity_id']}")
        return {"tree": _tree(store, root)}
    roots = _rows(store,
                  "SELECT * FROM entities WHERE parent_id IS NULL"
                  " ORDER BY entity_id")
    return {"trees": [_tree(store, r) for r in roots]}


def tool_get_inspections(store, args: dict) -> dict:
    sql = "SELECT * FROM inspections WHERE 1=1"
    params: list = []
    if args.get("entity_id"):
        sql += " AND entity_id = ?"
        params.append(args["entity_id"])
    if args.get("step"):
        sql += " AND step = ?"
        params.append(args["step"])
    limit = _limit(args)
    sql += " ORDER BY inspected_at, inspection_id"
    rows, truncated = _capped(store, sql, params, limit)
    return {"inspections": rows, "truncated": truncated, "limit": limit}


def tool_get_inspection(store, args: dict) -> dict:
    if args.get("inspection_id"):
        row = _get(store, "inspections", "inspection_id",
                   args["inspection_id"])
    elif args.get("entity_id"):
        sql = "SELECT * FROM inspections WHERE entity_id = ?"
        params: list = [args["entity_id"]]
        if args.get("step"):
            sql += " AND step = ?"
            params.append(args["step"])
        sql += " ORDER BY inspected_at LIMIT 1"
        rows = _rows(store, sql, tuple(params))
        row = rows[0] if rows else None
    else:
        raise ValueError("get_inspection needs inspection_id or entity_id")
    if row is None:
        raise LookupError("inspection not found")
    return {"inspection": row}


def tool_get_counts(store, args: dict) -> dict:
    sql = "SELECT * FROM counts WHERE 1=1"
    params: list = []
    if args.get("step"):
        sql += " AND step = ?"
        params.append(args["step"])
    if args.get("order_id"):
        sql += " AND order_id = ?"
        params.append(args["order_id"])
    limit = _limit(args)
    sql += " ORDER BY step"
    rows, truncated = _capped(store, sql, params, limit)
    return {"counts": rows, "truncated": truncated, "limit": limit}


def tool_get_escalations(store, args: dict) -> dict:
    sql = ("SELECT e.*, f.sentence AS finding_sentence,"
           " f.status AS finding_status"
           " FROM escalations e LEFT JOIN findings f"
           "   ON f.finding_id = e.finding_id WHERE 1=1")
    params: list = []
    if args.get("status"):
        sql += " AND e.status = ?"
        params.append(args["status"])
    if args.get("finding_id"):
        sql += " AND e.finding_id = ?"
        params.append(args["finding_id"])
    limit = _limit(args)
    sql += " ORDER BY e.opened_at, e.escalation_id"
    rows, truncated = _capped(store, sql, params, limit)
    return {"escalations": rows, "truncated": truncated, "limit": limit}


def tool_get_findings(store, args: dict) -> dict:
    sql = "SELECT * FROM findings WHERE 1=1"
    params: list = []
    if args.get("status"):
        sql += " AND status = ?"
        params.append(args["status"])
    if args.get("source"):
        sql += " AND source = ?"
        params.append(args["source"])
    limit = _limit(args)
    sql += " ORDER BY reported_at, finding_id"
    rows, truncated = _capped(store, sql, params, limit)
    return {"findings": rows, "truncated": truncated, "limit": limit}


def tool_get_telemetry(store, args: dict) -> dict:
    sql = "SELECT * FROM telemetry WHERE 1=1"
    params: list = []
    if args.get("zone"):
        sql += " AND zone = ?"
        params.append(args["zone"])
    if args.get("metric"):
        sql += " AND metric = ?"
        params.append(args["metric"])
    if args.get("since"):
        sql += " AND ts >= ?"
        params.append(args["since"])
    limit = _limit(args)
    sql += " ORDER BY ts"
    rows, truncated = _capped(store, sql, params, limit)
    return {"telemetry": rows, "truncated": truncated, "limit": limit}


# --------------------------------------------------------------------------
# write tools — the only two that change the store of record
# --------------------------------------------------------------------------

def tool_report_finding(store, args: dict) -> dict:
    sentence = (args.get("sentence") or "").strip()
    if not sentence:
        raise ValueError("sentence must not be empty")
    source = args.get("source", "agent")
    if source not in ("agent", "watchdog", "process", "injection"):
        raise ValueError(f"bad source {source!r}")
    evidence = args.get("evidence") or {}
    if not isinstance(evidence, dict):
        raise ValueError("evidence must be an object")
    prefix = "FND-W" if source == "watchdog" else "FND-A"
    # Max-per-prefix, not line count: the sidecar mixes prefixes (watchdog
    # writes FND-W, the agent writes FND-A) and the watchdog's numbering
    # skips — a line count mints ids that already exist, and sync_findings'
    # ON CONFLICT DO UPDATE would then silently overwrite the earlier
    # finding's sentence and evidence in the store of record.
    finding_id = next_sidecar_id(store.findings_path, prefix)
    record = {
        "finding_id": finding_id,
        "source": source,
        "sentence": sentence,
        "evidence": {**evidence,
                     "dedup_key": "agent:" + hashlib.sha256(
                         sentence.encode()).hexdigest()[:16]},
        "reported_at": _now(),
        "status": "open",
    }
    path = store.findings_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    store.sync_findings()
    return {"finding_id": finding_id, "sentence": sentence, "source": source}


def tool_resolve_escalation(store, args: dict) -> dict:
    esc_id = args["escalation_id"]
    resolution = (args.get("resolution") or "").strip()
    if not resolution:
        raise ValueError("resolution must not be empty")
    resolved_by = args.get("resolved_by", "human")
    if resolved_by not in ("agent", "human"):
        raise ValueError(f"resolved_by must be agent|human, got {resolved_by!r}")
    esc = _get(store, "escalations", "escalation_id", esc_id)
    if esc is None:
        raise LookupError(f"no escalation {esc_id}")
    if esc["status"] == "resolved":
        raise ValueError(f"escalation {esc_id} is already resolved")
    now = _now()
    finding_id = esc["finding_id"]
    finding = None
    if finding_id:
        finding = _get(store, "findings", "finding_id", finding_id)
        if finding is None:
            raise LookupError(
                f"escalation {esc_id} links finding {finding_id}, which is"
                " not in the store of record — refusing to resolve blind")
    # Every refusal check runs BEFORE the first emit: resolving the
    # escalation and only then refusing the finding would leave the store
    # of record with a resolved escalation pointing at a finding that was
    # never resolved — no rollback, and the agent's retry hears "already
    # resolved" instead of the truth.
    store.emit("escalation_resolved",
               {"escalation_id": esc_id, "resolution": resolution,
                "resolved_by": resolved_by, "resolved_at": now}, at=now)
    if finding is not None:
        store.emit("finding_resolved",
                   {"finding_id": finding_id, "source": finding["source"],
                    "sentence": finding["sentence"],
                    "evidence": json.loads(finding["evidence_json"] or "{}"),
                    "reported_at": finding["reported_at"],
                    "resolution": resolution, "resolved_by": resolved_by,
                    "resolved_at": now}, at=now)
    return {"escalation_id": esc_id, "status": "resolved",
            "resolved_by": resolved_by, "finding_id": finding_id}


HANDLERS = {
    "get_entity": tool_get_entity,
    "get_lineage": tool_get_lineage,
    "get_inspections": tool_get_inspections,
    "get_inspection": tool_get_inspection,
    "get_counts": tool_get_counts,
    "get_escalations": tool_get_escalations,
    "get_findings": tool_get_findings,
    "get_telemetry": tool_get_telemetry,
    "report_finding": tool_report_finding,
    "resolve_escalation": tool_resolve_escalation,
}


# --------------------------------------------------------------------------
# JSON-RPC 2.0 / MCP stdio loop
# --------------------------------------------------------------------------

def handle_message(store, msg: dict) -> dict | None:
    """Process one JSON-RPC request; return the response (None = notification).

    Split out from the IO loop so tests can drive the real server logic
    against a real store without a subprocess.
    """
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    def result(payload: dict) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": payload}

    def error(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": code, "message": message}}

    if method == "initialize":
        return result({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })
    if method == "tools/list":
        return result({"tools": TOOL_SCHEMAS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in HANDLERS:
            return result({"content": [{"type": "text",
                                        "text": f"unknown tool: {name}"}],
                           "isError": True})
        if not isinstance(arguments, dict):
            return result({"content": [{"type": "text",
                                        "text": "arguments must be an object"}],
                           "isError": True})
        try:
            payload = HANDLERS[name](store, arguments)
        except (ValueError, LookupError) as exc:
            return result({"content": [{"type": "text", "text": str(exc)}],
                           "isError": True})
        return result({"content": [{"type": "text",
                                    "text": json.dumps(payload)}],
                       "isError": False})
    if msg_id is None:
        # Notification (e.g. "notifications/initialized"): no response.
        return None
    return error(-32601, f"method not found: {method}")


def serve(store, stdin=None, stdout=None) -> None:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}
        else:
            if not isinstance(msg, dict):
                # Valid JSON that is not an object ([1,2,3], "hello") would
                # crash msg.get in handle_message and take the process down.
                # JSON-RPC 2.0 permits batch arrays, but this server handles
                # one request per line — reject as invalid request, keep
                # serving.
                resp = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32600,
                                  "message": "invalid request"}}
            else:
                try:
                    resp = handle_message(store, msg)
                except Exception as exc:
                    # The wire survives one misbehaving request: anything
                    # that escapes the handler's own ValueError/LookupError
                    # net (sqlite3.Error from a write tool, a bug in a
                    # projector) becomes a -32603 and the loop keeps serving.
                    print(f"mcp: internal error serving request: {exc}",
                          file=sys.stderr)
                    resp = {"jsonrpc": "2.0", "id": msg.get("id"),
                            "error": {"code": -32603,
                                      "message": "internal error"}}
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


def main(argv: list[str] | None = None) -> None:
    from .store import Store

    ap = argparse.ArgumentParser(
        prog="mcp_server",
        description="Stdio MCP server for the milestone-1 plant store.",
    )
    ap.add_argument("--run-dir", default="run-m3",
                    help="directory holding plant.db + events.jsonl")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    store = Store(run_dir / "plant.db", run_dir / "events.jsonl")
    store.sync_findings()  # mirror any sidecar rows written since last open
    try:
        serve(store)
    finally:
        store.close()


if __name__ == "__main__":
    main()
