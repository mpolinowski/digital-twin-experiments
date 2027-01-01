"""T6's observability gate: the findings sidecar, the bridge's
telemetry wiring, and the store's own voice at the door.

Three seams, each pinned where it lives:

  - ``findings.write_broker_down``: m4's record shape, m6's dedup
    discipline — the SAME outage never pages twice, and a restart
    cannot re-page it either (the dedup key is re-read from the
    sidecar's own history, not held in memory);
  - ``bridge.MqttBridge``: the transport-down cascade writes the
    finding, runs it under a span, and measures the signals — asserted
    through the SDK's OWN in-memory exporters (m6's ``in_memory_telemetry``
    is the assertion, nothing is mocked);
  - ``store.LiveStore.require_built``: one JSON line at the door —
    WHICH store (address+database only, never WITH WHAT) and WHICH
    schema. A password must never ride a log line.

Plus m9's own observability module: the JSON handler on the ``m9``
hierarchy (m6's formatter, m9's loggers), and the metric-flush cadence
for a long-running host.
"""
from __future__ import annotations

import io
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from milestone_6_app.observability import in_memory_telemetry

from milestone_9_app import observability
from milestone_9_app.bridge import TOPIC_ROOT, MqttBridge
from milestone_9_app.config import MqttConfig
from milestone_9_app.findings import dedup_key, write_broker_down
from milestone_9_app.live import (
    TRANSPORT_DOWN,
    LiveHub,
)
from milestone_9_app.migrate import migrate
from milestone_9_app.store import LOG as STORE_LOG, SCHEMA, dsn_handle

AT = "2027-01-02T00:00:00.000+00:00"


def _clock():
    """Deterministic stamps — same shape as test_t2_bridge's (monotonic
    milliseconds, ISO; lexicographic order matches real order)."""
    base = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
    ticks = iter(range(1, 10000))

    def tick() -> str:
        return (base + timedelta(milliseconds=next(ticks) * 1000)
                ).isoformat(timespec="milliseconds")

    return tick


def _birth_payload():
    return json.dumps({"metrics": ["snapshot"], "emitter": "m9-sim"})


def _metric_map(reader) -> dict[str, list[tuple[dict, float]]]:
    # SDK 1.46: get_metrics_data() returns a MetricsData (or None when
    # nothing was collected) — m6's test_r2 reads it the same way.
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


def _counter_sum(metrics: dict, name: str) -> float:
    return sum(value for _, value in metrics.get(name, []))


class _RecordCollector(logging.Handler):
    """Captures records on the logger it is attached to — immune to the
    ``m9`` hierarchy's propagate flag (which setup_logging turns off on
    purpose), so these assertions never depend on test order."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


# ---------------------------------------------------------------------------
# findings.write_broker_down — m4's shape, m6's discipline
# ---------------------------------------------------------------------------
def test_dedup_key_is_the_outage_identity():
    # One broker, one condition, one source — stable across restarts,
    # which is the whole point of deduping on it.
    assert dedup_key() == "transport:broker_down:bridge"


def test_write_broker_down_appends_one_m4_shaped_record(tmp_path):
    # GIVEN an empty sidecar:
    sidecar = tmp_path / "findings.jsonl"

    # WHEN the bridge reports the outage:
    record = write_broker_down(sidecar, at=AT,
                               detail="connection reset by peer",
                               devices_declared=3)

    # THEN the record is m4's contract, and the sentence cites BOTH the
    # wire's reason and the lifecycle fact (a finding without evidence
    # is a rumour):
    assert record is not None
    for key in ("finding_id", "source", "sentence", "reported_at",
                "status"):
        assert key in record
    assert record["finding_id"].startswith("FND-TL-")
    assert record["status"] == "advisory"  # ADVISORY only — a human approves
    assert "connection reset by peer" in record["sentence"]
    assert AT in record["sentence"]
    assert record["evidence"]["dedup_key"] == dedup_key()
    assert record["evidence"]["devices_declared_unobservable"] == 3


def test_write_broker_down_dedups_against_the_records_own_history(
        tmp_path):
    # GIVEN the outage already on the record:
    sidecar = tmp_path / "findings.jsonl"
    first = write_broker_down(sidecar, at=AT,
                              detail="connection reset by peer",
                              devices_declared=1)
    assert first is not None
    bytes_after_first = sidecar.read_bytes()

    # WHEN the same outage pages again (a restart re-reads the record,
    # it does not trust memory):
    second = write_broker_down(sidecar, at="2027-01-02T00:05:00.000+00:00",
                               detail="connection reset by peer",
                               devices_declared=1)

    # THEN nothing new is written — the same outage never pages twice,
    # and the record's bytes are intact (append-only, never rewritten):
    assert second is None
    assert sidecar.read_bytes() == bytes_after_first


# ---------------------------------------------------------------------------
# the bridge — the finding, the span, the counters
# ---------------------------------------------------------------------------
def _wired_bridge(clean_dsn, tmp_path, telemetry, *, with_findings=True):
    """A bridge over a fresh store with T6's seams injected."""
    tracer, meter, span_exporter, metric_reader = telemetry
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    hub = LiveHub()
    findings = tmp_path / "findings.jsonl"
    b = MqttBridge(
        MqttConfig(broker="127.0.0.1", port=18883), store, hub,
        clock=_clock(),
        findings_path=findings if with_findings else None,
        tracer_provider=tracer, meter_provider=meter)
    return b, store, hub, findings, span_exporter, metric_reader


