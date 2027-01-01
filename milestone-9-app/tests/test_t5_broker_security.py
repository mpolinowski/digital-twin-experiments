"""T5's NBIRTH security boundary — pinned against the REAL broker.

The T5 spec's wire half: dynamic onboarding speaks NBIRTH, and only a
credentialed client may. The broker's anonymous refusal (m9 T2's named
seam, ``allow_anonymous false`` on both listeners) is what keeps the
pool's front door closed — an anonymous NBIRTH never reaches the lane:
it is refused at the CONNECT, before any topic or payload matters.

The probe is honest about what it observes: mosquitto rejects the
anonymous CONNECT at the door, so there is no anonymous PUBLISH to
watch land — the test opens a real MQTT session as an anonymous client
with an NBIRTH-shaped message in hand and asserts the refusal. The
CREDENTIALED POSITIVE CONTROL proves the broker is up and the password
file works: a broker that refused EVERYONE would pass the anonymous
probe alone, and that is not the fact being pinned.

Skip-by-name discipline (mission T1/T2): no running stack → SKIP with
the reason printed, never a silent pass. The credentialed publish rides
a BENIGN topic (``m9/t5-nbirth-probe``) — outside the lane's
``spBv1.0/twin-poc/#`` subscription — so this pin never pollutes the
live store; the NBIRTH lane's ingest itself is pinned at the pure seam
(test_t5_onboarding.py), where the wire is driven directly.
"""
from __future__ import annotations

import json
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

# Benign — OUTSIDE the lane's spBv1.0/twin-poc/# subscription: the
# broker carries the credentialed session, the bridge never sees the
# message, the live store stays clean.
TOPIC = "m9/t5-nbirth-probe"

# An honest NBIRTH — a known template, a known schema version. The
# broker's business is WHO may speak, never what the message says.
NBIRTH_PAYLOAD = json.dumps({
    "emitter": "m9-t5-probe",
    "metrics": ["pressure"],
    "template_id": "pressure",
    "schema_version": "templates/1",
})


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
    """One real MQTT session: connect, then ATTEMPT the NBIRTH publish.

    Returns {"rc": <connect reason> | None, "published": bool,
    "error": str | None}. rc None with no error = the connection never
    completed (the broker took the socket and hung up — also a refusal,
    observed as such).

    The publish is issued from THIS thread, after the CONNACK verdict —
    never from inside on_connect (that callback runs on paho's network
    loop thread; blocking it on its own PUBACK deadlocks the wait)."""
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
        client_id="m9-t5-nbirth-probe")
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
            info = client.publish(TOPIC, NBIRTH_PAYLOAD, qos=1)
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


def _skip_without_broker(host: str, port: int) -> None:
    if not _reachable(host, port):
        pytest.skip(f"the stack's broker is not reachable at {host}:{port} "
                    f"— the compose stack is down; start it "
                    f"(run/dev.sh --compose) and re-run")


def test_anonymous_nbirth_publish_is_refused_at_the_broker():
    """T5's pinned wire fact: the onboarding door is credentialed-only.
    An anonymous client carrying an NBIRTH never reaches the lane — the
    refusal lands at the CONNECT."""
    host, port = _endpoint()
    _skip_without_broker(host, port)

    verdict = _anonymous_or_credentialed_attempt()

    assert verdict["rc"] is not None, (
        f"the anonymous session got no CONNACK verdict and no error — "
        f"ambiguous, and NOT a pin: the broker should answer the "
        f"anonymous CONNECT with a refusal code: {verdict}")
    assert verdict["rc"] != 0, (
        "the broker ACCEPTED an anonymous client — allow_anonymous is "
        f"not being enforced on the stack's broker (mosquitto.conf or "
        f"the entrypoint regressed): {verdict}")
    assert verdict["published"] is False, (
        f"an anonymous NBIRTH PUBLISH was accepted — the refusal must "
        f"land at the CONNECT, before any topic or payload matters: "
        f"{verdict}")


def test_credentialed_nbirth_publish_lands_at_the_broker():
    """The positive control: the SAME broker, WITH the .env credentials,
    accepts and carries the NBIRTH-shaped publish. Without this, the
    anonymous probe above could be passing on a broker that refuses
    everyone."""
    host, port = _endpoint()
    _skip_without_broker(host, port)

    creds = _stack_env_credentials()
    if creds is None:
        pytest.skip("no MQTT_USER/MQTT_PASSWORD in the environment or in "
                    "milestone-9-app/.env — the positive control needs "
                    "the stack's own credentials (cp .env.example .env, "
                    "fill them in, bring the stack up)")
    user, password = creds

    verdict = _anonymous_or_credentialed_attempt(user, password)

    assert verdict["error"] is None, (
        f"the credentialed session errored: {verdict}")
    assert verdict["rc"] == 0, (
        f"the broker refused the STACK'S OWN credentials "
        f"(rc={verdict['rc']}) — its password file does not match .env "
        f"(the entrypoint regenerates it on every start; a stale .env "
        f"edit without a restart is the classic cause)")
    assert verdict["published"] is True, (
        f"the credentialed NBIRTH publish did not ack — the broker took "
        f"the session but not the message: {verdict}")