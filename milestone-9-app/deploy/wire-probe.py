"""The sim's healthcheck, on the wire: stdlib-only MQTT 3.1.1 probe.

WHY NOT mosquitto_sub: the app image carries NO apt layer at all — one
less network dependency at build time, one less surface at runtime. The
probe speaks the protocol directly (CONNECT with the sim's OWN
credential, SUBSCRIBE to the device topics, wait for the first PUBLISH)
— the health is "still emitting on the wire", not "process up".

What a healthy exit proves, in order:
  1. the broker is reachable AND accepts the stack's credential
     (a CONNACK failure exits 1, by name — the same refusal the tests
     pin from the other side);
  2. the subscription took (SUBACK);
  3. a device PUBLISH lands within the window — the sim is emitting.

A dead sim fails by name: no PUBLISH inside the window, or the broker
closes the session first (keepalive). Exit codes ARE the compose
healthcheck's contract.
"""
from __future__ import annotations

import os
import socket
import sys
import time

# The topics the sim emits under (bridge.py's TOPIC_ROOT + the sim's
# publishes). One filter covers NBIRTH/NDATA/NDEATH.
DEFAULT_TOPIC = "spBv1.0/#"


def _remaining_length(sock: socket.socket) -> int:
    """The variable-byte remaining length — MQTT's own encoding."""
    multiplier = 1
    value = 0
    while True:
        byte = sock.recv(1)
        if not byte:
            raise ConnectionError("broker closed the connection mid-header")
        b = byte[0]
        value += (b & 0x7F) * multiplier
        if not (b & 0x80):
            return value
        multiplier *= 128
        if multiplier > 128 ** 3:
            raise ValueError("malformed remaining length")


def _send_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            return bytes(out)


def _string(value: str) -> bytes:
    encoded = value.encode("utf-8")
    return len(encoded).to_bytes(2, "big") + encoded


def main() -> int:
    broker = os.environ.get("MQTT_BROKER", "")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    user = os.environ.get("MQTT_USER", "")
    password = os.environ.get("MQTT_PASSWORD", "")
    topic = os.environ.get("PROBE_TOPIC", DEFAULT_TOPIC)
    window = float(os.environ.get("PROBE_WINDOW_S", "45"))
    if not broker or not user or not password:
        print("wire-probe: refused: MQTT_BROKER/MQTT_USER/MQTT_PASSWORD "
              "must all be set (the probe rides the sim's own credential)",
              file=sys.stderr)
        return 1

    try:
        sock = socket.create_connection((broker, port), timeout=10)
    except OSError as exc:
        print(f"wire-probe: the broker {broker}:{port} is unreachable: {exc}",
              file=sys.stderr)
        return 1

    try:
        sock.settimeout(window)

        # CONNECT: clean session, keepalive 10s, the stack's credential.
        client_id = f"m9-wire-probe-{os.getpid()}"
        payload = _string(client_id) + _string(user) + _string(password)
        header = bytes([0x10]) + _send_remaining_length(10 + len(payload))
        variable = (b"\x00\x04MQTT\x04\xc2"   # proto name, level 4,
                    # flags: username + password + clean start
                    b"\x00\x0a")               # keepalive 10s
        sock.sendall(header + variable + payload)

        # CONNACK: 0x20, two bytes — [session present, return code].
        resp_type = sock.recv(1)
        if not resp_type:
            print("wire-probe: the broker closed the connection at CONNECT "
                  "— refused or dead (the credential's refusal is the same "
                  "door the anonymous probe tests)", file=sys.stderr)
            return 1
        _remaining_length(sock)
        connack = sock.recv(2)
        if connack[1] != 0:
            print(f"wire-probe: the broker refused the CONNECT "
                  f"(CONNACK code {connack[1]}) — the stack's credential "
                  f"is wrong for this broker", file=sys.stderr)
            return 1

        # SUBSCRIBE (QoS 0) to the device topics, packet id 1.
        # The packet id IS part of the remaining length (it lives in the
        # variable header) — counting it twice here deadlocked a real
        # broker on the first drill: it waited for bytes that never came.
        sub_payload = (b"\x00\x01" + _string(topic) + b"\x00")
        header = bytes([0x82]) + _send_remaining_length(len(sub_payload))
        sock.sendall(header + sub_payload)

        # Read until the first PUBLISH (type 3) — the sim is emitting —
        # or the window/close ends the probe.
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            head = sock.recv(1)
            if not head:
                print("wire-probe: the broker closed the session before any "
                      "PUBLISH landed — the sim is NOT emitting (or the "
                      "broker dropped a silent session)", file=sys.stderr)
                return 1
            body_len = _remaining_length(sock)
            body = b""
            while len(body) < body_len:
                chunk = sock.recv(min(4096, body_len - len(body)))
                if not chunk:
                    break
                body += chunk
            packet_type = head[0] >> 4
            if packet_type == 3:      # PUBLISH — a device spoke
                print(f"wire-probe: PUBLISH landed on {topic!r} — the sim "
                      f"is emitting", file=sys.stderr)
                return 0
            # SUBACK (9) and friends: the subscription works; keep reading.
        print(f"wire-probe: no PUBLISH on {topic!r} within {window:.0f}s — "
              f"the sim is not emitting", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"wire-probe: probe failed: {exc}", file=sys.stderr)
        return 1
    finally:
        sock.close()


if __name__ == "__main__":
    raise SystemExit(main())