"""L2 — MQTT adapter + camera emulator. No mocks, no network.

The wire fixtures below are the recorded message shapes of the INSTAR cam
contract (netops parser ground truth, cross-checked against the live broker
in the L2 evidence run); the emulator stands in for the camera in every
deterministic test. The paho shell itself is proven by the live-camera
evidence run (broker connection + narrow subscription + ingestion) — that
is exactly the split the L2 gate names: emulator-driven test output plus a
live evidence log, and the live camera is never a test dependency.
"""
from __future__ import annotations

import base64
import json

import pytest

from milestone_3_app import registry
from milestone_3_app.adapter import (
    DECODERS, IngestPipeline, ParseError, load_mapping, main, narrow_topics,
)
from milestone_3_app.emulator import CameraEmulator

ROOT = "cameras/224"

# --- recorded wire shapes (the contract, not guesses) -------------------------
TRIGGERED_FIRE = '{"val": "1"}'
TRIGGERED_CLEAR = '{"val": "0"}'
TRIGGERS_ALL = '{"val": "4095"}'          # every known trigger bit
TRIGGERS_UNKNOWN = '{"val": "12287"}'     # 4095 | 8192 (unknown bit 13)
OBJECT_PERSON = '{"val": "1"}'
OBJECTS_TWO = json.dumps({"val": json.dumps([
    {"class": "person", "confidence": 0.91, "x": 12, "y": 34, "w": 56, "h": 78},
    {"class": "none", "confidence": 0.0, "x": 0, "y": 0, "w": 0, "h": 0},
    {"class": "vehicle", "confidence": 0.64, "x": 200, "y": 10, "w": 90, "h": 40},
    {"class": "none", "confidence": 0.0, "x": 0, "y": 0, "w": 0, "h": 0},
    {"class": "none", "confidence": 0.0, "x": 0, "y": 0, "w": 0, "h": 0},
    {"class": "none", "confidence": 0.0, "x": 0, "y": 0, "w": 0, "h": 0},
    {"class": "none", "confidence": 0.0, "x": 0, "y": 0, "w": 0, "h": 0},
    {"oops": "malformed slot"},
])})
SNAPSHOT_URI = ("data:image/jpeg;base64," + base64.b64encode(
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
).decode())
SNAPSHOT_MSG = json.dumps({"val": SNAPSHOT_URI})


def _pipeline(tmp_path, mqtt_id="224", **kwargs):
    return IngestPipeline(tmp_path, mqtt_id, **kwargs)


def _records(tmp_path):
    from milestone_3_app.store import iter_jsonl
    return [rec for _, rec in iter_jsonl(tmp_path / "ingest.jsonl")]


# --- mapping is data, validated against the model ------------------------------
def test_mapping_references_only_declared_events_and_known_decoders():
    mapping = load_mapping()
    assert mapping["registry_version"] == registry.REGISTRY_VERSION
    for rule in mapping["rules"]:
        assert rule["event"] in registry.CLASSES
        assert rule["decode"] in DECODERS


def test_subscriptions_are_narrow_and_refuse_a_bare_hash():
    mapping = load_mapping()
    topics = narrow_topics(mapping, "224")
    assert topics == [("cameras/224/status/#", 1),
                      ("cameras/224/mute/state/#", 1)]
    broken = {"subscriptions": [{"topic": "#", "qos": 1}]}
    with pytest.raises(SystemExit, match="stay narrow"):
        narrow_topics(broken, "224")


def test_mapping_targets_a_stale_registry_and_is_refused(tmp_path):
    mapping = load_mapping()
    mapping["registry_version"] = "0.0.1"
    stale = tmp_path / "mapping.json"
    stale.write_text(json.dumps(mapping))
    with pytest.raises(SystemExit, match="model moved"):
        load_mapping(stale)


# --- decode: the contract bites -------------------------------------------------
def _decode(tmp_path, topic_suffix, payload):
    pipe = _pipeline(tmp_path)
    record = pipe.ingest(f"{ROOT}/{topic_suffix}", payload)
    return record


def test_alarm_triggered_decodes_fire_and_clear(tmp_path):
    fire = _decode(tmp_path, "status/alarm/triggered", TRIGGERED_FIRE)
    clear = _decode(tmp_path, "status/alarm/triggered", TRIGGERED_CLEAR)
    assert fire["payload"]["alarm_state"] == "fire"
    assert clear["payload"]["alarm_state"] == "clear"
    assert fire["payload"]["source_entity_id"] == "CAM-224"


def test_unexpected_alarm_value_fails_closed(tmp_path):
    pipe = _pipeline(tmp_path)
    record = pipe.ingest(f"{ROOT}/status/alarm/triggered", '{"val": "7"}')
    assert record is None
    assert pipe.stats["decode_failures"] == 1
    assert not (tmp_path / "ingest.jsonl").exists()