@pytest.fixture()
def telemetry():
    return in_memory_telemetry()


def test_transport_down_writes_the_finding_under_a_span(clean_dsn, tmp_path,
                                                        telemetry):
    # GIVEN a bridge with all four T6 seams wired:
    b, _, hub, findings, span_exporter, metric_reader = _wired_bridge(
        clean_dsn, tmp_path, telemetry)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/SIM-VISION-CAM", _birth_payload())
    assert hub.status()["devices"][0]["state"] == "online"

    # WHEN the link drops:
    b._transport_down("connection reset by peer")

    # THEN the finding is on the sidecar, citing the wire's reason and
    # the declared devices:
    rows = [json.loads(line) for line in findings.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["evidence"]["dedup_key"] == dedup_key()
    assert rows[0]["evidence"]["devices_declared_unobservable"] == 1
    assert "connection reset by peer" in rows[0]["sentence"]

    # AND the write ran under a span, and the signals were measured at
    # the source (the SDK's own exporters — nothing mocked):
    names = [s.name for s in span_exporter.get_finished_spans()]
    assert "findings.write" in names
    metrics = _metric_map(metric_reader)
    assert _counter_sum(metrics, "m9.findings.created") == 1
    assert _counter_sum(metrics, "m9.findings.deduped") == 0
    assert _counter_sum(metrics, "m9.bridge.transport_events") == 1


def test_a_second_outage_pages_once_the_record_holds_it(clean_dsn, tmp_path,
                                                        telemetry):
    # GIVEN a bridge that already wrote the broker-down finding:
    b, _, _, findings, _, metric_reader = _wired_bridge(
        clean_dsn, tmp_path, telemetry)
    b._transport_down("connection reset by peer")
    assert findings.exists()

    # WHEN the link flaps again without recovering first (the record
    # still holds the outage):
    b._transport_down("connection reset by peer")

    # THEN the sidecar holds ONE row — the dedup key is re-read from
    # the record every time, not held in memory — and the counters say
    # which path each write took:
    rows = [json.loads(line) for line in findings.read_text().splitlines()]
    assert len(rows) == 1
    metrics = _metric_map(metric_reader)
    assert _counter_sum(metrics, "m9.findings.created") == 1
    assert _counter_sum(metrics, "m9.findings.deduped") == 1


def test_a_findings_write_failure_never_fails_the_lane(clean_dsn, tmp_path,
                                                       telemetry):
    # GIVEN a bridge whose findings path is unwritable (a directory
    # where the sidecar should be — OSError at the door):
    b, _, hub, findings, _, _ = _wired_bridge(clean_dsn, tmp_path, telemetry)
    findings.mkdir()  # a directory is not a sidecar: every write fails

    # WHEN the link drops anyway:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/SIM-VISION-CAM", _birth_payload())
    b._transport_down("connection reset by peer")

    # THEN the outage is still on the record (hub + lifecycle — the
    # record is the truth; the finding is the advisory copy):
    assert hub.status()["transport"]["state"] == TRANSPORT_DOWN
    gaps = hub.status()["gaps"]
    assert len(gaps) == 1


def test_the_findings_omission_is_said_out_loud(clean_dsn, tmp_path):
    # GIVEN a bridge with NO findings sidecar (the named omission —
    # the stack must say so, never be silent):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    b = MqttBridge(MqttConfig(broker="127.0.0.1", port=18883), store,
                   LiveHub(), clock=_clock())
    collector = _RecordCollector()
    bridge_logger = logging.getLogger("m9.bridge")
    bridge_logger.addHandler(collector)
    bridge_logger.setLevel(logging.INFO)  # no handler installed in
    # tests: the effective level would be root's WARNING, and the
    # omission line is info — the stack installs INFO at its door.
    # The paho shell is the only thing start() touches that this test
    # has no broker for: the seam under test is the LOG at the door.
    b._client = SimpleNamespace(
        connect=lambda *a, **k: None, loop_start=lambda: None)

    try:
        # WHEN the bridge starts without --findings:
        b.start()
    finally:
        bridge_logger.removeHandler(collector)
        bridge_logger.setLevel(logging.NOTSET)

    # THEN the omission is named in the log — and the lane still ran:
    messages = [r.getMessage() for r in collector.records]
    assert any("findings lane not configured" in m for m in messages)
    assert any("pass --findings" in m.lower() or "--findings" in m
               for m in messages)


