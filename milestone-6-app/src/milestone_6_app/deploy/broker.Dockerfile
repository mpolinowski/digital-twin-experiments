# Dev broker — mosquitto, from Debian's own repos.
#
# Deviation (logged in MISSION C5): the gate names eclipse-mosquitto:2,
# but Docker Hub is unreachable from this machine (registry-1.docker.io
# times out), so that image cannot be pulled. This builds the SAME
# broker — mosquitto 2.x from Debian trixie — on the locally cached
# python:3.14-slim base. Same broker, same protocol, same config
# contract; only the packaging differs.
#
# mosquitto-clients rides along: the healthcheck and the evidence-run
# feed (emulator -> broker -> adapter) both use mosquitto_pub.
FROM python:3.14-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends mosquitto mosquitto-clients \
 && rm -rf /var/lib/apt/lists/*

COPY mosquitto.conf /mosquitto.conf

EXPOSE 1883
USER mosquitto
CMD ["mosquitto", "-c", "/mosquitto.conf", "-v"]