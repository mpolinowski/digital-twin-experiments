"""R2 — observability (ROADMAP 5.3): structured logs, metrics, traces,
and alerting on m3's health doc.

The gate is test output + a metrics/logs dump; what the suite proves:

1. **The alert brain is pure**: evaluate_alerts(doc) — same doc, same
   alerts, no I/O, no clock. The two named kinds (offline sources past
   declaration/silence, open gaps past the threshold) fire exactly at
   the boundary, never off-by-one.
2. **Findings are real sidecar rows, append-only and deduped**: the
   same outage never pages twice; a second evaluation writes nothing;
   the first row's bytes are never rewritten (the alarms.report
   discipline, m3). Status is advisory — a human approves.
3. **Telemetry is the real SDK, not a mock**: InMemorySpanExporter /
   InMemoryMetricReader — the SDK's own test surfaces. Spans and counter
   values are asserted as exported data.
4. **Dirt is data**: a torn tail or corrupt lines warn in the log and
   surface in the doc/exit code; nothing crashes, nothing is invented.
5. **Structured logs are one JSON line**: ts/level/logger/msg plus
   fields, parseable end to end.
"""
from __future__ import annotations

import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest

from milestone_6_app import health, observability

# A fixed evaluation moment: 2026-12-25T06:00:26Z — every record below
# is minutes old at most, so silence-derived states are reproducible.
T = datetime(2026, 12, 25, 6, 0, 26, tzinfo=timezone.utc).timestamp()


def _at(seconds_before_t: int) -> str:
    """Aware ISO stamp ``seconds_before_t`` before the fixed t."""
    return datetime.fromtimestamp(T - seconds_before_t,
                                  tz=timezone.utc).isoformat()


def _write_log(tmp_path: Path, records: list[dict], *,
               raw_tail: str | None = None) -> Path:
    """Write a real ingest.jsonl; ``raw_tail`` appends an unparseable
    last line (the torn-tail fixture)."""
    path = tmp_path / health.LOG_NAME
    lines = [json.dumps(r, sort_keys=True) for r in records]
    text = "".join(line + "\n" for line in lines)
    if raw_tail is not None:
        text += raw_tail
    path.write_text(text, encoding="utf-8")
    return path


def _wire(sid: str, seq: int, seconds_before_t: int) -> dict:
    return {"at": _at(seconds_before_t), "event_id": f"ING-{seq:06d}",
            "type": "camera_snapshot",
            "payload": {"source_entity_id": sid, "seq": seq}}


def _lifecycle(etype: str, sid: str, seconds_before_t: int,
               **payload) -> dict:
    return {"at": _at(seconds_before_t),
            "event_id": f"ING-LC-{sid}-{seconds_before_t}",
            "type": etype,
            "payload": {"source_entity_id": sid, **payload}}


def _doc_for(records: list[dict], *, torn_tail: bool = False) -> dict:
    return health.health_doc(records, T, torn_tail=torn_tail)


# ---------------------------------------------------------------------------
# 1. the alert brain — pure, deterministic, exact at the boundary
# ---------------------------------------------------------------------------
def test_evaluate_alerts_flags_declared_broker_down_source():
    # GIVEN a source declared offline via broker_disconnect:
    doc = _doc_for([
        _wire("CAM-001", 1, 10),
        _lifecycle("source_offline", "CAM-002", 12, reason="broker_disconnect"),
    ])

    # WHEN the brain reads the doc:
    alerts = observability.evaluate_alerts(doc)

    # THEN exactly one offline alert names the source, its severity,
    # and its evidence refs:
    offline = [a for a in alerts if a["kind"] == "offline"]
    assert len(offline) == 1
    alert = offline[0]
    assert alert["source_entity_id"] == "CAM-002"
    assert alert["state"] == health._STATE_BROKER_DOWN
    assert alert["severity"] == "high"
    assert "CAM-002" in alert["sentence"]
    assert "broker_disconnect" in alert["sentence"]
    assert f"t={doc['t']}" in alert["sentence"]


def test_evaluate_alerts_flags_silence_derived_camera_offline():
    # GIVEN a source whose last wire event is 90s old (threshold 45s):
    doc = _doc_for([_wire("CAM-009", 1, 90)])

    # WHEN the brain reads the doc:
    alerts = observability.evaluate_alerts(doc)

    # THEN the derived camera_offline state fires as an offline alert:
    offline = [a for a in alerts if a["kind"] == "offline"]
    assert len(offline) == 1
    assert offline[0]["state"] == health._STATE_CAMERA_OFFLINE
    assert offline[0]["reason"] == health._REASON_SILENCE_DERIVED


def test_evaluate_alerts_all_online_doc_yields_no_alerts():
    doc = _doc_for([_wire("CAM-001", 1, 5), _wire("CAM-001", 2, 2)])

    assert observability.evaluate_alerts(doc) == []


