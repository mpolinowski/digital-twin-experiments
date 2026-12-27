"""Stdio MCP server (3.4): ten tools, ALL reads — read-only by design.

Pattern source: m1's mcp_server.py (newline-delimited JSON-RPC 2.0,
protocol 2024-11-05, result caps, evidence refs, the -32603 net that
keeps one bad request from taking the wire down). The structural
difference from m1 is the point: m1 had eight read tools and two WRITE
tools; this surface has ZERO write tools. Read-only is proven three
ways, independently:

  1. schema   — TOOL_SCHEMAS are all get_* readers; there is no write
                tool to call, and a write-shaped name is "unknown tool".
  2. handler  — every handler is a pure reader over the canonical log;
                no handler can write, because none contains a write.
  3. policy   — policies.json grants no subject any write permission,
                so even a hypothetical write path would be denied to
                everyone. (The first two make that hypothetical moot.)

The shared readers live in api/server.py — the HTTP surface and this
surface derive from the same code, so they cannot drift.

Authn: the subject arrives with the session (``--subject`` / $M4_SUBJECT);
the edge (handle_message, below) checks policies.json BEFORE any handler
runs. initialize and tools/list are handshake, not data — they answer
what the server IS, not what the plant did, so they stay ungated (m1
precedent). Unknown subject = default-deny on every data call.

Run it:  m4-mcp serve --events <log> --subject ops
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import server as edge
from .server import ApiError, PolicyError, TwinAPI, authorize, load_policies

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "milestone-4-twin", "version": "0.4.0"}

# --------------------------------------------------------------------------
# tool schemas — the advertised surface (10, all reads, no more no less)
# --------------------------------------------------------------------------

def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props,
            "required": required or []}


AS_OF = {"type": "string",
         "description": "as-of ISO timestamp (default: the log's last event)"}

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "get_health",
        "description": "Liveness of the twin's log: event count, first/last "
                       "timestamps. The surface's own vitals.",
        "inputSchema": _schema({}),
    },
    {
        "name": "get_hierarchy",
        "description": "The ISA-95 hierarchy contract as data: levels, "
                       "nodes, placements, boundary steps, step->center map, "
                       "flow kinds.",
        "inputSchema": _schema({}),
    },
    {
        "name": "get_entity",
        "description": "One entity row plus its declared lineage parent, "
                       "direct children, and the container it was packed "
                       "into — folded from the canonical log.",
        "inputSchema": _schema({"entity_id": {"type": "string"}},
                               ["entity_id"]),
    },
    {
        "name": "get_lineage",
        "description": "The lineage tree (box_in -> pineapple -> can -> "
                       "box_out). Without entity_id returns every root; "
                       "with one, the subtree rooted there.",
        "inputSchema": _schema({"entity_id": {"type": "string"}}),
    },
    {
        "name": "get_state",
        "description": "Work-center machine states as of a moment — the "
                       "C2 guarded fold over the log prefix. Optionally "
                       "filtered to one machine.",
        "inputSchema": _schema({"machine": {"type": "string"},
                                "as_of": AS_OF}),
    },
    {
        "name": "get_events",
        "description": "Canonical log records, result-capped, optionally "
                       "filtered by type or since-timestamp.",
        "inputSchema": _schema({"type": {"type": "string"},
                                "since": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
    {
        "name": "get_kpis",
        "description": "OEE, cycle time, WIP age, gate pass rates — the "
                       "pure fold of (events, t). Nulls are honest: a "
                       "zero-width window is null with a reason, never a "
                       "fabricated 1.0.",
        "inputSchema": _schema({"as_of": AS_OF}),
    },
    {
        "name": "get_alarms",
        "description": "The alarms scan at a moment: violations with "
                       "severity and evidence refs. READ-ONLY — this "
                       "surface never writes findings; recording a finding "
                       "is a human decision (advisory stance).",
        "inputSchema": _schema({"as_of": AS_OF}),
    },
    {
        "name": "get_findings",
        "description": "Findings sidecar rows (if any), result-capped. The "
                       "surface reads what humans recorded; it never "
                       "writes them.",
        "inputSchema": _schema({"limit": {"type": "integer"}}),
    },
    {
        "name": "get_telemetry",
        "description": "Sensor telemetry rows from the log, optionally "
                       "filtered by zone, metric or a since-timestamp.",
        "inputSchema": _schema({"zone": {"type": "string"},
                                "metric": {"type": "string"},
                                "since": {"type": "string"},
                                "limit": {"type": "integer"}}),
    },
]

# tool -> the policy action the edge checks before the handler runs.
# Declared here, once; policies.json grants against these strings.
TOOL_ACTIONS: dict[str, str] = {
    "get_health": "read:health",
    "get_hierarchy": "read:hierarchy",
    "get_entity": "read:entity",
    "get_lineage": "read:lineage",
    "get_state": "read:state",
    "get_events": "read:events",
    "get_kpis": "read:kpis",
    "get_alarms": "read:alarms",
    "get_findings": "read:findings",
    "get_telemetry": "read:telemetry",
}

HANDLERS = {
    "get_health": lambda app, args: edge.read_health(app.records,
                                                     app.events_path),
    "get_hierarchy": lambda app, args: edge.read_hierarchy(app.tree),
    "get_entity": lambda app, args: edge.read_entity(app.records,
                                                     args["entity_id"]),
    "get_lineage": lambda app, args: edge.read_lineage(
        app.records, args.get("entity_id")),
    "get_state": lambda app, args: edge.read_state(app.records, app.tree,
                                                   args),
    "get_events": lambda app, args: edge.read_events(app.records, args),
    "get_kpis": lambda app, args: edge.read_kpis(app.records, app.tree, args),
    "get_alarms": lambda app, args: edge.read_alarms(app.records, app.tree,
                                                     args),
    "get_findings": lambda app, args: edge.read_findings(app.findings_path,
                                                         args),
    "get_telemetry": lambda app, args: edge.read_telemetry(app.records, args),
}

# Every advertised tool must be a declared handler with a declared action —
# the surface IS the boundary, and the boundary is auditable by set
# equality, not by reading code. (An explicit check, not an assert: this
# guard must survive python -O, where asserts are stripped.)
_surface = set(HANDLERS)
if not (_surface == set(TOOL_ACTIONS) == {s["name"] for s in TOOL_SCHEMAS}):
    raise RuntimeError(
        f"tool surface drifted: handlers={sorted(_surface)}, "
        f"actions={sorted(TOOL_ACTIONS)}, "
        f"schemas={sorted(s['name'] for s in TOOL_SCHEMAS)}")


# --------------------------------------------------------------------------
# JSON-RPC 2.0 / MCP stdio logic — handle_message is the edge
# --------------------------------------------------------------------------
def handle_message(app: TwinAPI, policies: dict, subject: str,
                   msg: dict) -> dict | None:
    """Process one JSON-RPC request; return the response (None = notification).

    Split out from the IO loop so tests drive the REAL server logic —
    including the policy check — without a subprocess. The policy check
    runs HERE, at the edge, before any handler: handlers stay pure and
    authorization lives in data.
    """
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    def result(payload: dict) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id, "result": payload}

    def error(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": code, "message": message}}

    def tool_error(text: str) -> dict:
        return result({"content": [{"type": "text", "text": text}],
                       "isError": True})

    if method == "initialize":
        # Handshake, not data: what the server IS, ungated (m1 precedent).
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
            # No write path exists: write-shaped names land here.
            return tool_error(f"unknown tool: {name} — this surface is "
                              "read-only by design; there is no write tool")
        if not isinstance(arguments, dict):
            return tool_error("arguments must be an object")
        # THE policy check — at the edge, data-driven, before any handler.
        action = TOOL_ACTIONS[name]
        allowed, why = authorize(policies, subject, action)
        if not allowed:
            return tool_error(f"{why} (action {action})")
        try:
            payload = HANDLERS[name](app, arguments)
        except LookupError as exc:
            return tool_error(str(exc))
        except (ApiError, ValueError) as exc:
            return tool_error(str(exc))
        except (edge.kpi.KpiError, edge.StateError,
                edge.hierarchy.HierarchyError, edge.alarms.AlarmError) as exc:
            # A broken log cannot yield an honest answer: say so loudly.
            return tool_error(f"refused: {exc}")
        payload = edge.with_evidence(app.records, app.events_path, payload)
        return result({"content": [{"type": "text",
                                    "text": json.dumps(payload,
                                                       sort_keys=True)}],
                       "isError": False})
    if msg_id is None:
        # Notification (e.g. "notifications/initialized"): no response.
        return None
    return error(-32601, f"method not found: {method}")


def serve(app: TwinAPI, policies: dict, subject: str,
          stdin=None, stdout=None) -> None:
    """The stdio loop — m1's wire discipline, kept intact.

    One misbehaving request must not take the wire down: parse errors,
    invalid requests and escaped handler exceptions become JSON-RPC
    errors and the loop keeps serving.
    """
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
                resp = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32600,
                                  "message": "invalid request"}}
            else:
                try:
                    resp = handle_message(app, policies, subject, msg)
                except Exception as exc:
                    print(f"mcp: internal error serving request: {exc}",
                          file=sys.stderr)
                    resp = {"jsonrpc": "2.0", "id": msg.get("id"),
                            "error": {"code": -32603,
                                      "message": "internal error"}}
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-mcp",
        description="Stdio MCP server for the milestone-4 twin: ten read "
                    "tools, read-only by design, policy-checked at the edge.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="serve the read-only tool surface")
    p.add_argument("--events", required=True, help="canonical log (read-only)")
    p.add_argument("--subject",
                   default=os.environ.get("M4_SUBJECT"),
                   help="policy subject (default: $M4_SUBJECT)")
    p.add_argument("--policies", default=None,
                   help="policy file (default: the packaged policies.json)")
    p.add_argument("--findings", default=None,
                   help="findings sidecar to read (default: run/findings.jsonl)")
    args = parser.parse_args(argv)

    if not args.subject:
        print("refused: --subject (or $M4_SUBJECT) is required — the tool "
              "surface is policy-checked and a subjectless session is "
              "anonymous (default-deny on every data call)", file=sys.stderr)
        return 1
    try:
        policies = load_policies(args.policies)
        app = TwinAPI(args.events, policies, findings_path=args.findings)
    except (PolicyError, ApiError, edge.kpi.KpiError, edge.StateError,
            edge.hierarchy.HierarchyError) as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1
    serve(app, policies, args.subject)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "PROTOCOL_VERSION", "SERVER_INFO", "TOOL_SCHEMAS", "TOOL_ACTIONS",
    "HANDLERS", "handle_message", "serve", "main",
]