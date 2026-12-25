"""Agent-loop demo (M3): watchdog finding -> MCP investigation -> human call.

The demo spawns the REAL stdio MCP server as a subprocess (newline-delimited
JSON-RPC 2.0, no SDK on either side) and plays the agent:

1. ``initialize`` + ``tools/list`` — prove the surface is exactly 10 tools.
2. ``get_findings`` — pick up an open watchdog finding (default: the
   timing_plausibility one, i.e. the ts_desync injection).
3. Investigate with READ tools only: ``get_entity`` (parent link),
   ``get_inspection`` (canning ts vs cut ts) — the sentence's evidence refs
   are followed, not taken on faith.
4. ``get_escalations`` — find the open escalation the watchdog filed.
5. Record the human decision: ``resolve_escalation`` — event-sourced:
   escalation_resolved, plus finding_resolved for the linked finding.
6. Verify in the store of record: the finding and escalation are closed.

Nothing is mocked: real sqlite, real event log, real subprocess, real wire.

Run it (after the evidence cycle + scan exist):

    .venv/bin/python -m milestone_1_app.agent_demo --run-dir run-m3
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


class McpClient:
    """Minimal newline-delimited JSON-RPC client for the plant MCP server."""

    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self._next_id = 0

    def _send(self, obj: dict) -> None:
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _read(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed the connection")
        return json.loads(line)

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        msg_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": msg_id, "method": method,
                    "params": params or {}})
        while True:
            resp = self._read()
            if resp.get("id") == msg_id:
                if "error" in resp:
                    raise RuntimeError(f"{method}: {resp['error']}")
                return resp["result"]
            # notifications/initialized etc. carry no id — skip past them

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        result = self.request("tools/call",
                              {"name": name, "arguments": arguments or {}})
        payload = json.loads(result["content"][0]["text"])
        if result.get("isError"):
            raise RuntimeError(f"tool {name} failed: {payload}")
        return payload


def _say(step: str, detail: str = "") -> None:
    print(f"\n== {step} ==")
    if detail:
        print(detail)


def run_demo(run_dir: Path, check: str, resolution: str) -> int:
    db = run_dir / "plant.db"
    events = run_dir / "events.jsonl"
    if not db.exists() or not events.exists():
        print(f"no cycle in {run_dir} — run the CLI first "
              f"(e.g. milestone-1-app --inject ts_desync --run-dir {run_dir} --scan)",
              file=sys.stderr)
        return 2

    proc = subprocess.Popen(
        [sys.executable, "-m", "milestone_1_app.mcp_server",
         "--run-dir", str(run_dir)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    client = McpClient(proc)
    try:
        init = client.request("initialize")
        _say("initialize",
             f"server={init['serverInfo']['name']} "
             f"protocol={init['protocolVersion']}")

        tools = client.request("tools/list")["tools"]
        names = [t["name"] for t in tools]
        _say("tools/list", f"{len(names)} tools: {', '.join(names)}")
        if len(names) != 10:
            print(f"FAIL: expected exactly 10 tools, got {len(names)}",
                  file=sys.stderr)
            return 1

        findings = client.call_tool(
            "get_findings", {"status": "open", "source": "watchdog"}
        )["findings"]
        target = None
        for f in findings:
            ev = json.loads(f["evidence_json"] or "{}")
            if ev.get("check") == check:
                target = f
                break
        if target is None:
            _say("get_findings",
                 f"no open watchdog finding with check={check!r} — "
                 "nothing to investigate (already resolved, or the scan "
                 "has not run). Demo ends here.")
            return 0
        ev = json.loads(target["evidence_json"] or "{}")
        _say("get_findings", target["sentence"])
        print(f"   finding_id={target['finding_id']} check={ev.get('check')}")

        subject = ev.get("fields", {}).get("can_id") or \
            ev.get("dedup_key", "").split(":", 1)[-1]
        entity = client.call_tool("get_entity", {"entity_id": subject})
        parent_id = entity["entity"]["parent_id"]
        _say("get_entity", f"{subject} -> parent {parent_id} "
                           f"({entity['parent']['kind'] if entity['parent'] else '?'})")

        can_insp = client.call_tool(
            "get_inspection", {"entity_id": subject})["inspection"]
        cut_insp = client.call_tool(
            "get_inspection",
            {"entity_id": parent_id, "step": "cut"})["inspection"]
        _say("get_inspection",
             f"can step={can_insp['step']} at {can_insp['inspected_at']}; "
             f"parent cut at {cut_insp['inspected_at']}")
        if can_insp["inspected_at"] >= cut_insp["inspected_at"]:
            print("   timestamps no longer desynced — unexpected; stopping.",
                  file=sys.stderr)
            return 1
        print("   CONFIRMED: the can is recorded before its fruit was cut. "
              "The per-step gates could not see this; the watchdog did.")

        escs = client.call_tool(
            "get_escalations", {"finding_id": target["finding_id"]}
        )["escalations"]
        open_esc = next((e for e in escs if e["status"] == "open"), None)
        if open_esc is None:
            print("no open escalation linked to the finding — unexpected.",
                  file=sys.stderr)
            return 1
        _say("get_escalations",
             f"{open_esc['escalation_id']} open, severity={open_esc['severity']}")

        resolved = client.call_tool("resolve_escalation", {
            "escalation_id": open_esc["escalation_id"],
            "resolution": resolution,
            "resolved_by": "human",
        })
        _say("resolve_escalation",
             f"recorded: {resolved['escalation_id']} "
             f"({resolved['resolved_by']}), finding "
             f"{resolved['finding_id']} closed with it")

        still_open = client.call_tool(
            "get_findings", {"status": "open"})["findings"]
        gone = all(f["finding_id"] != target["finding_id"] for f in still_open)
        _say("verify",
             f"finding {target['finding_id']} "
             f"{'closed in the store of record' if gone else 'STILL OPEN — bug'}")
        return 0 if gone else 1
    finally:
        try:
            client.proc.stdin.close()
        except Exception:
            pass
        client.proc.wait(timeout=10)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="agent_demo",
        description="Drive the plant MCP server through one full agent loop.",
    )
    ap.add_argument("--run-dir", default="run-m3")
    ap.add_argument("--check", default="timing_plausibility",
                    help="watchdog check whose open finding the agent works")
    ap.add_argument("--resolution", default=(
        "Canning feed clock lag confirmed: CAN-003 was backdated 4 minutes "
        "before its fruit passed cut. Feed NTP re-synced; records annotated. "
        "No product impact — the can itself passed label CV."))
    args = ap.parse_args(argv)
    raise SystemExit(run_demo(Path(args.run_dir), args.check, args.resolution))


if __name__ == "__main__":
    main()