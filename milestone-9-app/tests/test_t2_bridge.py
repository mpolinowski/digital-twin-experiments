"""T2's bridge gate: the pure ingest seam, no broker required.

``MqttBridge.ingest()`` is the test seam — everything the paho thread
would do with a wire message, driven directly. These tests pin the
lane's whole contract in one place:

  - NBIRTH lands the device discovered AND online (latest-wins on
    rebirth, never a duplicate); NDEATH takes it offline with the
    reason named — a device that announces its own death spoke, so it
    opens NO gap;
  - NDATA flows only from a born-and-online device: unknown device,
    data-after-death, and data-before-birth are all REFUSED BY NAME
    under their own lifecycle event (policy, not malformed wire);
  - malformed wire (bad topic shape, non-JSON, wrong payload shape)
    is recorded, named, dropped — never guessed at;
  - a blind window OPENS at the loss and is recorded FIRST at the
    rebirth that closes it (m3's gap discipline);
  - the restart rescan: a new process observed NOTHING, so every prior
    'online' claim is declared stale (``restart_unobserved``) — once
    each, never duplicated;
  - the subscription list stays NARROW (three topics, one device level,
    QoS 1 — never ``#``).

The NDATA-before-NBIRTH test is the drill's own regression: the sim's
first cycle once beat its own birth by 20ms on the wire, and the
fail-closed lane caught it. The lane still catches it; the sim no
longer sends it — and this test is where the catch lives.
"""
from __future__ import annotations

import itertools
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.rows import dict_row
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from milestone_9_app.bridge import (
    GROUP_ID,
    REASON_NDEATH,
    SUBSCRIBE_TOPICS,
    TOPIC_ROOT,
    MqttBridge,
)
from milestone_9_app.config import MqttConfig
from milestone_9_app.live import (
    REASON_BROKER_DISCONNECT,
    REASON_RESTART_UNOBSERVED,
    STATE_OFFLINE,
    STATE_ONLINE,
    TRANSPORT_CONNECTED,
    TRANSPORT_DOWN,
    LiveHub,
)
from milestone_9_app.migrate import migrate

SIM_DEV = "SIM-VISION-CAM"


def _clock():
    """Deterministic stamps: monotonic milliseconds, ISO — lexicographic
    order matches real order, so latest-wins assertions are honest."""
    base = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
    ticks = itertools.count()

    def tick() -> str:
        return (base + timedelta(milliseconds=next(ticks) * 1000)
                ).isoformat(timespec="milliseconds")

    return tick


@pytest.fixture()
def bridge(clean_dsn, tmp_path):
    """A bridge over a fresh store — the full m9 topology, no broker."""
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    hub = LiveHub()
    cfg = MqttConfig(broker="127.0.0.1", port=18883)
    b = MqttBridge(cfg, store, hub, clock=_clock())
    return b, store, hub


def _lifecycle(dsn, **_unused):
    """The lane's accounting, in record order — read straight from SQL
    (the store opens its own connection per op; this is the audit view)."""
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT seq, at, device_id, event, detail FROM lifecycle "
            "ORDER BY seq")]


def _events(hub: LiveHub, sub, timeout: float = 0.05) -> list[dict]:
    events = []
    while True:
        event = sub.get(timeout=timeout)
        if event is None:
            return events
        events.append(event)


def _birth_payload(**overrides):
    payload = {"metrics": ["snapshot", "alarm_state"], "emitter": "m9-sim"}
    payload.update(overrides)
    return json.dumps(payload)


def _data_payload(metrics, ts="2026-12-31T12:00:05.000+00:00"):
    return json.dumps({"timestamp": ts, "metrics": metrics})


# ---------------------------------------------------------------------------
# NBIRTH — the announcement
# ---------------------------------------------------------------------------
def test_nbirth_lands_the_device_online_in_hub_and_store(bridge):
    b, store, hub = bridge
    sub, _ = hub.subscribe()

    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())

    device = hub.status()["devices"][0]
    assert device["state"] == STATE_ONLINE
    assert device["emitter"] == "m9-sim"
    assert device["metrics"] == ["snapshot", "alarm_state"]
    assert device["last_seen"]  # the birth's own stamp

    discovered = [d for d in store.read_state()["discovered"]
                  if d["device_id"] == SIM_DEV]
    assert len(discovered) == 1
    assert discovered[0]["state"] == STATE_ONLINE
    assert discovered[0]["emitter"] == "m9-sim"
    assert discovered[0]["metrics"] == ["snapshot", "alarm_state"]

    assert b.summary()["births"] == 1
    assert [e["type"] for e in _events(hub, sub)] == ["device_birth"]


