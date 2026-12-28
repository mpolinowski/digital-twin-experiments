"""serve.py behavior tests: static serving, the no-proxy rule, traversal.

The contract under test (O1, entity map): this server serves the built app
and NOTHING else. /v1/ must 404 with a legible JSON body — never proxied,
never HTML — and path traversal must be rejected, not clamped.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from milestone_7_app.serve import make_server


@pytest.fixture()
def surface(tmp_path):
    """A tiny built app + a live server on an ephemeral port."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Operator Surface</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log('shell');")

    server = make_server(tmp_path, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def get(base: str, path: str):
    """GET returning (status, headers, body-bytes); 4xx/5xx are results, not exceptions."""
    req = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, dict(res.headers), res.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def test_root_serves_index_html(surface):
    status, headers, body = get(surface, "/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"Operator Surface" in body


def test_asset_served_with_js_content_type(surface):
    status, headers, body = get(surface, "/assets/app.js")
    assert status == 200
    assert headers["Content-Type"].startswith("text/javascript")
    assert b"console.log" in body


def test_v1_is_never_proxied_and_never_html(surface):
    # The whole point of the no-proxy rule: an operator (or a bug) hitting
    # the API through the static server gets a legible JSON 404.
    status, headers, body = get(surface, "/v1/kpis")
    assert status == 404
    assert headers["Content-Type"].startswith("application/json")
    payload = json.loads(body)
    assert payload["error"] == "not_proxied"


def test_v1_root_also_404s(surface):
    status, _, body = get(surface, "/v1")
    assert status == 404
    assert json.loads(body)["error"] == "not_proxied"


def test_traversal_is_rejected_not_clamped(surface, tmp_path):
    # Encoded dots must not escape dist. Anything outside is 403/404 —
    # never a neighboring file.
    status, _, body = get(surface, "/%2e%2e%2f%2e%2e%2fetc%2fpasswd")
    assert status in (403, 404)
    assert b"root:" not in body


def test_unknown_path_falls_back_to_index_for_spa_deep_links(surface):
    status, headers, body = get(surface, "/orders/abc")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")


def test_missing_index_is_a_plain_404(tmp_path):
    # No index.html at all: the server still answers, honestly.
    server = make_server(tmp_path, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        status, _, _ = get(f"http://{host}:{port}", "/anything")
        assert status == 404
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_main_without_a_build_exits_2_with_a_hint(tmp_path, capsys):
    from milestone_7_app.serve import main

    code = main(["--dist", str(tmp_path)])
    assert code == 2
    assert "npm run build" in capsys.readouterr().err