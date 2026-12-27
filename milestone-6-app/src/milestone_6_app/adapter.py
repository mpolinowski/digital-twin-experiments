"""MQTT adapter — the honest listener (MISSION L2).

Wire in, canonical events out. Three pieces:

1. **Decode vocabulary** — the INSTAR wire contract, grounded in the netops
   parser (probed, not guessed): ``{"val": ...}`` single-key wrapper,
   trigger/object bitmasks decoded bitwise with unknown bits preserved and
   reported, the 8-slot YOLO object array, base64-JPEG snapshots. Malformed
   payloads raise ``ParseError``; callers record them loudly, they never
   vanish and nothing is invented into the log (fail closed).

2. **``IngestPipeline``** — the testable core, no MQTT anywhere near it:
   route the topic through ``mapping.json`` (data, not code), decode, stamp
   per-source sequence numbers (Sparkplug discipline; gaps are L3's
   ``source_gap`` business), write one canonical event per wire message.
   The adapter holds **no accumulated state**: correlation (fire..clear
   episodes, double-counts, stale detections) is a read-side concern.

3. **``MqttSource``** — a thin paho-mqtt 2.x shell: narrow subscribe in
   ``on_connect`` (QoS 1, never ``#`` on the shared broker — retained state
   re-arrives on every reconnect), ``on_message`` feeds the pipeline, and
   connection flaps feed the optional ``LifecycleMonitor`` (L3).

Sink: the canonical **ingestion log** (``<run-dir>/ingest.jsonl``),
append-only, ``ING-`` event ids — the plant log (``events.jsonl``) is owned
by the ported Store and keeps its ``EV-`` namespace and SQL projection; the
ingestion log is registry-validated like any canonical log but carries no
projection of its own (consumers read events directly, same philosophy as
``plant.db`` being rebuildable). Snapshots are derived artifacts: the JPEG
lands in ``<run-dir>/snapshots/``, the event cites sha256 + byte count.

CLI:
    m3-adapter --emulate --run-dir run-demo            # seeded, no network
    m3-adapter --live --run-dir run --seconds 45      # real broker (env creds)
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from functools import reduce
from pathlib import Path
from typing import Callable

import paho.mqtt.client as mqtt

from . import registry, versioning
from .store import iter_jsonl

MAPPING_PATH = Path(__file__).with_name("mapping.json")

# Detection provenance: how a wire record arrived. Stamped by the pipeline
# at ingest (the ingest side knows its own mode; the read side must not
# have to guess). "unattributed" is perception.py's honest fallback for
# records written before the stamp existed — never a silent guess.
METHOD_EMULATOR = "emulator"
METHOD_CAMERA = "camera"
_METHODS = frozenset({METHOD_EMULATOR, METHOD_CAMERA})

# --- decode vocabulary (the wire contract, in code) ----------------------------
# Bit tables grounded in the netops alarmserver parser contract (probed on
# the live broker): triggers area1-8 / pir / input / audio / manual; objects
# person / vehicle / animal. Unknown bits are preserved and reported, never
# silently dropped. The vendor doc's compound rows are not trusted (the
# "Area6 & Audio = 567" row is a typo: 512 + 64 = 576).

TRIGGER_FLAGS: dict[int, str] = {
    1: "area1", 2: "area2", 4: "area3", 8: "area4",
    16: "pir", 32: "input", 64: "audio", 128: "manual",
    256: "area5", 512: "area6", 1024: "area7", 2048: "area8",
}
_OBJECT_FLAGS: dict[int, str] = {1: "person", 2: "vehicle", 4: "animal"}
KNOWN_TRIGGER_MASK = reduce(lambda a, b: a | b, TRIGGER_FLAGS)
KNOWN_OBJECT_MASK = reduce(lambda a, b: a | b, _OBJECT_FLAGS)
OBJECT_CLASSES = frozenset({"person", "vehicle", "animal", "none"})

_DATA_URI = re.compile(r"^data:image/jpeg;base64,([A-Za-z0-9+/]+={0,2})$")
_JPEG_MAGIC = b"\xff\xd8\xff"
_JPEG_EOI = b"\xff\xd9"


class ParseError(ValueError):
    """A message could not be decoded. Recorded, never dropped."""


def _loads(payload_str: str):
    """JSON-parse a wire payload, translating parse errors into the
    fail-closed vocabulary (a corrupt payload is a decode failure to be
    counted, not an exception that takes the listener down)."""
    try:
        return json.loads(payload_str)
    except json.JSONDecodeError as exc:
        raise ParseError(f"payload is not valid JSON: {exc}") from None


def unwrap_val(parsed):
    """The camera wraps scalars as ``{"val": ...}`` — exact single-key only.

    Arrays and other objects (config/state topics) pass through untouched;
    anything ambiguous fails closed rather than guessing.
    """
    if isinstance(parsed, dict) and set(parsed.keys()) == {"val"}:
        return parsed["val"]
    return parsed


def parse_int_val(raw) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ParseError(f"expected integer value, got {raw!r}") from None
    if value < 0:
        raise ParseError(f"negative bitmask value not allowed: {value}")
    return value


def _decode_flags(value: int, table: dict[int, str], known_mask: int) -> dict:
    flags = [table[bit] for bit in sorted(table) if value & bit]
    return {"flags": flags, "unknown_bits": value & ~known_mask}


def _parse_slot(slot) -> dict | None:
    if not isinstance(slot, dict):
        return None
    cls = slot.get("class")
    if not isinstance(cls, str) or cls not in OBJECT_CLASSES:
        return None
    conf = slot.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    conf = max(0.0, min(1.0, float(conf)))  # clamp per contract
    bbox: dict[str, int] = {}
    for key in ("x", "y", "w", "h"):
        val = slot.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        if val != int(val) or val < 0:
            return None
        bbox[key] = int(val)
    return {"class": cls, "confidence": conf, **bbox}


# --- the named decoders (mapping.json references these by name) --------------
# Each returns the payload-field dict for one wire message. A decoder may
# set "_artifact" (raw bytes) — the pipeline consumes it, writes the derived
# file, and it never reaches the log.

def _alarm_state(parsed) -> dict:
    value = parse_int_val(unwrap_val(parsed))
    if value == 1:
        state = "fire"
    elif value == 0:
        state = "clear"
    else:
        raise ParseError(f"unexpected alarm_state value: {value!r}")
    return {"alarm_state": state, "alarm_val": value}


def _trigger_bitmask(parsed) -> dict:
    value = parse_int_val(unwrap_val(parsed))
    decoded = _decode_flags(value, TRIGGER_FLAGS, KNOWN_TRIGGER_MASK)
    return {"trigger_flags": decoded["flags"],
            "unknown_trigger_bits": decoded["unknown_bits"],
            "trigger_val": value}


def _object_bitmask(parsed) -> dict:
    value = parse_int_val(unwrap_val(parsed))
    decoded = _decode_flags(value, _OBJECT_FLAGS, KNOWN_OBJECT_MASK)
    return {"object_flags": decoded["flags"],
            "unknown_object_bits": decoded["unknown_bits"],
            "object_val": value}


def _yolo_objects(parsed) -> dict:
    raw = unwrap_val(parsed)
    if isinstance(raw, str):
        try:
            slots = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ParseError(f"detection payload is not valid JSON: {exc}") from None
    else:
        slots = raw
    if not isinstance(slots, list):
        raise ParseError("detection payload is not a JSON array")
    detections = [obj for obj in (_parse_slot(s) for s in slots)
                  if obj is not None]
    malformed = len(slots) - len(detections)
    if slots and not detections:
        # Every slot malformed is a suspicious payload, not an empty scene.
        raise ParseError(f"all {len(slots)} detection slots malformed")
    payload: dict = {"detections": detections}
    if malformed:
        # Reported, never silently dropped.
        payload["malformed_slots"] = malformed
    return payload


def _passthrough(parsed) -> dict:
    value = unwrap_val(parsed)
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ParseError(f"heartbeat carries no scalar val: {value!r}")
    return {"val": value}


def _snapshot_base64(parsed) -> dict:
    value = unwrap_val(parsed)
    if not isinstance(value, str):
        raise ParseError("snapshot payload is not a data URI string")
    match = _DATA_URI.match(value)
    if match is None:
        raise ParseError("snapshot payload is not a data:image/jpeg;base64 URI")
    try:
        jpeg = base64.b64decode(match.group(1), validate=True)
    except (binascii.Error, ValueError):
        raise ParseError("snapshot base64 payload is corrupt") from None
    if not jpeg.startswith(_JPEG_MAGIC):
        raise ParseError("snapshot bytes are not a JPEG")
    return {"sha256": hashlib.sha256(jpeg).hexdigest(),
            "bytes": len(jpeg), "format": "jpeg", "_artifact": jpeg}


DECODERS: dict[str, Callable] = {
    "alarm_state": _alarm_state,
    "trigger_bitmask": _trigger_bitmask,
    "object_bitmask": _object_bitmask,
    "yolo_objects": _yolo_objects,
    "passthrough": _passthrough,
    "snapshot_base64": _snapshot_base64,
}


# --- mapping loading (data, validated against the registry) -------------------
def load_mapping(path: Path | None = None) -> dict:
    mapping = json.loads((path or MAPPING_PATH).read_text())
    if mapping.get("registry_version") != registry.REGISTRY_VERSION:
        raise SystemExit(
            f"mapping.json targets registry {mapping.get('registry_version')!r} "
            f"but the declared model is {registry.REGISTRY_VERSION!r} — the "
            f"model moved; re-validate the mapping before ingesting"
        )
    for rule in mapping["rules"]:
        if rule["event"] not in registry.CLASSES:
            raise SystemExit(f"mapping rule references undeclared event "
                             f"{rule['event']!r}")
        if rule["decode"] not in DECODERS:
            raise SystemExit(f"mapping rule references unknown decoder "
                             f"{rule['decode']!r}")
        if rule["match"] not in ("exact", "prefix"):
            raise SystemExit(f"mapping rule has unknown match mode "
                             f"{rule['match']!r}")
    return mapping


def narrow_topics(mapping: dict, mqtt_id: str) -> list[tuple[str, int]]:
    """The subscription list, formatted — narrow, never a bare ``#``."""
    topics = []
    for sub in mapping["subscriptions"]:
        topic = sub["topic"].format(mqtt_id=mqtt_id)
        if topic == "#" or not topic.startswith("cameras/"):
            raise SystemExit(f"refusing to subscribe {topic!r} on the shared "
                             f"broker — subscriptions stay narrow per source")
        topics.append((topic, sub["qos"]))
    return topics