def test_nbirth_rebirth_updates_the_row_and_never_duplicates(bridge):
    b, store, _ = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}",
             _birth_payload(emitter="m9-sim-v2", metrics=["snapshot"]))

    discovered = [d for d in store.read_state()["discovered"]
                  if d["device_id"] == SIM_DEV]
    assert len(discovered) == 1  # latest-wins, one row
    assert discovered[0]["emitter"] == "m9-sim-v2"


def test_nbirth_metrics_accept_strings_or_named_objects(bridge):
    b, _, hub = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/SIM-A",
             _birth_payload(metrics=["temp_c", {"name": "alarm_state"}]))
    device = [d for d in hub.status()["devices"]
              if d["device_id"] == "SIM-A"][0]
    assert device["metrics"] == ["temp_c", "alarm_state"]


def test_nbirth_with_bad_metrics_is_malformed_not_a_birth(clean_dsn,
                                                          tmp_path):
    # The shape is refused, the device never lands — and the refusal is
    # malformed wire (the message itself was wrong), not a policy call.
    b, store, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload(metrics=[]))
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload(metrics=[42]))
    assert hub.status()["devices"] == []
    assert b.summary()["malformed"] == 2
    events = [row["event"] for row in _lifecycle(clean_dsn)]
    assert events == ["malformed", "malformed"]


def test_nbirth_with_non_string_emitter_is_malformed(clean_dsn, tmp_path):
    b, _, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}",
             _birth_payload(emitter={"not": "a string"}))
    assert hub.status()["devices"] == []
    assert b.summary()["malformed"] == 1


# ---------------------------------------------------------------------------
# NDEATH — the named goodbye
# ---------------------------------------------------------------------------
def test_ndeath_takes_the_device_offline_without_a_gap(bridge):
    b, store, hub = bridge
    sub, _ = hub.subscribe()
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDEATH/{SIM_DEV}",
             json.dumps({"reason": "sim_shutdown"}))

    device = hub.status()["devices"][0]
    assert device["state"] == STATE_OFFLINE
    # A device that announces its own death SPOKE — it is not a blind
    # window. The gap belongs to transport loss, never to a goodbye.
    assert hub.status()["gaps"] == []
    assert [e["type"] for e in _events(hub, sub)] == ["device_birth",
                                                      "device_death"]
    assert b.summary()["deaths"] == 1


def test_ndeath_without_a_reason_uses_the_named_default(bridge):
    b, _, hub = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDEATH/{SIM_DEV}", "{}")
    deaths = [row for row in _lifecycle_rows(b) if row["event"] == "death"]
    assert len(deaths) == 1
    # The reason is NEVER silent: an NDEATH without one rides the
    # lane's own named default.
    assert json.loads(deaths[0]["detail"])["reason"] == REASON_NDEATH
    assert hub.status()["devices"][0]["state"] == STATE_OFFLINE
    assert b.summary()["deaths"] == 1


# ---------------------------------------------------------------------------
# NDATA — the observation, fail-closed
# ---------------------------------------------------------------------------
def test_ndata_after_birth_lands_latest_wins(bridge):
    b, store, hub = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())

    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload([{"name": "snapshot", "value": "ok"}],
                           ts="2026-12-31T12:00:01.000+00:00"))
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload([{"name": "snapshot", "value": "alarm"}],
                           ts="2026-12-31T12:00:02.000+00:00"))
    # The mapping shape rides too — {name: scalar} is the same lane.
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"alarm_state": 1},
                           ts="2026-12-31T12:00:03.000+00:00"))

    readings = store.read_state()["readings"][SIM_DEV]
    assert readings["snapshot"] == {"value": "alarm",
                                    "ts": "2026-12-31T12:00:02.000+00:00"}
    assert readings["alarm_state"]["value"] == 1
    assert b.summary()["readings"] == 3


