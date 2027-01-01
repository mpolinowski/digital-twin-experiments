"""The broker's startup: credentials and dev TLS certs in, privileges
out — then mosquitto.

Root for the first few milliseconds, the mosquitto user for the lifetime
of the stack:

  1. the password file is GENERATED from MQTT_USER/MQTT_PASSWORD (the
     .env-fed credentials) — no credential is baked into the image;
  2. the dev TLS certs are generated into /tls (the gitignored ./tls
     mount) IF ABSENT — a restart reuses them, a clean clone regenerates.
     Self-signed, dev-only: the real-device CA/cert trust story is NAMED,
     not built (real certificates are Mike's infrastructure);
  3. both corners are chowned to the mosquitto user, then the process
     DROPS (os.setgid/setuid) and execs mosquitto.

The password rides the command line of mosquitto_passwd (-b) — a
container-local, root-only moment on a loopback dev stack; named here so
nobody finds it by accident and nobody mistakes it for a secret's handling
pattern.
"""
from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import sys

CONF = "/mosquitto.conf"
PASSWD = "/mosquitto/config/mosquitto.passwd"
TLS_CRT = "/tls/broker.crt"
TLS_KEY = "/tls/broker.key"


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed ({proc.returncode}): "
                           f"{proc.stderr.strip() or proc.stdout.strip()}")


def main() -> int:
    user = (os.environ.get("MQTT_USER") or "").strip()
    password = (os.environ.get("MQTT_PASSWORD") or "").strip()
    if not user or not password:
        print("broker-entrypoint: refused to start: MQTT_USER/MQTT_PASSWORD "
              "must both be set (the .env feeds them; the broker refuses "
              "anonymous AND refuses to serve without a password file)",
              file=sys.stderr)
        return 1

    # 1. The password file — regenerated on every start (the credentials
    # are the config; a stale file would outlive a .env edit).
    _run(["mosquitto_passwd", "-b", "-c", PASSWD, user, password])

    # 2. The dev TLS certs — only if absent (a restart must not churn
    # keys under connected clients; a clean clone regenerates).
    #
    # The SAN is the part that makes the seam REAL: OpenSSL 3.x refuses
    # hostname verification on a CN-only cert, so without it even a
    # client that trusts this cert fails the handshake ("host name
    # verification failed" — the smoke test caught exactly that). The
    # SAN covers the dev hostnames/addresses the stack can be reached
    # at. This is STILL dev-only: a real device needs a real CA's chain,
    # which is the trust story NAMED in mosquitto.conf, not built here.
    if not (os.path.exists(TLS_CRT) and os.path.exists(TLS_KEY)):
        _run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
              "-keyout", TLS_KEY, "-out", TLS_CRT,
              "-days", "3650", "-nodes",
              "-subj", "/CN=m9-dev-broker (self-signed — dev only)",
              "-addext", "subjectAltName=DNS:localhost,DNS:broker,"
                         "IP:127.0.0.1"])

    # 3. Hand both corners to the mosquitto user, drop, exec.
    mosq = pwd.getpwnam("mosquitto")
    for path in (PASSWD, TLS_CRT, TLS_KEY):
        os.chown(path, mosq.pw_uid, mosq.pw_gid)
    os.chmod(PASSWD, 0o600)
    os.chmod(TLS_KEY, 0o600)
    os.chmod(TLS_CRT, 0o644)

    mosquitto = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
    if not os.path.exists(mosquitto):
        print(f"broker-entrypoint: refused: no mosquitto binary at "
              f"{mosquitto!r} — the image is broken, not the config",
              file=sys.stderr)
        return 1

    os.setgid(mosq.pw_gid)
    os.setuid(mosq.pw_uid)
    os.execv(mosquitto, ["mosquitto", "-c", CONF, "-v"])
    return 0  # unreachable — execv replaced this process


if __name__ == "__main__":
    raise SystemExit(main())
