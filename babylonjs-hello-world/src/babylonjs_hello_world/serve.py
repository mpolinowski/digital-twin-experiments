"""Stdlib HTTP server: the built web app + the canonical log (B1).

Two things the browser needs, nothing else:

- ``/events.jsonl`` — the canonical log, served no-cache so the live
  polling loop sees it grow line by line while Python emits.
- ``/layout.json``  — the layout contract (zones, totes, shift frame).
  Python owns the layout; the client never duplicates it.

Everything else is served from ``web/dist`` (the built app). The log is
the source of truth; this server adds no state of its own.
"""
from __future__ import annotations

import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import hello


class TwinHandler(SimpleHTTPRequestHandler):
    """Static dist + the two data routes. Poll noise stays out of the log."""

    def do_GET(self) -> None:  # noqa: N802 — stdlib naming
        if self.path == "/events.jsonl":
            self._send_file(self.server.events_path, "application/x-ndjson")  # type: ignore[attr-defined]
            return
        if self.path == "/layout.json":
            body = json.dumps(hello.layout_json(), sort_keys=True).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def _send_file(self, path: Path, content_type: str) -> None:
        try:
            body = path.read_bytes()
        except FileNotFoundError:
            self.send_error(404, "no log yet — run with --emit-only or wait")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # no-cache: the live loop re-fetches this every ~500 ms by design
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        # The live poller hits /events.jsonl twice a second; logging that
        # would bury everything else. Errors still print.
        if "/events.jsonl" in (self.path or ""):
            return
        super().log_message(fmt, *args)


def serve(dist: Path, events_path: Path, port: int = 8000) -> ThreadingHTTPServer:
    handler = partial(TwinHandler, directory=str(dist))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)  # type: ignore[arg-type]
    httpd.events_path = events_path  # type: ignore[attr-defined]
    return httpd