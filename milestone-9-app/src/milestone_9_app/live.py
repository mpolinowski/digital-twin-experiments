"""The live hub (m8 T2): the bridge's state, fanned out to SSE
subscribers.

The bridge (a paho thread) writes; the gateway's ``/v1/live`` lane (a
thread per connection) reads. The hub is the only place the two meet:
a lock-guarded in-memory state plus bounded per-subscriber queues. The
STORE is the durable record of what happened; the HUB is what the floor
sees RIGHT NOW — a subscriber gets the full snapshot at subscribe time
and deltas after, never a poll.

Honesty rules — the same ones the Live badge lives by:

  - The hub never fabricates. A device is online only when a birth
    arrived; a reading exists only when the wire carried it; a gap is
    named with its window, never backfilled.
  - Connection is not observation (m3's discipline): ``transport``
    events say what the BRIDGE's link is doing, and nothing about any
    device. A device comes back only when it speaks again.
  - A slow consumer is dropped by name — its subscription closes, the
    browser's EventSource reconnects and gets a fresh snapshot. Never
    silently throttled, never allowed to grow without bound.
  - The transport's state is a first-class fact: connecting / connected
    / down, with the reason for the loss. "Broker down" is a named
    error state, and the hub says so before any surface asks.
"""
from __future__ import annotations

import queue
import threading
from datetime import datetime, timezone

# Transport states — the bridge's own link, nothing about devices.
TRANSPORT_CONNECTING = "connecting"
TRANSPORT_CONNECTED = "connected"
TRANSPORT_DOWN = "down"

# Device states (the store's vocabulary, mirrored here).
STATE_ONLINE = "online"
STATE_OFFLINE = "offline"

# Why a device left the pool — the named reasons, m3's vocabulary.
REASON_BROKER_DISCONNECT = "broker_disconnect"
REASON_RESTART_UNOBSERVED = "restart_unobserved"

# The bounded queue depth. A consumer that cannot keep up is dropped
# (its EventSource reconnects and re-snapshots) — a stalled browser must
# never grow the gateway's memory without bound.
MAX_QUEUE = 256


def _instant(stamp: str) -> datetime:
    """An ISO stamp as an aware instant — the hub's mirror of the
    store's rule: stamps are compared as INSTANTS, never as strings
    (string order lies across offset spellings, and an unparseable
    stamp like "zzz" outranks every honest stamp there too). Naive
    stamps are UTC — the lane's convention. The bridge validates every
    stamp at the door, so this is the last line, not the first; a
    stamp that still cannot be parsed raises RuntimeError BY NAME
    (the bridge's divergence accounting carries it), never a guessed
    comparison."""
    try:
        parsed = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        raise RuntimeError(
            f"reading stamp {stamp!r} is not ISO-8601 — the hub compares "
            "stamps as instants, not strings; a stamp that cannot be "
            "parsed cannot order anything") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class Subscription:
    """One SSE consumer's event queue — bounded, closeable, thread-safe.

    ``put`` returns False when the queue is full: the hub then closes
    the subscription (the slow-consumer drop, named at the hub, felt by
    the client as a reconnect). ``get`` returns None on timeout (the
    handler turns that into a keep-alive comment) and raises
    ``QueueClosed`` once the subscription is dead.
    """

    class QueueClosed(RuntimeError):
        pass

    def __init__(self, maxsize: int = MAX_QUEUE):
        self._q: queue.Queue = queue.Queue(maxsize=maxsize)
        self.closed = False

    def put(self, event: dict) -> bool:
        if self.closed:
            return False
        try:
            self._q.put_nowait(event)
            return True
        except queue.Full:
            self.closed = True
            return False

    def get(self, timeout: float) -> dict | None:
        """The next event, or None on timeout. QueueClosed once dead."""
        if self.closed and self._q.empty():
            raise Subscription.QueueClosed()
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True


