"""The Operator Surface entry point: serve the built app, proxies NOTHING."""

from milestone_7_app.serve import main as _serve_main


def main() -> None:
    raise SystemExit(_serve_main())