def test_ndata_for_an_unknown_device_is_refused_not_malformed(clean_dsn,
                                                              tmp_path):
    # The lane is fail-closed: data alone never invents a device. The
    # message is WELL-FORMED — the refusal is policy, and policy rides
    # its own lifecycle event, separable from garbage for audit.
    b, store, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NDATA/SIM-GHOST",
             _data_payload({"temp_c": 3.5}))

    assert b.summary()["refused"] == 1
    assert b.summary()["malformed"] == 0
    assert hub.status()["devices"] == []
    rows = _lifecycle(clean_dsn)
    assert [row["event"] for row in rows] == ["refused"]
    assert "unknown device" in json.loads(rows[0]["detail"])["detail"]


def test_an_unparseable_ndata_timestamp_is_malformed_never_lands(bridge):
    b, store, hub = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())

    # WHEN a reading arrives with a stamp that cannot be parsed:
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"temp_c": 3.5}, ts="zzz"))

    # THEN it is malformed wire BY NAME — not a policy refusal — and
    # it cannot pin the metric the way "zzz" outranking every honest
    # stamp would in a string comparison. The store and the hub both
    # compare stamps as instants; this is the door that keeps garbage
    # from ever reaching them.
    assert b.summary()["malformed"] == 1
    assert b.summary()["refused"] == 0
    # T5: the hintless birth is NAMED on the lifecycle record (an
    # honest "unknown device", not a failure) — the record precedes the
    # birth it describes, then the malformed NDATA follows.
    assert [row["event"] for row in _lifecycle_rows(b)] == ["templateless",
                                                            "birth",
                                                            "malformed"]
    device = hub.status()["devices"][0]
    assert "temp_c" not in device["readings"]

    # WHEN an honest reading follows:
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"temp_c": 1.1}))
    # THEN the metric flows — nothing was pinned:
    device = hub.status()["devices"][0]
    assert device["readings"]["temp_c"]["value"] == 1.1


def test_ndata_after_death_is_refused_by_name(clean_dsn, tmp_path):
    b, _, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDEATH/{SIM_DEV}", "{}")
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"snapshot": "ok"}))

    assert b.summary()["refused"] == 1
    refused = [row for row in _lifecycle_rows(b) if row["event"] == "refused"]
    assert refused
    assert "not online" in json.loads(refused[-1]["detail"])["detail"]


def test_ndata_before_birth_is_refused_then_birth_heals_it(clean_dsn,
                                                           tmp_path):
    # THE drill's regression, pinned: a device's first NDATA arriving
    # before its NBIRTH (the sim's 20ms race) is refused by name —
    # data flows only from a born-and-online device. After the birth,
    # the same data flows. The lane catches it either way; the contract
    # is what this test guards.
    b, store, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"snapshot": "ok"}))
    assert b.summary()["refused"] == 1
    assert hub.status()["devices"] == []

    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload({"snapshot": "ok"}))
    assert b.summary()["readings"] == 1
    assert store.read_state()["readings"][SIM_DEV]["snapshot"]["value"] == "ok"


def test_ndata_non_scalar_value_is_refused(clean_dsn, tmp_path):
    # Values ride as JSON scalars — a nested shape is a shape change,
    # refused by name rather than stored as an unqueryable blob.
    b, _, _ = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
             _data_payload([{"name": "pos", "value": {"x": 1, "y": 2}}]))
    assert b.summary()["refused"] == 1
    assert b.summary()["malformed"] == 0


# ---------------------------------------------------------------------------
# malformed wire — recorded, named, dropped
# ---------------------------------------------------------------------------
def test_malformed_topic_shapes_are_named_and_dropped(clean_dsn, tmp_path):
    b, _, hub = _fresh(clean_dsn, tmp_path)
    # The PoC's contract is FOUR levels (no edge-node tier). The real
    # Sparkplug five-level shape, a wrong group, a missing device, and
    # an unknown message type are all malformed here — named, dropped.
    b.ingest("spBv1.0/twin-poc/edge1/NBIRTH/" + SIM_DEV, _birth_payload())
    b.ingest("spBv1.0/other-group/NDATA/" + SIM_DEV, "{}")
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NCMD/{SIM_DEV}", "{}")
    assert hub.status()["devices"] == []
    assert b.summary()["malformed"] == 4
    assert b.summary()["births"] == 0


