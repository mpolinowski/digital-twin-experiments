"""T2's hub gate: the live state, the deltas, and the slow consumer.

The hub is the ONLY place the bridge's thread and the SSE lane's
thread meet — a lock-guarded in-memory state plus bounded per-
subscriber queues. These tests pin the honesty rules the Live badge
and the floor render live by:

  - the snapshot's shape is the contract the web client binds to
    (transport, devices, gaps — nothing fabricated, nothing missing);
  - a subscriber gets the snapshot at subscribe time and deltas after
    (subscribe is ATOMIC — a delta can never land between the two);
  - latest-wins by ts: a late-arriving older reading never rewinds
    the readout, and emits nothing (the store enforces the same rule);
  - a reading flows only from a born-and-online device — the hub
    raises BY NAME, the same fail-closed story as the store;
  - a slow consumer is dropped by name: its queue fills, the hub
    closes it, the gateway's memory stays bounded, and the hub keeps
    serving everyone else.
"""
from __future__ import annotations

import pytest

from milestone_9_app.live import (
    MAX_QUEUE,
    REASON_BROKER_DISCONNECT,
    STATE_OFFLINE,
    STATE_ONLINE,
    TRANSPORT_CONNECTED,
    TRANSPORT_CONNECTING,
    TRANSPORT_DOWN,
    LiveHub,
    Subscription,
)

BIRTH_AT = "2026-12-31T12:00:00.000+00:00"


def _drain(sub: Subscription, timeout: float = 0.05) -> list[dict]:
    """Everything currently queued, without blocking past the timeout."""
    events = []
    while True:
        event = sub.get(timeout=timeout)
        if event is None:
            return events
        events.append(event)


def test_fresh_hub_is_connecting_with_an_empty_floor():
    hub = LiveHub()
    snapshot = hub.status()
    assert snapshot["transport"] == {"state": TRANSPORT_CONNECTING,
                                     "at": None, "detail": None}
    assert snapshot["devices"] == []
    assert snapshot["gaps"] == []


def test_transport_state_vocabulary_is_closed():
    hub = LiveHub()
    hub.note_transport(TRANSPORT_CONNECTED, BIRTH_AT)
    hub.note_transport(TRANSPORT_DOWN, BIRTH_AT, detail="connection reset")
    snapshot = hub.status()
    assert snapshot["transport"]["state"] == TRANSPORT_DOWN
    assert snapshot["transport"]["detail"] == "connection reset"

    with pytest.raises(ValueError, match="unknown transport state"):
        hub.note_transport("flappy", BIRTH_AT)


def test_subscriber_gets_the_snapshot_then_the_deltas():
    hub = LiveHub()
    sub, snapshot = hub.subscribe()

    # The snapshot is taken AT subscribe time — the delta below can
    # never land between the snapshot and the queue (atomic by design).
    assert snapshot["devices"] == []

    hub.note_birth("SIM-CAM", BIRTH_AT, "m9-sim", ["snapshot"])
    events = _drain(sub)
    assert [e["type"] for e in events] == ["device_birth"]
    assert events[0]["device_id"] == "SIM-CAM"
    # The snapshot the client already holds is NOT retroactively updated:
    # deltas ride the stream, the floor merges them itself.
    assert snapshot["devices"] == []


def test_lifecycle_events_carry_their_names():
    hub = LiveHub()
    sub, _ = hub.subscribe()

    hub.note_birth("SIM-CAM", BIRTH_AT, "m9-sim", ["snapshot"])
    hub.note_death("SIM-CAM", BIRTH_AT, REASON_BROKER_DISCONNECT)
    hub.note_birth("SIM-CAM", BIRTH_AT, "m9-sim", ["snapshot"])
    hub.note_reading("SIM-CAM", "snapshot", "ok", BIRTH_AT)
    hub.open_gap("SIM-CAM", BIRTH_AT, REASON_BROKER_DISCONNECT)
    hub.close_gap("SIM-CAM", BIRTH_AT)
    hub.note_malformed(BIRTH_AT, "spBv1.0/x", "bad")

    events = _drain(sub)
    assert [e["type"] for e in events] == [
        "device_birth", "device_death", "device_birth", "reading",
        "gap_opened", "gap_closed", "malformed",
    ]
    # The vocabulary stays at SEVEN — refusals ride the store's
    # lifecycle, not the stream (they change no device state).


