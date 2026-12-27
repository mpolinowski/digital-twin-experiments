"""L3 — lifecycle, health, and the trichotomy (MISSION L3, ROADMAP 2.3).

Discipline: no network, no MQTT, no mocks. Every test drives the REAL
``LifecycleMonitor`` + ``IngestPipeline`` against a temp log and reads it
back with the REAL ``health`` reader. The write side (monitor) is steered
through its seams (transport_connected/lost, check_silence, ingest) with a
fake clock; the read side (``health_doc``) is a pure function of
(events, t), so the trichotomy is proven *from the log alone*.

The three states the watchdog must tell apart:

- ``camera_offline`` — transport story intact, source silent (declared
  ``silent_camera`` or derived from the silence threshold).
- ``broker_down``    — the connection side declared ``broker_disconnect``.
- ``torn``           — the log's tail is torn and no death stands: the
  decisive record may be in the torn region, so state is unknowable.
"""
from __future__ import annotations

import json

import pytest

from milestone_3_app import health, registry
from milestone_3_app.adapter import IngestPipeline
from milestone_3_app.lifecycle import (
    GAP_CAMERA_SILENT,
    GAP_SEQ_HOLE,
    GAP_TRANSPORT_BLIND,
    LifecycleMonitor,
    REASON_BIRTH,
    REASON_BROKER_DISCONNECT,
    REASON_REBIRTH,
    REASON_SILENT_CAMERA,
)

MQTT_ID = "224"
SID = "CAM-224"


# --- helpers ------------------------------------------------------------------
class FakeClock:
    """The monitor's float clock (silence arithmetic). Distinct from the
    pipeline's wall clock, which stamps each record's ``at``."""

    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


def make_pipe(run_dir, mqtt_id: str = MQTT_ID) -> IngestPipeline:
    return IngestPipeline(run_dir, mqtt_id)


def wire(suffix: str = "mute/state/motion", val: str = "0",
         mqtt_id: str = MQTT_ID) -> tuple[str, str]:
    return f"cameras/{mqtt_id}/{suffix}", json.dumps({"val": val})


def read_log(run_dir):
    return health.read_ingest_log(run_dir / "ingest.jsonl")


def of_type(events, etype):
    return [e for e in events if e["type"] == etype]


def last_wire_epoch(events):
    """Epoch of the last wire record (has a seq) — the read-side clock
    anchor for derived-silence tests."""
    epochs = [health._epoch(e["at"]) for e in events
              if isinstance(e.get("payload"), dict)
              and isinstance(e["payload"].get("seq"), int)]
    epochs = [e for e in epochs if e is not None]
    return max(epochs) if epochs else None


def raw_record(seq: int, at: str = "2026-01-01T00:00:00+00:00") -> str:
    """A minimal wire record, written directly to the log to simulate an
    out-of-band writer / a restart over an existing log."""
    return json.dumps({
        "event_id": f"ING-{seq:06d}", "type": "heartbeat", "at": at,
        "payload": {"source_entity_id": SID, "seq": seq, "val": "0"}})


def monitor_on(run_dir, clock=None):
    pipe = make_pipe(run_dir)
    return LifecycleMonitor(pipe, clock=clock or FakeClock()), pipe


