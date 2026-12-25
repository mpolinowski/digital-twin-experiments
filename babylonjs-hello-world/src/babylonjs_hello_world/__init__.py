"""babylonjs-hello-world — the web loop for the food-factory digital twin.

Proves Python data -> browser render (Babylon.js) -> interactive timeline
-> deterministic replay, the same de-risking role rerun-hello-world played
for the Rerun viewer. One command, like every other leg:

    uv run babylonjs-hello-world              # emit the shift (paced, ~30 s)
                                              # + serve web/dist + open browser
    uv run babylonjs-hello-world --emit-only  # just write run/events.jsonl
    uv run babylonjs-hello-world --no-browser # serve, don't open a tab

The Python side stays stdlib; the web app (web/) is the only new runtime.
See MISSION.md for the B0-B4 plan and the verification log.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import hello
from .serve import serve


def _project_root() -> Path:
    # src layout: <root>/src/babylonjs_hello_world/__init__.py (editable
    # install keeps __file__ in the tree; fall back to CWD if not).
    here = Path(__file__).resolve().parents[2]
    if (here / "web" / "dist").is_dir():
        return here
    return Path.cwd()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="babylonjs-hello-world",
        description="Emit the toy shift as a canonical event log and serve "
                    "the Babylon.js replay of it.")
    parser.add_argument("--emit-only", action="store_true",
                        help="write the log and exit (no server, no browser)")
    parser.add_argument("--no-browser", action="store_true",
                        help="serve without opening a browser tab")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--run-dir", default="run",
                        help="where events.jsonl lands (default: run)")
    parser.add_argument("--no-pace", action="store_true",
                        help="write the whole log at once instead of pacing "
                             "it across ~30 s (skips the live-motion demo)")
    args = parser.parse_args(argv)

    root = _project_root()
    dist = root / "web" / "dist"
    events_path = Path(args.run_dir) / "events.jsonl"

    if not args.emit_only and not dist.is_dir():
        sys.exit(f"web/dist missing — run `npm run build` in {root / 'web'} first.")

    paced = not args.no_pace and not args.emit_only
    count = hello.write_log(events_path, paced=paced)
    print(f"wrote {count} events -> {events_path}")

    if args.emit_only:
        return

    httpd = serve(dist, events_path, port=args.port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"serving {dist} at {url} (Ctrl-C to stop)")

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