def test_malformed_payloads_are_named_and_dropped(clean_dsn, tmp_path):
    b, _, hub = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}", "not json at all")
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}", "[1, 2, 3]")  # not an object
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", "{}")          # no metrics
    assert hub.status()["devices"] == []
    assert b.summary()["malformed"] == 3


def test_ndata_without_a_timestamp_is_malformed(clean_dsn, tmp_path):
    b, _, _ = _fresh(clean_dsn, tmp_path)
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    b.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}", json.dumps({"metrics": {}}))
    assert b.summary()["malformed"] == 1
    assert b.summary()["readings"] == 0


# ---------------------------------------------------------------------------
# gaps — the blind window, m3's discipline
# ---------------------------------------------------------------------------
def test_birth_closes_the_window_and_records_it_first(bridge):
    b, _, hub = bridge
    sub, _ = hub.subscribe()
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    last_seen = hub.status()["devices"][0]["last_seen"]

    # The loss opens the window at the device's last observation...
    hub.open_gap(SIM_DEV, last_seen, REASON_BROKER_DISCONNECT)
    # ...and the rebirth accounts it: the gap record lands BEFORE the
    # birth (never while the window is still open), then the device
    # comes back online.
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())

    rows = _lifecycle_rows(b)
    events = [row["event"] for row in rows if row["device_id"] == SIM_DEV]
    # T5: both births are hintless, so each is NAMED templateless —
    # and the gap still lands BEFORE the rebirth's birth (never while
    # the window is open), between the rebirth's templateless record
    # and its birth.
    assert events == ["templateless", "birth",
                      "templateless", "gap", "birth"]
    gap_row = rows[events.index("gap")]
    assert gap_row["event"] == "gap"
    detail = json.loads(gap_row["detail"])
    assert detail["from"] == last_seen
    assert detail["reason"] == REASON_BROKER_DISCONNECT
    assert hub.status()["gaps"] == []
    types = [e["type"] for e in _events(hub, sub)]
    assert "gap_opened" in types and "gap_closed" in types


# ---------------------------------------------------------------------------
# transport loss — the named state, the cascade
# ---------------------------------------------------------------------------
def test_transport_down_declares_online_devices_once(bridge):
    b, store, hub = bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    last_seen = hub.status()["devices"][0]["last_seen"]

    # The link drops: a NAMED state (the Live badge renders it), a
    # record in the lane, and every observed online device declared
    # unobservable with its window opened — connection is not
    # observation, and neither is its absence.
    b._transport_down("connection reset by peer")

    assert hub.status()["transport"]["state"] == TRANSPORT_DOWN
    device = hub.status()["devices"][0]
    assert device["state"] == STATE_OFFLINE
    gaps = hub.status()["gaps"]
    assert gaps == [{"device_id": SIM_DEV, "from": last_seen,
                     "reason": REASON_BROKER_DISCONNECT}]
    rows = _lifecycle_rows(b)
    assert [row["event"] for row in rows if row["event"] == "transport_down"]
    deaths = [row for row in rows if row["event"] == "death"]
    assert len(deaths) == 1
    assert json.loads(deaths[0]["detail"])["reason"] == REASON_BROKER_DISCONNECT

    # A second drop does NOT re-declare — the accounting never
    # duplicates (the device is already offline).
    b._transport_down("connection reset by peer")
    deaths = [row for row in _lifecycle_rows(b) if row["event"] == "death"]
    assert len(deaths) == 1


def test_on_connect_notifies_the_hub_and_records_the_lane(bridge):
    b, store, hub = bridge
    # paho 2.x: the reason code is a ReasonCode, never an int — the
    # bridge reads .is_failure, so the test feeds it the real type.
    # (identifier=0 on CONNACK is the success code.)
    subscribed: list[tuple[str, int]] = []
    fake_client = SimpleNamespace(
        subscribe=lambda topic, qos: subscribed.append((topic, qos)))
    b._on_connect(fake_client, None, None,
                  ReasonCode(PacketTypes.CONNACK, identifier=0))

    assert hub.status()["transport"]["state"] == TRANSPORT_CONNECTED
    # Subscribe rides INSIDE on_connect: on every reconnect the narrow
    # list re-arrives (m6/netops discipline) — and it is narrow.
    assert [topic for topic, _ in subscribed] == [
        f"{TOPIC_ROOT}/NBIRTH/+", f"{TOPIC_ROOT}/NDEATH/+",
        f"{TOPIC_ROOT}/NDATA/+"]
    rows = [row["event"] for row in _lifecycle_rows(b)]
    assert "transport_up" in rows