def test_trigger_bitmask_decodes_and_preserves_unknown_bits(tmp_path):
    record = _decode(tmp_path, "status/alarm/triggered/triggers", TRIGGERS_ALL)
    assert record["payload"]["trigger_flags"] == [
        "area1", "area2", "area3", "area4", "pir", "input", "audio",
        "manual", "area5", "area6", "area7", "area8"]
    assert record["payload"]["unknown_trigger_bits"] == 0

    record = _decode(tmp_path, "status/alarm/triggered/triggers",
                     TRIGGERS_UNKNOWN)
    assert record["payload"]["trigger_val"] == 12287
    assert record["payload"]["unknown_trigger_bits"] == 8192  # bit 13 preserved
    assert "manual" in record["payload"]["trigger_flags"]


def test_object_bitmask_decodes(tmp_path):
    record = _decode(tmp_path, "status/alarm/triggered/object", OBJECT_PERSON)
    assert record["payload"]["object_flags"] == ["person"]


def test_val_wrapper_is_exact_single_key_only(tmp_path):
    # An ambiguous wrapper is not the contract: fail closed, never guess.
    record = _decode(tmp_path, "status/alarm/triggered",
                     '{"val": "1", "extra": "x"}')
    assert record is None


def test_objects_array_keeps_slots_and_reports_malformed(tmp_path):
    record = _decode(tmp_path, "status/alarm/triggered/objects", OBJECTS_TWO)
    detections = record["payload"]["detections"]
    assert [d["class"] for d in detections] == [
        "person", "none", "vehicle", "none", "none", "none", "none"]
    assert record["payload"]["malformed_slots"] == 1
    person = detections[0]
    assert person == {"class": "person", "confidence": 0.91,
                      "x": 12, "y": 34, "w": 56, "h": 78}


def test_all_malformed_slots_fail_closed(tmp_path):
    payload = json.dumps({"val": json.dumps([{"nope": 1}, "junk", 42])})
    record = _decode(tmp_path, "status/alarm/triggered/objects", payload)
    assert record is None


def test_negative_bitmask_fails_closed(tmp_path):
    record = _decode(tmp_path, "status/alarm/triggered/triggers",
                     '{"val": "-1"}')
    assert record is None


# --- fail closed: loud, counted, never invented ---------------------------------
def test_undecodable_payloads_are_counted_and_never_reach_the_log(tmp_path,
                                                                  capsys):
    pipe = _pipeline(tmp_path)
    pipe.ingest(f"{ROOT}/status/alarm/triggered", "not json at all")
    pipe.ingest(f"{ROOT}/status/alarm/triggered/triggers", '{"val": "abc"}')
    assert pipe.stats["decode_failures"] == 2
    assert pipe.stats["ingested"] == 0
    assert not (tmp_path / "ingest.jsonl").exists()  # nothing invented
    assert "decode failure" in capsys.readouterr().err


def test_unmapped_and_foreign_topics_are_counted_not_errors(tmp_path):
    pipe = _pipeline(tmp_path)
    # The retained config tree: under the root, not declared interesting.
    pipe.ingest(f"{ROOT}/status/alarm/sensitivity", '{"val": "3"}')
    # Another camera on the shared broker: never touched, not even routed.
    pipe.ingest("cameras/155/status/alarm/triggered", TRIGGERED_FIRE)
    assert pipe.stats["unmapped"] == 1
    assert pipe.stats["foreign"] == 1
    assert pipe.stats["ingested"] == 0


# --- snapshots: cited, never embedded -------------------------------------------
def test_snapshot_is_cited_by_sha256_and_the_blob_never_enters_the_log(
        tmp_path):
    pipe = _pipeline(tmp_path)
    record = pipe.ingest(f"{ROOT}/status/task/photoseries/snap/base64",
                         SNAPSHOT_MSG)
    payload = record["payload"]
    import hashlib
    expected = hashlib.sha256(
        base64.b64decode(SNAPSHOT_URI.split(",", 1)[1])).hexdigest()
    assert payload["sha256"] == expected
    assert payload["format"] == "jpeg"
    assert payload["path"] == f"snapshots/{expected}.jpg"
    jpeg = (tmp_path / "snapshots" / f"{expected}.jpg").read_bytes()
    assert len(jpeg) == payload["bytes"]
    assert jpeg.startswith(b"\xff\xd8\xff")
    log_line = (tmp_path / "ingest.jsonl").read_text()
    assert "base64" not in log_line.split('"sha256"')[0]  # no blob in the log
    assert SNAPSHOT_URI.split(",", 1)[1][:40] not in log_line


def test_snapshot_write_is_idempotent_across_duplicate_messages(tmp_path):
    pipe = _pipeline(tmp_path)
    first = pipe.ingest(f"{ROOT}/status/task/photoseries/snap/base64",
                        SNAPSHOT_MSG)
    second = pipe.ingest(f"{ROOT}/status/task/photoseries/snap/base64",
                         SNAPSHOT_MSG)
    assert first["payload"]["sha256"] == second["payload"]["sha256"]
    assert first["event_id"] != second["event_id"]  # one event per message
    assert second["payload"]["seq"] == first["payload"]["seq"] + 1


