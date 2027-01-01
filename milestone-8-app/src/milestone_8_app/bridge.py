"""The MQTT bridge (m8 T2): the gateway's ingestion lane, one layer up.

NOT greenfield — m6's ``adapter.py`` ships the thin paho-mqtt 2.x shell
(``MqttSource``: connect, narrow-subscribe, backoff reconnect, callbacks
that feed the pipeline). This is the same discipline, pointed at the
m8 lane: the broker connection lives at the stack's only public surface
(the gateway), never inside the twin.

What the bridge does with what arrives (m3's lifecycle discipline,
verbatim):

  - **NBIRTH** closes any open blind window for the device (gap record
    written FIRST — the window is accounted at rebirth, never while it
    is still open), then lands the device in the pool: discovered AND
    online. Rebirth UPDATES the row (latest-wins), never duplicates it.
  - **NDEATH** takes the device offline with the reason named. A device
    that announces its own death is not a blind window — it spoke.
  - **NDATA** lands latest-wins per (device, metric) in SQL. Data flows
    ONLY from a born-and-online device: unknown devices are refused by
    name, data after death is refused by name (rebirth first — the
    lane is fail-closed, the house rule).
  - **Transport loss** is a named state, never silence: every observed
    online device is declared unobservable (``broker_disconnect``) and
    a blind window OPENS at its last observation. Connection is not
    observation — the link coming back up declares nothing about any
    device; a device returns only when it speaks again.
  - **Restart** re-scans fail-closed: a new process has observed
    NOTHING, so a prior 'online' claim is stale — each such device is
    declared offline (``restart_unobserved``) with its window opened,
    and waits for the device to speak again.
  - **Malformed wire** (bad JSON, unknown shape, unknown topic) is
    recorded and DROPPED — fail-closed, never guessed at.

Writes go to SQL (the store) and the hub (SSE fan-out). The canonical
log is untouched: the bridge reads the WIRE, not the log, and
gateway-writes-to-SQL is this lane's only write path.

Topic convention (PoC, JSON encoding): ``spBv1.0/<group>/<NBIRTH|
NDEATH|NDATA>/<device_id>`` — the real Sparkplug namespace, one device
level (the PoC has no edge-node tier; the seam is named here, not
hidden). Protobuf is Sparkplug B's native encoding and is the seam for
when real devices arrive; consumers bind by metric NAME (m4's
``emit_birth`` ruling), so the encoding can swap without touching the
fold. Subscriptions are NARROW (three topics, QoS 1) — never ``#``.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from .config import MqttConfig
from .live import (LiveHub, REASON_BROKER_DISCONNECT,
                   STATE_ONLINE, TRANSPORT_CONNECTED, TRANSPORT_DOWN)

# The PoC's Sparkplug group. One constant, named: the sim client and
# the bridge must agree on it, and a real deployment would take it from
# config instead.
GROUP_ID = "twin-poc"
TOPIC_ROOT = f"spBv1.0/{GROUP_ID}"

# The narrow subscription list — one per lifecycle message, one device
# level deep (`+` matches exactly one topic level: the device id, never
# a deeper tree). The shared-broker lesson (m6: ~1743 topics, never
# `#`) applies to the dev broker too — and an exact-match subscription
# here would silently receive NOTHING (the device level is a child, not
# the topic itself).
SUBSCRIBE_TOPICS = tuple(
    (f"{TOPIC_ROOT}/{msg}/+", 1) for msg in ("NBIRTH", "NDEATH", "NDATA"))

# Named refusal reasons (the lane's vocabulary — every rejection says
# WHY, by name).
REASON_RESTART_UNOBSERVED = "restart_unobserved"
REASON_NDEATH = "ndeath"
REASON_UNKNOWN_DEVICE = "unknown_device"
REASON_DEVICE_OFFLINE = "device_offline"


def _utcnow_stamp() -> str:
    """The lane's stamp format: timezone-aware UTC, millisecond
    precision, ISO. Every stamp in the lane (wire ts, store stamps,
    lifecycle records) uses this shape, so lexicographic comparison —
    which the store's latest-wins rule relies on — stays honest."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class MqttBridge:
    """The paho shell, one layer up from m6's ``MqttSource``.

    Thread model: ``start()`` runs on the caller's thread (the stack's
    startup), paho's callbacks run on paho's network thread. Every
    shared fact (store, hub) is safe for that: the store opens a
    transaction per fact, the hub is lock-guarded. ``ingest()`` is the
    pure seam — tests drive it directly, no broker required.
    """

    def __init__(self, config: MqttConfig, store, hub: LiveHub,
                 clock=_utcnow_stamp) -> None:
        self._config = config
        self._store = store
        self._hub = hub
        self._clock = clock
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.client_id or f"gateway-bridge-{os.getpid()}",
            protocol=mqtt.MQTTv311,  # as observed on the wire (m6)
        )
        if config.user:  # the dev broker is anonymous; real ones are not
            self._client.username_pw_set(config.user, config.password)
        # Reconnect with backoff (m6 discipline): paho retries in the
        # background after a drop; every flap reaches the hub through
        # the callbacks below — a drop is a NAMED state, never silence.
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._stopping = False
        self._declared_offline: set[str] = set()
        # The lane's accounting — evidence, and the shutdown summary.
        self._counts = {"births": 0, "deaths": 0, "readings": 0,
                        "malformed": 0, "refused": 0,
                        "transport_up": 0, "transport_down": 0}
        self._lock = threading.Lock()

    # -- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        """Seed, re-scan fail-closed, connect.

        Seeding mirrors the STORE's current pool into the hub (silent —
        a restart is not an observation), then the restart rescan
        (m3's ``_resume_scan`` discipline) declares every prior 'online'
        claim stale: the new process observed nothing, so each such
        device goes offline (``restart_unobserved``) with its blind
        window opened at its last observation. It returns when it
        speaks again.
        """
        self._rescan()
        self._client.connect(self._config.broker, self._config.port,
                             keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        """Planned shutdown — NOT a transport fault: no transport_down
        record, no offline declarations. The gateway is going down;
        the lane's next life will re-scan anyway."""
        self._stopping = True
        try:
            self._client.disconnect()  # flush DISCONNECT before loop_stop
        finally:
            self._client.loop_stop()

    def summary(self) -> dict:
        with self._lock:
            return dict(self._counts)

    # -- the paho callbacks ---------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code,
                    properties=None) -> None:
        if reason_code.is_failure:  # paho 2.x: ReasonCode enum, never int()
            self._transport_down(str(reason_code))
            return
        # Subscribe in on_connect: on every reconnect, the narrow list
        # re-arrives (m6/netops discipline).
        for topic, qos in SUBSCRIBE_TOPICS:
            client.subscribe(topic, qos=qos)
        at = self._clock()
        self._hub.note_transport(TRANSPORT_CONNECTED, at)
        self._store.note_transport("transport_up", at)
        with self._lock:
            self._counts["transport_up"] += 1

    def _on_disconnect(self, client, userdata, disconnect_flags,
                       reason_code, properties=None) -> None:
        if self._stopping:
            return  # planned shutdown — not a transport fault
        self._transport_down(str(reason_code))

    def _transport_down(self, detail: str) -> None:
        """The link is down: a NAMED state on the hub (the Live badge
        renders it), a record in the lane, and every observed online
        device declared unobservable with its window opened (m3's
        ``transport_lost`` discipline — connection is not observation,
        and neither is its absence)."""
        at = self._clock()
        self._hub.note_transport(TRANSPORT_DOWN, at, detail=detail)
        self._store.note_transport("transport_down", at, detail=detail)
        with self._lock:
            self._counts["transport_down"] += 1
        # Declare every still-online device unobservable — once each
        # (a device already declared offline is not re-declared; m3).
        status = self._hub.status()
        for dev in status["devices"]:
            did = dev["device_id"]
            if dev["state"] != STATE_ONLINE or did in self._declared_offline:
                continue
            self._declared_offline.add(did)
            self._store.note_death(did, at, REASON_BROKER_DISCONNECT)
            self._hub.note_death(did, at, REASON_BROKER_DISCONNECT)
            self._hub.open_gap(did, dev["last_seen"],
                               REASON_BROKER_DISCONNECT)

    def _on_message(self, client, userdata, msg) -> None:
        self.ingest(msg.topic, msg.payload.decode("utf-8",
                                                  errors="replace"))

    # -- the pure seam (tests drive this directly, no broker) ----------------
    def ingest(self, topic: str, payload_text: str) -> None:
        """One wire message: parse the topic, shape the payload, land
        it. Everything here is fail-closed — a message the lane cannot
        shape is recorded (named) and dropped, never guessed at."""
        parts = topic.split("/")
        # The PoC's shape: spBv1.0/<group>/<msg>/<device_id> — FOUR
        # levels. (Real Sparkplug B carries an edge-node tier between
        # the message and the device — FIVE. The seam is named here;
        # the PoC has no edge node, so four is the contract.)
        if (len(parts) != 4 or parts[0] != "spBv1.0"
                or parts[1] != GROUP_ID or not parts[3]):
            self._malformed(topic, "topic is not "
                            f"spBv1.0/{GROUP_ID}/<msg>/<device_id>")
            return
        msg_type, device_id = parts[2], parts[3]
        try:
            payload = json.loads(payload_text)
        except (json.JSONDecodeError, ValueError):
            self._malformed(topic, "payload is not JSON")
            return
        if not isinstance(payload, dict):
            self._malformed(topic, "payload is not a JSON object")
            return
        handler = {"NBIRTH": self._on_birth, "NDEATH": self._on_death,
                   "NDATA": self._on_data}.get(msg_type)
        if handler is None:
            self._malformed(topic, f"unknown message type {msg_type!r}")
            return
        handler(device_id, payload)

    def _on_birth(self, device_id: str, payload: dict) -> None:
        at = self._clock()
        metrics = self._metric_names(payload.get("metrics"))
        if metrics is None:
            self._malformed(f"{TOPIC_ROOT}/NBIRTH/{device_id}",
                            "NBIRTH metrics must be a non-empty list of "
                            "names (string or {name})")
            return
        emitter = payload.get("emitter")
        if emitter is not None and not isinstance(emitter, str):
            self._malformed(f"{TOPIC_ROOT}/NBIRTH/{device_id}",
                            "NBIRTH emitter must be a string or absent")
            return
        # The gap record FIRST (m3: accounted at rebirth, never while
        # the window is still open), then the device lands online.
        window = self._hub.close_gap(device_id, at)
        if window is not None:
            self._store.note_gap(at, window["from"], window["to"],
                                 window["reason"], device_id)
        self._store.note_birth(
            {"device_id": device_id, "emitter": emitter,
             "metrics": metrics}, None, at)
        self._hub.note_birth(device_id, at, emitter, metrics)
        self._declared_offline.discard(device_id)
        with self._lock:
            self._counts["births"] += 1

    def _on_death(self, device_id: str, payload: dict) -> None:
        at = self._clock()
        reason = payload.get("reason")
        if reason is not None and not isinstance(reason, str):
            self._malformed(f"{TOPIC_ROOT}/NDEATH/{device_id}",
                            "NDEATH reason must be a string or absent")
            return
        # A device that announces its own death is not a blind window —
        # it spoke. No gap here; the window belongs to transport loss.
        self._store.note_death(device_id, at, reason or REASON_NDEATH)
        self._hub.note_death(device_id, at, reason or REASON_NDEATH)
        with self._lock:
            self._counts["deaths"] += 1

    def _on_data(self, device_id: str, payload: dict) -> None:
        ts = payload.get("timestamp")
        if not isinstance(ts, str) or not ts:
            self._malformed(f"{TOPIC_ROOT}/NDATA/{device_id}",
                            "NDATA must carry a 'timestamp' (ISO stamp)")
            return
        try:
            datetime.fromisoformat(ts)
        except ValueError:
            # The door check: a stamp that cannot be parsed cannot
            # order anything — the store and the hub both compare
            # stamps as instants, and an unparseable string ("zzz")
            # would outrank every honest stamp in a string world.
            # Refused as malformed wire, BY NAME, before it lands.
            self._malformed(f"{TOPIC_ROOT}/NDATA/{device_id}",
                            f"NDATA timestamp {ts!r} is not ISO-8601 — "
                            "the lane compares stamps as instants, not "
                            "strings; a stamp that cannot be parsed "
                            "cannot order anything")
            return
        metrics = self._metric_values(payload.get("metrics"))
        if metrics is None:
            self._malformed(f"{TOPIC_ROOT}/NDATA/{device_id}",
                            "NDATA metrics must be a non-empty list of "
                            "{name, value} (or {name: scalar})")
            return
        topic = f"{TOPIC_ROOT}/NDATA/{device_id}"
        for name, value in metrics:
            try:
                self._store.note_reading(device_id, name, value, ts)
            except Exception as exc:  # StoreError, by name — the refusal
                # IS the accounting (fail-closed: unknown device, a
                # device that is not online, or a non-scalar value).
                self._refused(topic, str(exc))
                continue
            try:
                self._hub.note_reading(device_id, name, value, ts)
            except RuntimeError as exc:
                # The two views diverged (a race: the link dropped
                # between the store's write and this update). The
                # store's record is the durable truth; the live view
                # heals at the device's next birth. Loud, counted, on
                # the record — never silent.
                self._refused(topic, f"hub divergence: {exc}")
                continue
            with self._lock:
                self._counts["readings"] += 1

    # -- shapers / refusals ---------------------------------------------------
    @staticmethod
    def _metric_names(raw) -> list[str] | None:
        """Normalize an NBIRTH metrics list: strings or {name: ...}.
        None when the shape is wrong (the caller records it)."""
        if not isinstance(raw, list) or not raw:
            return None
        names: list[str] = []
        for m in raw:
            if isinstance(m, str) and m.strip():
                names.append(m.strip())
            elif isinstance(m, dict) and isinstance(m.get("name"), str) \
                    and m["name"].strip():
                names.append(m["name"].strip())
            else:
                return None
        return names

    @staticmethod
    def _metric_values(raw) -> list[tuple[str, object]] | None:
        """Normalize an NDATA metrics list: {name, value} objects or a
        {name: scalar} mapping. Values are validated by the STORE (a
        JSON scalar, fail-closed) — this shaper only fixes the shape.
        None when the shape is wrong (the caller records it)."""
        if isinstance(raw, dict) and raw:
            pairs = [(k, v) for k, v in raw.items()
                     if isinstance(k, str) and k.strip()]
            return pairs or None
        if not isinstance(raw, list) or not raw:
            return None
        pairs: list[tuple[str, object]] = []
        for m in raw:
            if (isinstance(m, dict) and isinstance(m.get("name"), str)
                    and m["name"].strip() and "value" in m):
                pairs.append((m["name"].strip(), m["value"]))
            else:
                return None
        return pairs

    def _malformed(self, topic: str, detail: str) -> None:
        """A wire message the lane could not shape: recorded, named,
        dropped (fail-closed — never guessed at)."""
        at = self._clock()
        self._store.note_malformed_live(at, topic, detail)
        self._hub.note_malformed(at, topic, detail)
        with self._lock:
            self._counts["malformed"] += 1
        print(f"[bridge] malformed on {topic}: {detail}",
              file=sys.stderr, flush=True)

    def _refused(self, topic: str, detail: str) -> None:
        """A well-formed wire message the lane refused BY NAME (unknown
        device, device not online, non-scalar value, hub divergence):
        counted, on the record under its OWN event (a refusal is policy,
        not malformed wire — the two must stay separable for audit),
        dropped. The hub is untouched: a refused reading changes no
        device state (the device is already offline — that is why it
        was refused), so the live view stays honest without it."""
        at = self._clock()
        self._store.note_refused(at, topic, detail)
        with self._lock:
            self._counts["refused"] += 1
        print(f"[bridge] refused on {topic}: {detail}",
              file=sys.stderr, flush=True)

    # -- the restart rescan ----------------------------------------------------
    def _rescan(self) -> None:
        """m3's ``_resume_scan``, SQL edition: mirror the store's pool
        into the hub (silent), then declare every prior 'online' claim
        stale — the new process observed NOTHING, so each such device
        goes offline (``restart_unobserved``) with its blind window
        opened at its last observation. Already-declared devices are
        not re-declared (a restart never duplicates the accounting)."""
        state = self._store.read_state()
        readings = state.get("readings") or {}
        for dev in state.get("discovered") or []:
            self._hub.seed_device(
                dev["device_id"], dev.get("state"), dev.get("last_seen"),
                emitter=dev.get("emitter"), metrics=dev.get("metrics"),
                readings=readings.get(dev["device_id"]) or {})
        at = self._clock()
        for stale in self._store.stale_online_devices():
            did = stale["device_id"]
            if did in self._declared_offline:
                continue
            self._declared_offline.add(did)
            self._store.note_death(did, at, REASON_RESTART_UNOBSERVED)
            self._hub.note_death(did, at, REASON_RESTART_UNOBSERVED)
            self._hub.open_gap(did, stale["last_seen"],
                               REASON_RESTART_UNOBSERVED)


__all__ = ["MqttBridge", "GROUP_ID", "TOPIC_ROOT", "SUBSCRIBE_TOPICS",
           "_utcnow_stamp"]