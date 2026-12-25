"""m2-viewer — serve the Babylon.js web app over the run's canonical log.

The milestone-1 viewer spawned the Rerun viewer; this one serves the web
app (N1: the server skeleton — the app itself lands in N2) plus the two
data routes the app will consume:

- ``/events.jsonl`` — the canonical log, no-store (the client polls it).
- ``/layout.json``  — zones + kind colours from ``zones.py`` (layout is
  data, not code; the N2 full floor-plan contract extends this).

Stdlib only, same as the rest of the core. Replay stays read-only: this
server never writes to the run dir.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import zones
from .store import read_events

_PLACEHOLDER_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>milestone-2-app</title>
<style>body{font-family:system-ui;background:#14161a;color:#d7dbe2;
margin:3rem;max-width:40rem;line-height:1.5}</style></head>
<body><h1>milestone-2-app</h1>
<p>The Babylon.js web app lands in <strong>N2</strong>. This server
(N1) already serves the data routes:</p>
<ul><li><a href="/events.jsonl">/events.jsonl</a> — the canonical log</li>
<li><a href="/layout.json">/layout.json</a> — zones + kind colours</li></ul>
<p>Build the app into <code>web/dist</code> and restart to see it here.</p>
</body></html>
"""


class TwinHandler(SimpleHTTPRequestHandler):
    """Static web/dist + the two data routes. Poll noise stays quiet."""

    def do_GET(self) -> None:  # noqa: N802 — stdlib naming
        if self.path == "/events.jsonl":
            self._send_bytes(
                b"".join(
                    json.dumps(ev, sort_keys=True).encode() + b"\n"
                    for ev in self.server.events  # type: ignore[attr-defined]
                ),
                "application/x-ndjson",
            )
            return
        if self.path == "/layout.json":
            self._send_bytes(json.dumps(layout_json(), sort_keys=True).encode(),
                             "application/json")
            return
        super().do_GET()

    def _send_bytes(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        if "/events.jsonl" in (self.path or ""):
            return  # the live poller would bury everything else
        super().log_message(fmt, *args)


def layout_json() -> dict:
    """The layout contract: zones, kind colours, and the N2 floor plan.

    Everything the web client draws comes from here — layout is data, not
    code. Coordinates are zones.py's plan frame (x, y, meters); the client
    maps y to Babylon's z.

    ``floor`` carries the architectural plan: rooms (rects), doors (gaps
    in shared edges), the conveyor polyline and per-room labels. The
    client derives wall segments from rooms+doors (pure function, tested
    headless) — Python never ships pre-computed wall geometry.
    """
    return {
        "zones": [
            {"id": zid, "x": x, "y": y, "color": _hex(rgb)}
            for zid, (x, y, rgb) in zones.ZONES.items()
        ],
        "kindColors": {
            kind: _hex(rgb) for kind, rgb in zones.KIND_RGB.items()
        },
        "stepZone": dict(zones.STEP_ZONE),
        "jitterExtent": zones.JITTER_EXTENT,
        "floor": {
            "rooms": [
                {
                    "id": rid,
                    "x0": r[0], "y0": r[1], "x1": r[2], "y1": r[3],
                    "color": _hex(r[4]),
                    "label": zones.ROOM_LABEL[rid],
                    "steps": zones.STEP_OF_ROOM[rid],
                }
                for rid, r in zones.FLOOR_ROOMS.items()
            ],
            "doors": [
                {"a": a, "b": b, "x": x, "y": y}
                for a, b, x, y in zones.FLOOR_DOORS
            ],
            "doorWidth": zones.DOOR_WIDTH,
            "conveyor": [{"x": x, "y": y} for x, y in zones.CONVEYOR],
        },
    }


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def serve(web_dir: Path, events: list[dict], port: int = 8000) -> ThreadingHTTPServer:
    if web_dir.is_dir():
        handler = partial(TwinHandler, directory=str(web_dir))
    else:
        # N1: no built app yet — serve the placeholder for everything
        # that isn't a data route.
        class PlaceholderHandler(TwinHandler):
            def do_GET(self):  # noqa: N802
                if self.path not in ("/events.jsonl", "/layout.json"):
                    self._send_bytes(_PLACEHOLDER_HTML.encode(), "text/html")
                    return
                super().do_GET()

        handler = partial(PlaceholderHandler, directory=str(web_dir))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)  # type: ignore[arg-type]
    httpd.events = events  # type: ignore[attr-defined]
    return httpd


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="m2-viewer", description=__doc__)
    parser.add_argument("--run-dir", default="run",
                        help="run dir containing events.jsonl")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true",
                        help="serve without opening a browser tab")
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir)
    events = read_events(run_dir)  # hard error if the plant never ran

    # web/dist next to the package root if present (editable install),
    # else ./web/dist relative to CWD.
    here = Path(__file__).resolve().parents[2]
    web_dir = here / "web" / "dist"
    if not web_dir.is_dir():
        web_dir = Path.cwd() / "web" / "dist"

    httpd = serve(web_dir, events, port=args.port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"[view] events={len(events)} serving at {url} (Ctrl-C to stop)")

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:  # headless box — the URL above is enough
            pass

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    main()