class LiveHub:
    """The bridge's live state, fan-out to subscribers.

    Every ``note_*`` method is driven by the bridge (the only writer)
    and does two things: updates the guarded state and publishes the
    event to every live subscription. ``status()`` / ``subscribe()``
    are the read side the SSE lane uses; ``subscribe()`` returns the
    subscription AND the snapshot atomically, so a delta can never land
    between the two (a subscriber always sees a consistent moment).
    """

    def __init__(self, maxsize: int = MAX_QUEUE):
        self._lock = threading.Lock()
        self._maxsize = maxsize
        self._transport: dict = {"state": TRANSPORT_CONNECTING,
                                 "at": None, "detail": None}
        # device_id -> {"state", "last_seen", "emitter", "metrics",
        #               "readings": {metric: {"value", "ts"}}}
        self._devices: dict[str, dict] = {}
        # device_id -> {"from", "reason"} — the OPEN blind windows.
        # Closed at the device's next birth (m3: gap record first, then
        # rebirth) — never while the window is still open.
        self._gaps: dict[str, dict] = {}
        self._subs: list[Subscription] = []

    # -- the bridge's write side (one fact = one state update + one event) --
    def seed_device(self, device_id: str, state: str | None,
                    last_seen: str | None, emitter: str | None = None,
                    metrics: list | None = None,
                    readings: dict | None = None) -> None:
        """Mirror a STORE row into the hub at startup — no event.

        The hub's snapshot must show the whole current pool after a
        gateway restart, not only the devices that spoke since. Seeding
        is silent by construction: a restart is not an observation.
        """
        with self._lock:
            self._devices[device_id] = {
                "state": state, "last_seen": last_seen, "emitter": emitter,
                "metrics": list(metrics or []),
                "readings": dict(readings or {}),
            }

    def note_transport(self, state: str, at: str,
                       detail: str | None = None) -> None:
        if state not in (TRANSPORT_CONNECTING, TRANSPORT_CONNECTED,
                         TRANSPORT_DOWN):
            raise ValueError(f"unknown transport state {state!r}")
        with self._lock:
            self._transport = {"state": state, "at": at, "detail": detail}
            self._publish_locked(
                {"type": "transport", "state": state, "at": at,
                 "detail": detail})

    def note_birth(self, device_id: str, at: str, emitter: str | None,
                   metrics: list) -> None:
        with self._lock:
            dev = self._devices.get(device_id, {})
            dev.update({"state": STATE_ONLINE, "last_seen": at,
                        "emitter": emitter, "metrics": list(metrics)})
            dev.setdefault("readings", {})
            self._devices[device_id] = dev
            self._publish_locked(
                {"type": "device_birth", "device_id": device_id, "at": at,
                 "emitter": emitter, "metrics": list(metrics)})

    def note_death(self, device_id: str, at: str, reason: str) -> None:
        with self._lock:
            dev = self._devices.get(device_id, {})
            dev["state"] = STATE_OFFLINE
            self._devices[device_id] = dev
            self._publish_locked(
                {"type": "device_death", "device_id": device_id, "at": at,
                 "reason": reason})

    def note_reading(self, device_id: str, metric: str, value,
                     ts: str) -> None:
        """The hub's mirror of the store's rule — same fail-closed
        story: readings flow only from born-and-online devices. Raises
        ``RuntimeError`` by name; the bridge only calls this AFTER the
        store accepted, so a raise here means the two views diverged
        (a race: the link dropped between the store's write and this
        update) — the bridge records it and moves on; the store's
        record is the durable truth and the live view heals at the
        device's next birth."""
        with self._lock:
            dev = self._devices.get(device_id)
            if dev is None:
                raise RuntimeError(
                    f"reading for unknown device {device_id!r} — the hub "
                    "mirrors the store: data flows only from born "
                    "devices")
            if dev.get("state") != STATE_ONLINE:
                raise RuntimeError(
                    f"reading from {device_id!r} while it is not online "
                    f"(state={dev.get('state')!r}) — rebirth first")
            readings = dev.setdefault("readings", {})
            current = readings.get(metric)
            # Latest-wins by INSTANT — a late-arriving older reading
            # never rewinds the readout (the store enforces the same
            # rule; ties do not overwrite, same as the store's strict
            # comparison). A stamp that cannot be parsed is named by
            # _instant, never compared as a string.
            reading_at = _instant(ts)
            if current is None or _instant(current["ts"]) < reading_at:
                readings[metric] = {"value": value, "ts": ts}
                dev["last_seen"] = ts
                self._devices[device_id] = dev
                self._publish_locked(
                    {"type": "reading", "device_id": device_id,
                     "metric": metric, "value": value, "ts": ts})

    def open_gap(self, device_id: str, from_ts: str | None,
                 reason: str) -> None:
        """A blind window OPENS (the loss is declared; the window starts
        at the device's last observation). The record itself is written
        when the window CLOSES — m3's discipline: the gap is accounted
        at rebirth, never while it is still open."""
        with self._lock:
            self._gaps[device_id] = {"from": from_ts, "reason": reason}
            self._publish_locked(
                {"type": "gap_opened", "device_id": device_id,
                 "from": from_ts, "reason": reason})

    def close_gap(self, device_id: str, to_ts: str) -> dict | None:
        """Close the device's open window; returns the closed window
        (the caller records it) or None when there was none."""
        with self._lock:
            window = self._gaps.pop(device_id, None)
            if window is None:
                return None
            closed = {"device_id": device_id, "from": window["from"],
                      "to": to_ts, "reason": window["reason"]}
            self._publish_locked({"type": "gap_closed", **closed})
            return closed

    def note_malformed(self, at: str, topic: str, detail: str) -> None:
        with self._lock:
            self._publish_locked(
                {"type": "malformed", "at": at, "topic": topic,
                 "detail": detail})

    # -- the SSE lane's read side ------------------------------------------
    def status(self) -> dict:
        """The full current state — the snapshot's shape."""
        with self._lock:
            return self._status_locked()

    def subscribe(self) -> tuple[Subscription, dict]:
        """The subscription AND the snapshot, atomically — a delta can
        never land between the two."""
        sub = Subscription(self._maxsize)
        with self._lock:
            self._subs.append(sub)
            snapshot = self._status_locked()
        return sub, snapshot

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    # -- internals ----------------------------------------------------------
    def _status_locked(self) -> dict:
        # (the lock must already be held)
        return {
            "transport": dict(self._transport),
            "devices": [
                {"device_id": did, "state": d.get("state"),
                 "last_seen": d.get("last_seen"),
                 "emitter": d.get("emitter"),
                 "metrics": list(d.get("metrics") or []),
                 "readings": {m: dict(r)
                              for m, r in (d.get("readings") or {}).items()}}
                for did, d in sorted(self._devices.items())],
            "gaps": [{"device_id": did, "from": g["from"],
                      "reason": g["reason"]}
                     for did, g in sorted(self._gaps.items())],
        }

    def _publish_locked(self, event: dict) -> None:
        # (the lock must already be held) Drop-and-close slow consumers
        # here, by name: a full queue is the consumer's problem to
        # reconnect, not the gateway's memory to carry.
        live: list[Subscription] = []
        for sub in self._subs:
            if sub.put(event):
                live.append(sub)
        self._subs = live
