"""Observability (R2 / ROADMAP 5.3): structured logs, metrics, traces,
and alerting on m3's health doc.

Three signals, one discipline — **evidence, never vibes**:

1. **Structured logs** — stdlib ``logging`` with a JSON formatter: every
   line is ``{"ts", "level", "logger", "msg", ...fields}``, machine-
   readable in ``docker compose logs`` and in a terminal. The decision
   (logged in MISSION R2): OTel for metrics and traces, stdlib JSON for
   logs — the OTel logs API would add machinery without adding signal
   here, and "minimal deps" was the recommendation's whole point.

2. **Metrics + traces** — OpenTelemetry API + SDK (the ROADMAP-named
   standard), console/stdout exporters by default (printed at flush —
   the gate's "metrics/logs dump"). The full OTLP exporter
   (``opentelemetry-exporter-otlp-proto-http``) is the documented
   seam: swap the exporter in ``setup_telemetry`` and the signals go to
   a collector untouched — the measurement code never changes.

3. **Alerting on the health doc** — the doc is the alert source. Two
   named kinds (the gate's words): ``source_offline`` declarations (any
   source not ``online``: broker_down / camera_offline, declared OR
   silence-derived) and the gap-count threshold (``open_gaps`` past
   ``--gap-threshold``). Each alert becomes a finding in the sidecar —
   ADVISORY only, human approves (inherited non-negotiable), deduped by
   ``health:<kind>:<source>`` so the same outage never pages twice, and
   every sentence ends with its evidence refs.

The measurement core is pure: ``evaluate_alerts(doc, gap_threshold)``
is a pure function of the doc, ``run_health_evaluation`` orchestrates
the signals around it, and the CLI is thin. Tests drive the functions
with the SDK's own InMemory exporters — real SDK, no mocks.

Run it:  m6-observability alert --run-dir run [--findings-out run/findings.jsonl]
                     [--t now] [--silence 45] [--gap-threshold 1]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (ConsoleMetricExporter,
                                              InMemoryMetricReader,
                                              PeriodicExportingMetricReader)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (ConsoleSpanExporter,
                                            SimpleSpanProcessor)
# The SDK's own test exporter — lives in its module, not the export
# package's public surface (this has been its home for years).
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter)

from . import health
from .store import iter_jsonl, next_sidecar_id

TRACER_NAME = "milestone_6_app.health"
METER_NAME = "milestone_6_app.health"

# Severity ladder for the named alert kinds (the health doc's states,
# ranked by what a human should do first).
_SEVERITY = {"broker_down": "high", "camera_offline": "medium",
             "torn": "medium", "unknown": "medium", "gaps": "medium"}


# ---------------------------------------------------------------------------
# structured logs — one JSON line per record, no exceptions
# ---------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    """stdlib logging -> one JSON line. The log IS data, not prose."""

    def format(self, record: logging.LogRecord) -> str:
        row = {
            "ts": datetime.fromtimestamp(record.created,
                                         tz=timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in (getattr(record, "fields", None) or {}).items():
            row[key] = value
        return json.dumps(row, sort_keys=True, default=str)


def setup_logging(stream=None) -> logging.Logger:
    """The app's one logger: JSON lines on stderr (compose captures both,
    but stdout stays the data channel). Idempotent — re-running never
    doubles the handlers."""
    logger = logging.getLogger("m6")
    if not logger.handlers:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


LOG = setup_logging()


def log(logger: logging.Logger, level: str, msg: str, **fields) -> None:
    """One structured line. ``level`` is the lowercase name ("info",
    "warning"); ``fields`` ride on the record (extra=) so the formatter
    sees them — the log stays data end to end."""
    level_no = logging.getLevelName(level.upper())
    if not isinstance(level_no, int):
        raise ValueError(f"unknown log level {level!r}")
    logger.log(level_no, msg, extra={"fields": fields})


# ---------------------------------------------------------------------------
# telemetry — OTel with console exporters; OTLP is the documented seam
# ---------------------------------------------------------------------------
def setup_telemetry(console: bool = True):
    """(tracer_provider, meter_provider). Console exporters print at
    flush — the gate's dump. To face a real collector: install
    ``opentelemetry-exporter-otlp-proto-http`` and replace the console
    exporter here. Nothing downstream of this function knows or cares."""
    tracer_provider = TracerProvider()
    # Long periodic interval on purpose: short runs never wait for the
    # periodic thread — force_flush() collects and prints on demand (the
    # CLI flushes before printing the dump). Long-running hosts can drop
    # the interval to whatever their collector cadence is.
    # out= is passed explicitly at call time: the SDK's default streams
    # bind at import, which would bypass a redirected stdout.
    meter_provider = MeterProvider(
        metric_readers=[PeriodicExportingMetricReader(
            ConsoleMetricExporter(out=sys.stdout),
            export_interval_millis=100000)])
    if console:
        tracer_provider.add_span_processor(
            SimpleSpanProcessor(ConsoleSpanExporter(out=sys.stdout)))
    return tracer_provider, meter_provider


def in_memory_telemetry():
    """(tracer_provider, meter_provider, span_exporter, metric_reader) —
    the SDK's own test exporters. Tests read real exported telemetry;
    nothing is mocked, the SDK's InMemory surface IS the assertion."""
    span_exporter = InMemorySpanExporter()
    metric_reader = InMemoryMetricReader()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    meter_provider = MeterProvider(metric_readers=[metric_reader])
    return tracer_provider, meter_provider, span_exporter, metric_reader


