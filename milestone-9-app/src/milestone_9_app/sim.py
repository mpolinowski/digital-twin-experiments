"""The sim client (m8 T2): sensors on the wire, under the Sparkplug
convention, with the lane's identity ON THE FACE of every message.

The camera itself won't speak Sparkplug (the broker is the test target
and the real device arrives later — named seam, not hidden), so THIS
process supplies the sensors: one device per m4 profile, SIM- ids
(lane honesty — the prefix names the lane at a glance, flag #8c's
discipline), ``emitter: "m9-sim"`` on every birth (the store and the
P12 rows carry it, and the canonical log's own ``source:"sim"`` records
are untouched — this process never writes the log).

Wire contract (the PoC's JSON encoding; protobuf is Sparkplug B's
native encoding and the named seam for real devices — consumers bind
by metric NAME, m4's ``emit_birth`` ruling, so the encoding can swap
without touching the fold):

  NBIRTH  spBv1.0/twin-poc/NBIRTH/<device_id>
          {"emitter": "m9-sim", "metrics": ["temp_c", ...]}
          — plus T5's template hint when the device declares what it
          is: {"template_id": ..., "schema_version": ...} beside the
          emitter and metrics (validated at the bridge BEFORE the
          device exists anywhere)
  NDATA   spBv1.0/twin-poc/NDATA/<device_id>
          {"timestamp": "<iso>", "metrics": [{"name": ..., "value": ...}]}
  NDEATH  spBv1.0/twin-poc/NDEATH/<device_id>
          {"reason": "<named>"}

Lifecycle discipline (m3's, verbatim): NBIRTH on connect AND on every
reconnect (rebirth — the bridge's fail-closed rescan declared the pool
offline while this process was away, and only a birth revives it);
NDATA on a cycle; NDEATH on planned shutdown. A dropped broker is
reconnected with backoff and answered with a fresh NBIRTH — the
bridge's gap windows close at that rebirth, named, never backfilled.

Config rides the SAME authority as the bridge (config.py — env wins
over .env, named refusals). dev.sh points it at the loopback broker
(MQTT_PORT=18883); the INSTAR broker is the test target and needs no
code change here, only config.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

from .bridge import GROUP_ID, TOPIC_ROOT
from .config import ConfigError, load_mqtt_config

EMITTER = "m9-sim"
REASON_SHUTDOWN = "sim_shutdown"
DEFAULT_INTERVAL_S = 2.0

# The camera fixture's frame (Mike, 2027-01-01): the sim's camera emits
# a REAL JPEG as bare base64 — the camera's own wire vocabulary (the m3
# wire's snapshot metric; the devices panel and the rail's camera tile
# render it directly). The fixture stands in for the real camera's
# frames until the device arrives; resolved against the repo layout, so
# the sim works from any cwd.
DEFAULT_SNAPSHOT = (
    Path(__file__).resolve().parents[2] / "assets" / "camera_snapshot.jpg"
)


def _stamp() -> str:
    """The lane's stamp format (bridge._utcnow_stamp's twin — same
    shape, so the store's lexicographic latest-wins stays honest)."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# --- the simulated sensors ---------------------------------------------------
# One device per m4 profile, so every birth binds (P12's bound count
# goes green) and the fold's metric names are the ones the wire
# actually carries. Values are honest PoC data: a cold store walks
# around its setpoint, a vibration sensor walks in its band, a camera
# counts triggers AND emits its fixture frame as base64 JPEG — the
# camera's own wire vocabulary, a real image the surfaces render.
# Nothing here fabricates a reading the lane did not carry — the walk
# IS the data.
class _SimSensor:
    """One SIM- device: its metrics, its walk, its birth payload.

    ``template_id``/``schema_version`` (T5) are the birth's template
    hint — what the device IS, declared on the wire. Both ride or
    neither rides: a half-claimed identity is a refusal at the bridge's
    door, and the sim never sends one."""

    def __init__(self, device_id: str, metrics: dict[str, tuple],
                 rng: random.Random, template_id: str | None = None,
                 schema_version: str | None = None) -> None:
        self.device_id = device_id
        self._metrics = metrics  # name -> (kind, state)
        self._rng = rng
        self._template_id = template_id
        self._schema_version = schema_version

    @property
    def metric_names(self) -> list[str]:
        return list(self._metrics)

    def sample(self) -> list[dict]:
        """One NDATA payload's metric list — every metric, walked."""
        out: list[dict] = []
        for name, (kind, state) in self._metrics.items():
            if kind == "walk":
                lo, hi, step, value = state
                value = min(hi, max(lo, value + self._rng.uniform(-step, step)))
                self._metrics[name] = (kind, (lo, hi, step, value))
                out.append({"name": name, "value": round(value, 2)})
            elif kind == "counter":
                state += 1
                self._metrics[name] = (kind, state)
                out.append({"name": name, "value": state})
            else:  # "fixed"
                out.append({"name": name, "value": state})
        return out

    def birth_payload(self) -> dict:
        payload = {"emitter": EMITTER, "metrics": self.metric_names}
        if self._template_id is not None:
            # The hint rides WITH the birth — both fields, always
            # together (the pair is the contract; a partial pair is a
            # named refusal at the bridge's door).
            payload["template_id"] = self._template_id
            payload["schema_version"] = self._schema_version
        return payload