# --- the ingestion pipeline (no MQTT anywhere near it) ------------------------
def _wall_clock() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class IngestPipeline:
    """Route → decode → stamp → append. One canonical event per wire
    message; the only sink is the append-only ingestion log."""

    LOG_NAME = "ingest.jsonl"
    SNAPSHOT_DIR = "snapshots"

    def __init__(self, run_dir: str | Path, mqtt_id: str,
                 mapping: dict | None = None,
                 clock: Callable[[], str] = _wall_clock,
                 method: str | None = None) -> None:
        """``method`` (MISSION L4) stamps every wire record with how it
        arrived — "emulator" or "camera". It is ingest-time provenance:
        the pipeline knows its own mode, the read side must not guess.
        None (default) leaves records unstamped — pre-L4 callers and
        tests keep their exact byte shape; perception.py reports the
        absence honestly as "unattributed"."""
        if method is not None and method not in _METHODS:
            raise ValueError(f"unknown ingest method {method!r}; "
                             f"choose from {sorted(_METHODS)}")
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.mapping = mapping if mapping is not None else load_mapping()
        self.root = self.mapping["source"]["topic_root"].format(mqtt_id=mqtt_id)
        self.source_entity_id = f"CAM-{mqtt_id}"  # registry camera_source prefix
        self.log_path = self.run_dir / self.LOG_NAME
        self._clock = clock
        self.method = method
        self._next_seq = 1
        self._next_event_id = 1
        self._resume_from_log()
        self.stats = {"ingested": 0, "decode_failures": 0,
                      "unmapped": 0, "foreign": 0, "snapshots": 0,
                      "lifecycle": 0, "by_type": {}}

    def _resume_from_log(self) -> None:
        """seq and event ids continue from the log — the log is the truth,
        a restart never renumbers. A torn last line is quarantined by
        iter_jsonl exactly as everywhere else — AND truncated here, because
        the writer cannot append after it without corrupting the join (the
        next record would fuse onto the fragment's line and the reader
        would drop both: silent data loss on the recovery path). The torn
        tail was never committed — a writer died mid-flush — so truncating
        it is WAL recovery, not rewriting committed data. Readers never
        truncate; quarantine stays as defense in depth."""
        if not self.log_path.exists():
            return
        self._truncate_uncommitted_tail()
        max_seq = 0
        max_event = 0
        for _, record in iter_jsonl(self.log_path):
            payload = record.get("payload") or {}
            if payload.get("source_entity_id") == self.source_entity_id:
                seq = payload.get("seq")
                if isinstance(seq, int) and seq > max_seq:
                    max_seq = seq
            event_id = record.get("event_id", "")
            if event_id.startswith("ING-"):
                try:
                    max_event = max(max_event, int(event_id[4:]))
                except ValueError:
                    pass  # malformed id: the log validator will name it
        self._next_seq = max_seq + 1
        self._next_event_id = max_event + 1

    def _truncate_uncommitted_tail(self) -> bool:
        """Drop a physically incomplete last line (no trailing newline).
        Returns True if anything was truncated. A complete record always
        ends with '\\n' (the append path writes record + newline), so an
        unterminated tail can only be a mid-flush fragment."""
        data = self.log_path.read_bytes()
        if not data or data.endswith(b"\n"):
            return False
        cut = data.rfind(b"\n") + 1
        with open(self.log_path, "r+b") as fh:
            fh.truncate(cut)
        return True

    def ingest(self, topic: str, payload_str: str) -> dict | None:
        """Feed one wire message. Returns the canonical record, or None
        when the message is foreign, unmapped, or failed to decode."""
        if not topic.startswith(self.root + "/"):
            self.stats["foreign"] += 1  # another camera on the shared broker
            return None
        suffix = topic[len(self.root) + 1:]
        rule = self._route(suffix)
        if rule is None:
            # The retained config tree lives here by design: the mapping
            # declares interest, everything else is counted and ignored.
            self.stats["unmapped"] += 1
            return None
        try:
            parsed = _loads(payload_str)
            additions = DECODERS[rule["decode"]](parsed)
        except ParseError as exc:
            self.stats["decode_failures"] += 1
            print(f"[adapter] decode failure on {topic}: {exc}",
                  file=sys.stderr, flush=True)
            return None

        artifact = additions.pop("_artifact", None)
        seq = self._next_seq
        self._next_seq += 1
        event_id = f"ING-{self._next_event_id:06d}"
        self._next_event_id += 1

        payload = {"source_entity_id": self.source_entity_id, "seq": seq,
                   "topic": topic, **additions}
        if self.method is not None:
            # L4 provenance: every wire record carries how it arrived.
            payload["method"] = self.method
        if artifact is not None:
            payload["path"] = self._write_snapshot(payload["sha256"], artifact)
            self.stats["snapshots"] += 1

        record = {"event_id": event_id, "type": rule["event"],
                  "at": self._clock(), "payload": payload,
                  "schema": versioning.INGEST_TAG}
        with self.log_path.open("a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        self.stats["ingested"] += 1
        by_type = self.stats["by_type"]
        by_type[rule["event"]] = by_type.get(rule["event"], 0) + 1
        return record

    def emit_lifecycle(self, event_type: str, payload_extra: dict) -> dict:
        """Append one lifecycle record (``source_online``/``source_offline``/
        ``source_gap``) — L3's write path, owned by ``lifecycle.py``.

        Lifecycle events are not wire measurements: they carry no ``seq``
        (that namespace stays a wire-message discipline), but they share
        the ``ING-`` event-id counter, the clock, and the append path —
        one log, one discipline. Undeclared types are refused loudly, like
        every other write here.
        """
        if event_type not in registry.CLASSES:
            raise ValueError(f"undeclared lifecycle event type "
                             f"{event_type!r}")
        event_id = f"ING-{self._next_event_id:06d}"
        self._next_event_id += 1
        payload = {"source_entity_id": self.source_entity_id,
                   **payload_extra}
        record = {"event_id": event_id, "type": event_type,
                  "at": self._clock(), "payload": payload,
                  "schema": versioning.INGEST_TAG}
        with self.log_path.open("a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        self.stats["lifecycle"] += 1
        return record

    def _route(self, suffix: str) -> dict | None:
        for rule in self.mapping["rules"]:  # declared order, first match wins
            if rule["match"] == "exact" and suffix == rule["suffix"]:
                return rule
            if rule["match"] == "prefix":
                # Segment-boundary match: the declared suffix matches the
                # topic exactly, or the topic continues below it. Trailing
                # slashes in the declaration are noise, not semantics.
                base = rule["suffix"].rstrip("/")
                if suffix == base or suffix.startswith(base + "/"):
                    return rule
        return None

    def _write_snapshot(self, sha256: str, jpeg: bytes) -> str:
        snap_dir = self.run_dir / self.SNAPSHOT_DIR
        snap_dir.mkdir(exist_ok=True)
        name = f"{sha256}.jpg"
        path = snap_dir / name
        if not path.exists():  # idempotent: same bytes, same artifact
            path.write_bytes(jpeg)
        return f"{self.SNAPSHOT_DIR}/{name}"  # relative to run_dir: portable

    def summary(self) -> dict:
        """Run summary + the log validated against the declared model —
        an ingestion log that violates the registry is not a shipped log."""
        report = registry.validate_log(self.log_path)
        return {
            "source_entity_id": self.source_entity_id,
            "ingest_log": str(self.log_path),
            "stats": self.stats,
            "registry_version": registry.REGISTRY_VERSION,
            "registry_violations": report["violations"],
            "undeclared_types": report["undeclared_types"],
        }


# --- the paho shell (thin: connect, narrow-subscribe, feed the pipeline) ------
class MqttSource:
    def __init__(self, pipeline: IngestPipeline, host: str, port: int,
                 user: str | None, password: str | None, mqtt_id: str,
                 client_id: str | None = None, monitor=None) -> None:
        self._pipeline = pipeline
        self._topics = narrow_topics(pipeline.mapping, mqtt_id)
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id or f"twin-adapter-{os.getpid()}",
            protocol=mqtt.MQTTv311,  # as observed on the wire
        )
        if user:  # the demo broker is anonymous; production cameras are not
            self._client.username_pw_set(user, password)
        # Reconnect with backoff (ROADMAP 2.3): paho retries in the
        # background after a drop; every flap reaches the lifecycle
        # monitor through the callbacks below.
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._monitor = monitor
        self._stopping = False
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._host = host
        self._port = port

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:  # paho 2.x: ReasonCode enum, never int()
            print(f"[adapter] broker refused connection: {reason_code}",
                  file=sys.stderr, flush=True)
            return
        # Subscribe in on_connect: retained state re-arrives on every
        # reconnect (netops p2 discipline), and the narrow list is the
        # whole point — the shared broker has ~1743 topics, never `#`.
        for topic, qos in self._topics:
            client.subscribe(topic, qos=qos)
            print(f"[adapter] subscribed {topic} (QoS {qos})",
                  file=sys.stderr, flush=True)
        if self._monitor is not None:
            # Connection is not observation: no records here. Birth waits
            # for the first wire message (Sparkplug discipline — the
            # device announces itself by speaking, not by the transport
            # coming up).
            self._monitor.transport_connected()

    def _on_disconnect(self, client, userdata, disconnect_flags,
                       reason_code, properties=None):
        if self._stopping:
            return  # planned shutdown — not a transport fault
        detail = str(reason_code)
        print(f"[adapter] connection lost: {reason_code}",
              file=sys.stderr, flush=True)
        if self._monitor is not None:
            self._monitor.transport_lost(detail=detail)

    def _on_message(self, client, userdata, msg):
        if self._monitor is not None:
            self._monitor.ingest(msg.topic, msg.payload.decode(
                "utf-8", errors="replace"))
        else:
            self._pipeline.ingest(msg.topic, msg.payload.decode(
                "utf-8", errors="replace"))

    def connect(self) -> None:
        self._client.connect(self._host, self._port, keepalive=30)

    def run(self, seconds: float) -> dict:
        self.connect()
        self._client.loop_start()
        try:
            time.sleep(seconds)
        finally:
            self._stopping = True
            self._client.disconnect()  # before loop_stop: flush DISCONNECT
            self._client.loop_stop()
        return self._pipeline.summary()


# --- CLI ----------------------------------------------------------------------
def _load_env_file(path: Path) -> dict:
    env = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def _live_env(args) -> dict:
    """Env precedence: real environment wins; then the env file (CWD or
    package root). Credentials never live in code or in the log."""
    candidates = [Path.cwd() / ".env"]
    if args.env_file:
        candidates.insert(0, Path(args.env_file))
    candidates.append(Path(__file__).resolve().parents[2] / ".env")
    file_env: dict = {}
    for candidate in candidates:
        if candidate.exists():
            file_env = _load_env_file(candidate)
            break
    def get(name: str) -> str:
        value = os.environ.get(name) or file_env.get(name, "")
        if not value:
            raise SystemExit(f"missing {name}: set it in the environment or "
                             f"in an env file (see .env.example)")
        return value
    return {"host": get("MQTT_BROKER"), "port": int(get("MQTT_PORT")),
            "user": get("MQTT_USER"), "password": get("MQTT_PASSWORD"),
            "mqtt_id": get("CAM_1_MQTT_ID")}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m6-adapter",
        description="Ingest camera wire messages into the canonical "
                    "ingestion log (MISSION L2). Mapping is data "
                    "(mapping.json); decode is fail-closed.")
    parser.add_argument("--run-dir", required=True,
                        help="where ingest.jsonl + snapshots/ land")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--emulate", action="store_true",
                      help="drive the pipeline from the seeded camera "
                           "emulator (no network)")
    mode.add_argument("--live", action="store_true",
                      help="connect to the real broker (credentials via "
                           "env; evidence runs only, never autonomous)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario", default="nominal",
                        choices=("nominal", "occlusion", "double", "stale"),
                        help="emulator scenario; perception failures are "
                             "planted on demand")
    parser.add_argument("--seconds", type=float, default=45.0,
                        help="live capture window")
    parser.add_argument("--env-file", default=None,
                        help="explicit env file for live credentials")
    args = parser.parse_args(argv)

    if args.emulate:
        from .emulator import CameraEmulator
        from .lifecycle import LifecycleMonitor

        emulator = CameraEmulator(seed=args.seed, scenario=args.scenario)
        pipeline = IngestPipeline(args.run_dir, emulator.mqtt_id,
                                  method=METHOD_EMULATOR)
        monitor = LifecycleMonitor(pipeline)
        for topic, payload in emulator.messages():
            monitor.ingest(topic, payload)
        summary = pipeline.summary()
        summary["mode"] = "emulate"
        summary["scenario"] = args.scenario
        summary["seed"] = args.seed
    else:
        from .lifecycle import LifecycleMonitor

        env = _live_env(args)
        pipeline = IngestPipeline(args.run_dir, env["mqtt_id"],
                                  method=METHOD_CAMERA)
        monitor = LifecycleMonitor(pipeline)
        source = MqttSource(pipeline, env["host"], env["port"],
                            env["user"], env["password"], env["mqtt_id"],
                            monitor=monitor)
        try:
            summary = source.run(args.seconds)
        except (ConnectionRefusedError, OSError) as exc:
            raise SystemExit(f"broker connection failed: {exc}") from None
        summary["mode"] = "live"
        summary["broker"] = f"{env['host']}:{env['port']}"

    print(json.dumps(summary, indent=2, sort_keys=True))
    if summary["registry_violations"] or summary["undeclared_types"]:
        raise SystemExit(1)
    if summary["stats"]["decode_failures"]:
        # Loud, counted, and the run exits non-zero: an honest listener
        # does not paper over messages it could not decode.
        raise SystemExit(1)


__all__ = [
    "ParseError", "TRIGGER_FLAGS", "OBJECT_CLASSES", "DECODERS",
    "IngestPipeline", "MqttSource", "load_mapping", "narrow_topics", "main",
]