def test_evaluate_alerts_gap_fires_at_threshold_boundary_not_before():
    # GIVEN one source with one open blind-window gap:
    doc = _doc_for([
        _wire("CAM-003", 1, 20),
        _lifecycle("source_gap", "CAM-003", 10,
                   reason="transport_blind",
                   gap_start=_at(30), gap_end=_at(10)),
    ])

    # WHEN the threshold is 0 (any open gap fires):
    assert [a["kind"] for a in observability.evaluate_alerts(doc, 0)] == ["gaps"]
    # WHEN the threshold is 1 (one open gap tolerated):
    assert observability.evaluate_alerts(doc, 1) == []
    # WHEN the threshold is raised past the count:
    assert observability.evaluate_alerts(doc, 2) == []


def test_evaluate_alerts_is_pure_and_deterministic():
    doc = _doc_for([
        _wire("CAM-001", 1, 10),
        _lifecycle("source_offline", "CAM-002", 12, reason="broker_disconnect"),
    ])

    # Same doc in, same alerts out — no state, no clock, no I/O:
    first = observability.evaluate_alerts(doc)
    second = observability.evaluate_alerts(json.loads(json.dumps(doc)))
    assert first == second


# ---------------------------------------------------------------------------
# 2. findings — real sidecar rows, append-only, deduped, advisory
# ---------------------------------------------------------------------------
def test_write_findings_records_advisory_rows_with_evidence(tmp_path):
    # GIVEN alerts from a real doc:
    doc = _doc_for([_lifecycle("source_offline", "CAM-002", 12,
                               reason="broker_disconnect")])
    alerts = observability.evaluate_alerts(doc)
    sidecar = tmp_path / "findings.jsonl"

    # WHEN they are written to a sidecar that does not exist yet:
    created = observability.write_findings(
        alerts, sidecar, stamp="2026-12-25T06:00:30+00:00", doc=doc)

    # THEN the rows are real, ADVISORY, id'd, and carry their evidence:
    assert len(created) == 1
    row = created[0]
    assert row["finding_id"] == "FND-HL-001"
    assert row["status"] == "advisory"   # human approves, never auto-act
    assert row["reported_at"] == "2026-12-25T06:00:30+00:00"
    assert row["evidence"]["dedup_key"] == "health:offline:CAM-002"
    assert row["evidence"]["health_doc"]["t"] == doc["t"]
    assert "evidence:" in row["sentence"]   # a finding without refs is noise
    assert sidecar.read_text(encoding="utf-8").count("\n") == 1


def test_write_findings_dedupes_and_never_rewrites(tmp_path):
    # GIVEN a sidecar that already carries the finding:
    doc = _doc_for([_lifecycle("source_offline", "CAM-002", 12,
                               reason="broker_disconnect")])
    alerts = observability.evaluate_alerts(doc)
    sidecar = tmp_path / "findings.jsonl"
    observability.write_findings(alerts, sidecar,
                                 stamp="2026-12-25T06:00:30+00:00", doc=doc)
    bytes_after_first = sidecar.read_bytes()

    # WHEN the same evaluation runs again:
    created = observability.write_findings(alerts, sidecar,
                                           stamp="2026-12-25T06:01:00+00:00",
                                           doc=doc)

    # THEN nothing new is written and the first row's bytes are intact
    # (append-only: no rewriting, no rewriting history):
    assert created == []
    assert sidecar.read_bytes() == bytes_after_first


# ---------------------------------------------------------------------------
# 3. telemetry — the real SDK's own exporters, no mocks
# ---------------------------------------------------------------------------
def _metric_map(reader) -> dict[str, list[tuple[dict, float]]]:
    # SDK 1.46: get_metrics_data() returns a MetricsData (or None when
    # nothing was collected) — not a bare list.
    data = reader.get_metrics_data()
    out: dict[str, list[tuple[dict, float]]] = {}
    if data is None:
        return out
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                out[metric.name] = [(dict(dp.attributes), dp.value)
                                    for dp in metric.data.data_points]
    return out


def test_run_health_evaluation_emits_real_spans_and_metrics(tmp_path):
    # GIVEN a real log with one healthy source and one declared offline:
    _write_log(tmp_path, [
        _wire("CAM-001", 1, 10),
        _lifecycle("source_offline", "CAM-002", 12, reason="broker_disconnect"),
    ])
    (tracer, meter, span_exporter, metric_reader) = (
        observability.in_memory_telemetry())

    # WHEN one evaluation runs through it:
    result = observability.run_health_evaluation(
        tmp_path, findings_path=tmp_path / "findings.jsonl", t=T,
        tracer_provider=tracer, meter_provider=meter)

    # THEN the spans are exported with their attributes:
    names = [s.name for s in span_exporter.get_finished_spans()]
    assert "health.evaluate" in names
    assert "health.emit_alerts" in names
    emit = next(s for s in span_exporter.get_finished_spans()
                if s.name == "health.emit_alerts")
    assert emit.attributes["m6.alerts"] == 1

    # AND the counters are exported with real values:
    metrics = _metric_map(metric_reader)
    assert metrics["m6.health.evaluations"][0][1] == 1
    states = {(attrs.get("source"), attrs.get("state"))
              for attrs, _ in metrics["m6.health.source_states"]}
    assert ("CAM-001", "online") in states
    assert ("CAM-002", "broker_down") in states
    kinds = {attrs.get("kind"): value
             for attrs, value in metrics["m6.health.alerts_created"]}
    assert kinds.get("offline") == 1

    # AND the result matches what the sidecar actually holds:
    assert len(result["created"]) == 1
    assert len(result["alerts"]) == 1