def build_sensors(seed: int = 42,
                  snapshot_path: Path = DEFAULT_SNAPSHOT) -> list[_SimSensor]:
    """The SIM- fleet: three devices, one per m4 profile, PLUS one
    device that declares what it is (T5) — the pressure sensor carries
    ``template_id: "pressure"`` on every birth, so the bridge validates
    the hint against the registry and the device lands in the P12 pool
    bound to its template, no hand-registration anywhere. The three
    profile devices keep their template-less births — the drill
    exercises BOTH paths (hinted and hintless) in one run.

    The camera's frame is read ONCE here (a fixture is a fixture, not a
    per-cycle fetch): a missing file is a named refusal at the source —
    the sim never pretends to see when it cannot."""
    rng = random.Random(seed)
    snapshot_b64 = base64.b64encode(
        snapshot_path.read_bytes()).decode("ascii")
    return [
        _SimSensor("SIM-COLD-STORE-TEMP",
                   {"temp_c": ("walk", (0.5, 4.0, 0.15, 1.8))}, rng),
        _SimSensor("SIM-WORK-CENTER-VIBRATION",
                   {"vibration": ("walk", (0.1, 8.0, 0.4, 1.2)),
                    "status": ("fixed", "running")}, rng),
        _SimSensor("SIM-VISION-CAM",
                   {"trigger_count": ("counter", 0),
                    "alarm_state": ("fixed", 0),
                    "snapshot": ("fixed", snapshot_b64)}, rng),
        # T5's protagonist: a NEW device type (pressure) publishing
        # with its template hint — the registry knows it, the pool
        # takes it, and its readout renders per-template (gauge, bar).
        _SimSensor("SIM-PRESSURE-HEADER",
                   {"pressure": ("walk", (0.8, 2.5, 0.05, 1.4))}, rng,
                   template_id="pressure", schema_version="templates/1"),
    ]


# --- the publisher -----------------------------------------------------------
class SimPublisher:
    """The paho shell, mirror of the bridge's: connect, publish births
    on connect (AND on every reconnect — rebirth), cycle NDATA, NDEATH
    on shutdown."""

    def __init__(self, broker: str, port: int, sensors: list[_SimSensor],
                 user: str | None = None,
                 password: str | None = None) -> None:
        self._broker = broker
        self._port = port
        self._sensors = sensors
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"m9-sim-{os.getpid()}",
            protocol=mqtt.MQTTv311,
        )
        if user:
            self._client.username_pw_set(user, password)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._stop = threading.Event()
        # The birth-before-data gate. NBIRTH rides on_connect (network
        # thread); the cycle loop runs on the main thread — without
        # this gate, the first NDATA of a run (and of every reconnect)
        # can reach the broker BEFORE the birth (the connection is
        # async: start() returns before CONNACK), and the fail-closed
        # lane refuses data from a device that has not been born. The
        # bridge named that refusal by name; the sim now never sends it.
        self._born = threading.Event()

    def _on_connect(self, client, userdata, flags, reason_code,
                    properties=None) -> None:
        if reason_code.is_failure:
            print(f"[m9-sim] broker refused connection: {reason_code}",
                  file=sys.stderr, flush=True)
            return
        # Birth on EVERY connect — first run and rebirth are one path
        # (the bridge's fail-closed rescan declared the pool offline;
        # only a birth revives it). Connection is not observation: the
        # NDATA cycle is the observation.
        for sensor in self._sensors:
            client.publish(f"{TOPIC_ROOT}/NBIRTH/{sensor.device_id}",
                           json.dumps(sensor.birth_payload()), qos=1)
        self._born.set()
        print(f"[m9-sim] connected — NBIRTH x{len(self._sensors)} "
              f"({', '.join(s.device_id for s in self._sensors)})",
              file=sys.stderr, flush=True)

    def _on_disconnect(self, client, userdata, disconnect_flags,
                       reason_code, properties=None) -> None:
        # The birth this connection earned is over: the next connect
        # rebirths (NBIRTH on every connect). Clearing here gates the
        # cycle loop off data until that rebirth has gone out.
        self._born.clear()

    def start(self) -> None:
        self._client.connect(self._broker, self._port, keepalive=30)
        self._client.loop_start()

    @property
    def stopping(self) -> bool:
        """True once a stop has been requested (signal or deadline)."""
        return self._stop.is_set()

    def request_stop(self) -> None:
        """Ask the cycle loop to wind down — the signal handler's ONLY
        job. The shutdown (NDEATH + DISCONNECT) happens once, in the
        loop's finally, never from the handler (a double shutdown is a
        double NDEATH, and the bridge would name both)."""
        self._stop.set()

    def publish_cycle(self) -> bool:
        """One NDATA cycle — but ONLY once the current connection's
        birth has gone out (the lane is fail-closed: data from an
        unborn device is refused by name, so the sim never sends it).
        False when the cycle was skipped for want of a birth."""
        if not self._born.is_set():
            return False
        stamp = _stamp()
        for sensor in self._sensors:
            payload = {"timestamp": stamp,
                       "metrics": sensor.sample()}
            self._client.publish(f"{TOPIC_ROOT}/NDATA/{sensor.device_id}",
                                 json.dumps(payload), qos=1)
        return True

    def shutdown(self, reason: str = REASON_SHUTDOWN) -> None:
        """Planned shutdown: NDEATH every device (named), then flush
        DISCONNECT. A device that announces its own death is not a
        blind window — it spoke (the bridge's own rule)."""
        self._stop.set()
        for sensor in self._sensors:
            self._client.publish(f"{TOPIC_ROOT}/NDEATH/{sensor.device_id}",
                                 json.dumps({"reason": reason}), qos=1)
        # Give the NDEATHs a moment to reach the broker before the
        # DISCONNECT flushes (qos=1 handshakes are fast on loopback).
        time.sleep(0.2)
        self._client.disconnect()
        self._client.loop_stop()
        print(f"[m9-sim] stopped — NDEATH x{len(self._sensors)} "
              f"({reason})", file=sys.stderr, flush=True)


