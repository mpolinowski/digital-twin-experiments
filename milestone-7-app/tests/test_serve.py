"""serve.py behavior tests: static serving, the no-proxy rule, traversal.

The contract under test (O1, entity map): this server serves the built app
and NOTHING else. /v1/ must 404 with a legible JSON body — never proxied,
never HTML — and path traversal must be rejected, not clamped.

Wire-level rules (REPORT bugs 1-3): one request gets exactly ONE response;
malformed input gets an answer, not a dead connection; the /v1/ guard sees
the decoded path. urllib reads only the first response and hides the rest,
so these use a raw socket — the blindness that let a double response ship.
"""

from __future__ import annotations

import json
import socket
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


def raw_get(base: str, target: str) -> bytes:
    """One raw request, read to EOF — the whole stream, not just the first
    response. What a browser's parser sees; what urllib's convenience
    hides."""
    host, port = base.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as s:
        s.sendall(f"GET {target} HTTP/1.0\r\nHost: {base}\r\n\r\n".encode())
        chunks = []
        while True:
            b = s.recv(4096)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks)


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
    # Encoded dots must not escape dist. Anything outside is 403 —
    # deterministically, never a neighboring file, never clamped.
    status, _, body = get(surface, "/%2e%2e%2f%2e%2e%2fetc%2fpasswd")
    assert status == 403
    assert b"root:" not in body


def test_traversal_writes_exactly_one_response(surface):
    # REPORT bug 1: _resolve used to send its own 403 and return None, so
    # do_GET read "rejected" as "not found" and wrote a SECOND response
    # (200 + index.html) onto the same connection. urllib reads only the
    # first response and never saw it; the socket does.
    data = raw_get(surface, "/%2e%2e%2f%2e%2e%2fetc%2fpasswd")
    assert data.count(b"HTTP/1.") == 1
    assert data.startswith(b"HTTP/1.0 403")


def test_raw_unencoded_traversal_also_single_response(surface):
    data = raw_get(surface, "/../../etc/passwd")
    assert data.count(b"HTTP/1.") == 1
    assert data.startswith(b"HTTP/1.0 403")


def test_in_dist_dotdot_resolves_inside_and_serves(surface):
    # Containment is not a ban on everything dot-shaped: /assets/../index.html
    # resolves INSIDE dist and must serve the file, not 403.
    data = raw_get(surface, "/assets/../index.html")
    assert data.startswith(b"HTTP/1.0 200")
    assert b"Operator Surface" in data


def test_nul_byte_gets_an_answer_not_a_dead_connection(surface):
    # REPORT bug 2: pathlib raises ValueError on embedded NULs; the
    # exception used to escape do_GET and reset the connection with zero
    # bytes written. Malformed input gets a status line, always.
    data = raw_get(surface, "/a%00b")
    assert data.count(b"HTTP/1.") == 1
    assert data.startswith(b"HTTP/1.0 400")


def test_encoded_v1_gets_the_json_404_not_spa_html(surface):
    # REPORT bug 3: the no-proxy guard checks the DECODED path — an
    # encoded /v1/ is still /v1/ and must not fall through to the SPA
    # fallback ("hand HTML to an API caller ... worse than a 404").
    status, headers, body = get(surface, "/%76%31/kpis")
    assert status == 404
    assert headers["Content-Type"].startswith("application/json")
    assert json.loads(body)["error"] == "not_proxied"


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