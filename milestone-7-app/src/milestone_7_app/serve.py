"""Static server for the built Operator Surface (web/dist).

Serves files. Proxies NOTHING. Per the entity map, the only thing that may
put /v1/ on the wire in production is the m6 gateway (O3) — this server's
/v1/ answers are an explicit 404 so the failure mode is legible instead of
mysterious (an SPA fallback would hand HTML to an API caller, which is
worse than a 404).

Usage:
    uv run milestone-7-app            # serves web/dist on 127.0.0.1:8080
    uv run milestone-7-app --port 9000 --dist /some/dist
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080

# src/milestone_7_app/serve.py -> src -> milestone-7-app
_REPO_APP = Path(__file__).resolve().parents[2]
DEFAULT_DIST = _REPO_APP / "web" / "dist"

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def _dist_handler(dist: Path) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to one dist directory."""

    class SurfaceHandler(BaseHTTPRequestHandler):
        server_version = "m7-surface/0.1"

        def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
            path = urllib.parse.urlparse(self.path).path

            # The edge is not here. Say so plainly, in JSON.
            if path.startswith("/v1/") or path == "/v1":
                self._send_json(404, {"error": "not_proxied",
                                      "detail": "this server proxies nothing; /v1/ lives at the twin or the m6 gateway"})
                return

            target = self._resolve(path)
            if target is None:
                # Unknown non-API path: SPA fallback to index.html, so a
                # deep link on a later gate still boots the shell.
                target = dist / "index.html"
                if not target.is_file():
                    self._send_text(404, "not found")
                    return

            self._send_file(target)

        def _resolve(self, path: str) -> Path | None:
            """Map a URL path to a file inside dist, or None. Traversal
            attempts resolve OUTSIDE dist and are rejected here — never
            silently clamped, never served."""
            rel = urllib.parse.unquote(path).lstrip("/")
            if rel == "":
                candidate = dist / "index.html"
            else:
                candidate = (dist / rel).resolve()
            if not candidate.is_relative_to(dist.resolve()):
                self._send_text(403, "forbidden")
                return None
            return candidate if candidate.is_file() else None

        def _send_file(self, target: Path) -> None:
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", _MIME.get(target.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_text(self, status: int, text: str) -> None:
            body = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:  # quiet: dev servers chatter enough
            pass

    return SurfaceHandler


def make_server(dist: Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Construct (not start) the server — tests bind port 0 and drive it."""
    handler = _dist_handler(dist.resolve())
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="milestone-7-app",
        description="Serve the built Operator Surface (static only, proxies nothing).",
    )
    p.add_argument("--dist", type=Path, default=DEFAULT_DIST,
                   help=f"directory to serve (default: {DEFAULT_DIST})")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = p.parse_args(argv)

    dist: Path = args.dist
    if not (dist / "index.html").is_file():
        print(f"error: no built app at {dist} — run 'npm run build' in web/ first",
              file=sys.stderr)
        return 2

    server = make_server(dist, args.host, args.port)
    host, port = server.server_address[:2]
    print(f"Operator Surface on http://{host}:{port} (serving {dist})")
    print("NOTE: /v1/ returns 404 here — this server proxies nothing by design.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0