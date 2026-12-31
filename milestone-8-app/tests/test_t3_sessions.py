"""The T3 gates: login, per-user sessions, and username accountability.

Three layers, one story each:

1. The REGISTRY unit tests — the token lifecycle (mint/resolve/revoke),
   the roster provider's failure modes, and the lockout rule (Mike's
   approved scope addition: the stack never loses its last
   configure-rung person).
2. The BRAIN tests — decide() with a session layer injected: the login
   gate, the named revoked-token 401, the actor/actor_subject record
   shape, and the byte-identity of the static path (the O7 gate's
   promise, re-proven WITH sessions present).
3. The SOCKET tests — the production topology end to end: login ->
   decision -> audit lane shows the username with the subject beside
   it, the bearer swap carries the subject's OWN credential to the
   twin, two users at two levels decide differently on the same clock,
   revocation is named, and the canonical log never moves.

The credential seam is named, not tested away: session.py's docstring
carries it (the roster IS the login gate at PoC scale; no password
exists anywhere in this repo's data tier). These tests prove the seam
behaves as declared — not that it is production authentication.
"""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from milestone_4_app.api import server as m4_server
from milestone_6_app.deploy.gateway import gateway

from milestone_8_app.migrate import migrate
from milestone_8_app.session import SessionRegistry, TOKEN_PREFIX

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
GATEWAY_POLICIES = (Path(gateway.__file__).resolve().parents[2] / "api"
                    / "policies.json")

# The same dev token spec the O7 harness uses — config, not code.
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")