# ---------------------------------------------------------------------------
# the store — its own voice at the door, address only
# ---------------------------------------------------------------------------
def test_dsn_handle_never_carries_the_password():
    handle = dsn_handle("postgresql://user:secret@db.example:5432/twin")
    assert handle == "db.example:5432/twin"
    assert "secret" not in handle
    # An unparseable DSN degrades to 'unnamed' — the log's job is the
    # fact, not the string:
    assert dsn_handle("not a dsn at all") == "unnamed"


def test_store_require_built_logs_which_store_and_which_schema(
        clean_dsn, tmp_path):
    # GIVEN a built store:
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    collector = _RecordCollector()
    STORE_LOG.addHandler(collector)
    STORE_LOG.setLevel(logging.INFO)  # same reason as the bridge test:
    # the stack installs INFO at its door; tests must say so too.

    try:
        # WHEN a reader opens the projection at the door:
        store.require_built()
    finally:
        STORE_LOG.removeHandler(collector)
        STORE_LOG.setLevel(logging.NOTSET)

    # THEN exactly one line names WHICH store (address+database only,
    # never WITH WHAT) and WHICH schema:
    opened = [r for r in collector.records
              if r.getMessage() == "store open — schema stamp served"]
    assert len(opened) == 1
    fields = opened[0].fields
    assert fields["schema"] == SCHEMA
    assert "secret" not in fields["store"]
    assert fields["store"].endswith("/twin_test")  # the test DSN's db


# ---------------------------------------------------------------------------
# m9's observability module — the JSON handler, the flush cadence
# ---------------------------------------------------------------------------
def test_setup_logging_emits_m6_shape_json_and_never_doubles_handlers():
    # Isolate the hierarchy first: other gates' entry-point tests
    # (twin.main installs the JSON handler) may have left one behind,
    # and this test pins setup_logging's OWN behavior, not its history.
    logger = logging.getLogger(observability.ROOT)
    saved_handlers = list(logger.handlers)
    saved_propagate = logger.propagate
    for handler in saved_handlers:
        logger.removeHandler(handler)

    # GIVEN a redirected stream:
    stream = io.StringIO()
    logger = observability.setup_logging(stream=stream)

    try:
        # WHEN it is re-run (every entry point calls it idempotently):
        observability.setup_logging(stream=io.StringIO())

        # THEN the handler count did not double:
        assert len(logger.handlers) == 1

        # AND a child seam's record comes out as ONE JSON line in m6's
        # shape — msg, level, logger, and the fields riding on it:
        logging.getLogger("m9.store").info(
            "lane up", extra={"fields": {"store": "db/twin"}})
        row = json.loads(stream.getvalue().strip())
        assert row["msg"] == "lane up"
        assert row["level"] == "info"
        assert row["logger"] == "m9.store"
        assert row["store"] == "db/twin"
        assert "ts" in row
    finally:
        # Restore the hierarchy exactly as found:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        logger.handlers.extend(saved_handlers)
        logger.propagate = saved_propagate


def test_metric_flush_thread_is_a_daemon_that_flushes_on_its_timer():
    # GIVEN a provider with a counter waiting to be exported:
    _tracer, meter_provider, _span_exporter, metric_reader = (
        in_memory_telemetry())
    counter = meter_provider.get_meter("m9.test").create_counter(
        "m9.test.flush_probe")
    counter.add(2)

    # WHEN the flush cadence starts (a long-running host flushes on its
    # own timer; nobody calls force_flush by hand):
    thread = observability.start_metric_flush(meter_provider, 0.02)

    try:
        # THEN the thread is a daemon (a killed container never lingers
        # on it) and the counter lands on the reader without a manual
        # flush:
        assert thread.name == "m9-metric-flush"
        assert thread.daemon
        deadline = time.monotonic() + 2.0
        total = 0.0
        while time.monotonic() < deadline:
            total = _counter_sum(_metric_map(metric_reader),
                                 "m9.test.flush_probe")
            if total == 2:
                break
            time.sleep(0.05)
        assert total == 2
    finally:
        thread.join(timeout=0.1)