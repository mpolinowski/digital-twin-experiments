"""The sim's lane gate (m9 T2): start emitting only once the live lane
actually answers ``connected``.

The race it exists for (m8 T2's documented coin toss): a birth published
before the bridge's subscribe lands is LOST — no retained messages, by
design. The sim's NBIRTH is the device's introduction; if the bridge is
not listening yet, the device is born into a void and the floor never
learns of it. So the sim container waits: poll the gateway's /v1/live,
read the FIRST snapshot frame, and only when its transport says
``connected`` does ``m9-sim`` start (the compose command chains them).

Stdlib only — this script runs in the app image as ``nobody``, before
the sim exists, and it must not depend on anything the sim depends on.

Env:
  GATEWAY_TOKENS   'subject:token,...' — the FIRST pair's token is the
                   probe's bearer (same list the edge authenticates).
  GATEWAY_URL      default http://gateway:8798 (the compose network).
  WAIT_TIMEOUT_S   default 60 — the named refusal after this.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

URL_PATH = "/v1/live"


def _token() -> str | None:
    spec = os.environ.get("GATEWAY_TOKENS", "")
    pair = spec.split(",")[0].split(":", 1)
    if len(pair) != 2 or not pair[1].strip():
        return None
    return pair[1].strip()


def main() -> int:
    token = _token()
    if token is None:
        print("wait-lane: refused: GATEWAY_TOKENS must carry at least one "
              "'subject:token' pair (the probe's bearer)", file=sys.stderr)
        return 1

    base = os.environ.get("GATEWAY_URL", "http://gateway:8798").rstrip("/")
    url = base + URL_PATH
    timeout_s = float(os.environ.get("WAIT_TIMEOUT_S", "60"))
    deadline = time.monotonic() + timeout_s

    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"})

    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                # The stream: snapshot first (no `type` key), then device
                # deltas, then keep-alive comments every 15s. One frame
                # is all the gate reads — the rest rides the sim's own
                # EventSource once it starts.
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data: "):
                        continue
                    try:
                        frame = json.loads(line[len("data: "):])
                    except json.JSONDecodeError:
                        continue
                    transport = frame.get("transport") or {}
                    state = transport.get("state")
                    if state == "connected":
                        print(f"wait-lane: live lane connected — sim may "
                              f"start (its NBIRTH will be heard)",
                              file=sys.stderr)
                        return 0
                    # 'connecting'/'down' or a device delta: keep reading
                    # this stream; the snapshot already came.
        except (OSError, urllib.error.URLError):
            pass  # the edge is not up yet — retry until the deadline
        time.sleep(0.5)

    print(f"wait-lane: refused to start the sim: the live lane never "
          f"answered 'connected' within {timeout_s:.0f}s ({url}) — the "
          f"gateway is healthy but the lane is not; a sim started anyway "
          f"would be born into a void", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