def test_slow_consumer_is_dropped_by_name_and_the_hub_survives():
    hub = LiveHub(maxsize=1)
    slow, _ = hub.subscribe()

    # One event fills the bounded queue; the second closes it by name —
    # a stalled browser must never grow the gateway's memory.
    hub.note_birth("SIM-A", BIRTH_AT, None, [])
    hub.note_birth("SIM-B", BIRTH_AT, None, [])

    assert slow.closed is True
    # The event that fit rides through; the one that didn't is gone —
    # a full queue is the consumer's problem to reconnect, not the
    # gateway's memory to carry.
    assert slow.get(timeout=0.01)["device_id"] == "SIM-A"
    with pytest.raises(Subscription.QueueClosed):
        slow.get(timeout=0.01)

    # The drop is the HUB's to make: the hub keeps serving everyone else.
    fast, fast_snapshot = hub.subscribe()
    hub.note_birth("SIM-D", BIRTH_AT, None, [])
    assert [e["type"] for e in _drain(fast)] == ["device_birth"]
    assert fast_snapshot["transport"]["state"] == TRANSPORT_CONNECTING


def test_subscription_get_times_out_to_none_and_dies_when_closed():
    hub = LiveHub()
    sub, _ = hub.subscribe()

    # No event waiting -> None on timeout (the handler turns that into
    # a keep-alive comment; never a block, never a spin).
    assert sub.get(timeout=0.01) is None

    sub.close()
    with pytest.raises(Subscription.QueueClosed):
        sub.get(timeout=0.01)


def test_latest_wins_by_ts_and_a_stale_reading_is_silent():
    hub = LiveHub()
    sub, _ = hub.subscribe()
    hub.note_birth("SIM-T", BIRTH_AT, None, ["temp_c"])

    hub.note_reading("SIM-T", "temp_c", 3.5, "2026-12-31T12:00:01.000+00:00")
    hub.note_reading("SIM-T", "temp_c", 9.9, "2026-12-31T12:00:02.000+00:00")
    # A late-arriving OLDER reading: refused by the rule, not by an
    # error — the readout never rewinds, and no event rides it.
    hub.note_reading("SIM-T", "temp_c", 0.1, "2026-12-31T12:00:00.500+00:00")

    device = hub.status()["devices"][0]
    assert device["readings"]["temp_c"] == {"value": 9.9,
                                            "ts": "2026-12-31T12:00:02.000+00:00"}
    # last_seen advanced only to the newest observation.
    assert device["last_seen"] == "2026-12-31T12:00:02.000+00:00"

    events = _drain(sub)
    assert [e["type"] for e in events] == ["device_birth", "reading", "reading"]


def test_readings_compare_as_instants_not_strings():
    hub = LiveHub()
    sub, _ = hub.subscribe()
    hub.note_birth("SIM-T", BIRTH_AT, None, ["temp_c"])
    hub.note_reading("SIM-T", "temp_c", 3.5,
                     "2026-12-31T12:00:01.000+00:00")

    # The SAME instant spelled with an offset — 13:00:01+01:00 IS
    # 12:00:01Z: a tie, not a rewrite (the string sorts higher):
    hub.note_reading("SIM-T", "temp_c", 9.9,
                     "2026-12-31T13:00:01.000+01:00")
    device = hub.status()["devices"][0]
    assert device["readings"]["temp_c"]["value"] == 3.5

    # An OLDER instant whose string sorts higher — 12:59:59+01:00 is
    # 11:59:59Z, older than 12:00:01Z: the readout stands (a string
    # comparison would have rewound it):
    hub.note_reading("SIM-T", "temp_c", 7.7,
                     "2026-12-31T12:59:59.000+01:00")
    device = hub.status()["devices"][0]
    assert device["readings"]["temp_c"]["value"] == 3.5
    assert device["last_seen"] == "2026-12-31T12:00:01.000+00:00"

    # And a stamp that cannot be parsed is refused BY NAME — the hub
    # is the last line (the bridge validates at the door), never a
    # guessed string comparison:
    with pytest.raises(RuntimeError, match="ISO-8601"):
        hub.note_reading("SIM-T", "temp_c", 1.0, "zzz")