def test_planned_shutdown_is_not_a_transport_fault(bridge):
    b, _, hub = bridge
    b._stopping = True  # stop() sets this BEFORE disconnect()
    fake_client = SimpleNamespace(subscribe=lambda topic, qos: None)
    b._on_disconnect(fake_client, None, None,
                     ReasonCode(PacketTypes.DISCONNECT, identifier=0))
    # The gateway is going down — no transport_down record, no offline
    # declarations. The lane's next life will re-scan anyway.
    assert hub.status()["transport"]["state"] != TRANSPORT_DOWN
    assert [row["event"] for row in _lifecycle_rows(b)
            if row["event"] == "transport_down"] == []


# ---------------------------------------------------------------------------
# the restart rescan — a new process observed nothing
# ---------------------------------------------------------------------------
def test_restart_rescan_declares_stale_online_devices_once(clean_dsn,
                                                           tmp_path):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    cfg = MqttConfig(broker="127.0.0.1", port=18883)

    # First life: a device is born and speaks.
    first = MqttBridge(cfg, store, LiveHub(), clock=_clock())
    first.ingest(f"{TOPIC_ROOT}/NBIRTH/{SIM_DEV}", _birth_payload())
    first.ingest(f"{TOPIC_ROOT}/NDATA/{SIM_DEV}",
                 _data_payload({"snapshot": "ok"}))
    last_seen = first._hub.status()["devices"][0]["last_seen"]

    # Second life (the gateway restarted): the new hub starts empty,
    # the rescan mirrors the store's pool, then declares every prior
    # 'online' claim stale — the new process observed NOTHING.
    second_hub = LiveHub()
    second = MqttBridge(cfg, store, second_hub, clock=_clock())
    second._rescan()

    device = second_hub.status()["devices"][0]
    assert device["device_id"] == SIM_DEV
    assert device["state"] == STATE_OFFLINE
    # The window opens at the LAST OBSERVATION — not at the restart.
    assert second_hub.status()["gaps"] == [
        {"device_id": SIM_DEV, "from": last_seen,
         "reason": REASON_RESTART_UNOBSERVED}]
    # The seeded readings ride along (the store's record, not a guess).
    assert device["readings"]["snapshot"]["value"] == "ok"

    rows = _lifecycle_rows(second)
    deaths = [row for row in rows if row["event"] == "death"
              and json.loads(row["detail"] or "{}").get("reason")
              == REASON_RESTART_UNOBSERVED]
    assert len(deaths) == 1

    # A second rescan duplicates nothing — the accounting is once each.
    second._rescan()
    rows = _lifecycle_rows(second)
    deaths = [row for row in rows if row["event"] == "death"
              and json.loads(row["detail"] or "{}").get("reason")
              == REASON_RESTART_UNOBSERVED]
    assert len(deaths) == 1


# ---------------------------------------------------------------------------
# the subscription list — narrow, always
# ---------------------------------------------------------------------------
def test_subscribe_topics_are_narrow_and_wildcarded_at_one_device_level():
    # The shared-broker lesson (m6: ~1743 topics, never `#`) applies to
    # the dev broker too — and an exact-match subscription would
    # silently receive NOTHING (the device level is a child).
    assert SUBSCRIBE_TOPICS == tuple(
        (f"{TOPIC_ROOT}/{msg}/+", 1)
        for msg in ("NBIRTH", "NDEATH", "NDATA"))
    assert all("#" not in topic for topic, _ in SUBSCRIBE_TOPICS)
    assert GROUP_ID == "twin-poc"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _fresh(dsn, tmp_path):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(dsn, audit_path=lane)
    hub = LiveHub()
    cfg = MqttConfig(broker="127.0.0.1", port=18883)
    return MqttBridge(cfg, store, hub, clock=_clock()), store, hub


def _lifecycle_rows(bridge) -> list[dict]:
    return _lifecycle(bridge._store.dsn)