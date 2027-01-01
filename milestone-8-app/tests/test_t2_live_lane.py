"""T2's lane gate: the edge's OWN read surface, /v1/live.

The live lane is the one route that TERMINATES at the edge — the hub
is injected (same discipline as the store/sessions: the gateway
module never imports it), the stream rides the edge's own threads,
and the twin never sees a byte. These tests pin:

  - the decision: GET-only (405 by name), authorized on the EXISTING
    read:devices grant (named decision — no new policy entry), denied
    to the subject whose allow list carries no device read, and NOT
    in ACTION_MAP (the drift gate's twin-route assertion must never
    grow the edge's own surface);
  - the EventSource seam: the browser cannot set headers, so the
    token rides ?token= — synthesized into the SAME Bearer shape
    decide() already understands, one auth authority, no second gate;
  - the stream: snapshot at subscribe, deltas after, SSE frames the
    web client's addEventListener binds to; and the stream's OWN
    death: it re-resolves its bearer on every wake and closes when
    the bearer is revoked or expired — a static bearer ("unknown" to
    the registry) keeps its stream;
  - the honesty: an unconfigured hub answers 503 BY NAME (never a
    silent empty stream), and the query token NEVER rides the access
    log (redaction at the one choke point every log line passes).
"""
from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from milestone_6_app.deploy.gateway import gateway

from milestone_8_app.live import LiveHub
from milestone_8_app.session import SessionRegistry

GATEWAY_POLICIES = (Path(gateway.__file__).resolve().parents[2] / "api"
                    / "policies.json")
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,"
              "analytics:tok-analytics,auditor:tok-auditor")


@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(GATEWAY_POLICIES)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def _decide(method, auth, path, policies, tokens, query=""):
    return gateway.decide(method, auth, path, policies, tokens,
                          query=query)


# ---------------------------------------------------------------------------
# the decision (pure — no sockets, the brain's own tests)
# ---------------------------------------------------------------------------
def test_the_live_lane_is_get_only(policies, tokens):
    out = _decide("POST", "Bearer tok-ops", gateway.LIVE_PATH,
                  policies, tokens)
    assert out["status"] == 405
    assert "GET-only" in out["payload"]["detail"]


def test_unauthenticated_callers_never_reach_the_lane(policies, tokens):
    out = _decide("GET", None, gateway.LIVE_PATH, policies, tokens)
    assert out["status"] == 401


def test_the_contractor_is_denied_the_lane_by_existing_policy(policies,
                                                             tokens):
    # Contractor's narrow allow list (raw log + liveness) carries no
    # device read — the lane rides the EXISTING read:devices grant, so
    # the policy file answers this without a single new entry.
    out = _decide("GET", "Bearer tok-con", gateway.LIVE_PATH,
                  policies, tokens)
    assert out["status"] == 403
    assert out["payload"]["action"] == gateway.LIVE_ACTION


def test_ops_gets_the_lane_on_the_existing_read_grant(policies, tokens):
    out = _decide("GET", "Bearer tok-ops", gateway.LIVE_PATH,
                  policies, tokens)
    assert out["status"] == 200
    assert out["log"]["action"] == "read:devices"
    # The log row carries the PATH only — the query (where the token
    # rides) never lands in a log, decide()'s discipline.
    assert out["log"]["path"] == gateway.LIVE_PATH


def test_the_live_lane_is_not_in_action_map():
    # Named decision: LIVE_PATH is the edge's OWN surface — same as
    # SIM_PATH. The drift gate (m6's test_r1) asserts ACTION_MAP ==
    # the twin's routes; the edge's own lanes must never grow into it.
    assert gateway.LIVE_PATH not in gateway.ACTION_MAP
    assert gateway.LIVE_ACTION == "read:devices"