# --- CLI ----------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-sim",
        description="The T2 sim client: SIM- sensors on the wire under "
                    "the Sparkplug convention (JSON PoC), NBIRTH/NDATA/"
                    "NDEATH lifecycle, rebirth on reconnect.")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S,
                        help="NDATA cycle seconds (default "
                             f"{DEFAULT_INTERVAL_S})")
    parser.add_argument("--seconds", type=float, default=0,
                        help="run window (0 = forever; Ctrl-C stops "
                             "cleanly either way)")
    parser.add_argument("--seed", type=int, default=42,
                        help="the walk's seed (reproducible PoC data)")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT,
                        help="the camera fixture's JPEG frame (default: "
                             "assets/camera_snapshot.jpg beside this "
                             "package's repo)")
    parser.add_argument("--broker", default=None,
                        help="override MQTT_BROKER (env/.env otherwise)")
    parser.add_argument("--port", type=int, default=None,
                        help="override MQTT_PORT (env/.env otherwise)")
    args = parser.parse_args(argv)

    # The SAME config authority as the bridge — env wins over .env,
    # named refusals either way. The CLI overrides ride on top.
    overrides: dict[str, str] = {}
    if args.broker is not None:
        overrides["MQTT_BROKER"] = args.broker
    if args.port is not None:
        overrides["MQTT_PORT"] = str(args.port)
    try:
        config = load_mqtt_config(env={**os.environ, **overrides})
    except ConfigError as exc:
        print(f"m9-sim: refused to start: {exc}", file=sys.stderr)
        return 1
    if config is None:
        print("m9-sim: refused to start: no MQTT config — set MQTT_BROKER "
              "(env, .env, or --broker). The sim needs a broker to "
              "speak to; it is not a silent no-op.", file=sys.stderr)
        return 1

    sensors = None
    try:
        sensors = build_sensors(seed=args.seed, snapshot_path=args.snapshot)
    except OSError as exc:
        # The named refusal: a camera that cannot see its fixture is
        # not a silent no-op and not a fake frame — the sim says so.
        print(f"m9-sim: refused to start: camera fixture {args.snapshot} "
              f"is unreadable: {exc}", file=sys.stderr)
        return 1
    pub = SimPublisher(config.broker, config.port, sensors,
                       user=config.user, password=config.password)

    def _stop(signum, frame) -> None:  # noqa: ARG001 — signal signature
        # The handler's ONLY job: ask the loop to wind down. The
        # shutdown (NDEATH + DISCONNECT) happens once, in the loop's
        # finally — never from the handler.
        pub.request_stop()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        pub.start()
    except (ConnectionRefusedError, OSError) as exc:
        print(f"m9-sim: refused to start: broker {config.describe()} "
              f"unreachable: {exc}", file=sys.stderr)
        return 1

    print(f"[m9-sim] publishing {len(sensors)} SIM- device(s) to "
          f"{config.describe()} every {args.interval}s "
          f"({'forever' if args.seconds <= 0 else f'{args.seconds}s'})",
          file=sys.stderr, flush=True)

    deadline = time.monotonic() + args.seconds if args.seconds > 0 else None
    try:
        while not pub.stopping:
            pub.publish_cycle()
            if deadline is not None and time.monotonic() >= deadline:
                break
            # Chunked wait so a signal lands fast (the shutdown's
            # NDEATHs must not wait out a full cycle).
            pub._stop.wait(args.interval)  # noqa: SLF001 — same package
    except KeyboardInterrupt:
        pass
    finally:
        pub.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())