# ---------------------------------------------------------------------------
# the alert brain — pure function of the health doc
# ---------------------------------------------------------------------------
def evaluate_alerts(doc: dict, gap_threshold: int = 0,
                   log_path: str | None = None) -> list[dict]:
    """Health doc -> alert events. Pure: same doc, same alerts.

    Two named kinds, the gate's words:
    - ``offline``: any source whose state is not ``online`` — broker_down,
      camera_offline (declared or silence-derived), torn, unknown. The
      doc IS the declaration; this only ranks and cites it.
    - ``gaps``: a source whose ``open_gaps`` count is past the threshold.

    Torn tails and corrupt lines are NOT findings here — the health doc
    already exits 1 on them and the sidecar is for actionable findings;
    they are logged as warnings instead (run_health_evaluation).
    """
    alerts: list[dict] = []
    sources = doc.get("sources", {})
    ref = log_path or doc.get("log", "ingest.jsonl")
    for sid in sorted(sources):
        s = sources[sid]
        state = s["state"]
        if state != health._STATE_ONLINE:
            alerts.append({
                "kind": "offline",
                "source_entity_id": sid,
                "state": state,
                "reason": s.get("reason"),
                "silent_for_s": s.get("silent_for_s"),
                "severity": _SEVERITY.get(state, "medium"),
                "sentence": (
                    f"Source {sid} is {state.replace('_', ' ')}"
                    + (f" (reason: {s['reason']})" if s.get("reason") else "")
                    + (f" — silent for {s['silent_for_s']}s"
                       if s.get("silent_for_s") else "")
                    + f" — evidence: {ref} (health doc t={doc['t']})"),
            })
        open_gaps = s.get("open_gaps", 0)
        if open_gaps > gap_threshold:
            alerts.append({
                "kind": "gaps",
                "source_entity_id": sid,
                "state": state,
                "open_gaps": open_gaps,
                "gap_threshold": gap_threshold,
                "severity": _SEVERITY["gaps"],
                "sentence": (
                    f"Source {sid} has {open_gaps} open blind-window gap(s)"
                    f" (threshold {gap_threshold}) — evidence: {ref}"
                    f" (health doc t={doc['t']})"),
            })
    return alerts


def _dedup_keys(sidecar_path: Path) -> set[str]:
    keys: set[str] = set()
    for _, rec in iter_jsonl(sidecar_path):
        key = (rec.get("evidence") or {}).get("dedup_key")
        if key:
            keys.add(key)
    return keys


