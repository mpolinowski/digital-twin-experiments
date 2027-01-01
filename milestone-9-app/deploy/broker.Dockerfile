# The hardened dev broker (m9 T2) — mosquitto 2.x from Debian's own
# repos, on the locally cached python:3.14-slim base (m6's packaging
# precedent; Docker Hub is unreachable from this machine, so eclipse-
# mosquitto cannot be pulled — same broker, same protocol, different
# packaging).
#
# mosquitto-clients rides along: the healthcheck AND the evidence runs
# (the anonymous-refusal probe, the credentialed ping) use mosquitto_pub.
#
# HARDENING: allow_anonymous false on every listener + a password file
# GENERATED AT STARTUP from the .env-fed credentials (broker-entrypoint.py
# — no credential ever enters the image). Dev self-signed TLS certs are
# generated at startup into the gitignored ./tls mount; the real-device
# trust story is NAMED, not built (mosquitto.conf).
FROM python:3.14-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends mosquitto mosquitto-clients \
 && rm -rf /var/lib/apt/lists/*

COPY mosquitto.conf /mosquitto.conf
COPY broker-entrypoint.py /opt/broker-entrypoint.py

# The runtime config corner the entrypoint writes the password file into.
RUN mkdir -p /mosquitto/config /tls && chown -R mosquitto:mosquitto /mosquitto/config /tls

EXPOSE 1883 8883

# No USER directive: the entrypoint runs as root BY DESIGN — it generates
# the password file and the dev TLS certs (write access to both corners),
# then DROPS to the mosquitto user (os.setuid) and execs mosquitto. The
# broker itself never runs privileged; no-new-privileges still holds (the
# drop is a privilege LOSS, which NNP permits).
CMD ["python", "/opt/broker-entrypoint.py"]