def test_findings_dedup_across_two_real_evaluations(tmp_path):
    # GIVEN a declared outage in a real log:
    _write_log(tmp_path, [_lifecycle("source_offline", "CAM-002", 12,
                                     reason="broker_disconnect")])
    sidecar = tmp_path / "findings.jsonl"
    kwargs = dict(findings_path=sidecar, t=T)

    # WHEN two evaluations run in sequence:
    first = observability.run_health_evaluation(tmp_path, **kwargs)
    second = observability.run_health_evaluation(tmp_path, **kwargs)

    # THEN the first writes the finding, the second writes nothing,
    # and the sidecar holds exactly one row:
    assert len(first["created"]) == 1
    assert second["created"] == []
    rows = [json.loads(line)
            for line in sidecar.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["status"] == "advisory"


# ---------------------------------------------------------------------------
# 4. dirt is data — torn tail and corrupt lines warn, never crash
# ---------------------------------------------------------------------------
def test_torn_tail_warns_and_surfaces_without_crashing(tmp_path, capsys):
    # GIVEN a log whose last line is torn mid-write:
    _write_log(tmp_path, [_wire("CAM-001", 1, 10)],
               raw_tail='{"at": "2026-12-25T06:00:2')
    stream = io.StringIO()
    logger = logging.getLogger("m6-test-torn")
    logger.handlers.clear()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(observability.JsonFormatter())
    logger.addHandler(handler)
    logger.propagate = False

    # WHEN the evaluation runs:
    result = observability.run_health_evaluation(
        tmp_path, findings_path=tmp_path / "findings.jsonl", t=T,
        logger=logger)

    # THEN the doc says torn, every source is torn (the decisive record
    # may be in the torn region), and the log carries a warning line:
    assert result["doc"]["torn_tail"] is True
    assert all(s["state"] == health._STATE_TORN
               for s in result["doc"]["sources"].values())
    warning_lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert any(rec["level"] == "warning" and "torn" in rec["msg"]
               for rec in warning_lines)


def test_corrupt_mid_file_line_reported_as_data_not_fatal(tmp_path):
    # GIVEN a corrupt line in the middle of an otherwise healthy log:
    _write_log(tmp_path, [_wire("CAM-001", 1, 10)],
               raw_tail=None)
    path = tmp_path / health.LOG_NAME
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text(lines[0] + "\n" + "{not json at all}\n" + "\n".join(
        lines[1:]) + "\n", encoding="utf-8")

    events, torn_tail, corrupt_lines = health.read_ingest_log(path)

    # THEN the corrupt line is reported by number, the events survive,
    # and the file was never "repaired" (append-only reader discipline):
    assert torn_tail is False
    assert corrupt_lines == [2]
    assert len(events) == 1


# ---------------------------------------------------------------------------
# 5. structured logs + CLI
# ---------------------------------------------------------------------------
def test_json_formatter_emits_one_parseable_line_with_fields():
    stream = io.StringIO()
    logger = logging.getLogger("m6-test-fmt")
    logger.handlers.clear()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(observability.JsonFormatter())
    logger.addHandler(handler)
    logger.propagate = False

    observability.log(logger, "warning", "health alert", source="CAM-002",
                      state="broker_down")

    # THEN exactly one JSON line, with the standard keys and the fields:
    lines = stream.getvalue().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["level"] == "warning"
    assert rec["logger"] == "m6-test-fmt"
    assert rec["msg"] == "health alert"
    assert rec["source"] == "CAM-002"
    assert rec["state"] == "broker_down"
    assert "ts" in rec


def test_cli_alert_exits_1_and_dumps_telemetry_on_unhealthy_log(tmp_path,
                                                                 capsys):
    # GIVEN an unhealthy real log:
    _write_log(tmp_path, [_lifecycle("source_offline", "CAM-002", 12,
                                     reason="broker_disconnect")])

    # WHEN the CLI runs with a fixed t:
    code = observability.main(["alert", "--run-dir", str(tmp_path),
                               "--t", str(T)])
    out = capsys.readouterr().out

    # THEN exit says unhealthy, the dump shows the alert and the spans,
    # and the finding landed in the default sidecar:
    assert code == 1
    assert "CAM-002" in out
    assert "health.evaluate" in out            # console span exporter ran
    assert (tmp_path / "findings.jsonl").exists()


def test_cli_alert_exits_0_on_healthy_log(tmp_path, capsys):
    # GIVEN a log where every source is online:
    _write_log(tmp_path, [_wire("CAM-001", 1, 5), _wire("CAM-001", 2, 1)])

    # WHEN the CLI runs:
    code = observability.main(["alert", "--run-dir", str(tmp_path),
                               "--t", str(T)])

    # THEN exit 0, no alert sentences, no findings:
    out = capsys.readouterr().out
    assert code == 0
    assert '"alerts": []' in out
    assert not (tmp_path / "findings.jsonl").exists()