# --- birth / death basics -----------------------------------------------------
def test_first_wire_message_births_the_source(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    events, _, _ = read_log(tmp_path)
    births = [e for e in of_type(events, "source_online")
              if e["payload"].get("reason") == REASON_BIRTH]
    assert len(births) == 1
    assert births[0]["payload"]["source_entity_id"] == SID


def test_connection_alone_does_not_birth(tmp_path):
    # Sparkplug discipline: the device announces itself by SPEAKING, not by
    # the transport coming up. A connection with no wire message is silent.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    events, _, _ = read_log(tmp_path)
    assert of_type(events, "source_online") == []
    assert of_type(events, "source_offline") == []


def test_check_silence_declares_a_silent_camera(tmp_path):
    clock = FakeClock(1000.0)
    mon, _ = monitor_on(tmp_path, clock=clock)
    mon.transport_connected()
    mon.ingest(*wire())
    clock.advance(100)  # 100s of silence, threshold 45
    mon.check_silence(45.0)
    events, _, _ = read_log(tmp_path)
    offs = of_type(events, "source_offline")
    assert len(offs) == 1
    assert offs[0]["payload"]["reason"] == REASON_SILENT_CAMERA


def test_silence_threshold_is_an_input(tmp_path):
    # 40s of silence: under a 45s threshold nothing is declared; over a 30s
    # threshold it is. The threshold is a real input, not a constant.
    clock = FakeClock(1000.0)
    mon, _ = monitor_on(tmp_path, clock=clock)
    mon.transport_connected()
    mon.ingest(*wire())
    clock.advance(40)
    mon.check_silence(45.0)
    events, _, _ = read_log(tmp_path)
    assert of_type(events, "source_offline") == []
    clock.advance(10)  # now 50s
    mon.check_silence(45.0)
    events, _, _ = read_log(tmp_path)
    assert len(of_type(events, "source_offline")) == 1


def test_transport_lost_declares_broker_down(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    mon.transport_lost(detail="connection reset")
    events, _, _ = read_log(tmp_path)
    offs = of_type(events, "source_offline")
    assert len(offs) == 1
    assert offs[0]["payload"]["reason"] == REASON_BROKER_DISCONNECT


def test_transport_lost_without_prior_observation_declares_nothing(tmp_path):
    # Nothing was ever observed → nothing to retire.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.transport_lost()
    events, _, _ = read_log(tmp_path)
    assert of_type(events, "source_offline") == []


# --- the trichotomy, from the log alone --------------------------------------
def test_trichotomy_three_planted_scenarios_three_distinct_states(tmp_path):
    # Scenario A — camera offline (transport intact, source went silent):
    cam_dir = tmp_path / "cam"
    clock = FakeClock(1000.0)
    mon_a, _ = monitor_on(cam_dir, clock=clock)
    mon_a.transport_connected()
    mon_a.ingest(*wire())
    clock.advance(100)
    mon_a.check_silence(45.0)
    events_a, torn_a, _ = read_log(cam_dir)
    state_a = health.health_doc(events_a, last_wire_epoch(events_a) + 1,
                                45.0, torn_a)
    state_a = next(iter(state_a["sources"].values()))["state"]

    # Scenario B — broker down (connection side declared it):
    br_dir = tmp_path / "broker"
    mon_b, _ = monitor_on(br_dir)
    mon_b.transport_connected()
    mon_b.ingest(*wire())
    mon_b.transport_lost()
    events_b, torn_b, _ = read_log(br_dir)
    state_b = health.health_doc(events_b, last_wire_epoch(events_b) + 1,
                                45.0, torn_b)
    state_b = next(iter(state_b["sources"].values()))["state"]

    # Scenario C — torn tail (log completeness suspect, no death stands):
    to_dir = tmp_path / "torn"
    to_dir.mkdir()
    mon_c, _ = monitor_on(to_dir)
    mon_c.transport_connected()
    mon_c.ingest(*wire())
    mon_c.ingest(*wire())
    with (to_dir / "ingest.jsonl").open("a") as fh:
        fh.write('{"event_id":"ING-000099","type":"heart')  # torn mid-write
    events_c, torn_c, _ = read_log(to_dir)
    assert torn_c is True  # the reader SAW the tear
    state_c = health.health_doc(events_c, last_wire_epoch(events_c) + 1,
                                45.0, torn_c)
    state_c = next(iter(state_c["sources"].values()))["state"]

    assert state_a == "camera_offline"
    assert state_b == "broker_down"
    assert state_c == "torn"
    assert len({state_a, state_b, state_c}) == 3  # all distinct


def test_camera_offline_also_derivable_without_a_declared_record(tmp_path):
    # The purest "from the log alone": only wire events, no death record.
    # The reader derives camera_offline from the silence threshold.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    events, torn, _ = read_log(tmp_path)
    doc = health.health_doc(events, last_wire_epoch(events) + 100, 45.0, torn)
    src = next(iter(doc["sources"].values()))
    assert src["state"] == "camera_offline"
    assert src["reason"] == "silence_threshold"
    assert src["silent_for_s"] == pytest.approx(100.0, abs=1.0)


def test_online_when_seen_within_threshold(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    events, torn, _ = read_log(tmp_path)
    doc = health.health_doc(events, last_wire_epoch(events) + 1, 45.0, torn)
    assert next(iter(doc["sources"].values()))["state"] == "online"


def test_torn_does_not_override_a_complete_death_declaration(tmp_path):
    # A trailing source_offline is a COMPLETE record; the tear is after it.
    # The declaration stands (broker_down), but the doc flags log_torn.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    mon.transport_lost()
    with (tmp_path / "ingest.jsonl").open("a") as fh:
        fh.write('{"event_id":"ING-000099","type":"heart')
    events, torn, _ = read_log(tmp_path)
    assert torn is True
    doc = health.health_doc(events, last_wire_epoch(events) + 1, 45.0, torn)
    src = next(iter(doc["sources"].values()))
    assert src["state"] == "broker_down"
    assert src["log_torn"] is True


def test_resume_truncates_the_uncommitted_torn_tail(tmp_path):
    # A reader quarantines a torn tail; a WRITER cannot append after one:
    # the next record would fuse onto the fragment's line and the reader
    # would drop both — silent data loss on the recovery path. Resume
    # truncates the uncommitted tail first (the fragment was never
    # committed — a writer died mid-flush), then appends cleanly.
    # GIVEN a log with one committed record and a torn fragment after it:
    log = tmp_path / "ingest.jsonl"
    log.write_text(raw_record(1) + "\n" + '{"event_id":"ING-000002","typ',
                   encoding="utf-8")

    # WHEN a pipeline resumes from that log and ingests:
    pipe = make_pipe(tmp_path)
    rec = pipe.ingest(*wire())

    # THEN the fragment is gone, the committed record stands, and the
    # fresh record joins as a complete, parseable line — not fused debris:
    events, torn, _ = read_log(tmp_path)
    assert torn is False
    assert [e["event_id"] for e in events] == ["ING-000001", "ING-000002"]
    assert rec is not None
    assert rec["event_id"] == "ING-000002"  # ids continued from the log
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(json.loads(line) for line in lines)  # every line whole


# --- gap accounting ------------------------------------------------------------
def test_transport_blind_gap_closes_on_rebirth(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())          # birth, seq 1
    mon.transport_lost()         # broker_disconnect
    mon.transport_connected()
    mon.ingest(*wire())          # rebirth
    events, _, _ = read_log(tmp_path)

    gaps = of_type(events, "source_gap")
    blind = [g for g in gaps if g["payload"].get("reason") == GAP_TRANSPORT_BLIND]
    assert len(blind) == 1
    g = blind[0]["payload"]
    assert g["gap_start"] is not None and g["gap_end"] is not None
    # the wire carries no seq → missed count is unmeasurable, and we say so
    assert "unmeasurable" in g["missed"]

    rebirths = [e for e in of_type(events, "source_online")
                if e["payload"].get("reason") == REASON_REBIRTH]
    assert len(rebirths) == 1
    # the gap precedes the rebirth (accounting first, then the rebirth)
    assert blind[0]["event_id"] < rebirths[0]["event_id"]


def test_camera_silent_gap_uses_its_own_reason(tmp_path):
    clock = FakeClock(1000.0)
    mon, _ = monitor_on(tmp_path, clock=clock)
    mon.transport_connected()
    mon.ingest(*wire())
    clock.advance(100)
    mon.check_silence(45.0)      # silent_camera offline
    mon.ingest(*wire())          # rebirth
    events, _, _ = read_log(tmp_path)
    gaps = of_type(events, "source_gap")
    silent = [g for g in gaps
              if g["payload"].get("reason") == GAP_CAMERA_SILENT]
    assert len(silent) == 1     # NOT transport_blind — the transport was fine


def test_open_gap_is_open_until_rebirth(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    mon.transport_lost()        # gap recorded? no — gap comes at rebirth.
    events, _, _ = read_log(tmp_path)
    doc = health.health_doc(events, last_wire_epoch(events) + 1, 45.0, False)
    src = next(iter(doc["sources"].values()))
    assert src["state"] == "broker_down"
    assert src["open_gaps"] == 0  # no blind-gap record yet (it comes at rebirth)

    mon.transport_connected()
    mon.ingest(*wire())          # rebirth → gap recorded then closed
    events, _, _ = read_log(tmp_path)
    doc = health.health_doc(events, last_wire_epoch(events) + 1, 45.0, False)
    src = next(iter(doc["sources"].values()))
    assert src["state"] == "online"
    assert len(src["gaps"]) == 1
    assert src["open_gaps"] == 0  # closed by the rebirth


def test_seq_hole_named_on_restart(tmp_path):
    # A log with a discontinuity (seq 1,2,5): a restart re-scans and names
    # the missing range 3..4.
    (tmp_path / "ingest.jsonl").write_text(
        raw_record(1) + "\n" + raw_record(2) + "\n" + raw_record(5) + "\n")
    monitor_on(tmp_path)  # constructing runs the resume scan → names the hole
    events, _, _ = read_log(tmp_path)
    holes = [g for g in of_type(events, "source_gap")
             if g["payload"].get("reason") == GAP_SEQ_HOLE]
    assert len(holes) == 1
    assert holes[0]["payload"]["missing_from"] == 3
    assert holes[0]["payload"]["missing_to"] == 4


def test_name_seq_hole_consults_the_log_not_a_blind_range(tmp_path):
    # present = {1,2,5}; a discontinuity 2→6 must name 3..4 only (5 exists
    # out-of-band), not 3..5.
    (tmp_path / "ingest.jsonl").write_text(
        raw_record(1) + "\n" + raw_record(2) + "\n" + raw_record(5) + "\n")
    mon, _ = monitor_on(tmp_path)
    # erase the resume-scan gap so we can drive _name_seq_hole cleanly
    (tmp_path / "ingest.jsonl").write_text(
        raw_record(1) + "\n" + raw_record(2) + "\n" + raw_record(5) + "\n")
    mon._name_seq_hole(last=2, seq=6)
    events, _, _ = read_log(tmp_path)
    holes = [g for g in of_type(events, "source_gap")
             if g["payload"].get("reason") == GAP_SEQ_HOLE]
    assert len(holes) == 1
    assert holes[0]["payload"]["missing_from"] == 3
    assert holes[0]["payload"]["missing_to"] == 4


def test_restart_does_not_duplicate_a_recorded_hole(tmp_path):
    (tmp_path / "ingest.jsonl").write_text(
        raw_record(1) + "\n" + raw_record(2) + "\n" + raw_record(5) + "\n")
    monitor_on(tmp_path)          # first restart names 3..4
    monitor_on(tmp_path)          # second restart must NOT re-name it
    events, _, _ = read_log(tmp_path)
    holes = [g for g in of_type(events, "source_gap")
             if g["payload"].get("reason") == GAP_SEQ_HOLE]
    assert len(holes) == 1


def test_gap_never_backfills(tmp_path):
    # After a transport_blind rebirth, the log must contain no wire records
    # for the blind window — the gap is accounted, the missed messages are
    # not invented.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    r1 = mon.ingest(*wire())
    mon.transport_lost()
    mon.transport_connected()
    r2 = mon.ingest(*wire())
    events, _, _ = read_log(tmp_path)
    seqs = sorted(e["payload"]["seq"] for e in events
                  if isinstance(e.get("payload"), dict)
                  and isinstance(e["payload"].get("seq"), int))
    # exactly two wire records (seq 1 and 2), no fabricated middle
    assert seqs == [r1["payload"]["seq"], r2["payload"]["seq"]]
    assert len(of_type(events, "source_gap")) == 1


# --- health purity -------------------------------------------------------------
def test_health_doc_is_pure_and_deterministic(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    mon.ingest(*wire())
    events, torn, _ = read_log(tmp_path)
    t = 1798300000.0
    d1 = health.health_doc(events, t, 45.0, torn)
    d2 = health.health_doc(events, t, 45.0, torn)
    assert d1 == d2
    json.dumps(d1)  # no datetime objects, no non-serializable state


def test_health_doc_t_is_a_real_input(tmp_path):
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    events, torn, _ = read_log(tmp_path)
    base = last_wire_epoch(events)
    d_near = health.health_doc(events, base + 1, 45.0, torn)
    d_far = health.health_doc(events, base + 1000, 45.0, torn)
    near = next(iter(d_near["sources"].values()))
    far = next(iter(d_far["sources"].values()))
    assert near["state"] == "online"
    assert far["state"] == "camera_offline"
    assert far["silent_for_s"] > near["silent_for_s"]


def test_health_doc_on_empty_log(tmp_path):
    doc = health.health_doc([], 1798300000.0, 45.0, False)
    assert doc["sources"] == {}
    assert doc["summary"] == {}
    assert doc["torn_tail"] is False


def test_reader_reports_torn_tail_and_corrupt_lines(tmp_path):
    log = tmp_path / "ingest.jsonl"
    log.write_text(raw_record(1) + "\n" + raw_record(2) + "\n")
    # mid-file corruption is reported as data, not raised
    lines = log.read_text().split("\n")
    lines[1] = "{not json"
    log.write_text("\n".join(lines) + "\n" + '{"event_id":"ING-3","typ')
    events, torn, corrupt = read_log(tmp_path)
    assert torn is True            # last line torn
    assert corrupt == [2]          # middle line corrupt, reported not raised
    assert len(events) == 1        # only the good first record parsed


# --- registry cleanliness of lifecycle records --------------------------------
def test_lifecycle_records_validate_against_the_registry(tmp_path):
    # Drive a full episode (birth → broker down → rebirth) and validate the
    # whole log: lifecycle records must be registry-clean (declared types,
    # resolvable entity refs), no violations.
    mon, _ = monitor_on(tmp_path)
    mon.transport_connected()
    mon.ingest(*wire())
    mon.transport_lost()
    mon.transport_connected()
    mon.ingest(*wire())
    result = registry.validate_log(tmp_path / "ingest.jsonl")
    assert result["violations"] == []
    assert result["undeclared_types"] == []
    events, _, _ = read_log(tmp_path)
    types = {e["type"] for e in events}
    assert {"source_online", "source_offline", "source_gap"} <= types


# --- emulator integration (end-to-end, still no network) ----------------------
def test_emulator_nominal_run_births_and_stays_online(tmp_path):
    from milestone_3_app.emulator import CameraEmulator

    emulator = CameraEmulator(seed=42, scenario="nominal")
    pipe = make_pipe(tmp_path, emulator.mqtt_id)
    mon = LifecycleMonitor(pipe, clock=FakeClock())
    mon.transport_connected()
    for topic, payload in emulator.messages():
        mon.ingest(topic, payload)

    events, torn, _ = read_log(tmp_path)
    assert torn is False
    births = [e for e in of_type(events, "source_online")
              if e["payload"].get("reason") == REASON_BIRTH]
    assert len(births) == 1
    doc = health.health_doc(events, last_wire_epoch(events) + 1, 45.0, torn)
    src = next(iter(doc["sources"].values()))
    assert src["state"] == "online"
    assert src["last_seq"] == max(
        e["payload"]["seq"] for e in events
        if isinstance(e.get("payload"), dict)
        and isinstance(e["payload"].get("seq"), int))