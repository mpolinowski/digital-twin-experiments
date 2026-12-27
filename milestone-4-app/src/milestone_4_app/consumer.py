"""Second-consumer CLI (3.5) — the whole app's exit test.

This module consumes the SAME /v1/ API a stranger would: HTTP plus a
bearer token, nothing else. It imports **no milestone_4_app module** —
tests/test_c5.py proves that by parsing this file's AST against
``sys.stdlib_module_names``. If the consumer ever reaches into internals,
the exit test proves nothing, and that test fails first.

The report folds the four endpoints a shift review actually needs —
health, kpis, alarms, telemetry — into a human summary that cites the
evidence refs the API returns (log path, event count, as_of). No
derivation happens here: the twin derives, the consumer reads. That
division IS the contract being proven.

Exit discipline:
    0   report rendered
    1   denied by policy (401/403 — the denial cites policies.json)
    2   transport or malformed-payload failure (loud, with the reason)

Run it:
    m4-consumer report --base-url http://127.0.0.1:8799 --token <tok>
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "http://127.0.0.1:8799"
REPORT_PATHS = {
    "health": "/v1/health",
    "kpis": "/v1/kpis",
    "alarms": "/v1/alarms",
    "telemetry": "/v1/telemetry",
}


class ConsumerError(RuntimeError):
    """Transport or payload failure — the report cannot be rendered."""


class ConsumerDenied(ConsumerError):
    """The edge said no, and cited the policy. Exit 1, loudly."""

    def __init__(self, code: int, detail: str):
        super().__init__(f"HTTP {code}: {detail}")
        self.code = code
        self.detail = detail


def map_http_error(exc: urllib.error.HTTPError) -> ConsumerError:
    """An HTTPError becomes a typed consumer failure, body parsed.

    Pure given the exception object — tests build these in memory
    (urllib.error.HTTPError accepts an fp), no sockets involved.
    """
    try:
        body = json.load(exc)
    except (ValueError, AttributeError, OSError):
        body = {}
    detail = body.get("detail") or (exc.reason or f"HTTP {exc.code}")
    if exc.code in (401, 403):
        return ConsumerDenied(exc.code, detail)
    return ConsumerError(f"HTTP {exc.code}: {detail}")


def fetch(base_url: str, token: str, path: str,
          timeout: float = 10.0) -> dict:
    """One GET against the twin's surface. Bearer token, no ceremony."""
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise map_http_error(exc) from exc
    except (urllib.error.URLError, TimeoutError, OSError,
            json.JSONDecodeError) as exc:
        raise ConsumerError(f"{path}: {exc}") from exc


def _fmt_minutes(value) -> str:
    return "n/a" if value is None else f"{value:g} min"


def _telemetry_lines(rows: list) -> list[str]:
    """Group readings by (zone, metric) — the shift-review shape."""
    if not rows:
        return ["telemetry none recorded in this window"]
    groups: dict[tuple, list] = {}
    for row in rows:
        groups.setdefault((row.get("zone"), row.get("metric")),
                          []).append(row)
    lines = []
    for (zone, metric), readings in sorted(groups.items()):
        readings.sort(key=lambda r: r.get("ts") or "")
        rendered = ", ".join(f"{r.get('value')} @{r.get('ts', '')[11:16]}"
                             for r in readings)
        lines.append(f"telemetry {zone} {metric}: {rendered}")
    return lines


def format_report(health: dict, kpis: dict, alarms: dict,
                  telemetry: dict) -> str:
    """Pure fold of the four payloads into the shift summary.

    Reads only what the API sends — evidence refs included — and never
    recomputes anything the twin already computed. That is the exit
    test's whole argument, rendered as code.
    """
    try:
        evidence = kpis["evidence"]
        oee = kpis["oee"]
        gates = kpis["gates"]["overall"]
        order = kpis["cycle"]["order"]
    except KeyError as exc:
        raise ConsumerError(f"malformed kpis payload, missing {exc}") from exc

    lines = [
        "== Food Processing Plant — shift report (via /v1/) ==",
        "",
        f"health     {health['status']} — {health['events']} events, "
        f"{health['first_at']} → {health['last_at']}",
        f"oee        {oee['oee'] if oee['oee'] is not None else 'n/a'}"
        f"  (availability {oee['availability']} × "
        f"performance {oee['performance']} × quality {oee['quality']})",
        f"gates      {gates['passed']}/{gates['total']} pass "
        f"(rate {gates['rate']})",
        f"cycle      production {_fmt_minutes(order['production_minutes'])}, "
        f"order {_fmt_minutes(order['order_minutes'])} "
        f"({order['first_material_at'][11:16]} → "
        f"{order['shipped_at'][11:16]} → "
        f"{order['cycle_closed_at'][11:16]})",
        f"wip        {kpis['wip']['count']} units at close",
        f"alarms     {len(alarms['violations'])} violations "
        f"(as_of {alarms['as_of']})",
    ]
    lines.extend(_telemetry_lines(telemetry["telemetry"]))
    lines.append(
        f"evidence   {evidence['log']} — {evidence['events']} events, "
        f"as_of {evidence['as_of']}")
    return "\n".join(lines)


def report(base_url: str, token: str, timeout: float = 10.0) -> str:
    """Fetch all four endpoints and render. The only IO in this module."""
    payloads = {name: fetch(base_url, token, path, timeout)
                for name, path in REPORT_PATHS.items()}
    return format_report(payloads["health"], payloads["kpis"],
                         payloads["alarms"], payloads["telemetry"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-consumer",
        description="Second consumer: consumes the twin's /v1/ API and "
                    "nothing else — the exit test.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("report", help="render the shift report")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL,
                   help=f"twin surface (default: {DEFAULT_BASE_URL})")
    p.add_argument("--token", required=True,
                   help="bearer token (M4_API_TOKENS subject's token)")
    p.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)

    try:
        print(report(args.base_url, args.token, args.timeout))
    except ConsumerDenied as exc:
        print(f"denied by policy — the edge said no: {exc}",
              file=sys.stderr)
        return 1
    except ConsumerError as exc:
        print(f"cannot render report: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ConsumerError", "ConsumerDenied", "map_http_error", "fetch",
    "format_report", "report", "main", "REPORT_PATHS",
]