# ---------------------------------------------------------------------------
# the sockets — the stream, the 503, the token
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def live_stack(policies, tokens):
    """A gateway with the hub injected, on an ephemeral port. The
    upstream is a dead address ON PURPOSE: the live lane terminates at
    the edge — if a byte ever rode toward the twin, the test would
    hang, and the hang would be the finding."""
    hub = LiveHub()
    server = gateway.serve(policies, tokens, upstream="http://127.0.0.1:1",
                           host="127.0.0.1", port=0, live=hub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, hub
    server.shutdown()
    server.server_close()


def _get_stream(port: int, path: str, timeout: float = 5.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", path)
    return conn, conn.getresponse()


def _read_frame(fp):
    """One SSE frame: the name line, the data line, the terminator."""
    name = fp.readline()
    data = fp.readline()
    assert name.startswith(b"event: ")
    assert fp.readline() == b"\n"
    return json.loads(data[len(b"data: "):].strip())


# ---------------------------------------------------------------------------
# the bearer's death — the stream never outlives the session
# ---------------------------------------------------------------------------
def _serve_with_sessions(policies, tokens, sessions):
    """A hub-backed gateway WITH a session layer — the stream's
    re-resolve needs a registry to re-resolve against."""
    hub = LiveHub()
    server = gateway.serve(policies, tokens, upstream="http://127.0.0.1:1",
                           host="127.0.0.1", port=0, live=hub,
                           sessions=sessions)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, hub


@pytest.fixture(scope="module")
def session_live_stack(policies, tokens):
    """The live lane with a registry whose roster is mia (operator on
    ops — the subject the read:devices grant answers for)."""
    roster = [{"username": "mia", "level": "operator", "subject": "ops"}]
    sessions = SessionRegistry(roster_provider=lambda: roster)
    server, hub = _serve_with_sessions(policies, tokens, sessions)
    yield server, hub, sessions
    server.shutdown()
    server.server_close()


def test_a_static_bearer_keeps_its_stream_with_sessions_present(
        session_live_stack):
    # A static token is not the registry's to judge — "unknown" KEEPS
    # the stream. The static lanes run exactly as they did before the
    # session layer existed; re-resolve must never close them.
    server, hub, _sessions = session_live_stack
    port = server.server_address[1]
    conn, resp = _get_stream(port, "/v1/live?token=tok-ops")
    try:
        assert resp.status == 200
        _read_frame(resp.fp)  # the snapshot
        hub.note_birth("SIM-CAM", "2026-12-31T12:00:00.000+00:00",
                       "m8-sim", ["snapshot"])
        event = _read_frame(resp.fp)  # the stream SURVIVED the wake
        assert event["device_id"] == "SIM-CAM"
    finally:
        conn.close()


def test_the_stream_dies_when_the_bearer_is_revoked(session_live_stack):
    server, hub, sessions = session_live_stack
    port = server.server_address[1]
    token = sessions.mint("mia", "ops", "operator")
    conn, resp = _get_stream(port, f"/v1/live?token={token}")
    try:
        assert resp.status == 200
        _read_frame(resp.fp)  # the snapshot — the session opened it

        # A live bearer keeps the stream alive across events:
        hub.note_birth("SIM-CAM", "2026-12-31T12:00:00.000+00:00",
                       "m8-sim", ["snapshot"])
        assert _read_frame(resp.fp)["device_id"] == "SIM-CAM"

        # WHEN the bearer is revoked and the next event wakes the lane:
        sessions.revoke(token)
        hub.note_birth("SIM-DOOR", "2026-12-31T12:00:01.000+00:00",
                       "m8-sim", ["snapshot"])

        # THEN the stream closes — EOF, not an event, not an error:
        # a logged-out principal's stream cannot outlive its session.
        assert resp.fp.readline() == b""
    finally:
        conn.close()


def test_the_stream_dies_when_the_bearer_expires(policies, tokens):
    # The same death, second name: a session whose lifespan ran out.
    roster = [{"username": "mia", "level": "operator", "subject": "ops"}]
    sessions = SessionRegistry(roster_provider=lambda: roster,
                               ttl_seconds=0.05)
    server, hub = _serve_with_sessions(policies, tokens, sessions)
    try:
        port = server.server_address[1]
        token = sessions.mint("mia", "ops", "operator")
        conn, resp = _get_stream(port, f"/v1/live?token={token}")
        try:
            assert resp.status == 200
            _read_frame(resp.fp)
            time.sleep(0.06)  # the lifespan runs out
            hub.note_birth("SIM-CAM", "2026-12-31T12:00:00.000+00:00",
                           "m8-sim", ["snapshot"])
            # the wake carries the re-resolve: "expired" closes it
            assert resp.fp.readline() == b""
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_an_expired_token_at_the_door_is_a_named_401(policies, tokens):
    # Expiry is named at OPEN too — never a silent fall-through:
    roster = [{"username": "mia", "level": "operator", "subject": "ops"}]
    sessions = SessionRegistry(roster_provider=lambda: roster,
                               ttl_seconds=0.05)
    server, _hub = _serve_with_sessions(policies, tokens, sessions)
    try:
        port = server.server_address[1]
        token = sessions.mint("mia", "ops", "operator")
        time.sleep(0.06)
        conn, resp = _get_stream(port, f"/v1/live?token={token}")
        try:
            assert resp.status == 401
            body = json.loads(resp.read())
            assert body["error"] == "unauthorized"
            assert "expired" in body["detail"]
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_event_source_token_synthesizes_a_bearer_and_streams(live_stack):
    server, hub = live_stack
    port = server.server_address[1]
    conn, resp = _get_stream(port, "/v1/live?token=tok-ops")
    try:
        assert resp.status == 200
        assert resp.getheader("Content-Type") == "text/event-stream"
        assert resp.getheader("Cache-Control") == "no-cache"

        # The first frame is the snapshot — the floor's starting point.
        name = resp.fp.readline()
        data = resp.fp.readline()
        assert name.startswith(b"event: snapshot")
        snapshot = json.loads(data[len(b"data: "):].strip())
        assert snapshot["devices"] == []
        assert snapshot["transport"]["state"] == "connecting"
        assert resp.fp.readline() == b"\n"  # the frame's terminator

        # The hub's deltas ride the SAME connection (the bridge's
        # role, driven here — the lane never polls).
        hub.note_birth("SIM-CAM", "2026-12-31T12:00:00.000+00:00",
                       "m8-sim", ["snapshot"])
        name = resp.fp.readline()
        data = resp.fp.readline()
        assert name.startswith(b"event: device_birth")
        event = json.loads(data[len(b"data: "):].strip())
        assert event["device_id"] == "SIM-CAM"
        assert event["emitter"] == "m8-sim"
    finally:
        conn.close()


def test_a_wrong_query_token_is_refused_like_any_other(live_stack):
    server, _hub = live_stack
    port = server.server_address[1]
    conn, resp = _get_stream(port, "/v1/live?token=not-a-token")
    try:
        # The synthesized Bearer goes through the ONE auth authority —
        # a wrong token is a 401, not a special case.
        assert resp.status == 401
        body = json.loads(resp.read())
        assert body["error"] == "unauthorized"
    finally:
        conn.close()


def test_an_unconfigured_hub_answers_503_by_name(policies, tokens):
    # No hub injected (the lane NOT CONFIGURED): the stream never
    # starts — a named 503, never a silent empty stream the floor
    # would read as "everything is fine".
    server = gateway.serve(policies, tokens, upstream="http://127.0.0.1:1",
                           host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        conn, resp = _get_stream(port, "/v1/live?token=tok-ops")
        try:
            assert resp.status == 503
            body = json.loads(resp.read())
            assert "not configured" in body["detail"]
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_the_query_token_never_rides_the_access_log(capsys):
    # EventSource cannot set headers — the credential rides ?token=.
    # The ONE place it is allowed; the choke point every log line
    # passes through redacts it. A credential in the access log is a
    # credential in every log shipper downstream.
    class _Stub:
        def address_string(self):
            return "127.0.0.1:54321"

    gateway._GatewayHandler.log_message(
        _Stub(),
        '"GET /v1/live?token=super-secret HTTP/1.1" 200 "-"')
    captured = capsys.readouterr()
    assert "super-secret" not in captured.err
    assert "token=REDACTED" in captured.err