# --- sequence discipline ----------------------------------------------------------
def test_seq_and_event_ids_resume_from_the_log(tmp_path):
    pipe = _pipeline(tmp_path)
    pipe.ingest(f"{ROOT}/status/alarm/triggered", TRIGGERED_FIRE)
    pipe.ingest(f"{ROOT}/status/alarm/triggered", TRIGGERED_CLEAR)
    restarted = _pipeline(tmp_path)  # a restart never renumbers
    record = restarted.ingest(f"{ROOT}/status/alarm/triggered",
                              TRIGGERED_FIRE)
    assert record["payload"]["seq"] == 3
    assert record["event_id"] == "ING-000003"


def test_per_source_seq_is_isolated_between_cameras(tmp_path):
    pipe_224 = _pipeline(tmp_path, mqtt_id="224")
    pipe_224.ingest(f"{ROOT}/status/alarm/triggered", TRIGGERED_FIRE)
    # A second source constructed against the same run dir: its seq counter
    # starts at 1 (per-source discipline), but event ids resume from the log
    # — the log is the truth, two sources never collide on ids.
    pipe_155 = IngestPipeline(tmp_path, "155")
    record_155 = pipe_155.ingest("cameras/155/status/alarm/triggered",
                                 TRIGGERED_FIRE)
    assert record_155["payload"]["source_entity_id"] == "CAM-155"
    assert record_155["payload"]["seq"] == 1
    assert record_155["event_id"] == "ING-000002"


# --- the emulator: deterministic, and it plants failures --------------------------
def test_emulator_is_deterministic_per_seed_and_scenario():
    a = list(CameraEmulator(seed=42, scenario="nominal").messages())
    b = list(CameraEmulator(seed=42, scenario="nominal").messages())
    assert a == b
    different = list(CameraEmulator(seed=7, scenario="nominal").messages())
    frames_a = [p for t, p in a if t.endswith("/objects")]
    frames_b = [p for t, p in different if t.endswith("/objects")]
    assert frames_a != frames_b  # the seed actually drives content


def test_emulator_rejects_unknown_scenarios():
    with pytest.raises(ValueError, match="unknown scenario"):
        CameraEmulator(scenario="apocalypse")


def _ingest_emulator(tmp_path, scenario, seed=42):
    emulator = CameraEmulator(seed=seed, scenario=scenario)
    pipe = _pipeline(tmp_path)
    for topic, payload in emulator.messages():
        pipe.ingest(topic, payload)
    return pipe, _records(tmp_path)


def test_emulator_nominal_stream_ingests_clean_and_validates(tmp_path):
    pipe, records = _ingest_emulator(tmp_path, "nominal")
    assert pipe.stats["ingested"] == 10
    assert pipe.stats["decode_failures"] == 0
    summary = pipe.summary()
    assert summary["registry_violations"] == []
    assert summary["undeclared_types"] == []
    types = [r["type"] for r in records]
    assert types.count("heartbeat") == 3
    assert types.count("snapshot_captured") == 1
    assert types.count("detection_observed") == 6


def test_occlusion_plants_fire_without_evidence(tmp_path):
    _, records = _ingest_emulator(tmp_path, "occlusion")
    types = [r["type"] for r in records]
    assert "detection_observed" in types          # fire + bitmasks arrived
    assert "snapshot_captured" not in types       # but no evidence followed
    states = [r["payload"].get("alarm_state") for r in records
              if "alarm_state" in r["payload"]]
    assert states == ["fire", "clear"]            # the episode closed blind


def test_double_plants_an_immediate_duplicate_detection(tmp_path):
    _, records = _ingest_emulator(tmp_path, "double")
    detections = [r["payload"]["detections"] for r in records
                  if "detections" in r["payload"]]
    assert len(detections) == 2
    assert detections[0] == detections[1]         # same frame, twice


def test_stale_freezes_the_detection_while_the_episode_moves(tmp_path):
    _, records = _ingest_emulator(tmp_path, "stale")
    detections = [r["payload"]["detections"] for r in records
                  if "detections" in r["payload"]]
    assert len(detections) == 2
    assert detections[0] == detections[-1]        # frozen bbox ...
    triggers = [r["payload"]["trigger_val"] for r in records
                if "trigger_val" in r["payload"]]
    assert len(triggers) == 2 and triggers[0] != triggers[1]  # ... world moved


# --- the CLI is a consumer too ----------------------------------------------------
def test_emulate_cli_runs_a_scenario_end_to_end(tmp_path, capsys):
    main(["--emulate", "--run-dir", str(tmp_path / "run"),
          "--scenario", "nominal", "--seed", "42"])
    out = capsys.readouterr().out
    summary = json.loads(out)
    assert summary["mode"] == "emulate"
    assert summary["stats"]["ingested"] == 10
    assert summary["registry_violations"] == []