def write_findings(alerts: list[dict], sidecar_path: str | Path, *,
                   stamp: str, doc: dict) -> list[dict]:
    """Alerts -> ADVISORY findings in the sidecar. Append-only, deduped
    on ``health:<kind>:<source>`` — the same outage never pages twice,
    and this never rewrites a record (alarms.report discipline, m3)."""
    path = Path(sidecar_path)
    known = _dedup_keys(path)
    created: list[dict] = []
    seen: set[str] = set()
    for alert in alerts:
        key = f"health:{alert['kind']}:{alert['source_entity_id']}"
        if key in known or key in seen:
            continue
        seen.add(key)
        record = {
            "finding_id": next_sidecar_id(path, "FND-HL"),
            "source": "health",
            "sentence": alert["sentence"],
            "evidence": {
                "dedup_key": key,
                "check": "health_doc",
                "source_entity_id": alert["source_entity_id"],
                "state": alert["state"],
                "reason": alert.get("reason"),
                "open_gaps": alert.get("open_gaps"),
                "health_doc": {"t": doc["t"],
                               "log": doc.get("log", "ingest.jsonl")},
                "first_action": {"tool": "m6-health",
                                 "query": "--run-dir run"},
            },
            "reported_at": stamp,
            "status": "advisory",   # ADVISORY only — human approves.
            "severity": alert["severity"],
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        created.append(record)
    return created


# ---------------------------------------------------------------------------
# the orchestrated run — logs + metrics + traces around the pure core
# ---------------------------------------------------------------------------
def run_health_evaluation(run_dir: str | Path, *, findings_path: str | Path,
                          t: float | None = None,
                          silence_threshold_s: float = health.DEFAULT_SILENCE_THRESHOLD_S,
                          gap_threshold: int = 0,
                          tracer_provider: TracerProvider | None = None,
                          meter_provider: MeterProvider | None = None,
                          logger: logging.Logger | None = None) -> dict:
    """Read the ingestion log -> health doc -> alerts -> sidecar, with
    every signal emitted. Returns a result dict (alerts, created findings,
    doc summary) so tests and the CLI read the same shape.

    ``t`` defaults to now; pass a fixed t for scrubbing (m3's discipline).
    Telemetry providers are injected — the CLI passes console exporters,
    tests pass the SDK's InMemory ones. No mocks anywhere.
    """
    logger = logger or LOG
    run_dir = Path(run_dir)
    log_path = run_dir / health.LOG_NAME
    findings_path = Path(findings_path)

    tracer = (tracer_provider or trace.get_tracer_provider()).get_tracer(TRACER_NAME)
    meter = (meter_provider or metrics.get_meter_provider()).get_meter(METER_NAME)
    evaluations = meter.create_counter("m6.health.evaluations",
                                       unit="1", description="Health doc evaluations")
    source_states = meter.create_counter(
        "m6.health.source_states", unit="1",
        description="Source states observed per evaluation (by state)")
    alerts_created = meter.create_counter(
        "m6.health.alerts_created", unit="1",
        description="Findings written to the sidecar (by alert kind)")

    stamp = datetime.now(timezone.utc).isoformat()
    events, torn_tail, corrupt_lines = health.read_ingest_log(log_path)
    t = time.time() if t is None else t

    evaluations.add(1)
    with tracer.start_as_current_span("health.evaluate") as span:
        span.set_attribute("m6.run_dir", str(run_dir))
        span.set_attribute("m6.events", len(events))
        doc = health.health_doc(events, t, silence_threshold_s, torn_tail)
        doc["log"] = str(log_path)
        doc["corrupt_lines"] = corrupt_lines
        for sid, s in doc["sources"].items():
            source_states.add(1, {"state": s["state"], "source": sid})

        # Dirt is data, not a traceback (m3's reader discipline): warn,
        # never crash, never invent a finding the doc does not stand behind.
        if torn_tail:
            log(logger, "warning", "ingest log tail is torn — health doc flags "
                "every source as unknowable past the tear",
                log_path=str(log_path))
        if corrupt_lines:
            log(logger, "warning", "corrupt lines in ingest log reported as data",
                log_path=str(log_path), corrupt_lines=corrupt_lines)

        alerts = evaluate_alerts(doc, gap_threshold, str(log_path))
        for alert in alerts:
            # The alert event itself is a log line AND a span child —
            # denials and outages are never quieter than their sidecar row.
            log(logger, "warning" if alert["severity"] == "high" else "info",
                "health alert", alert_kind=alert["kind"],
                source=alert["source_entity_id"], state=alert["state"],
                reason=alert.get("reason"),
                open_gaps=alert.get("open_gaps"),
                sentence=alert["sentence"])
        with tracer.start_as_current_span("health.emit_alerts") as emit:
            emit.set_attribute("m6.alerts", len(alerts))
            created = write_findings(alerts, findings_path, stamp=stamp, doc=doc)
            # Count what was actually WRITTEN, by kind — deduped findings
            # are not counted twice, and a quiet run adds nothing.
            by_kind: dict[str, int] = {}
            for finding in created:
                kind = finding["evidence"]["dedup_key"].split(":")[1]
                by_kind[kind] = by_kind.get(kind, 0) + 1
            for kind, n in sorted(by_kind.items()):
                alerts_created.add(n, {"kind": kind})

        log(logger, "info", "health evaluation complete",
            events=len(events), sources=len(doc["sources"]),
            summary=doc["summary"], alerts=len(alerts),
            findings_created=len(created), t=t)
        return {
            "doc": doc,
            "alerts": alerts,
            "created": created,
            "summary": doc["summary"],
            "t": t,
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-observability",
        description="Observability: structured logs + OTel metrics/traces "
                    "(console exporters; OTLP is the documented seam) and "
                    "alerting on the health doc -> findings sidecar "
                    "(ADVISORY only — a human approves).")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("alert",
                       help="evaluate the health doc and report findings")
    p.add_argument("--run-dir", default="run",
                   help="run directory holding ingest.jsonl (default: run)")
    p.add_argument("--findings-out", default=None,
                   help="findings sidecar (default: <run-dir>/findings.jsonl)")
    p.add_argument("--t", default="now",
                   help="evaluation time: 'now' or epoch seconds")
    p.add_argument("--silence", type=float,
                   default=health.DEFAULT_SILENCE_THRESHOLD_S,
                   help="silence threshold in seconds (default: %(default)s)")
    p.add_argument("--gap-threshold", type=int, default=0,
                   help="tolerate this many open blind-window gaps per "
                        "source before alerting (default: %(default)s — "
                        "any open gap fires)")
    args = parser.parse_args(argv)

    if args.command != "alert":
        return 2

    tracer_provider, meter_provider = setup_telemetry(console=True)
    findings_path = (Path(args.run_dir) / "findings.jsonl"
                     if args.findings_out is None else Path(args.findings_out))
    findings_path.parent.mkdir(parents=True, exist_ok=True)
    t = time.time() if args.t == "now" else float(args.t)

    result = run_health_evaluation(
        args.run_dir, findings_path=findings_path, t=t,
        silence_threshold_s=args.silence, gap_threshold=args.gap_threshold,
        tracer_provider=tracer_provider, meter_provider=meter_provider)

    # The dump: flush both providers so the console exporters print the
    # metrics and the spans — the gate's evidence, on stdout. Then shut
    # them down: the SDK's atexit hooks would otherwise flush to streams
    # that may already be closed (tests, piped output).
    tracer_provider.force_flush()
    meter_provider.force_flush()
    print(json.dumps({
        "summary": result["summary"],
        "alerts": [a["sentence"] for a in result["alerts"]],
        "findings_created": [f["finding_id"] for f in result["created"]],
    }, indent=2, sort_keys=True))
    tracer_provider.shutdown()
    meter_provider.shutdown()
    # Exit discipline (m3 precedent): 0 = every source online and no
    # alerts written; 1 = the doc says otherwise.
    unhealthy = (result["doc"]["torn_tail"] or result["doc"]["corrupt_lines"]
                 or any(s["state"] != health._STATE_ONLINE
                        for s in result["doc"]["sources"].values()))
    return 1 if unhealthy else 0


if __name__ == "__main__":
    sys.exit(main())