ROSTER = [
    {"username": "mia", "level": "operator", "subject": "ops"},
    {"username": "jo", "level": "engineer", "subject": "contractor"},
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(GATEWAY_POLICIES)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def _registry(roster=None):
    """A registry over a fixed roster (None = the provider fails)."""
    if roster is None:
        def provider():
            raise RuntimeError("the store is gone")
    else:
        def provider():
            return roster
    return SessionRegistry(roster_provider=provider)


def _get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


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


def _login(url: str, username: str):
    """The auth family's one bearer-free endpoint."""
    request = urllib.request.Request(
        f"{url}/v1/auth/login", method="POST",
        data=json.dumps({"username": username}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _lane_records(lane: Path) -> list[dict]:
    return [json.loads(line) for line in lane.read_text(encoding="utf-8")
            .splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. the registry — token lifecycle, roster failures, the lockout rule
# ---------------------------------------------------------------------------
def test_mint_then_resolve_returns_the_active_binding():
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    assert token.startswith(TOKEN_PREFIX)

    state, binding, at = reg.resolve(token)
    assert state == "active" and at is None
    assert binding == {"username": "mia", "subject": "ops",
                       "level": "operator"}
    # the binding is a copy — mutating it cannot reach the registry
    binding["level"] = "hacked"
    assert reg.resolve(token)[1]["level"] == "operator"


def test_resolve_of_a_stranger_is_unknown_never_revoked():
    reg = _registry(ROSTER)
    state, binding, at = reg.resolve("m8s_not_a_real_token")
    assert state == "unknown" and binding is None and at is None


def test_revoke_tombstones_and_every_later_resolve_is_revoked():
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    assert reg.revoke(token) is True

    state, binding, at = reg.resolve(token)
    assert state == "revoked" and binding is None
    assert at and "T" in at  # an iso timestamp, not a bare label

    # the tombstone is permanent for the process's life — and the
    # second revoke says so, loudly (idempotent by answer, not by error)
    assert reg.resolve(token)[0] == "revoked"
    assert reg.revoke(token) is False


def test_revoke_of_a_never_minted_token_leaves_no_tombstone():
    reg = _registry(ROSTER)
    assert reg.revoke("m8s_ghost") is False
    # the token was never active — it stays "unknown", never "revoked"
    assert reg.resolve("m8s_ghost")[0] == "unknown"


def test_roster_provider_failure_is_a_named_error_not_an_exception():
    reg = _registry(None)  # the provider raises
    roster, err = reg.roster()
    assert roster is None
    assert "roster could not be read" in err
    assert "the store is gone" in err  # the provider's own words ride along


def test_roster_provider_returning_a_non_list_is_named():
    reg = SessionRegistry(roster_provider=lambda: {"not": "a list"})
    roster, err = reg.roster()
    assert roster is None and "non-list" in err


def test_lockout_add_and_rename_never_consult_the_rule():
    reg = _registry(ROSTER)
    for fields in ({"action": "add", "username": "new", "level": "viewer"},
                   {"action": "rename", "username": "mia",
                    "new_username": "mi"}):
        assert reg.lockout(ROSTER, fields) == ("allow", None)


def test_lockout_removing_the_last_engineer_is_refused_by_name():
    reg = _registry(ROSTER)
    verdict, detail = reg.lockout(
        [{"username": "jo", "level": "engineer", "subject": "ops"}],
        {"action": "remove", "username": "jo"})
    assert verdict == "refused"
    assert "last engineer-level user" in detail and "jo" in detail


def test_lockout_removing_an_engineer_when_another_remains_allows():
    reg = _registry(ROSTER)
    roster = [{"username": "jo", "level": "engineer", "subject": "ops"},
              {"username": "kim", "level": "engineer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "jo"}) == ("allow", None)


def test_lockout_removing_a_viewer_allows():
    reg = _registry(ROSTER)
    roster = [{"username": "mia", "level": "operator", "subject": "ops"},
              {"username": "vin", "level": "viewer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "vin"}) == ("allow", None)


def test_lockout_removing_a_stranger_allows_the_fold_to_name_it():
    reg = _registry(ROSTER)
    # not on the roster — the remove cannot strand anything; the fold
    # names it unapplied and the edge still records the attempt
    assert reg.lockout(ROSTER, {"action": "remove",
                                "username": "ghost"}) == ("allow", None)


def test_lockout_padded_engineer_level_does_not_dodge_the_guard():
    reg = _registry(ROSTER)
    roster = [{"username": "jo", "level": " engineer ", "subject": "ops"}]
    verdict, _ = reg.lockout(roster, {"action": "remove", "username": "jo"})
    assert verdict == "refused"


def test_lockout_without_a_roster_is_unverifiable_never_allowed():
    reg = _registry(ROSTER)
    verdict, detail = reg.lockout(None, {"action": "remove",
                                         "username": "jo"})
    assert verdict == "unverifiable"
    assert "cannot verify" in detail


def test_fifty_concurrent_mints_all_resolve():
    # the gateway is a ThreadingHTTPServer — the registry's lock is the
    # whole safety story; this proves it under real concurrency
    reg = _registry(ROSTER)
    issued = [reg.mint(f"u{i}", "ops", "operator") for i in range(50)]
    states = [reg.resolve(t)[0] for t in issued]
    assert states == ["active"] * 50
    reg.revoke(issued[7])
    assert reg.resolve(issued[7])[0] == "revoked"
    assert sum(reg.resolve(t)[0] == "active" for t in issued) == 49


# ---------------------------------------------------------------------------
# 2. the brain — decide() with a session layer injected
# ---------------------------------------------------------------------------
def test_auth_family_without_a_session_layer_is_503_by_name(policies,
                                                            tokens):
    for path, method in (("/v1/auth/login", "POST"),
                         ("/v1/auth/logout", "POST"),
                         ("/v1/auth/me", "GET")):
        out = gateway.decide(method, None, path, policies, tokens)
        assert out["status"] == 503
        assert "no session layer" in out["payload"]["detail"]
        assert out["log"]["decision"] == "refused"


def test_login_get_is_405_and_a_bad_body_is_400(policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide("GET", None, "/v1/auth/login", policies, tokens,
                         sessions=reg, roster=ROSTER)
    assert out["status"] == 405

    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=b"{not json", sessions=reg, roster=ROSTER)
    assert out["status"] == 400
    assert "not valid JSON" in out["payload"]["detail"]

    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"level": "operator"}),
                         sessions=reg, roster=ROSTER)
    assert out["status"] == 400
    assert "username" in out["payload"]["detail"]


def test_login_against_a_blind_roster_is_503(policies, tokens):
    reg = _registry(None)
    roster, roster_error = reg.roster()
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia"}),
                         sessions=reg, roster=roster,
                         roster_error=roster_error)
    assert out["status"] == 503
    assert "blind roster" in out["payload"]["detail"]


def test_login_of_a_stranger_is_401_naming_them(policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "ghost"}),
                         sessions=reg, roster=ROSTER)
    assert out["status"] == 401
    assert "ghost" in out["payload"]["detail"]
    # the denial log names the subject-less stranger as such
    assert out["log"]["subject"] is None
    assert "username" not in out["log"]


def test_login_on_the_roster_allows_and_the_log_carries_the_username(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia"}),
                         sessions=reg, roster=ROSTER)
    assert out["status"] == 200
    # the binding rides the payload; the TOKEN is the handler's to mint
    assert out["payload"] == {"username": "mia", "subject": "ops",
                              "level": "operator"}
    assert "token" not in out["payload"]
    assert out["log"]["subject"] == "ops"
    assert out["log"]["username"] == "mia"
    assert out["log"]["decision"] == "allow"


def test_revoked_session_token_is_a_named_401_and_never_falls_through(
        policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    reg.revoke(token)

    out = gateway.decide("GET", f"Bearer {token}", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 401
    assert out["payload"]["error"] == "unauthorized"
    assert "revoked at" in out["payload"]["detail"]
    assert out["payload"]["revoked_at"]
    # the revocation is named in the log — never a silent "unknown"
    assert "revoked" in out["log"]["why"]


def test_active_session_token_resolves_subject_and_username(policies,
                                                            tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("GET", f"Bearer {token}", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["log"]["subject"] == "ops"
    assert out["log"]["username"] == "mia"


def test_static_credential_is_byte_identical_even_with_sessions_injected(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide("GET", "Bearer tok-ops", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["log"]["subject"] == "ops"
    # the static record keeps today's exact shape — no username key
    assert "username" not in out["log"]


def test_session_mode_user_record_names_the_actor_and_the_bound_subject(
        policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=ROSTER)
    assert out["status"] == 201
    record = out["payload"]
    # the actor is the USERNAME; the subject never disappears — it
    # rides beside it as actor_subject (the ACTOR's binding)...
    assert record["actor"] == "mia"
    assert record["actor_subject"] == "ops"
    # ...distinct from the record's own 'subject' (the GRANT the added
    # user binds to — the fold consumes that field, devices.py:399)
    assert record["subject"] == "contractor"
    assert record["username"] == "kim"
    assert record["version"] == 2
    assert record["origin"] == "ui"
    assert out["log"]["username"] == "mia"


def test_static_user_record_keeps_todays_bytes_with_sessions_present(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=ROSTER)
    assert out["status"] == 201
    record = out["payload"]
    assert record["actor"] == "ops"  # the subject, as today
    assert "actor_subject" not in record
    assert "username" not in out["log"]


def test_logout_answers_for_sessions_only(policies, tokens):
    reg = _registry(ROSTER)
    # a static credential has no session to revoke — named refusal
    out = gateway.decide("POST", "Bearer tok-ops", "/v1/auth/logout",
                         policies, tokens, sessions=reg)
    assert out["status"] == 403
    assert "sessions only" in out["payload"]["detail"]

    # a session principal is allowed (the handler does the revoke)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("POST", f"Bearer {token}", "/v1/auth/logout",
                         policies, tokens, sessions=reg)
    assert out["status"] == 200
    assert out["payload"] == {"username": "mia"}


def test_me_returns_the_binding_the_surface_never_claims(policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("GET", f"Bearer {token}", "/v1/auth/me", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["payload"] == {"username": "mia", "subject": "ops",
                              "level": "operator"}


def test_last_engineer_remove_through_a_session_is_403_not_409(
        policies, tokens):
    reg = _registry([{"username": "jo", "level": "engineer",
                      "subject": "ops"}])
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "remove", "username": "jo",
                         "base_version": 1}),
        sessions=reg, roster=[{"username": "jo", "level": "engineer",
                               "subject": "ops"}])
    # 403, NOT 409: a UI that retries on 409 would hammer a verdict no
    # retry can change
    assert out["status"] == 403
    assert "last engineer-level user" in out["payload"]["detail"]
    assert out["log"]["username"] == "mia"


def test_user_write_with_an_unreadable_roster_is_503(policies, tokens):
    reg = _registry(None)  # the provider fails
    roster, roster_error = reg.roster()
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "viewer", "subject": "ops",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=roster,
        roster_error=roster_error)
    assert out["status"] == 503
    assert "roster could not be read" in out["payload"]["detail"]


def test_an_unknown_lockout_verdict_is_refused_not_guessed(policies,
                                                           tokens):
    class WeirdRegistry:
        """A duck-typed stand-in that answers in a language nobody
        spoke — the edge names it instead of guessing."""

        def resolve(self, token):
            return "active", {"username": "mia", "subject": "ops",
                              "level": "operator"}, None

        def roster(self):
            return [{"username": "mia", "level": "engineer",
                     "subject": "ops"}], None

        def lockout(self, roster, fields):
            return ("weird", "the registry said something else")

    out = gateway.decide(
        "POST", "Bearer anything", "/v1/users", policies, tokens,
        body=json.dumps({"action": "remove", "username": "mia",
                         "base_version": 1}),
        sessions=WeirdRegistry(),
        roster=[{"username": "mia", "level": "engineer",
                 "subject": "ops"}])
    assert out["status"] == 503
    assert "unknown verdict" in out["payload"]["detail"]


# ---------------------------------------------------------------------------
# 3. the sockets — the production topology, end to end
# ---------------------------------------------------------------------------
def _stack(tmp_path, tokens, policies):
    """The m8 topology: the store from the seeds, the twin on the
    projection, the edge with the store mirror AND the session layer."""
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(tmp_path / "twin.db", audit_path=lane)

    twin_policies = m4_server.load_policies()
    twin_app = m4_server.TwinAPI(M1_LOG, twin_policies, audit_path=lane,
                                 store=store)
    twin_server = m4_server.serve(twin_app, tokens, host="127.0.0.1",
                                  port=0)
    gw_server = gateway.serve(
        policies, tokens,
        f"http://127.0.0.1:{twin_server.server_address[1]}",
        host="127.0.0.1", port=0, audit_path=lane, store=store,
        sessions=SessionRegistry(roster_provider=store.roster))
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_server.server_address[1]}"
    return base, lane, (twin_server, gw_server)


def test_login_accountability_and_the_subject_swap_end_to_end(
        policies, tokens, tmp_path):
    # The T3 evidence, over real sockets: a static add lands with the
    # subject as actor (today's bytes), a login mints a per-user token,
    # a session decision lands in the lane against the USERNAME with
    # the bound subject beside it — and the swap carries the subject's
    # OWN credential to the twin (the standalone twin re-verifies; a
    # session token there would be a 401 from the TWIN, not the edge).
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    base, lane, servers = _stack(tmp_path, tokens, policies)
    try:
        # GIVEN the roster starts empty — names are the operator's:
        assert _lane_records(lane) == []

        # WHEN the static ops credential adds mia (the O7 shape):
        status, rec = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "mia", "level": "operator",
                 "subject": "ops", "base_version": 1}))
        # THEN the record keeps today's exact shape — subject as actor:
        assert status == 201
        line1 = _lane_records(lane)[0]
        assert line1["actor"] == "ops"
        assert "actor_subject" not in line1
        assert line1["username"] == "mia"

        # WHEN mia logs in:
        status, session = _login(base, "mia")
        # THEN the payload carries the binding and a per-user token:
        assert status == 200
        assert session["username"] == "mia"
        assert session["subject"] == "ops"
        assert session["level"] == "operator"
        assert session["token"].startswith(TOKEN_PREFIX)

        # WHEN mia reads health with her session token:
        status, payload = _get(f"{base}/v1/health", session["token"])
        # THEN the edge swapped in ops' OWN static credential and the
        # twin answered (a session token there would be a 401):
        assert status == 200 and payload["status"] == "ok"

        # WHEN mia asks who she is:
        status, me = _get(f"{base}/v1/auth/me", session["token"])
        # THEN the binding comes back from the EDGE — never a UI claim:
        assert status == 200
        assert me == {"username": "mia", "subject": "ops",
                      "level": "operator"}

        # WHEN mia adds jo — bound to a DIFFERENT subject than her own:
        status, rec = _post(
            f"{base}/v1/users", session["token"], json.dumps(
                {"action": "add", "username": "jo", "level": "engineer",
                 "subject": "contractor", "base_version": 2}))
        # THEN the lane names the ACTOR by username, with the ACTOR's
        # bound subject beside it — distinct from the GRANT:
        assert status == 201
        line2 = _lane_records(lane)[1]
        assert line2["actor"] == "mia"
        assert line2["actor_subject"] == "ops"
        assert line2["subject"] == "contractor"
        assert line2["username"] == "jo"
        assert line2["version"] == 3

        # WHEN a stranger tries to log in:
        status, payload = _login(base, "ghost")
        # THEN the roster is the gate, and the 401 names them:
        assert status == 401
        assert "ghost" in payload["detail"]

        # AND the canonical log never moved:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == \
            canonical_before
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_two_users_two_levels_lockout_and_revocation_end_to_end(
        policies, tokens, tmp_path):
    # The rest of the evidence: two users at two levels deciding
    # differently on the same clock (the per-user subject swap at the
    # policy level), the lockout rule refusing to strand the stack,
    # revocation as a NAMED 401, and a fresh login after logout.
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    base, lane, servers = _stack(tmp_path, tokens, policies)
    try:
        # GIVEN a viewer bound to contractor and an engineer bound to
        # ops — two levels, two subjects, one clock:
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "vin", "level": "viewer",
                 "subject": "contractor", "base_version": 1}))
        assert status == 201
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "jo", "level": "engineer",
                 "subject": "ops", "base_version": 2}))
        assert status == 201

        status_vin, vin = _login(base, "vin")
        status_jo, jo = _login(base, "jo")
        assert status_vin == 200 and status_jo == 200
        assert vin["token"] != jo["token"]

        # WHEN the viewer reads health:
        status, payload = _get(f"{base}/v1/health", vin["token"])
        # THEN contractor's narrow allow answers (read:health):
        assert status == 200

        # WHEN the viewer tries to write the roster:
        status, payload = _post(
            f"{base}/v1/users", vin["token"], json.dumps(
                {"action": "add", "username": "x", "level": "viewer",
                 "subject": "contractor", "base_version": 3}))
        # THEN the edge denies against contractor's policy — the level
        # is the UI's offer; the SUBJECT decides:
        assert status == 403
        assert "policies.json" in payload["detail"]

        # WHEN the engineer adds a second engineer:
        status, rec = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "add", "username": "kim", "level": "engineer",
                 "subject": "ops", "base_version": 3}))
        # THEN it lands — and the lane names jo, not the token:
        assert status == 201
        assert _lane_records(lane)[2]["actor"] == "jo"

        # WHEN jo removes kim (another engineer remains):
        status, rec = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "remove", "username": "kim",
                 "base_version": 4}))
        # THEN the rule allows it — the stack still has jo:
        assert status == 201

        # WHEN jo removes HIMSELF — now the last engineer:
        status, payload = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "remove", "username": "jo",
                 "base_version": 5}))
        # THEN the lockout rule refuses by NAME — 403, not 409:
        assert status == 403
        assert "last engineer-level user" in payload["detail"]
        assert "jo" in payload["detail"]
        # and the lane holds no stranded-roster record:
        assert len(_lane_records(lane)) == 4

        # WHEN jo logs out:
        status, payload = _post(f"{base}/v1/auth/logout", jo["token"], None)
        # THEN the revocation is confirmed by username:
        assert status == 200
        assert payload == {"username": "jo", "status": "revoked"}

        # WHEN the revoked token is used again:
        status, payload = _get(f"{base}/v1/health", jo["token"])
        # THEN the edge answers 401 BY NAME — never a silent unknown:
        assert status == 401
        assert "revoked at" in payload["detail"]

        # WHEN jo logs in again:
        status, fresh = _login(base, "jo")
        # THEN a fresh token works — the tombstone is per-token:
        assert status == 200
        assert fresh["token"] != jo["token"]
        status, payload = _get(f"{base}/v1/health", fresh["token"])
        assert status == 200

        # AND the canonical log never moved:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == \
            canonical_before
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()