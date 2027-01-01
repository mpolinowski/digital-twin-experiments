"""The broker's anonymous refusal (m9 T2) — pinned by a test that TRIES.

The m8 named seam, discharged HERE: every listener of the stack's
broker refuses anonymous clients (``allow_anonymous false`` + password
file on both). The probe is honest about what it observes: mosquitto
rejects the anonymous CONNECT at the door, so there is no anonymous
PUBLISH to watch land — the test opens a real MQTT connection as an
anonymous client, attempts the publish, and asserts the refusal. The
CREDENTIALED POSITIVE CONTROL proves the broker is up and the password
file works: a broker that refused EVERYONE would pass the anonymous
probe alone, and that is not the fact being pinned.

Skip-by-name discipline (mission T1/T2): no running stack → SKIP with
the reason printed, never a silent pass. The stack's broker binds
loopback :18884 (BROKER_HOST_PORT); the positive control reads the
SAME ``.env`` the compose stack reads (one knob, one name).
"""
from __future__ import annotations

import os
import socket
import time
from pathlib import Path

import pytest

pytest.importorskip(
    "paho.mqtt.client",
    reason="paho-mqtt is the repo's MQTT adapter (m3's sole runtime dep) "
           "— its absence means this is not the project's venv")

from paho.mqtt.client import CallbackAPIVersion, Client

M9_DIR = Path(__file__).resolve().parents[1]

TOPIC = "m9/t2-anonymous-probe"
PAYLOAD = "t2-probe"


def _endpoint() -> tuple[str, int]:
    host = os.environ.get("M9_BROKER_HOST", "127.0.0.1")
    port = int(os.environ.get("M9_BROKER_PORT", "18884"))
    return host, port


def _reachable(host: str, port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(2.0)
        return sock.connect_ex((host, port)) == 0


def _stack_env_credentials() -> tuple[str, str] | None:
    """MQTT_USER/MQTT_PASSWORD from the stack's .env — the same knobs
    the compose substitutions read. Env overrides win (config.py's
    discipline), for a stack that was fed differently."""
    user = os.environ.get("MQTT_USER")
    password = os.environ.get("MQTT_PASSWORD")
    if user and password:
        return user, password
    env_path = M9_DIR / ".env"
    if not env_path.is_file():
        return None
    values: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    user, password = values.get("MQTT_USER"), values.get("MQTT_PASSWORD")
    if user and password:
        return user, password
    return None


def _anonymous_or_credentialed_attempt(
        user: str | None = None, password: str | None = None) -> dict:
    """One real MQTT session: connect, then ATTEMPT the publish.

    Returns {"rc": <connect reason> | None, "published": bool,
    "error": str | None}. rc None with no error = the connection never
    completed (the broker took the socket and hung up — also a refusal,
    observed as such).

    The publish is issued from THIS thread, after the CONNACK verdict —
    never from inside on_connect. That callback runs on paho's network
    loop thread, and blocking it on the PUBACK of a message its own
    thread must deliver deadlocks the wait; and wait_for_publish()
    returns None even on success, so the verdict is is_published()."""
    result: dict = {"rc": None, "published": False, "error": None}

    def on_connect(client, userdata, flags, reason_code, properties=None):
        result["rc"] = getattr(reason_code, "value", reason_code)

    def on_disconnect(client, userdata, flags, reason_code, properties=None):
        if result["rc"] is None:
            result["error"] = (
                f"disconnected before any CONNACK "
                f"(reason {getattr(reason_code, 'value', reason_code)})")

    client = Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="m9-t2-probe")
    if user is not None:
        client.username_pw_set(user, password)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    try:
        client.connect(*_endpoint(), keepalive=5)
        client.loop_start()
        deadline = time.monotonic() + 6.0
        while result["rc"] is None and result["error"] is None \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        if result["rc"] == 0:
            # The session is AUTHENTICATED: attempt the publish and wait
            # for the QoS1 PUBACK on this thread (the loop thread serves
            # it). Anonymous sessions never reach here — the refusal
            # lands at the CONNECT, which is the fact being pinned.
            info = client.publish(TOPIC, PAYLOAD, qos=1)
            try:
                info.wait_for_publish(timeout=5)
                result["published"] = info.is_published()
            except (ValueError, OSError, RuntimeError) as exc:
                result["error"] = f"publish wait: {exc}"
    except (ConnectionError, OSError) as exc:
        result["error"] = f"connect: {exc}"
    finally:
        client.loop_stop()
        client.disconnect()
    return result


def test_anonymous_publish_to_stack_broker_is_refused():
    host, port = _endpoint()
    if not _reachable(host, port):
        pytest.skip(f"the stack's broker is not reachable at {host}:{port} "
                    f"— the compose stack is down; start it "
                    f"(run/dev.sh --compose) and re-run")

    verdict = _anonymous_or_credentialed_attempt()

    assert verdict["rc"] is not None, (
        f"the anonymous session got no CONNACK verdict and no error — "
        f"ambiguous, and NOT a pin: the broker should answer the "
        f"anonymous CONNECT with a refusal code: {verdict}")
    assert verdict["rc"] != 0, (
        "the broker ACCEPTED an anonymous client — allow_anonymous is not "
        f"being enforced on the stack's broker (mosquitto.conf or the "
        f"entrypoint regressed): {verdict}")
    assert verdict["published"] is False, (
        f"an anonymous PUBLISH was accepted — the refusal must land at "
        f"the CONNECT: {verdict}")


def test_credentialed_publish_to_stack_broker_lands():
    """The positive control: the SAME broker, WITH the .env credentials,
    accepts and carries the publish. Without this, the anonymous probe
    above could be passing on a broker that refuses everyone."""
    host, port = _endpoint()
    if not _reachable(host, port):
        pytest.skip(f"the stack's broker is not reachable at {host}:{port} "
                    f"— the compose stack is down; start it "
                    f"(run/dev.sh --compose) and re-run")

    creds = _stack_env_credentials()
    if creds is None:
        pytest.skip("no MQTT_USER/MQTT_PASSWORD in the environment or in "
                    "milestone-9-app/.env — the positive control needs the "
                    "stack's own credentials (cp .env.example .env, fill "
                    "them in, bring the stack up)")
    user, password = creds

    verdict = _anonymous_or_credentialed_attempt(user, password)

    assert verdict["error"] is None, f"the credentialed session errored: {verdict}"
    assert verdict["rc"] == 0, (
        f"the broker refused the STACK'S OWN credentials "
        f"(rc={verdict['rc']}) — its password file does not match .env "
        f"(the entrypoint regenerates it on every start; a stale .env "
        f"edit without a restart is the classic cause)")
    assert verdict["published"] is True, (
        f"the credentialed publish did not ack — the broker took the "
        f"session but not the message: {verdict}")