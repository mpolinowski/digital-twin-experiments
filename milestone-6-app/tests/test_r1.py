"""R1 — hardened orchestration + the gateway edge (5.1 + 5.2).

The gate itself is compose-up + the auth transcript (docker proves the
live wiring; that transcript lives in the verification log). What the
suite proves is the edge's BRAIN and the port's contract:

1. **Denials are policy tests, not handler tests** (m4's C4 discipline,
   kept): decide()/authorize() — pure data checks — against the
   committed policies.json. No handler is involved, because the gateway's
   whole point is that the twin contains zero authorization logic.
2. **The route-action map cannot drift**: the gateway's ACTION_MAP
   mirrors the twin's ROUTES — a test pins the two to the same decisions,
   so a route added without a policy action fails loudly here first.
3. **Standalone by discipline**: gateway and consumer import stdlib only
   (AST whitelist — m4's C5 pattern). The gateway cannot reach into the
   app's internals; it could be swapped for any Ditto-shaped edge.
4. **One real loopback end-to-end**: real twin + real gateway + the real
   committed log on ephemeral loopback ports. No mocks, no external
   network — the fixture tears the sockets down with the test.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from milestone_6_app.api import server

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
GATEWAY_PATH = (APP_DIR / "src" / "milestone_6_app" / "deploy" / "gateway"
                / "gateway.py")
POLICIES_PATH = (APP_DIR / "src" / "milestone_6_app" / "api"
                 / "policies.json")

# The gateway is a deploy artifact, not a package module — loaded by
# path, exactly as the image runs it (python /opt/gateway/gateway.py).
_spec = importlib.util.spec_from_file_location("m6_gateway", GATEWAY_PATH)
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

# The full action vocabulary — every action the edge can name.
ACTIONS = [
    "read:health", "read:hierarchy", "read:entity", "read:lineage",
    "read:state", "read:events", "read:kpis", "read:alarms",
    "read:findings", "read:audit", "read:telemetry",
    # O7 scope change (Mike-approved): the device lane. read:devices is
    # covered by the ops/analytics/auditor "read" prefix (the contractor's
    # narrow grant does not reach it — same spirit as the derived-state
    # reads); the two write actions are the gateway's O7 lanes, ops-only.
    "read:devices", "write:devices", "write:users",
]

# Dev tokens — the same shape .env.example ships (config, not code).
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")


@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(POLICIES_PATH)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


@pytest.fixture(scope="module")
def twin():
    return server.TwinAPI(M1_LOG)


def _get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


# ---------------------------------------------------------------------------
# the policy file itself — data the edge trusts, validated loudly
# ---------------------------------------------------------------------------
def test_shipped_policies_file_is_valid(policies):
    assert policies["default"] == "deny"
    assert set(policies["subjects"]) == {"ops", "contractor", "analytics",
                                         "auditor"}


def test_load_policies_refuses_a_broken_file(tmp_path):
    bad = tmp_path / "policies.json"
    bad.write_text('{"default": "allow", "subjects": {}}')
    with pytest.raises(gateway.GatewayError, match="default must be 'deny'"):
        gateway.load_policies(bad)
    bad.write_text("not json at all")
    with pytest.raises(gateway.GatewayError, match="cannot read policies"):
        gateway.load_policies(bad)


# ---------------------------------------------------------------------------
# authn — tokens are edge configuration, parsed strictly
# ---------------------------------------------------------------------------
def test_parse_tokens_maps_token_to_subject(tokens):
    assert tokens["tok-ops"] == "ops"
    assert tokens["tok-con"] == "contractor"


@pytest.mark.parametrize("spec,match", [
    ("ops", "want subject:token"),
    ("ops:,x:y", "empty subject/token"),
    ("ops:t,other:t", "duplicate token"),
    ("", "refuses to serve"),
])
def test_parse_tokens_refuses_bad_specs_loudly(spec, match):
    with pytest.raises(gateway.GatewayError, match=match):
        gateway.parse_tokens(spec)


# ---------------------------------------------------------------------------
# the route-action map — the twin's routes, mirrored, drift-proofed
# ---------------------------------------------------------------------------
def test_gateway_action_map_mirrors_twin_routes():
    # GIVEN both surfaces' route knowledge:
    twin_routes = {path: action for path, (action, _) in server.ROUTES.items()}
    # THEN the gateway grants exactly the same actions for exactly the
    # same paths — a new twin route without a policy action fails here,
    # not as an unguarded production endpoint.
    assert set(gateway.ACTION_MAP) == set(twin_routes)
    for path, action in twin_routes.items():
        assert gateway.ACTION_MAP[path] == action


def test_route_action_prefix_and_unknown_paths():
    assert gateway.route_action("/v1/entities/CAN-003") == "read:entity"
    assert gateway.route_action("/v1/entities") == "read:entity"
    # Unknown path = no grantable action -> decide() falls through to
    # default-deny. The gateway never guesses what a path means.
    assert gateway.route_action("/v1/ghost") is None
    assert gateway.route_action("/") is None


# ---------------------------------------------------------------------------
# the policy matrix — the edge's decisions, as data (m4's C4 test, ported)
# ---------------------------------------------------------------------------
def test_policy_matrix_every_subject_every_action(policies):
    # ops: full read surface + the three narrow writes.
    for action in ACTIONS:
        allowed, why = gateway.authorize(policies, "ops", action)
        assert allowed, why

    # contractor: raw log + liveness only — everything else falls through
    # to default-deny (the O7 writes included: the narrow allow never
    # widens).
    contractor_allowed = {"read:events", "read:health", "read:telemetry"}
    for action in ACTIONS:
        allowed, _ = gateway.authorize(policies, "contractor", action)
        assert allowed == (action in contractor_allowed), action

    # analytics: deny wins over its broad allow — the verdict lanes AND
    # the O7 device/user writes are denied (the writes would fall through
    # to default-deny anyway; the explicit deny states the intent).
    for action in ACTIONS:
        allowed, _ = gateway.authorize(policies, "analytics", action)
        assert allowed == (action not in ("read:findings", "read:audit",
                                          "write:devices", "write:users")), \
            action

    # auditor: deny wins over its broad allow — same two O7 writes.
    for action in ACTIONS:
        allowed, _ = gateway.authorize(policies, "auditor", action)
        assert allowed == (action not in ("read:kpis",
                                          "write:devices", "write:users")), \
            action


def test_unknown_subject_is_default_deny(policies):
    for action in ACTIONS:
        allowed, why = gateway.authorize(policies, "intruder", action)
        assert not allowed
        assert "default" in why


# ---------------------------------------------------------------------------
# decide() — the whole edge in one pure function
# ---------------------------------------------------------------------------
def test_decide_matrix(policies, tokens):
    # valid token, known route -> allow, with the subject vouched for.
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/health", policies, tokens)
    assert d["status"] == 200 and d["log"]["decision"] == "allow"
    assert d["log"]["subject"] == "ops" and d["log"]["action"] == "read:health"

    # no token / unknown token -> 401 at the edge, before any routing.
    for header in (None, "Bearer garbage", "garbage", "Basic tok-ops"):
        d = gateway.decide("GET", header, "/v1/health", policies, tokens)
        assert d["status"] == 401 and d["log"]["decision"] == "unauthorized"
        assert d["log"]["subject"] is None

    # authn BEFORE method discipline: a stranger's POST is 401, never a
    # method hint (m4's edge order, kept).
    d = gateway.decide("POST", None, "/v1/health", policies, tokens)
    assert d["status"] == 401

    # authenticated write -> 405 at the edge; the twin is never asked.
    d = gateway.decide("POST", "Bearer tok-ops", "/v1/health", policies, tokens)
    assert d["status"] == 405 and d["log"]["decision"] == "method_not_allowed"

    # policy denials cite the policy row.
    d = gateway.decide("GET", "Bearer tok-con", "/v1/kpis", policies, tokens)
    assert d["status"] == 403 and d["log"]["decision"] == "forbidden"
    assert "policies.json" in d["payload"]["detail"]
    d = gateway.decide("GET", "Bearer tok-analytics", "/v1/findings",
                       policies, tokens)
    assert d["status"] == 403   # deny wins
    d = gateway.decide("GET", "Bearer tok-auditor", "/v1/kpis",
                       policies, tokens)
    assert d["status"] == 403   # deny wins

    # unknown path with a valid token -> no action -> default-deny, and
    # the detail says so (no route-existence oracle).
    d = gateway.decide("GET", "Bearer tok-ops", "/v1/ghost", policies, tokens)
    assert d["status"] == 403
    assert "no policy action" in d["payload"]["detail"]

    # every decision carries the audit row fields — denials are never
    # quieter than the response the client sees.
    for verdict in ("allow", "unauthorized", "forbidden", "method_not_allowed"):
        cases = {
            "allow": ("GET", "Bearer tok-ops", "/v1/health"),
            "unauthorized": ("GET", None, "/v1/health"),
            "forbidden": ("GET", "Bearer tok-con", "/v1/kpis"),
            "method_not_allowed": ("POST", "Bearer tok-ops", "/v1/health"),
        }
        m, h, p = cases[verdict]
        d = gateway.decide(m, h, p, policies, tokens)
        assert d["log"]["decision"] == verdict
        row = d["log"]
        assert set(row) == {"at", "method", "path", "subject", "action",
                            "decision", "status", "why"}
        if verdict != "allow":
            assert row["why"]


# ---------------------------------------------------------------------------
# O4 — alarm ack/resolve: decided at the edge, pure
# ---------------------------------------------------------------------------
def test_narrow_write_decision_matrix_is_pure(policies, tokens):
    # The order is the contract: authn BEFORE method BEFORE authz BEFORE
    # body. A stranger never learns the endpoint exists; a denied subject
    # never probes the schema; nobody earns a 201 the policies didn't.
    # GIVEN a well-formed decision body:
    body = json.dumps({"action": "ack",
                       "target": {"kind": "violation", "id": "stuck:WC-CUT#1"}})

    # WHEN a stranger posts:
    stranger = gateway.decide("POST", "Bearer no-such-token",
                              "/v1/alarms/decisions", policies, tokens, body)
    # THEN 401 — authn first, even on the write path:
    assert stranger["status"] == 401
    assert stranger["log"]["subject"] is None

    # WHEN ops posts well-formed:
    granted = gateway.decide("POST", "Bearer tok-ops",
                             "/v1/alarms/decisions", policies, tokens, body)
    # THEN 201 carrying the record itself — actor stamped server-side,
    # clock stamped by the edge, origin honest ("ui": every row in this
    # lane is a human decision; the twin never writes):
    assert granted["status"] == 201
    record = granted["payload"]
    assert record["actor"] == "ops"
    assert record["action"] == "ack"
    assert record["target"] == {"kind": "violation", "id": "stuck:WC-CUT#1"}
    assert record["origin"] == "ui"
    assert record["at"], "the edge stamps the clock, not the client"
    assert granted["log"]["decision"] == "allow"

    # WHEN a non-ops subject posts:
    denied = gateway.decide("POST", "Bearer tok-con",
                            "/v1/alarms/decisions", policies, tokens, body)
    # THEN 403 citing the policy row — default-deny for write:alarms:
    assert denied["status"] == 403
    assert "write:alarms" in denied["payload"]["detail"]

    # WHEN the wrong verb targets the same path:
    wrong_verb = gateway.decide("DELETE", "Bearer tok-ops",
                                "/v1/alarms/decisions", policies, tokens, body)
    assert wrong_verb["status"] == 405

    # WHEN the body is garbage — each case 400 naming the problem:
    for bad, why in [
            (None, "needs a JSON body"),
            ("not json", "not valid JSON"),
            ('[1,2]', "must be a JSON object"),
            (json.dumps({"action": "mute", "target": {"kind": "violation",
                                                       "id": "x"}}),
             "must be one of"),
            (json.dumps({"action": "ack"}), "'target' must be an object"),
            (json.dumps({"action": "ack", "target": {"kind": "snooze",
                                                      "id": "x"}}),
             "'target.kind' must be"),
            (json.dumps({"action": "ack", "target": {"kind": "violation",
                                                      "id": "  "}}),
             "non-empty string"),
    ]:
        got = gateway.decide("POST", "Bearer tok-ops",
                             "/v1/alarms/decisions", policies, tokens, bad)
        assert got["status"] == 400, bad
        assert why in got["payload"]["detail"]


def test_the_stack_write_paths_terminate_at_the_edge(policies, tokens):
    # O4 widened the surface by one path; O7 widened it by three more. The
    # write map holds exactly those four, deliberately NOT in ACTION_MAP
    # (the edge's own surface — never forwarded to the twin), and every
    # OTHER path still refuses writes before they can reach the
    # read-only twin.
    assert gateway.WRITE_PATHS == {
        "/v1/alarms/decisions": "write:alarms",
        "/v1/devices/placements": "write:devices",
        "/v1/users": "write:users",
        "/v1/names": "write:names",
    }
    for path in gateway.WRITE_PATHS:
        assert path not in gateway.ACTION_MAP
    ok = "Bearer tok-ops"
    for method, path in [("PUT", "/v1/entities"), ("POST", "/v1/findings"),
                         ("DELETE", "/v1/health"), ("PATCH", "/v1/audit")]:
        d = gateway.decide(method, ok, path, policies, tokens)
        assert d["status"] == 405, (method, path)
    # A read of a write-only path is not a route the twin serves either:
    # no action, no grant, fail-closed — same as any unknown path.
    d = gateway.decide("GET", ok, "/v1/devices/placements", policies, tokens)
    assert d["status"] == 403
    assert "no policy action" in d["payload"]["detail"]


# ---------------------------------------------------------------------------
# O7 — the device/user lanes: writes at the edge, versions in the fold
# ---------------------------------------------------------------------------
# The order is the same contract as O4 — authn BEFORE method BEFORE
# authz BEFORE body shape — with ONE addition the O4 lane never needed:
# the optimistic-concurrency check. A body the shape-validator accepts
# still dies 503 (no lane to verify against) or 409 (stale base) before
# it earns a 201. The edge validates SHAPE and records what a human
# decided; it knows NO device ids and NO roster — a write the fold
# cannot apply (a move against an unknown device) is named THERE, in
# the doc's notes. The ONE exception is 'subject': every user binds to
# a policies.json subject, and that IS the edge's own fact.

DEVICE_PLACE_BODY = json.dumps({
    "action": "place", "device_id": "wc-01",
    "point": {"x": 3.0, "y": 0.5}, "base_version": 0})
USER_ADD_BODY = json.dumps({
    "action": "add", "username": "mia", "level": "operator",
    "subject": "ops", "base_version": 1})
FRESH_VERSIONS = {"devices": {}, "users": 1, "names": 1}


def test_device_write_decision_matrix_is_pure(policies, tokens):
    # WHEN a stranger posts to the placement lane:
    stranger = gateway.decide("POST", "Bearer no-such-token",
                              "/v1/devices/placements", policies, tokens,
                              DEVICE_PLACE_BODY)
    # THEN 401 — authn first, on every write path:
    assert stranger["status"] == 401
    assert stranger["log"]["subject"] is None

    # WHEN a non-ops subject posts (all three are denied — contractor by
    # its narrow allow, analytics/auditor by explicit deny):
    for token, subject in [("tok-con", "contractor"),
                           ("tok-analytics", "analytics"),
                           ("tok-auditor", "auditor")]:
        d = gateway.decide("POST", f"Bearer {token}",
                           "/v1/devices/placements", policies, tokens,
                           DEVICE_PLACE_BODY)
        assert d["status"] == 403, subject
        assert "write:devices" in d["payload"]["detail"]

    # WHEN the wrong verb targets the path:
    wrong_verb = gateway.decide("DELETE", "Bearer tok-ops",
                                "/v1/devices/placements", policies, tokens,
                                DEVICE_PLACE_BODY)
    # THEN 405 naming THIS endpoint — never a guess at another write:
    assert wrong_verb["status"] == 405
    assert "device placement endpoint is POST-only" \
        in wrong_verb["payload"]["detail"]

    # WHEN the body is garbage — each case 400 naming the problem:
    for bad, why in [
            (None, "needs a JSON body"),
            ("not json", "not valid JSON"),
            ('[1,2]', "must be a JSON object"),
            (json.dumps({"action": "launch", "device_id": "x",
                         "point": {"x": 0, "y": 0}, "base_version": 0}),
             "'action' must be one of"),
            (json.dumps({"action": "place", "device_id": "  ",
                         "point": {"x": 0, "y": 0}, "base_version": 0}),
             "'device_id' must be a non-empty string"),
            (json.dumps({"action": "place", "device_id": "x",
                         "point": {"x": 0, "y": 0}}),
             "'base_version' must be a non-negative integer"),
            (json.dumps({"action": "place", "device_id": "x",
                         "point": {"x": 0, "y": 0},
                         "base_version": True}),
             "'base_version' must be a non-negative integer"),
            (json.dumps({"action": "place", "device_id": "x",
                         "base_version": 0}),
             "'point' must be an object"),
            # json.loads parses NaN/Infinity literals — neither is a
            # coordinate (the isinstance(True, int) footgun, too):
            ('{"action": "place", "device_id": "x", "point": {"x": NaN, '
             '"y": 0}, "base_version": 0}',
             "'point.x' must be a finite number"),
            ('{"action": "place", "device_id": "x", "point": {"x": 1, '
             '"y": Infinity}, "base_version": 0}',
             "'point.y' must be a finite number"),
            (json.dumps({"action": "place", "device_id": "x",
                         "point": {"x": 0, "y": 0}, "base_version": 0,
                         "profile_id": 7}),
             "'profile_id' must be a non-empty string"),
            (json.dumps({"action": "place", "device_id": "x",
                         "point": {"x": 0, "y": 0}, "base_version": 0,
                         "config": [1, 2]}),
             "'config' must be an object"),
            # Mike's ruling (2026-12-29): place starts a NEW item —
            # the base is always 0; anything else is a re-place, and a
            # re-place of a removed device is a NEW place, not an edit:
            (json.dumps({"action": "place", "device_id": "x",
                         "point": {"x": 0, "y": 0}, "base_version": 3}),
             "'base_version' must be 0 for a place"),
            # move/config/remove NAME the floor item by its UUID —
            # a write without one (or with a non-UUID one) keys nothing:
            (json.dumps({"action": "move", "device_id": "x",
                         "point": {"x": 1, "y": 1}, "base_version": 1}),
             "names the floor item by 'placement_id'"),
            (json.dumps({"action": "config", "device_id": "x",
                         "placement_id": "not-a-uuid",
                         "config": {"alarm": {}}, "base_version": 1}),
             "names the floor item by 'placement_id'"),
            (json.dumps({"action": "remove", "device_id": "x",
                         "base_version": 1}),
             "names the floor item by 'placement_id'"),
            (json.dumps({"action": "config", "device_id": "x",
                         "placement_id": str(uuid.uuid4()),
                         "base_version": 0}),
             "a config write needs 'config' to be an object"),
    ]:
        got = gateway.decide("POST", "Bearer tok-ops",
                             "/v1/devices/placements", policies, tokens, bad,
                             versions=FRESH_VERSIONS)
        assert got["status"] == 400, bad
        assert why in got["payload"]["detail"]

    # WHEN there is no lane to verify against (versions=None — absent or
    # unreadable):
    no_lane = gateway.decide("POST", "Bearer tok-ops",
                             "/v1/devices/placements", policies, tokens,
                             DEVICE_PLACE_BODY, versions=None)
    # THEN 503 — the edge refuses a write it cannot verify, never
    # verifies blind:
    assert no_lane["status"] == 503
    assert "audit sidecar" in no_lane["payload"]["detail"]

    # WHEN the base is stale — place can NEVER be stale (it starts a
    # NEW item, always at 0), so the stale vector is move: the doc
    # moved on since the client read it:
    stale_pid = str(uuid.uuid4())
    stale = gateway.decide("POST", "Bearer tok-ops",
                           "/v1/devices/placements", policies, tokens,
                           json.dumps({"action": "move", "device_id": "wc-01",
                                       "placement_id": stale_pid,
                                       "point": {"x": 4.0, "y": 0.5},
                                       "base_version": 1}),
                           versions={"devices": {stale_pid: 3}, "users": 1})
    # THEN 409 naming the CURRENT version of the ITEM — the client
    # re-reads and retries; the edge records no stale write:
    assert stale["status"] == 409
    assert stale["log"]["decision"] == "conflict"
    assert "stale base_version" in stale["payload"]["detail"]
    assert f"item {stale_pid!r} is at version 3" \
        in stale["payload"]["detail"]

    # WHEN ops posts a well-formed place against a fresh lane:
    granted = gateway.decide("POST", "Bearer tok-ops",
                             "/v1/devices/placements", policies, tokens,
                             DEVICE_PLACE_BODY, versions=FRESH_VERSIONS)
    # THEN 201 carrying the record itself — actor and clock stamped by
    # the edge, base_version kept as provenance, version = base + 1:
    assert granted["status"] == 201
    record = granted["payload"]
    assert record["actor"] == "ops"
    assert record["action"] == "place"
    assert record["device_id"] == "wc-01"
    assert record["point"] == {"x": 3.0, "y": 0.5}
    assert record["base_version"] == 0
    assert record["version"] == 1
    assert record["origin"] == "ui"
    assert record["at"], "the edge stamps the clock, not the client"
    # AND the item's UUID is MINTED by the edge (Mike's ruling): a
    # client-sent placement_id on place is ignored, server authority:
    invented = str(uuid.uuid4())
    minted = gateway.decide("POST", "Bearer tok-ops",
                            "/v1/devices/placements", policies, tokens,
                            json.dumps({"action": "place", "device_id": "wc-01",
                                        "point": {"x": 3.0, "y": 0.5},
                                        "base_version": 0,
                                        "placement_id": invented}),
                            versions=FRESH_VERSIONS)
    assert minted["status"] == 201
    assert minted["payload"]["placement_id"] != invented
    assert gateway._is_uuid(minted["payload"]["placement_id"])
    assert granted["log"]["decision"] == "allow"
    assert granted["log"]["action"] == "write:devices"

    # AND the counter is per-ITEM: two places of the SAME device never
    # collide, and a third item's high counter does not touch either
    # (each new item starts at 0 — the seeds place nobody):
    other = json.dumps({"action": "place", "device_id": "pin-02",
                        "point": {"x": 0.25, "y": -1.25},
                        "base_version": 0})
    d = gateway.decide("POST", "Bearer tok-ops",
                       "/v1/devices/placements", policies, tokens, other,
                       versions={"devices": {"wc-01": 9}, "users": 1})
    assert d["status"] == 201 and d["payload"]["version"] == 1


def test_user_write_decision_matrix_is_pure(policies, tokens):
    # WHEN a stranger posts to the users lane:
    assert gateway.decide("POST", "Bearer no-such-token", "/v1/users",
                          policies, tokens, USER_ADD_BODY)["status"] == 401

    # WHEN a non-ops subject posts:
    for token, subject in [("tok-con", "contractor"),
                           ("tok-analytics", "analytics"),
                           ("tok-auditor", "auditor")]:
        d = gateway.decide("POST", f"Bearer {token}", "/v1/users",
                           policies, tokens, USER_ADD_BODY)
        assert d["status"] == 403, subject
        assert "write:users" in d["payload"]["detail"]

    # WHEN the wrong verb targets the path:
    wrong_verb = gateway.decide("DELETE", "Bearer tok-ops", "/v1/users",
                                policies, tokens, USER_ADD_BODY)
    assert wrong_verb["status"] == 405
    assert "users endpoint is POST-only" in wrong_verb["payload"]["detail"]

    # WHEN the body is garbage — each case 400 naming the problem:
    for bad, why in [
            (None, "needs a JSON body"),
            ("not json", "not valid JSON"),
            ('{"action": "delete", "username": "x", "base_version": 1}',
             "'action' must be one of"),
            (json.dumps({"action": "add", "username": "",
                         "level": "operator", "subject": "ops",
                         "base_version": 1}),
             "'username' must be a non-empty string"),
            (json.dumps({"action": "add", "username": "x", "subject": "ops",
                         "base_version": 1}),
             "an 'add' needs 'level'"),
            (json.dumps({"action": "add", "username": "x", "level": "  ",
                         "subject": "ops", "base_version": 1}),
             "an 'add' needs 'level'"),
            # The ONE shape check that is the edge's own fact: every
            # user binds to a policies.json subject. A ghost binding
            # would grant nothing forever — named, with the known
            # subjects, never guessed at.
            (json.dumps({"action": "add", "username": "x",
                         "level": "operator", "subject": "ghost",
                         "base_version": 1}),
             "'subject' must be a policies.json subject"),
            (json.dumps({"action": "rename", "username": "x",
                         "base_version": 1}),
             "'new_username' must be a non-empty string"),
    ]:
        got = gateway.decide("POST", "Bearer tok-ops", "/v1/users",
                             policies, tokens, bad, versions=FRESH_VERSIONS)
        assert got["status"] == 400, bad
        assert why in got["payload"]["detail"]

    # WHEN there is no lane, or the roster moved on:
    assert gateway.decide("POST", "Bearer tok-ops", "/v1/users",
                          policies, tokens, USER_ADD_BODY,
                          versions=None)["status"] == 503
    stale = gateway.decide("POST", "Bearer tok-ops", "/v1/users",
                           policies, tokens, USER_ADD_BODY,
                           versions={"devices": {}, "users": 4})
    assert stale["status"] == 409
    assert "user 'mia' is at version 4" in stale["payload"]["detail"]

    # WHEN ops adds a well-formed user against the seed's version:
    granted = gateway.decide("POST", "Bearer tok-ops", "/v1/users",
                             policies, tokens, USER_ADD_BODY,
                             versions=FRESH_VERSIONS)
    # THEN 201 — the roster counter is DOC-level (the seed IS version
    # 1), and the record carries the level and the subject binding as
    # given (the ladder's vocabulary is the twin's data, not the edge's):
    assert granted["status"] == 201
    record = granted["payload"]
    assert record["username"] == "mia"
    assert record["level"] == "operator"
    assert record["subject"] == "ops"
    assert record["base_version"] == 1 and record["version"] == 2
    assert record["origin"] == "ui"


NAME_SET_BODY = json.dumps({
    "action": "set", "target": {"kind": "room", "id": "kitchen"},
    "name": "Kitchen A", "base_version": 1})


def test_name_write_decision_matrix_is_pure(policies, tokens):
    # WHEN a stranger posts to the names lane:
    assert gateway.decide("POST", "Bearer no-such-token", "/v1/names",
                          policies, tokens, NAME_SET_BODY)["status"] == 401

    # WHEN a non-ops subject posts:
    for token, subject in [("tok-con", "contractor"),
                           ("tok-analytics", "analytics"),
                           ("tok-auditor", "auditor")]:
        d = gateway.decide("POST", f"Bearer {token}", "/v1/names",
                           policies, tokens, NAME_SET_BODY)
        assert d["status"] == 403, subject
        assert "write:names" in d["payload"]["detail"]

    # WHEN the wrong verb targets the path:
    wrong_verb = gateway.decide("DELETE", "Bearer tok-ops", "/v1/names",
                                policies, tokens, NAME_SET_BODY)
    assert wrong_verb["status"] == 405
    assert "display-names endpoint is POST-only" \
        in wrong_verb["payload"]["detail"]

    # WHEN the body is garbage — each case 400 naming the problem:
    pid = str(uuid.uuid4())
    for bad, why in [
            (None, "needs a JSON body"),
            ("not json", "not valid JSON"),
            ('[1,2]', "must be a JSON object"),
            (json.dumps({"action": "rename", "target": {"kind": "room",
                                                        "id": "kitchen"},
                         "base_version": 1}),
             "'action' must be one of"),
            # The target names WHAT gets named — no target, no name:
            (json.dumps({"action": "set", "name": "x",
                         "base_version": 1}),
             "'target' must be an object"),
            (json.dumps({"action": "set",
                         "target": {"kind": "machine", "id": "m1"},
                         "name": "x", "base_version": 1}),
             "'target.kind' must be one of"),
            (json.dumps({"action": "set", "target": {"kind": "room"},
                         "name": "x", "base_version": 1}),
             "'target.id' must be a non-empty string"),
            (json.dumps({"action": "set",
                         "target": {"kind": "room", "id": "  "},
                         "name": "x", "base_version": 1}),
             "'target.id' must be a non-empty string"),
            # A device is named by its PLACEMENT UUID (Mike's ruling) —
            # a device_id or a hand-rolled string keys nothing:
            (json.dumps({"action": "set",
                         "target": {"kind": "device", "id": "wc-01"},
                         "name": "x", "base_version": 1}),
             "placement UUID"),
            (json.dumps({"action": "set",
                         "target": {"kind": "device", "id": "not-a-uuid"},
                         "name": "x", "base_version": 1}),
             "placement UUID"),
            # A 'set' without a usable name is no override at all:
            (json.dumps({"action": "set", "target": {"kind": "room",
                                                     "id": "kitchen"},
                         "base_version": 1}),
             "a 'set' needs 'name'"),
            (json.dumps({"action": "set", "target": {"kind": "room",
                                                     "id": "kitchen"},
                         "name": "   ", "base_version": 1}),
             "a 'set' needs 'name'"),
            # The base is always required — the doc moves, the write
            # must say which version of it it read:
            (json.dumps({"action": "set", "target": {"kind": "room",
                                                     "id": "kitchen"},
                         "name": "x"}),
             "'base_version' must be a non-negative integer"),
            (json.dumps({"action": "set", "target": {"kind": "room",
                                                     "id": "kitchen"},
                         "name": "x", "base_version": True}),
             "'base_version' must be a non-negative integer"),
    ]:
        got = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                             policies, tokens, bad, versions=FRESH_VERSIONS)
        assert got["status"] == 400, bad
        assert why in got["payload"]["detail"]

    # WHEN there is no lane to verify against:
    no_lane = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                             policies, tokens, NAME_SET_BODY, versions=None)
    assert no_lane["status"] == 503
    assert "audit sidecar" in no_lane["payload"]["detail"]

    # WHEN the doc moved on since the client read it:
    stale = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                           policies, tokens, NAME_SET_BODY,
                           versions={"devices": {}, "users": 1, "names": 4})
    # THEN 409 naming THE DOC's current version — ONE counter over the
    # whole names doc, never per-target (a name write on any room or
    # device advances the same counter):
    assert stale["status"] == 409
    assert stale["log"]["decision"] == "conflict"
    assert "stale base_version" in stale["payload"]["detail"]
    assert "the names doc is at version 4" in stale["payload"]["detail"]

    # WHEN ops sets a room's name against the seed's version:
    granted = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                             policies, tokens, NAME_SET_BODY,
                             versions=FRESH_VERSIONS)
    # THEN 201 carrying the record — actor and clock stamped by the
    # edge, the target kept as provenance, version = base + 1:
    assert granted["status"] == 201
    record = granted["payload"]
    assert record["actor"] == "ops"
    assert record["action"] == "set"
    assert record["target"] == {"kind": "room", "id": "kitchen"}
    assert record["name"] == "Kitchen A"
    assert record["base_version"] == 1 and record["version"] == 2
    assert record["origin"] == "ui"
    assert record["at"], "the edge stamps the clock, not the client"
    assert granted["log"]["decision"] == "allow"
    assert granted["log"]["action"] == "write:names"

    # AND a device is named by its placement UUID, and a clear carries
    # no name field — action + target + base_version is the whole
    # record (the fold resolves what exists; the edge records what a
    # human decided):
    dev = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                         policies, tokens,
                         json.dumps({"action": "set",
                                     "target": {"kind": "device",
                                                "id": pid},
                                     "name": "Cold-store sensor",
                                     "base_version": 2}),
                         versions={"devices": {}, "users": 1, "names": 2})
    assert dev["status"] == 201 and dev["payload"]["version"] == 3
    cleared = gateway.decide("POST", "Bearer tok-ops", "/v1/names",
                             policies, tokens,
                             json.dumps({"action": "clear",
                                         "target": {"kind": "room",
                                                    "id": "kitchen"},
                                         "base_version": 3}),
                             versions={"devices": {}, "users": 1,
                                       "names": 3})
    assert cleared["status"] == 201
    assert "name" not in cleared["payload"]
    assert cleared["payload"]["version"] == 4


def test_the_shared_sidecar_leaks_no_write_journal_into_the_audit_lane(
        tmp_path):
    # Mirror of m4's pin, over the m6 twin: the O7 write lanes append
    # records to the SAME sidecar the decision lane reads — devices and
    # users WITHOUT a `target`, names WITH one (a room id or a
    # placement UUID) — but none of them is a decision. /v1/audit
    # serves decision-shaped rows only — the write journal's readers
    # are the gateway's version fold and the evidence chain, never the
    # bell's badge math.
    lane = tmp_path / "audit.jsonl"
    rows = [
        {"at": "2026-05-01T09:00:00+00:00", "actor": "ops",
         "action": "ack", "origin": "ui",
         "target": {"kind": "violation", "id": "gate_failed:CAN-003#1"}},
        {"at": "2026-05-01T09:05:00+00:00", "actor": "ops",
         "action": "config", "device_id": "TMP-01", "base_version": 4,
         "version": 5, "origin": "ui",
         "config": {"conditions": [{"metric": "temp_c", "max": 5.5}]}},
        {"at": "2026-05-01T09:10:00+00:00", "actor": "ops",
         "action": "set", "base_version": 1, "version": 2,
         "name": "Canning Hall", "origin": "ui",
         "target": {"kind": "room", "id": "canning"}},
    ]
    lane.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    app = server.TwinAPI(M1_LOG, audit_path=lane)

    status, payload = app.dispatch("GET", "/v1/audit")
    assert status == 200
    assert [e["action"] for e in payload["entries"]] == ["ack"]
    assert payload["entries"][0]["line"] == 1


def test_sidecar_versions_fold_is_honest(tmp_path, capsys):
    # The handler's fold: ONE fact — what version is each doc at. The
    # same discipline as the twin's store, mirrored in stdlib (the
    # gateway cannot import it): torn LAST line is a crash remnant,
    # dropped loudly; corruption ANYWHERE ELSE refuses the lane.
    lane = tmp_path / "audit.jsonl"

    # No lane configured -> None (decide() answers 503, never guesses):
    assert gateway._sidecar_versions(None) is None

    # Missing file -> empty state: legitimate — no write has ever
    # landed; every device sits at 0, the users doc and the names doc
    # at the seeds' 1:
    assert gateway._sidecar_versions(lane) == {"devices": {}, "users": 1,
                                               "names": 1}

    def line(**rec):
        return json.dumps(rec) + "\n"

    # Mike's ruling (2026-12-29): every device write carries the ITEM's
    # UUID; the counter lives per placement_id, never per device_id.
    pid_a, pid_b = str(uuid.uuid4()), str(uuid.uuid4())
    lane.write_text(
        line(action="ack", target={"kind": "violation", "id": "x#1"},
             actor="ops", origin="ui")          # O4: not a version
        + line(action="place", device_id="wc-01", placement_id=pid_a,
               version=1)
        + line(action="place", device_id="pin-02", placement_id=pid_b,
               version=1)
        + line(action="config", device_id="wc-01", placement_id=pid_a,
               version=2)
        + line(action="remove", device_id="pin-02", placement_id=pid_b,
               version=3)
        + line(action="place", device_id="wc-01", placement_id=pid_a,
               version=4)
        # Pre-UUID legacy: keys no item, contributes no version — the
        # twin's fold counts it in the doc's notes; this fold only
        # counts:
        + line(action="place", device_id="ghost", version=9)
        + line(action="add", username="mia", version=2)
        + line(action="rename", username="mia", version=3)
        # The names lane: ONE counter over the whole doc — the room
        # write and the device write both advance it; the clear counts
        # too (the journal IS the version history):
        + line(action="set", target={"kind": "room", "id": "kitchen"},
               name="Kitchen A", version=1)
        + line(action="set", target={"kind": "device", "id": pid_a},
               name="Cold-store sensor", version=2)
        + line(action="clear", target={"kind": "room", "id": "kitchen"},
               version=3),
        encoding="utf-8")
    # THEN the MAX per ITEM across ALL records — including the removed
    # one (the journal IS the version history; a re-place mints a NEW
    # UUID, so its old counter can never collide) — and the doc-level
    # users and names counters:
    assert gateway._sidecar_versions(lane) == {
        "devices": {pid_a: 4, pid_b: 3}, "users": 3, "names": 3}

    # Malformed shapes contribute nothing — the twin's fold names them
    # in the doc's notes; this fold only counts versions:
    pid_ok = str(uuid.uuid4())
    lane.write_text(
        line(action="place", device_id="wc-01", placement_id=pid_a,
             version=0)                                          # < 1
        + line(action="place", device_id="wc-01", placement_id=pid_a,
               version=True)  # bool
        + line(action="place", device_id="", placement_id=pid_a,
               version=2)          # empty id
        + '[1,2]\n'                                              # not dict
        + line(action="place", device_id="ok-01", placement_id=pid_ok,
               version=1)
        # Names records with foreign-shaped targets (no id, unknown
        # kind): malformed to the twin's fold — counted nowhere here:
        + line(action="set", target={"kind": "room"}, name="x",
               version=5)
        + line(action="set", target={"kind": "machine", "id": "m1"},
               name="x", version=6),
        encoding="utf-8")
    assert gateway._sidecar_versions(lane) == {
        "devices": {pid_ok: 1}, "users": 1, "names": 1}

    # A torn LAST line (mid-write flush remnant): dropped with a
    # warning, the fold still answers from what committed:
    lane.write_text(line(action="place", device_id="wc-01",
                         placement_id=pid_a, version=1)
                    + '{"action": "place", "devi', encoding="utf-8")
    assert gateway._sidecar_versions(lane) == {
        "devices": {pid_a: 1}, "users": 1, "names": 1}
    assert "torn last line" in capsys.readouterr().err

    # Corruption ANYWHERE ELSE is a real hole — the lane refuses:
    lane.write_text(line(action="place", device_id="a", placement_id=pid_a,
                         version=1)
                    + "{broken mid-file}\n"
                    + line(action="place", device_id="b", placement_id=pid_b,
                           version=2),
                    encoding="utf-8")
    assert gateway._sidecar_versions(lane) is None
    assert "corrupt" in capsys.readouterr().err


def test_user_removal_advances_the_users_counter(tmp_path):
    # Regression (m8 T3 runtime drill, 2026-12-31): "remove" lives in
    # BOTH write vocabularies (DEVICE_WRITE_ACTIONS and
    # USER_WRITE_ACTIONS). The fold once dispatched on action alone —
    # the device branch claimed every removal first, found no device
    # shape, and counted it nowhere. The users doc then lagged one
    # version behind the lane, and every later user write 409'd as
    # stale against a counter the lane itself disproves. Shape decides
    # (the twin's discipline): a removal carrying a username advances
    # the users counter; a removal carrying a device shape advances
    # that placement. Neither lane steals the other's record.
    lane = tmp_path / "audit.jsonl"
    pid = str(uuid.uuid4())

    # GIVEN a lane holding a user add, a user removal AND a device
    # removal:
    lane.write_text(
        json.dumps({"action": "add", "username": "jo", "version": 2})
        + "\n"
        + json.dumps({"action": "remove", "username": "jo", "version": 3})
        + "\n"
        + json.dumps({"action": "remove", "device_id": "wc-01",
                      "placement_id": pid, "version": 4})
        + "\n",
        encoding="utf-8")

    # WHEN the handler folds the lane for its write gates:
    versions = gateway._sidecar_versions(lane)

    # THEN both removals count, each in its own lane:
    assert versions == {"devices": {pid: 4}, "users": 3, "names": 1}


def test_gateway_write_vocabularies_match_the_twin_devices_module():
    # The devices module promises it: the gateway mirrors the write
    # vocabularies (it cannot import them — standalone by discipline),
    # and THIS test pins the mirror. A new action added to one side and
    # not the other fails here, not as a record the fold skips in
    # silence.
    from milestone_6_app import devices
    assert gateway.DEVICE_WRITE_ACTIONS == devices.DEVICE_WRITE_ACTIONS
    assert gateway.USER_WRITE_ACTIONS == devices.USER_WRITE_ACTIONS
    assert gateway.NAME_WRITE_ACTIONS == devices.NAME_WRITE_ACTIONS
    assert gateway.NAME_TARGET_KINDS == devices.NAME_TARGET_KINDS
    # The version defaults match the seeds too: placements start empty
    # (per-device 0), the users doc IS its seed (version 1), and the
    # names doc IS its seed (version 1 — one counter over the whole doc).
    assert gateway.DEVICE_VERSION_DEFAULT == 0
    assert gateway.USER_VERSION_DEFAULT == 1
    assert gateway.NAMES_VERSION_DEFAULT == 1


# ---------------------------------------------------------------------------
# standalone by discipline — AST whitelists (m4's C5 pattern, twice over)
# ---------------------------------------------------------------------------
def _imported_top_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # level > 0 = relative import (from . import x) — internal by
            # definition, however spelled.
            assert node.level == 0, \
                f"{path.name} line {node.lineno}: relative import"
            imported.add((node.module or "").split(".")[0])
    assert imported, f"AST scan of {path.name} found no imports — broken"
    return imported


def test_gateway_imports_stdlib_only():
    # GIVEN the gateway's own source:
    imported = _imported_top_names(GATEWAY_PATH)
    # THEN it reaches into no internals and no third parties — the edge
    # could be swapped for any Ditto-shaped gate tomorrow.
    internal = imported & {"milestone_6_app", "milestone_4_app",
                           "milestone_3_app", "milestone_1_app"}
    assert not internal, f"gateway reaches into internals: {internal}"
    non_stdlib = imported - set(sys.stdlib_module_names)
    assert not non_stdlib, f"gateway imports non-stdlib: {non_stdlib}"


def test_consumer_imports_stdlib_only():
    # The second consumer stays a stranger: HTTP + bearer, nothing else.
    imported = _imported_top_names(
        APP_DIR / "src" / "milestone_6_app" / "consumer.py")
    internal = imported & {"milestone_6_app", "milestone_4_app",
                           "milestone_3_app", "milestone_1_app"}
    assert not internal, f"consumer reaches into internals: {internal}"
    non_stdlib = imported - set(sys.stdlib_module_names)
    assert not non_stdlib, f"consumer imports non-stdlib: {non_stdlib}"


# ---------------------------------------------------------------------------
# the twin behind the edge — a pure reader, no auth left inside
# ---------------------------------------------------------------------------
def test_twin_dispatch_is_read_only_and_versioned(twin):
    # The signature is the proof: dispatch() takes no subject and no
    # token — authorization is not here, the gateway decided already.
    status, payload = twin.dispatch("GET", "/v1/health")
    assert status == 200 and payload["status"] == "ok"

    assert twin.dispatch("POST", "/v1/health")[0] == 405
    assert twin.dispatch("GET", "/v2/health")[0] == 404
    assert twin.dispatch("GET", "/")[0] == 404


def test_twin_refuses_to_serve_an_empty_log(tmp_path):
    empty = tmp_path / "events.jsonl"
    empty.write_text("")
    with pytest.raises(server.ApiError, match="refuses to serve an empty log"):
        server.TwinAPI(empty)


# ---------------------------------------------------------------------------
# the real edge — twin + gateway + the committed log, loopback only
# ---------------------------------------------------------------------------
def test_end_to_end_through_the_real_edge(policies, tokens, twin):
    # GIVEN the real twin serving the real committed log, and the real
    # gateway in front of it — ephemeral loopback ports, torn down below:
    twin_server = server.serve(twin, host="127.0.0.1", port=0)
    twin_port = twin_server.server_address[1]
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{twin_port}",
                              host="127.0.0.1", port=0)
    gw_port = gw_server.server_address[1]
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_port}"
    try:
        # WHEN a valid token asks for health:
        status, payload = _get(f"{base}/v1/health", "tok-ops")
        # THEN the edge vouched and forwarded, and the twin answered.
        assert status == 200 and payload["status"] == "ok"

        # WHEN a stranger asks with a garbage token:
        status, payload = _get(f"{base}/v1/health", "garbage")
        # THEN the edge said 401 — the twin never saw the request.
        assert status == 401 and payload["error"] == "unauthorized"

        # WHEN a policy-limited subject asks for a denied action:
        status, payload = _get(f"{base}/v1/kpis", "tok-con")
        # THEN the edge denied, citing the policy row.
        assert status == 403 and "policies.json" in payload["detail"]

        # WHEN anyone writes:
        request = urllib.request.Request(f"{base}/v1/health", method="POST",
                                         headers={"Authorization":
                                                  "Bearer tok-ops"})
        try:
            urllib.request.urlopen(request, timeout=5)
            pytest.fail("write method was not refused")
        except urllib.error.HTTPError as exc:
            assert exc.code == 405
    finally:
        for s in (gw_server, twin_server):
            s.shutdown()
            s.server_close()


# ---------------------------------------------------------------------------
# O4 end-to-end — the ONE write over real sockets, and the sacred log
# ---------------------------------------------------------------------------
def _post(url: str, token: str, body: str | None):
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = body.encode("utf-8")
    else:
        data = None
    request = urllib.request.Request(url, method="POST", data=data,
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_narrow_write_end_to_end_and_the_sacred_log_untouched(
        policies, tokens, tmp_path):
    # The O4 hard proof, over real sockets: a human ack lands in the
    # audit sidecar, comes back through /v1/audit, and the canonical
    # log's sha256 is IDENTICAL before and after. The twin never
    # writes, the log stays sacred, the decision is recorded — all
    # three at once.
    import hashlib
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()

    # GIVEN a twin reading a lane the gateway writes — same file, both
    # sides, exactly as the deploy wires them:
    lane = tmp_path / "audit.jsonl"
    twin_app = server.TwinAPI(M1_LOG, audit_path=lane)
    twin_server = server.serve(twin_app, host="127.0.0.1", port=0)
    twin_port = twin_server.server_address[1]
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{twin_port}",
                              host="127.0.0.1", port=0, audit_path=lane)
    gw_port = gw_server.server_address[1]
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_port}"
    body = json.dumps({"action": "ack",
                       "target": {"kind": "violation", "id": "gate_failed:PIN-001#1"}})
    try:
        # WHEN ops acks through the edge:
        status, record = _post(f"{base}/v1/alarms/decisions", "tok-ops", body)
        # THEN the 201 IS the audit row — promised only once on disk:
        assert status == 201
        assert record["actor"] == "ops" and record["action"] == "ack"
        assert record["target"] == {"kind": "violation",
                                    "id": "gate_failed:PIN-001#1"}
        assert record["origin"] == "ui"

        # AND the lane on disk holds exactly that line, nothing else:
        lines = lane.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0]) == record

        # AND the twin serves the decision back through the same edge:
        status, payload = _get(f"{base}/v1/audit", "tok-ops")
        assert status == 200
        assert [e["action"] for e in payload["entries"]] == ["ack"]
        assert payload["entries"][0]["actor"] == "ops"

        # WHEN a contractor tries the same write:
        status, payload = _post(f"{base}/v1/alarms/decisions", "tok-con", body)
        # THEN 403 — and the lane did NOT grow:
        assert status == 403
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 1

        # WHEN ops posts a malformed body:
        status, _ = _post(f"{base}/v1/alarms/decisions", "tok-ops", "{oops")
        # THEN 400 — and still one line:
        assert status == 400
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 1

        # AND the canonical log is untouched — the sha256 proof:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() \
            == canonical_before
    finally:
        for s in (gw_server, twin_server):
            s.shutdown()
            s.server_close()


def test_device_lane_end_to_end_versions_roster_and_the_sacred_log(
        policies, tokens, tmp_path):
    # The O7 hard proof, over real sockets: a placement lands in the
    # audit sidecar with the edge-minted item UUID, the twin folds it
    # back through /v1/devices (room DERIVED, never stored twice), a
    # stale base is a 409 naming the current version, REMOVE masks the
    # item AND its history, re-placing the same device is a NEW item
    # with a fresh counter, a user lands on the roster — and the
    # canonical log's sha256 is IDENTICAL before and after all of it.
    import hashlib
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()

    # GIVEN a twin reading the same lane the gateway writes:
    lane = tmp_path / "audit.jsonl"
    twin_app = server.TwinAPI(M1_LOG, audit_path=lane)
    twin_server = server.serve(twin_app, host="127.0.0.1", port=0)
    twin_port = twin_server.server_address[1]
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{twin_port}",
                              host="127.0.0.1", port=0, audit_path=lane)
    gw_port = gw_server.server_address[1]
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_port}"
    try:
        # WHEN ops places the first sensor of the shift (base 0 — the
        # seeds place nobody):
        place = json.dumps({"action": "place", "device_id": "wc-01",
                            "point": {"x": 3.0, "y": 0.5},
                            "base_version": 0})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               place)
        # THEN the 201 IS the audit row — version = base + 1, provenance
        # kept, the item's UUID MINTED by the edge, promised only once
        # on disk:
        assert status == 201
        assert record["version"] == 1 and record["base_version"] == 0
        assert record["origin"] == "ui" and record["actor"] == "ops"
        pid = record["placement_id"]
        assert gateway._is_uuid(pid)
        lines = lane.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1 and json.loads(lines[0]) == record

        # AND the twin serves it back folded — room DERIVED by
        # containment (x=3.0, y=0.5 sits in canning), grid-aligned:
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert status == 200
        placed = doc["devices"]["placed"]
        assert [p["device_id"] for p in placed] == ["wc-01"]
        assert placed[0]["placement_id"] == pid
        assert placed[0]["room"] == "canning"
        assert placed[0]["grid_aligned"] is True
        assert placed[0]["version"] == 1
        # AND the item states its inputs (the gate): the journal line
        # that built it — line 1 of the shared lane:
        assert placed[0]["inputs_used"] == [
            {"line": 1, "action": "place", "version": 1}]

        # WHEN a client moves it against a STALE base (place can never
        # go stale — it always starts a NEW item at 0 — so move is the
        # stale vector):
        stale_move = json.dumps({"action": "move", "device_id": "wc-01",
                                 "placement_id": pid,
                                 "point": {"x": 3.25, "y": 0.75},
                                 "base_version": 0})
        status, payload = _post(f"{base}/v1/devices/placements", "tok-ops",
                                stale_move)
        # THEN 409 naming the CURRENT version of the ITEM — no stale
        # write lands:
        assert status == 409
        assert f"item {pid!r} is at version 1" in payload["detail"]
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 1

        # WHEN ops moves it against the CURRENT base:
        move = json.dumps({"action": "move", "device_id": "wc-01",
                           "placement_id": pid,
                           "point": {"x": 3.25, "y": 0.75},
                           "base_version": 1})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               move)
        assert status == 201 and record["version"] == 2
        # AND the chain grew — place AND move, in journal order (the
        # refused stale move never entered the lane, so it is not
        # here either):
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert doc["devices"]["placed"][0]["inputs_used"] == [
            {"line": 1, "action": "place", "version": 1},
            {"line": 2, "action": "move", "version": 2},
        ]

        # WHEN ops removes the item (Mike's ruling: remove deletes the
        # item AND its history — the journal stays append-only, the
        # masking is the fold's):
        remove = json.dumps({"action": "remove", "device_id": "wc-01",
                             "placement_id": pid, "base_version": 2})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               remove)
        assert status == 201 and record["version"] == 3
        # THEN the twin serves an EMPTY floor — the removed item's
        # place/move history never surfaces again:
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert doc["devices"]["placed"] == []

        # AND re-placing the SAME device is a NEW item — fresh UUID,
        # fresh counter starting at 0 (the dead end is gone):
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               place)
        assert status == 201
        assert record["placement_id"] != pid
        assert record["version"] == 1
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        placed = doc["devices"]["placed"]
        assert [p["device_id"] for p in placed] == ["wc-01"]
        assert placed[0]["placement_id"] == record["placement_id"]
        assert placed[0]["version"] == 1
        # AND the NEW item's chain is only its own line (journal line
        # 4) — the masked item's history never leaks into it:
        assert placed[0]["inputs_used"] == [
            {"line": 4, "action": "place", "version": 1}]

        # AND a user lands on the roster through the OTHER lane — the
        # doc-level counter starts at the seed's 1:
        status, record = _post(f"{base}/v1/users", "tok-ops", USER_ADD_BODY)
        assert status == 201
        assert record["version"] == 2 and record["username"] == "mia"
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert [u["username"] for u in doc["devices"]["users"]] == ["mia"]
        assert doc["devices"]["users"][0]["subject"] == "ops"

        # WHEN a contractor tries either lane:
        status, _ = _post(f"{base}/v1/devices/placements", "tok-con", place)
        assert status == 403
        status, _ = _post(f"{base}/v1/users", "tok-con", USER_ADD_BODY)
        assert status == 403
        # THEN the lane did NOT grow — five records (place, move,
        # remove, re-place, user), nothing more:
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 5

        # AND the canonical log is untouched — the sha256 proof:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() \
            == canonical_before
    finally:
        for s in (gw_server, twin_server):
            s.shutdown()
            s.server_close()


def test_concurrent_moves_on_one_item_land_one_and_409_the_other(
        policies, tokens, tmp_path):
    # The race (REPORT.md #1), the serve-level proof: fold + staleness
    # check + audit append are ONE atomic step under _WRITE_LOCK. Two
    # clients hold the SAME base_version and fire at the same item —
    # without the lock both can fold the same state, both pass the
    # staleness check, and both append: a vanished edit with no 409
    # anywhere. With the lock, exactly one lands and the other's 409
    # names the winner's version.
    #
    # The race window (fold -> append) is microseconds wide, so the
    # barrier alone cannot force an overlap on every run — the rounds
    # below multiply the odds. With the lock, every round is
    # deterministic by contract: one 201, one 409, every time.
    lane = tmp_path / "audit.jsonl"
    # Writes terminate at the edge — the twin never sees one — so the
    # upstream address is a placeholder that is never dialed:
    gw_server = gateway.serve(policies, tokens, "http://127.0.0.1:1",
                              host="127.0.0.1", port=0, audit_path=lane)
    gw_port = gw_server.server_address[1]
    serve_thread = threading.Thread(target=gw_server.serve_forever,
                                    daemon=True)
    serve_thread.start()
    base = f"http://127.0.0.1:{gw_port}"
    try:
        for round_no in range(6):
            # GIVEN a fresh item at version 1 — place can never be
            # stale (it starts a NEW item at 0), so move is the race
            # vector, same as the stale-write tests above:
            place = json.dumps({"action": "place", "device_id": "wc-01",
                                "point": {"x": 3.0, "y": 0.5},
                                "base_version": 0})
            status, record = _post(f"{base}/v1/devices/placements",
                                   "tok-ops", place)
            assert status == 201
            pid = record["placement_id"]

            # WHEN two clients move it against the SAME base (1) at
            # the same instant:
            results = []
            barrier = threading.Barrier(2)

            def racer(x: float) -> None:
                body = json.dumps({"action": "move", "device_id": "wc-01",
                                   "placement_id": pid,
                                   "point": {"x": x, "y": 0.75},
                                   "base_version": 1})
                barrier.wait(timeout=5)
                results.append(_post(f"{base}/v1/devices/placements",
                                     "tok-ops", body))

            threads = [threading.Thread(target=racer, args=(x,))
                       for x in (3.25, 3.5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            assert all(not t.is_alive() for t in threads)

            # THEN exactly ONE move landed, and the other was refused
            # with a 409 naming the CURRENT (the winner's) version:
            statuses = sorted(r[0] for r in results)
            assert statuses == [201, 409], (round_no, results)
            winner = next(r for r in results if r[0] == 201)[1]
            loser = next(r for r in results if r[0] == 409)[1]
            assert winner["version"] == 2 and winner["base_version"] == 1
            assert f"item {pid!r} is at version 2" in loser["detail"]
            # AND the lane grew by exactly ONE line — the loser's
            # write never entered it:
            lines = lane.read_text(encoding="utf-8").splitlines()
            assert len(lines) == 2 * (round_no + 1)
            assert json.loads(lines[-1]) == winner
    finally:
        gw_server.shutdown()
        gw_server.server_close()


def test_names_lane_end_to_end_overrides_fold_and_the_sacred_log(
        policies, tokens, tmp_path):
    # The names lane's hard proof, over real sockets: a room's and a
    # placed item's display names land in the audit sidecar, the twin
    # folds them back through /v1/devices as OVERRIDES (the wire
    # carries the overrides — the UI resolves display_name ?? layout
    # label ?? id), a stale base is a 409 naming THE DOC's current
    # version, a clear of something never named lands in the journal
    # but is NAMED in the doc's notes — and the canonical log's sha256
    # is IDENTICAL before and after all of it.
    import hashlib
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()

    # GIVEN a twin reading the same lane the gateway writes:
    lane = tmp_path / "audit.jsonl"
    twin_app = server.TwinAPI(M1_LOG, audit_path=lane)
    twin_server = server.serve(twin_app, host="127.0.0.1", port=0)
    twin_port = twin_server.server_address[1]
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{twin_port}",
                              host="127.0.0.1", port=0, audit_path=lane)
    gw_port = gw_server.server_address[1]
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_port}"
    try:
        # GIVEN a placed item to name by its UUID:
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               DEVICE_PLACE_BODY)
        assert status == 201
        pid = record["placement_id"]

        # WHEN ops names the room (the names doc's counter starts at
        # the seed's 1):
        status, record = _post(f"{base}/v1/names", "tok-ops",
                               json.dumps({"action": "set",
                                           "target": {"kind": "room",
                                                      "id": "canning"},
                                           "name": "Canning Hall",
                                           "base_version": 1}))
        # THEN the 201 IS the audit row — ONE counter over the whole
        # doc, promised only once on disk:
        assert status == 201
        assert record["version"] == 2 and record["base_version"] == 1
        assert record["target"] == {"kind": "room", "id": "canning"}
        assert record["name"] == "Canning Hall"
        assert record["origin"] == "ui" and record["actor"] == "ops"

        # AND the twin serves the override back, names_version grown —
        # the overrides ride the doc, nothing is re-derived:
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert status == 200
        assert doc["devices"]["names"] == {
            "rooms": {"canning": "Canning Hall"}, "devices": {}}
        assert doc["devices"]["names_version"] == 2

        # WHEN ops names the placed item by its UUID (base 2 — the
        # room set advanced the shared counter):
        status, record = _post(f"{base}/v1/names", "tok-ops",
                               json.dumps({"action": "set",
                                           "target": {"kind": "device",
                                                      "id": pid},
                                           "name": "Cold-store sensor",
                                           "base_version": 2}))
        assert status == 201 and record["version"] == 3
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert doc["devices"]["names"]["devices"] == {
            pid: "Cold-store sensor"}
        assert doc["devices"]["names_version"] == 3

        # WHEN a client writes against a STALE base:
        status, payload = _post(f"{base}/v1/names", "tok-ops",
                                json.dumps({"action": "set",
                                            "target": {"kind": "room",
                                                       "id": "canning"},
                                            "name": "Stale",
                                            "base_version": 1}))
        # THEN 409 naming THE DOC's current version — no stale write
        # lands (one counter, not per-target):
        assert status == 409
        assert "the names doc is at version 3" in payload["detail"]

        # WHEN a contractor tries the lane:
        status, _ = _post(f"{base}/v1/names", "tok-con",
                          json.dumps({"action": "set",
                                      "target": {"kind": "room",
                                                 "id": "canning"},
                                      "name": "Nope",
                                      "base_version": 3}))
        assert status == 403

        # WHEN ops clears the room name (base 3):
        status, record = _post(f"{base}/v1/names", "tok-ops",
                               json.dumps({"action": "clear",
                                           "target": {"kind": "room",
                                                      "id": "canning"},
                                           "base_version": 3}))
        # THEN 201 — clear carries NO name field, and the fallback
        # returns: the fold drops the override, the journal keeps the
        # record (the journal IS the history):
        assert status == 201 and record["version"] == 4
        assert "name" not in record
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert doc["devices"]["names"] == {
            "rooms": {}, "devices": {pid: "Cold-store sensor"}}
        assert doc["devices"]["names_version"] == 4

        # WHEN ops clears something that was NEVER named:
        status, record = _post(f"{base}/v1/names", "tok-ops",
                               json.dumps({"action": "clear",
                                           "target": {"kind": "room",
                                                      "id": "storage"},
                                           "base_version": 4}))
        # THEN the write LANDS (the edge recorded what a human decided)
        # but the fold NAMES it in the doc's notes — never applied
        # blind, never silent (O4 discipline):
        assert status == 201 and record["version"] == 5
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert doc["devices"]["notes"]["names_unapplied"] == [
            "clear of room 'storage': no display name to clear"]

        # AND the lane holds exactly five records (place, room set,
        # device set, room clear, storage clear) — the stale and the
        # contractor writes never entered it:
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 5

        # AND the canonical log is untouched — the sha256 proof:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() \
            == canonical_before
    finally:
        for s in (gw_server, twin_server):
            s.shutdown()
            s.server_close()


def test_write_without_an_audit_lane_is_503(policies, tokens):
    # The edge refuses to record what it cannot write: a gateway started
    # WITHOUT --audit-log answers the write 503 — never a silent success.
    # (Upstream is irrelevant: the write terminates at the edge.)
    gw_server = gateway.serve(policies, tokens, "http://127.0.0.1:1",
                              host="127.0.0.1", port=0)
    port = gw_server.server_address[1]
    thread = threading.Thread(target=gw_server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        body = json.dumps({"action": "ack",
                           "target": {"kind": "violation", "id": "x#1"}})
        status, payload = _post(f"{base}/v1/alarms/decisions", "tok-ops",
                                body)
        assert status == 503
        assert "audit lane" in payload["detail"]
        # O7's lanes refuse the same way — and from decide() itself
        # (no lane to fold means no version to verify against), not
        # from the handler's record step:
        status, payload = _post(f"{base}/v1/devices/placements", "tok-ops",
                                DEVICE_PLACE_BODY)
        assert status == 503
        assert "audit sidecar" in payload["detail"]
        status, payload = _post(f"{base}/v1/users", "tok-ops",
                                USER_ADD_BODY)
        assert status == 503
        assert "audit sidecar" in payload["detail"]
    finally:
        gw_server.shutdown()
        gw_server.server_close()


def test_denials_are_logged_as_one_json_line(policies, tokens, twin, capsys):
    # O3: a denied call is logged at the gateway — not silently dropped.
    # Every request leaves exactly one JSON line; the denial names the
    # policy row that caused it, so the audit trail can answer "who asked
    # for what, and why was it refused" without re-running the decision.
    twin_server = server.serve(twin, host="127.0.0.1", port=0)
    twin_port = twin_server.server_address[1]
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{twin_port}",
                              host="127.0.0.1", port=0)
    gw_port = gw_server.server_address[1]
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_port}"
    try:
        # GIVEN one allowed request and one denied request through the edge:
        assert _get(f"{base}/v1/health", "tok-ops")[0] == 200
        assert _get(f"{base}/v1/kpis", "tok-con")[0] == 403

        # WHEN the gateway's log is read back:
        lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()
                 if ln.startswith("{")]

        # THEN each request left exactly one line — allowed and denied alike
        # (compared as a set: two handler threads, order is not the point):
        decisions = [(ln["decision"], ln["subject"], ln["path"]) for ln in lines]
        assert sorted(decisions) == sorted([
            ("allow", "ops", "/v1/health"),
            ("forbidden", "contractor", "/v1/kpis"),
        ])

        # AND the denial names the action and the policy row that refused it:
        denial = next(ln for ln in lines if ln["decision"] == "forbidden")
        assert denial["action"] == "read:kpis"
        assert denial["status"] == 403
        assert "policies.json" in denial["why"]
    finally:
        for s in (gw_server, twin_server):
            s.shutdown()
            s.server_close()

# ---------------------------------------------------------------------------
# record contract + log liveness — the review's two traps, pinned
# (mirrors milestone-4's test_c4 section; same contract, gateway edge)
# ---------------------------------------------------------------------------
def _write_log(tmp_path, records):
    log = tmp_path / "events.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in records),
                   encoding="utf-8")
    return log


def test_record_missing_a_field_is_refused_at_load_naming_the_line(tmp_path):
    # A record that parses as JSON but lacks a field the readers index is
    # corruption, not a record: served, it turns every read into a 404 'at'
    # that blames the caller's path. Refuse at load, naming the line.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
        {"event_id": "EV-2", "type": "telemetry_read", "payload": {}},
    ])
    with pytest.raises(server.ApiError) as excinfo:
        server.TwinAPI(log)
    assert ":2:" in str(excinfo.value)        # the offending line, named
    assert "'at'" in str(excinfo.value)       # the offending field, named


def test_unparseable_at_is_refused_at_load(tmp_path):
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read", "at": "not-a-time",
         "payload": {}},
    ])
    with pytest.raises(server.ApiError):
        server.TwinAPI(log)


def test_garbage_time_params_are_refused_400_naming_the_offender(twin):
    status, payload = twin.dispatch(
        "GET", "/v1/events", {"since": ["last tuesday"]})
    assert status == 400
    assert "since" in payload["detail"]

    status, payload = twin.dispatch(
        "GET", "/v1/kpis", {"as_of": ["yesterday-ish"]})
    assert status == 400
    assert "as_of" in payload["detail"]


def test_time_filters_compare_instants_not_strings():
    # "06:00+01:00" IS 05:00 UTC — earlier than 05:30, yet it sorts AFTER
    # it as text. String comparison lies; instant comparison does not.
    rec = (1, {"event_id": "EV-1", "type": "telemetry_read",
               "at": "2026-12-25T06:00:00+01:00", "payload": {}})
    # as_of 05:30 UTC: the 05:00-UTC record is IN the prefix (string
    # compare would have dropped it).
    assert server._prefix([rec], "2026-12-25T05:30:00") == [rec]
    # as_of 04:30 UTC: the record is NOT yet known.
    assert server._prefix([rec], "2026-12-25T04:30:00") == []


def test_telemetry_since_filters_by_instant(tmp_path):
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00+01:00",       # 05:00 UTC
         "payload": {"ts": "2026-12-25T06:00:00+01:00",
                     "metric": "temp_c", "value": 3.8}},
    ])
    app = server.TwinAPI(log)
    # since 05:30 UTC: the 05:00-UTC reading is excluded — string
    # comparison would have (wrongly) kept it.
    status, payload = app.dispatch(
        "GET", "/v1/telemetry", {"since": ["2026-12-25T05:30:00"]})
    assert status == 200
    assert payload["telemetry"] == []
    # since 04:30 UTC: it is in.
    status, payload = app.dispatch(
        "GET", "/v1/telemetry", {"since": ["2026-12-25T04:30:00"]})
    assert len(payload["telemetry"]) == 1


def test_log_append_is_visible_without_a_restart(tmp_path):
    # The edge used to serve a snapshot frozen at startup: health lied
    # about what the twin knew, and an append was invisible until
    # restart. The log is alive — re-read on change.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
    ])
    app = server.TwinAPI(log)
    status, payload = app.dispatch("GET", "/v1/health")
    assert payload["events"] == 1

    with log.open("a") as fh:
        fh.write(json.dumps({"event_id": "EV-2", "type": "telemetry_read",
                             "at": "2026-12-25T06:01:00",
                             "payload": {}}) + "\n")
    status, payload = app.dispatch("GET", "/v1/health")
    assert status == 200
    assert payload["events"] == 2


def test_a_rotten_append_keeps_the_last_good_snapshot(tmp_path, capsys):
    # Dirt is data, not a takedown: a log that grew into corruption does
    # not kill the surface — the last validated snapshot keeps serving,
    # and the refusal is announced on stderr, once per change.
    log = _write_log(tmp_path, [
        {"event_id": "EV-1", "type": "telemetry_read",
         "at": "2026-12-25T06:00:00", "payload": {}},
    ])
    app = server.TwinAPI(log)
    with log.open("a") as fh:
        fh.write(json.dumps({"event_id": "EV-2", "type": "telemetry_read",
                             "at": "yesterday-ish", "payload": {}}) + "\n")

    status, payload = app.dispatch("GET", "/v1/health")
    assert status == 200
    assert payload["events"] == 1        # the last good snapshot, on duty
    assert "refused" in capsys.readouterr().err


def test_bearer_resolves_constant_time(tokens):
    # The review's ask: network-comparable secrets resolve via
    # hmac.compare_digest, not a dict short-circuit that leaks how much
    # of a guessed token was right. Same answers, no prefix oracle.
    # (tokens maps token -> subject: "tok-ops" belongs to "ops".)
    assert gateway._bearer(tokens, "Bearer tok-ops") == "ops"
    # Garbage, near-miss, wrong scheme, malformed header: all None.
    assert gateway._bearer(tokens, "Bearer garbage") is None
    assert gateway._bearer(tokens, "Bearer tok-opz") is None   # one byte off
    assert gateway._bearer(tokens, "Basic tok-ops") is None
    assert gateway._bearer(tokens, "tok-ops") is None          # no scheme
    assert gateway._bearer(tokens, None) is None