def test_reading_from_an_unknown_device_raises_by_name():
    hub = LiveHub()
    with pytest.raises(RuntimeError, match="unknown device"):
        hub.note_reading("SIM-GHOST", "temp_c", 1.0, BIRTH_AT)


def test_reading_from_an_offline_device_raises_by_name():
    hub = LiveHub()
    hub.note_birth("SIM-T", BIRTH_AT, None, ["temp_c"])
    hub.note_death("SIM-T", BIRTH_AT, REASON_BROKER_DISCONNECT)
    # Data alone never revives a device that left the pool — the hub
    # mirrors the store's fail-closed rule by name.
    with pytest.raises(RuntimeError, match="not online"):
        hub.note_reading("SIM-T", "temp_c", 1.0, BIRTH_AT)


def test_seed_device_is_silent_by_construction():
    hub = LiveHub()
    sub, _ = hub.subscribe()
    # A restart mirrors the store's pool into the hub — a restart is
    # NOT an observation, so seeding emits nothing.
    hub.seed_device("SIM-OLD", STATE_ONLINE, BIRTH_AT, emitter="m9-sim",
                    metrics=["temp_c"], readings={"temp_c": {"value": 3.0,
                                                             "ts": BIRTH_AT}})
    snapshot = hub.status()
    assert snapshot["devices"] == [
        {"device_id": "SIM-OLD", "state": STATE_ONLINE, "last_seen": BIRTH_AT,
         "emitter": "m9-sim", "metrics": ["temp_c"],
         "readings": {"temp_c": {"value": 3.0, "ts": BIRTH_AT}}}]
    assert _drain(sub) == []


def test_gap_opens_at_the_last_observation_and_closes_returning_the_window():
    hub = LiveHub()
    sub, _ = hub.subscribe()
    hub.note_birth("SIM-T", BIRTH_AT, None, ["temp_c"])
    last_seen = "2026-12-31T12:00:05.000+00:00"

    hub.open_gap("SIM-T", last_seen, REASON_BROKER_DISCONNECT)
    opened = _drain(sub)[-1]
    assert opened == {"type": "gap_opened", "device_id": "SIM-T",
                      "from": last_seen, "reason": REASON_BROKER_DISCONNECT}

    # The window is accounted at CLOSE — the record carries from/to/reason.
    closed = hub.close_gap("SIM-T", BIRTH_AT)
    assert closed == {"device_id": "SIM-T", "from": last_seen, "to": BIRTH_AT,
                      "reason": REASON_BROKER_DISCONNECT}
    assert _drain(sub)[-1]["type"] == "gap_closed"
    # No window -> no record. Closing twice is not a second gap.
    assert hub.close_gap("SIM-T", BIRTH_AT) is None
    assert hub.status()["gaps"] == []


def test_offline_device_keeps_its_last_seen_and_reason():
    hub = LiveHub()
    hub.note_birth("SIM-T", BIRTH_AT, "m9-sim", ["temp_c"])
    hub.note_death("SIM-T", BIRTH_AT, "sim_shutdown")
    device = hub.status()["devices"][0]
    assert device["state"] == STATE_OFFLINE
    # The device spoke its own death — its last_seen stands; the reason
    # rides the event, the state stays in the snapshot.
    assert device["last_seen"] == BIRTH_AT